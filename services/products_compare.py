import json
import re
import logging
import hashlib
from datetime import datetime
from textwrap import shorten
from typing import List, Dict, Optional

import pandas as pd
from docx import Document
from langchain_gigachat import GigaChat

from config import AUTH
from utils.logger import log_event, _append
from prompts.all_prompts import (
    EXTRACT_PRODUCTS_PROMPT,
    COMPARE_PRODUCTS_PROMPT,
    EXTRACT_TASK_NAME_PROMPT,
    COMPARE_DIFF_PROMPT,
    _MATCH_PROMPT,
    _PRODUCT_INTENT_PROMPT,
    _ATTR_PROMPT
)

llm: GigaChat = GigaChat(
    credentials=AUTH,
    verify_ssl_certs=False,
    scope="GIGACHAT_API_CORP",
    model="GigaChat-2-Max",
    profanity_check=False,
)

# Константы колонок Excel
NAME_COLUMN: str = "НАИМЕНОВАНИЕ ПРОДУКТА ДЛЯ КОНСАЛТ. ПЛАНА"
DESC_COLUMN: str = "Описание продукта"
CURATOR_COLUMN: str = "КУРАТОР"
GROUP_COLUMN: str = "ГРУППА ПРОДУКТОВ"

SMART_QUOTES = {"«": '"', "»": '"', "“": '"', "”": '"', "‘": '"', "’": '"'}


def _sanitize(text: str) -> str:
    """Заменяет «умные кавычки» на обычные и обрезает пробелы."""
    for bad, good in SMART_QUOTES.items():
        text = text.replace(bad, good)
    return text.strip()


def _parse_llm_products(raw: str) -> List[str]:
    """Парсит список продуктов из ответа LLM (в формате JSON или текста)."""
    text = _sanitize(raw)
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return [str(x).strip() for x in data if str(x).strip()]
        if isinstance(data, dict):
            return [str(v).strip() for v in data.values() if str(v).strip()]
    except Exception:
        pass
    return [g.strip() for g in re.findall(r'"([^"]+)"', text) if g.strip()]


def _best_match_giga(name: str, product_names: List[str]) -> Optional[str]:
    """Находит лучшее совпадение продукта через LLM."""
    prompt = _MATCH_PROMPT.format(
        input_name=name.strip(),
        product_list="\n".join(f"- {p}" for p in product_names),
    )
    raw = llm.invoke(prompt).content.strip()
    return raw if raw in product_names else None


def _product_intent(question: str, df: pd.DataFrame) -> str:
    """Определяет намерение вопроса о продукте."""
    raw_intent = llm.invoke(_PRODUCT_INTENT_PROMPT.format(q=question)).content.strip().lower()
    if raw_intent in {"attribute", "compare"}:
        raw_names = llm.invoke(EXTRACT_PRODUCTS_PROMPT.format(question=question)).content.strip()
        names = list(dict.fromkeys(_parse_llm_products(raw_names)))
        matched = [n for n in names if _best_match_giga(n, df.index.tolist())]
        if not matched:
            return "plan_question"
        return raw_intent
    return "plan_question" if raw_intent not in {"modify_plan", "general"} else raw_intent


def _attribute_from_question(question: str) -> str:
    """Определяет атрибут продукта из вопроса."""
    attr = llm.invoke(_ATTR_PROMPT.format(question=question)).content.strip().lower()
    return attr if attr in {"curator", "group", "describe"} else "describe"


def _answer_single(df: pd.DataFrame, question: str, product: str) -> str:
    """Формирует ответ для одного продукта."""
    match = _best_match_giga(product, df.index.tolist())
    if not match:
        return f"Не удалось найти информацию о продукте «{product}». Проверьте название или переформулируйте вопрос."

    row = df.loc[match]
    attr = _attribute_from_question(question)

    if attr == "curator":
        return f"Куратор продукта «{match}» — <b>{row[CURATOR_COLUMN]}</b>."
    if attr == "group":
        return f"Продукт «{match}» относится к группе «<b>{row[GROUP_COLUMN]}</b>»."
    return f"<b>{match}</b> — {row[DESC_COLUMN]}"


