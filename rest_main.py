"""REST API (FastAPI): одна ручка /ask с той же оркестрацией, что была в Telegram-боте."""

import logging
import os
import json
from datetime import datetime
from typing import List, Optional, Dict

from fastapi import FastAPI
from pydantic import BaseModel, Field

from core.settings import settings
from core.llm import get_llm
from tools.plan_consult import question_about_plan, answer_consultation_question
from tools.client_data import answer_about_client_data
from tools.file_loader import load_text_from_file
from utils.intent_classifier import classify_question, classify_company_question_intent
from utils.text_cleaner import remove_asterisks, strip_md_headers
from utils.logger import _append, log_dialog_line
from prompts.all_prompts import PLAN_CONSULTATION_TYPE_PROMPT, EXTRACT_PRODUCTS_PROMPT, _ATTR_PROMPT, PLAN_ANALYSIS_QUESTIONS_PROMPT
import pandas as pd
from utils.product_catalog import resolve_product_columns, catalog_fuzzy_lookup

os.makedirs(settings.LOG_DIR, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[logging.FileHandler(os.path.join(settings.LOG_DIR, "py.log"), encoding="utf-8")],
    force=True,
)

llm = get_llm()
app = FastAPI(title="Nitrofox REST")

# Подключим контекст new_giga к жизненному циклу при необходимости
import os as _os
if _os.getenv("NEW_GIGA") == "1":
    try:
        from core.new_giga.context import APP_CTX as _APP_CTX
        @app.on_event("startup")
        async def _startup_ctx():
            await _APP_CTX.on_startup()
        @app.on_event("shutdown")
        async def _shutdown_ctx():
            await _APP_CTX.on_shutdown()
    except Exception:
        pass

def build_context(history: List[Dict[str, str]] | None, user_message: str, turns: int = 10) -> str:
    """Формирует контекст диалога для LLM."""
    history = history or []
    context_parts = [
        f"{'Пользователь' if m.get('role') == 'user' else 'Ассистент'}: {m.get('content','')}"
        for m in history[-turns:]
    ]
    context_parts.append(f"Пользователь: {user_message}")
    return "\n".join(context_parts)


class AskRequest(BaseModel):
    question: str = Field(..., description="Вопрос пользователя")
    plan_text: Optional[str] = Field(None, description="Текст консалт-плана (если не передан original_path)")
    original_path: Optional[str] = Field(None, description="Путь к файлу плана (DOCX/JSON)")
    chat_history: Optional[List[Dict[str, str]]] = Field(default=None, description="История [{role, content}]")
    excluded_products: Optional[List[str]] = Field(default=None, description="Не предлагать эти продукты")


class AskResponse(BaseModel):
    answer: str
    topic: str
    plan_type: Optional[str] = None
    selected_product: Optional[str] = None
    excluded_products: Optional[List[str]] = None