def _compare_logic(user_question: str, descriptions: Dict[str, str], task_text: str, *, verbose: bool = False) -> str:
    """Формирует сравнение двух продуктов на основе описаний и текста задачи."""
    block = "\n\n".join(f"{k}: {v}" for k, v in descriptions.items())
    base_prompt = COMPARE_PRODUCTS_PROMPT if any(w in user_question.lower() for w in ("почему", "вместо")) else COMPARE_DIFF_PROMPT
    prompt = base_prompt.format(products=block, task_text=task_text or "нет текста задачи", question=user_question)
    if verbose:
        logging.info("🔸 PROMPT to GigaChat:\n%s", shorten(prompt, 400))
    return llm.invoke(prompt).content.strip()


def _task_title_from_question(question: str) -> str:
    """Извлекает название задачи из вопроса."""
    return llm.invoke(EXTRACT_TASK_NAME_PROMPT.format(question=question)).content.strip()


def _task_text(docx_path: str, task_title: str) -> str:
    """Находит текст задачи в DOCX по заголовку."""
    doc = Document(docx_path)
    task_lower = task_title.lower()
    lines, taking = [], False

    for para_text in (p.text.strip() for p in doc.paragraphs if p.text.strip()):
        lowered = para_text.lower()
        if lowered.startswith("задача") and task_lower in lowered:
            taking = True
            lines.append(para_text)
            continue
        if taking and "продукт" in lowered:
            break
        if taking:
            lines.append(para_text)

    return "\n".join(lines).strip()

@log_event("products")
def compare_products_in_plan(
    docx_path: str,
    question: str,
    excel_path: str,
    *,
    verbose: bool = False,
) -> str:
    """
    Сравнивает продукты из плана или возвращает атрибут продукта на основе вопроса.

    Args:
        docx_path (str): Путь к DOCX с текстом плана.
        question (str): Вопрос пользователя.
        excel_path (str): Путь к Excel с данными продуктов.
        verbose (bool): Выводить дополнительную отладочную информацию.

    Returns:
        str: Ответ модели.
    """
    df = pd.read_excel(excel_path)[[NAME_COLUMN, DESC_COLUMN, CURATOR_COLUMN, GROUP_COLUMN]].set_index(NAME_COLUMN)

    intent = _product_intent(question, df)
    if intent not in {"attribute", "compare"}:
        raise ValueError("❌ Не удалось классифицировать запрос о продукте.")

    raw_names = llm.invoke(EXTRACT_PRODUCTS_PROMPT.format(question=question)).content.strip()
    product_names = list(dict.fromkeys(_parse_llm_products(raw_names)))[:2]

    if intent == "attribute":
        if not product_names:
            raise ValueError("❌ Не удалось определить название продукта.")
        answer = _answer_single(df, question, product_names[0])
    else:
        if len(product_names) < 2:
            raise ValueError("❌ Нужно упомянуть два продукта для сравнения.")

        mapped_products = [m for n in product_names if (m := _best_match_giga(n, df.index.tolist()))]
        if len(mapped_products) < 2:
            debug_info = (
                f"\n\n⚙️ raw: {shorten(raw_names, 200)}\n⚙️ names: {product_names}\n⚙️ map: {mapped_products}"
                if verbose else ""
            )
            raise ValueError("❌ Не удалось сопоставить оба продукта." + debug_info)

        prod1, prod2 = mapped_products[:2]
        descriptions = {
            prod1: df.loc[prod1][DESC_COLUMN],
            prod2: df.loc[prod2][DESC_COLUMN],
        }
        task_text = _task_text(docx_path, _task_title_from_question(question))
        answer = _compare_logic(question, descriptions, task_text, verbose=verbose)

    _append(
        {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "event": f"product_{intent}",
            "question": question,
            "products_raw": product_names,
            "products_mapped": mapped_products if intent == "compare" else product_names[:1],
            "answer": answer[:2000],
        },
        "files.json",
    )

    return answer