@app.post("/ask", response_model=AskResponse)
def ask(req: AskRequest) -> AskResponse:
    """Единая ручка оркестрации: принимает вопрос и (опционально) план/путь/историю,
    возвращает короткий ответ и поля отладки."""
    text = req.question.strip()
    try:
        log_dialog_line("user", text, context="user_question")
    except Exception:
        pass

    plan_text = req.plan_text
    original_path = req.original_path
    epk_id = None
    if not plan_text and original_path:
        plan_text = load_text_from_file(original_path)
        if str(original_path).lower().endswith(".json"):
            try:
                with open(original_path, encoding="utf-8") as f:
                    epk_id = (json.load(f) or {}).get("epk_id")
            except Exception:
                epk_id = None

    topic_map = {
        "plan_question": "План/консалтинг",
        "product_question": "Продукты",
        "finance_question": "Финвитрина",
        "modify_plan": "Правки плана",
    }
    # История нужна раньше, т.к. ниже есть ранний спец-кейс
    history = req.chat_history or []
    excluded_products = list(dict.fromkeys(req.excluded_products or []))

    # Спец-кейс: «принятие» плана → сразу 6 уточняющих вопросов (ретро-логика из Telegram)
    if (plan_text and (not history)) and (not text or "прими план" in text.lower() or "принял план" in text.lower()):
        logging.info("Пользователь: %s", text or "[init/accept plan]")
        logging.info("Тема: План/консалтинг")
        logging.info("ROUTE -> plan (init_questions)")
        prompt6 = PLAN_ANALYSIS_QUESTIONS_PROMPT.format(plan_text=plan_text)
        answer6 = llm.invoke(prompt6).content.strip()
        try:
            log_dialog_line("bot", answer6, context="plan_init_questions")
        except Exception:
            pass
        return AskResponse(
            answer=remove_asterisks(strip_md_headers(answer6)),
            topic="План/консалтинг",
            plan_type="ordinary",
            selected_product=None,
            excluded_products=excluded_products or None,
        )

    intent = classify_question(text)
    company_intent = classify_company_question_intent(text)
    topic_human = topic_map.get(intent, intent)

    logging.info("Пользователь: %s", text)
    logging.info("Тема: %s", topic_human)
    logging.info("ROUTE: intent=%s company_intent=%s", intent, company_intent)

    # excluded_products уже инициализирован выше

    answer = ""
    selected_product = ""
    plan_type = None

    try:
        if intent == "finance_question" or (intent == "plan_question" and company_intent == "external_info"):
            logging.info("ROUTE -> finance")
            if not epk_id:
                raise ValueError("Не найден epk_id в JSON-файле.")
            answer = answer_about_client_data(text, settings.DATASET_CSV, epk_id)

        elif intent == "product_question":
            logging.info("ROUTE -> products")
            # 1) извлечь потенциальные названия и атрибут
            raw_names = llm.invoke(EXTRACT_PRODUCTS_PROMPT.format(question=text)).content.strip()
            try:
                import json as _json
                names = []
                arr = _json.loads(raw_names)
                if isinstance(arr, list):
                    names = [str(x).strip() for x in arr if str(x).strip()]
            except Exception:
                names = []
            attr = llm.invoke(_ATTR_PROMPT.format(question=text)).content.strip().lower()
            if attr not in {"curator", "describe", "group"}:
                attr = "describe"
            if not names:
                # нет явного названия — отдаём в плановую ветку
                intent = "plan_question"
            else:
                # 2) открыть Excel и найти лучшие совпадения
                real_xlsx = settings.PRODUCTS_XLSX
                df = pd.read_excel(real_xlsx, dtype=str)
                name_col, desc_col, curator_col = resolve_product_columns(df)
                target = names[0]
                match, _ = catalog_fuzzy_lookup(df, name_col, desc_col, target)
                if not match:
                    answer = "Я не нашёл такой продукт в каталоге. Уточните точное название."
                else:
                    row = df[df[name_col] == match].iloc[0]
                    if attr == "curator":
                        curator = str(row.get(curator_col, "")).strip()
                        answer = f"Куратор продукта «{match}» — {curator}." if curator else f"Куратор для «{match}» не указан."
                    elif attr == "group":
                        # иногда группа отсутствует — просто отдадим описание
                        cols_lower = {c.lower(): c for c in df.columns}
                        group_col = next((cols_lower[k] for k in cols_lower.keys() if "группа" in k or k.endswith("group")), curator_col)
                        group = str(row.get(group_col, "")).strip()
                        answer = f"Продукт «{match}» относится к группе «{group}»." if group else f"Группа для «{match}» не указана."
                    else:
                        desc = str(row.get("Описание продукта", row.get(desc_col, ""))).strip()
                        answer = f"{match} — {desc}" if desc else f"Описание для «{match}» отсутствует."
        elif intent == "plan_question":
            logging.info("ROUTE -> plan")
            plan_type = "ordinary"
            try:
                plan_type = (
                    llm.invoke(PLAN_CONSULTATION_TYPE_PROMPT.format(question=text)).content.strip().lower()
                )
                if plan_type not in {"ordinary", "generalized"}:
                    plan_type = "ordinary"
            except Exception:
                plan_type = "ordinary"
            logging.info("plan_type=%s", plan_type)

            if plan_type == "generalized":
                if not plan_text:
                    raise ValueError("Сначала передайте plan_text или original_path.")
                resp = answer_consultation_question(
                    plan_text,
                    build_context(history, text),
                    epk_id=epk_id,
                    csv_path=settings.DATASET_CSV if epk_id else None,
                    excluded_products=excluded_products,
                )
                if isinstance(resp, dict):
                    answer = resp.get("answer", "")
                    sel = (resp.get("selected_product") or "").strip()
                    if sel:
                        selected_product = sel
                        if sel not in excluded_products:
                            excluded_products.append(sel)
                else:
                    answer = str(resp)
            else:
                if not plan_text:
                    raise ValueError("Сначала передайте plan_text или original_path.")
                answer = question_about_plan(plan_text, build_context(history, text))
                alow = answer.strip().lower() if isinstance(answer, str) else ""
                if (not alow) or ("информац" in alow and "отсутств" in alow) or len(alow) < 5:
                    resp = answer_consultation_question(
                        plan_text,
                        build_context(history, text),
                        epk_id=None,
                        csv_path=None,
                        excluded_products=excluded_products,
                    )
                    if isinstance(resp, dict):
                        answer = resp.get("answer", "")
                        sel = (resp.get("selected_product") or "").strip()
                        if sel:
                            selected_product = sel
                            if sel not in excluded_products:
                                excluded_products.append(sel)
                    else:
                        answer = str(resp)

        elif intent == "modify_plan":
            raise ValueError("Правки плана этой ручкой не поддержаны.")
        else:
            if not plan_text:
                raise ValueError("Сначала передайте plan_text или original_path.")
            answer = question_about_plan(plan_text, build_context(history, text))

    except Exception as exc:
        logging.exception("dialog turn")
        answer = f"Не удалось обработать запрос: {exc}"

    if isinstance(answer, str):
        answer = remove_asterisks(strip_md_headers(answer))

    _append(
        {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "q": text,
            "a": (answer or "")[:2000],
            "topic": topic_human,
            "selected_product": selected_product,
        },
        "dialog.json",
    )
    try:
        log_dialog_line("bot", answer, context="final_answer")
    except Exception:
        pass

    return AskResponse(
        answer=answer or "",
        topic=topic_human,
        plan_type=plan_type,
        selected_product=selected_product or None,
        excluded_products=excluded_products or None,
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("rest_main:app", host="0.0.0.0", port=8000, reload=False)

