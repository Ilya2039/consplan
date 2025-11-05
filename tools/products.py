"""Работа с продуктами: извлечение и сопоставление названий, атрибуты,
краткие описания, сравнение и обоснования в контексте плана."""

import json
import re
import logging
import hashlib
from datetime import datetime
from textwrap import shorten
from typing import List, Dict, Optional

import pandas as pd
from docx import Document
from pathlib import Path

from utils.logger import log_event, _append, log_gigachat_response
from prompts.all_prompts import (
    EXTRACT_PRODUCTS_PROMPT,
    COMPARE_PRODUCTS_PROMPT,
    EXTRACT_TASK_NAME_PROMPT,
    COMPARE_DIFF_PROMPT,
    _MATCH_PROMPT,
    _PRODUCT_INTENT_PROMPT,
    _ATTR_PROMPT,
    _PRODUCT_ANSWER_MODE_PROMPT,
    PRODUCT_REASON_WITH_PLAN_PROMPT,
    PRODUCT_DESCRIBE_BRIEF_PROMPT,
)

from core.llm import get_llm
from core.settings import settings
from tools.schema_loader import load_product_schema

llm = get_llm()

# ──────────────────────────────────────────────────────────────────────────
# Колонки Excel — берём из YAML-схемы (демо/тестовые имена, в проде — из витрин)
# ──────────────────────────────────────────────────────────────────────────
_schema = load_product_schema()
NAME_COLUMN: str = _schema["excel_columns"]["name"]
DESC_COLUMN: str = _schema["excel_columns"]["description"]
CURATOR_COLUMN: str = _schema["excel_columns"]["curator"]
GROUP_COLUMN: str = _schema["excel_columns"]["group"]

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
    """Определяет намерение вопроса о продукте с учётом факта наличия названий в каталоге.

    Правила (более стабильные):
    - Если в вопросе нашлось >=2 валидных названий → compare.
    - Если нашлось ровно 1 валидное название → attribute.
    - Если ни одного названия:
        • raw_intent in {modify_plan, general} → вернуть как есть,
        • иначе → plan_question (пусть решает другая ветка).
    """
    raw_intent = llm.invoke(_PRODUCT_INTENT_PROMPT.format(q=question)).content.strip().lower()

    raw_names = llm.invoke(EXTRACT_PRODUCTS_PROMPT.format(question=question)).content.strip()
    names = list(dict.fromkeys(_parse_llm_products(raw_names)))
    matched = [n for n in names if _best_match_giga(n, df.index.tolist())]

    if len(matched) >= 2:
        return "compare"
    if len(matched) == 1:
        return "attribute"

    # нет валидных названий — отдаём управление наверх
    return raw_intent if raw_intent in {"modify_plan", "general"} else "plan_question"


def _attribute_from_question(question: str) -> str:
    """Определяет атрибут продукта из вопроса."""
    attr = llm.invoke(_ATTR_PROMPT.format(question=question)).content.strip().lower()
    return attr if attr in {"curator", "group", "describe"} else "describe"


def _shorten_description(desc: str, question: str, max_len: int = 200) -> str:
    """
    Если в вопросе есть триггеры краткости ("кратк", "коротк", "brief"),
    возвращает первую осмысленную фразу/строку описания и обрезает по max_len.
    Иначе возвращает исходное описание как есть.
    """
    ql = question.lower()
    need_brief = any(k in ql for k in ("кратк", "коротк", "brief", "short"))
    if not need_brief:
        return desc

    # Возьмём первую строку до перевода строки/маркированного списка
    first_line = desc.strip().splitlines()[0].strip()
    # Разделим на предложения по точке/вопрос/воскл знакам
    import re as _re
    parts = [p.strip() for p in _re.split(r"(?<=[\.!?])\s+", first_line) if p.strip()]
    sentence = parts[0] if parts else first_line
    if len(sentence) > max_len:
        return (sentence[: max_len - 1] + "…").rstrip()
    return sentence

def _product_answer_mode(question: str) -> str:
    mode = llm.invoke(_PRODUCT_ANSWER_MODE_PROMPT.format(q=question)).content.strip().lower()
    if mode not in {"describe", "reason"}:
        mode = "describe"
    # Локальная эвристика: вопросы вида «нужно ли добавить …?» считаем рассуждением
    ql = question.lower()
    if any(k in ql for k in ("нужно ли добавить", "есть ли смысл добавить", "стоит ли добавить", "предложить", "add this product")):
        mode = "reason"
    return mode


def _coerce_cell_to_str(row_or_df: pd.DataFrame | pd.Series, column_name: str) -> str:
    """
    Возвращает строковое значение ячейки безопасно, даже если индекс неуникален
    и loc вернул DataFrame/Series с несколькими значениями.
    """
    try:
        # Если вернулся DataFrame (дубликаты индекса)
        if isinstance(row_or_df, pd.DataFrame):
            series = row_or_df[column_name]
            # series: pd.Series из колонки, взять первый непустой
            vals = [str(x).strip() for x in series.dropna().tolist() if str(x).strip()]
            return vals[0] if vals else ""

        # Если вернулся Series (одна строка) и колонка в нём — скаляр
        if isinstance(row_or_df, pd.Series):
            val = row_or_df.get(column_name)
            if isinstance(val, pd.Series):
                vals = [str(x).strip() for x in val.dropna().tolist() if str(x).strip()]
                return vals[0] if vals else ""
            return str(val).strip() if val is not None else ""
    except Exception:
        pass
    return ""


def _answer_single(df: pd.DataFrame, question: str, product: str) -> str:
    """Формирует ответ для одного продукта."""
    match = _best_match_giga(product, df.index.tolist())
    if not match:
        return "Я не знаю такого продукта. Попробуйте предложить другой продукт."

    row = df.loc[match]
    attr = _attribute_from_question(question)

    if attr == "curator":
        curator = _coerce_cell_to_str(row, CURATOR_COLUMN)
        return f"Куратор продукта «{match}» — <b>{curator}</b>." if curator else f"Куратор для «{match}» не указан."
    if attr == "group":
        group = _coerce_cell_to_str(row, GROUP_COLUMN)
        return f"Продукт «{match}» относится к группе «<b>{group}</b>»." if group else f"Группа для «{match}» не указана."
    desc = _coerce_cell_to_str(row, DESC_COLUMN)
    if not desc:
        return f"Описание для «{match}» отсутствует."
    # Если просят кратко — просим LLM сжать описание под вопрос
    ql = question.lower()
    if any(k in ql for k in ("кратк", "коротк", "brief", "short")):
        prompt = PRODUCT_DESCRIBE_BRIEF_PROMPT.format(description=desc, question=question)
        try:
            brief = llm.invoke(prompt).content.strip()
            log_gigachat_response(brief, context="products_brief_description")
        except Exception:
            brief = desc
        # Уберём дублирование названия в начале, если модель его добавила
        try:
            pattern = re.compile(rf'^\s*{re.escape(match)}\s*[—\-:]*\s*', flags=re.IGNORECASE)
            brief = pattern.sub('', brief).strip()
        except Exception:
            pass
        return f"<b>{match}</b> — {brief}"
    # Иначе отдаём полное описание
    return f"<b>{match}</b> — {desc}"


def _compare_logic(user_question: str, descriptions: Dict[str, str], task_text: str, *, verbose: bool = False) -> str:
    """Формирует сравнение двух продуктов на основе описаний и текста задачи."""
    block = "\n\n".join(f"{k}: {v}" for k, v in descriptions.items())
    base_prompt = COMPARE_PRODUCTS_PROMPT if any(w in user_question.lower() for w in ("почему", "вместо")) else COMPARE_DIFF_PROMPT
    prompt = base_prompt.format(products=block, task_text=task_text or "нет текста задачи", question=user_question)
    if verbose:
        logging.info("🔸 PROMPT (products compare) to GigaChat:\n%s", shorten(prompt, 400))
    response = llm.invoke(prompt).content.strip()
    log_gigachat_response(response, context="products_compare")
    return response


def _task_title_from_question(question: str) -> str:
    """Извлекает название задачи из вопроса."""
    return llm.invoke(EXTRACT_TASK_NAME_PROMPT.format(question=question)).content.strip()


def _justify_product_for_plan(
    df: pd.DataFrame,
    question: str,
    product: str,
    plan_path: Optional[str],
    *,
    verbose: bool = False,
) -> str:
    """
    Обоснование одного продукта под контекст плана: берём описание продукта
    и task_text из плана (если есть) и просим LLM дать reasoning-ответ.
    """
    match = _best_match_giga(product, df.index.tolist())
    if not match:
        return "Я не знаю такого продукта. Попробуйте предложить другой продукт."

    row = df.loc[match]
    desc = _coerce_cell_to_str(row, DESC_COLUMN)
    descriptions = {match: desc}

    # Попытаемся получить task_text (фрагмент задачи). Если не удалось — подадим весь план как контекст.
    plan_text = ""
    task_text = ""
    try:
        if plan_path:
            if Path(plan_path).suffix.lower() == ".json":
                with open(plan_path, "r", encoding="utf-8") as f:
                    plan_text = json.dumps(json.load(f), ensure_ascii=False, indent=2)
            elif Path(plan_path).suffix.lower() == ".docx":
                doc = Document(plan_path)
                plan_text = "\n".join(p.text.strip() for p in doc.paragraphs if p.text.strip())
            # приоритезируем точечный контекст задачи
            task_text = _task_text(plan_path, _task_title_from_question(question))
    except Exception:
        if verbose:
            logging.exception("justify: context extraction failed")

    # Если task_text есть — используем узкий промпт сравнения; иначе — reasoning с полным планом
    if task_text:
        return _compare_logic(question, descriptions, task_text, verbose=verbose)

    if plan_text:
        prompt = PRODUCT_REASON_WITH_PLAN_PROMPT.format(
            plan_text=plan_text,
            product_description=desc or "",
            question=question,
        )
        response = llm.invoke(prompt).content.strip()
        log_gigachat_response(response, context="products_justify_plan")
        return response

    # Фоллбек: только описание
    return f"<b>{match}</b> — {desc}" if desc else f"Описание для «{match}» отсутствует."


def _task_text(plan_path: str, task_title: str) -> str:
    """
    Возвращает текст задачи по заголовку из DOCX или JSON, в зависимости от расширения файла.
    """
    ext = Path(plan_path).suffix.lower()
    if ext == ".docx":
        return _task_text_from_docx(plan_path, task_title)
    if ext == ".json":
        return _task_text_from_json(plan_path, task_title)
    return ""


def _task_text_from_docx(docx_path: str, task_title: str) -> str:
    """Извлекает текст задачи по заголовку из DOCX-документа.

    Ищет раздел, начинающийся с «Задача …», затем собирает строки до
    следующего заголовка раздела. Возвращает склеенный текст.
    """
    doc = Document(docx_path)
    task_lower = task_title.lower()
    lines, taking = [], False

    for para_text in (p.text.strip() for p in doc.paragraphs if p.text.strip()):
        lowered = para_text.lower()
        if lowered.startswith("задача") and task_lower in lowered:
            taking = True
            lines.append(para_text)
            continue
        if taking and _looks_like_new_section_header(para_text):
            break
        if taking:
            lines.append(para_text)

    return "\n".join(lines).strip()


def _task_text_from_json(json_path: str, task_title: str) -> str:
    """Извлекает текст задачи по заголовку из JSON-документа.

    Поддерживает структурированный JSON (узлы с полями title/text/description…)
    и markdown-подобный текст внутри строк. Возвращает краткий фрагмент задачи.
    """
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    target = task_title.strip()
    matches: List[str] = []

    def walk(node):
        if isinstance(node, dict):
            title = node.get("title") or node.get("name") or node.get("heading")
            if isinstance(title, str) and title.strip() == target:
                for key in ("text", "description", "content", "body", "notes", "details", "summary"):
                    val = node.get(key)
                    if isinstance(val, str) and val.strip():
                        matches.append(val.strip())
                        break
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)
    if matches:
        # Нашли структурированный узел с текстом задачи
        return matches[0]

    # Фоллбек: JSON содержит markdown-текст (как в file.json). Пытаемся извлечь
    # контекст задачи вместе с рекомендациями на основе заголовков.
    try:
        return _task_context_from_markdown_json(json_path, task_title)
    except Exception:
        return ""


def _looks_like_new_section_header(text: str) -> bool:
    """Возвращает True, если строка похожа на заголовок нового раздела.

    Признаки: начинается с «Задача», «Этап», «Раздел» или нумерованного паттерна
    вида «1. …», «2) …». Нужна для корректного вычленения границ задачи.
    """
    t = text.strip()
    low = t.lower()
    return (
        low.startswith("задача ")
        or low.startswith("этап ")
        or low.startswith("раздел ")
        or bool(re.match(r"^\d+[\).]\s+", t))
    )


def _guess_stage_from_question(question: str) -> Optional[str]:
    """Пытается извлечь номер этапа из вопроса пользователя.

    Поддерживает формы «этап №3» и «этап 3». Возвращает номер этапа или None.
    """
    m = re.search(r"этап\s*№?\s*(\d+)", question, flags=re.IGNORECASE)
    return m.group(1) if m else None


def _task_context_from_markdown_json(json_path: str, task_title: str) -> str:
    """
    Извлекает из JSON (где значения — markdown) контекст задачи:
    Этап → Задача → Рекомендации (+ Продукты, если есть).
    Возвращает компактный текст, пригодный для промпта.
    """
    with open(json_path, "r", encoding="utf-8") as f:
        raw = json.load(f)

    # Склеим все строковые поля (кроме явных служебных) в один markdown-текст
    md_parts: List[str] = []
    for k, v in raw.items():
        if isinstance(v, str) and k != "epk_id":
            md_parts.append(v)
    md = "\n\n".join(md_parts)

    # Нормализуем кавычки для стабильного сравнения названия задачи
    norm_title = _sanitize(task_title)

    # Найдём секции этапов
    stage_re = re.compile(r"^###\s*Этап\s*№\s*(\d+)[^\n]*\n(?P<body>[\s\S]*?)(?=\n###\s*Этап|\Z)", re.MULTILINE)
    task_re = re.compile(r"^####\s*Задача:\s*(?P<title>.+?)\s*\n(?P<body>[\s\S]*?)(?=\n####\s*Задача:|\n###\s*Этап|\Z)", re.MULTILINE)
    recs_re = re.compile(r"^#####\s*Рекомендации:\s*\n(?P<rec>[\s\S]*?)(?=\n#####\s|\n####\s|\n###\s|\Z)", re.MULTILINE)
    products_re = re.compile(r"^#####\s*Продукты\s*Сбера:?\s*\n(?P<prod>[\s\S]*?)(?=\n#####\s|\n####\s|\n###\s|\Z)", re.MULTILINE)

    stage_hint = None
    # Попробуем вытащить номер этапа из вопроса (если был)
    stage_hint = _guess_stage_from_question(json_path)  # placeholder; will be replaced below

    # Исправление: stage_hint берём из вопроса, а не из пути
    stage_hint = _guess_stage_from_question("")  # default None
    # Вызовем ещё раз ниже из вызывающего контекста при формировании task_text

    best_fragment = ""

    for m_stage in stage_re.finditer(md):
        stage_num = m_stage.group(1)
        stage_body = m_stage.group("body") or ""

        # Если указан hint по номеру этапа и он не совпал — пропускаем
        # (если hint пуст — берём любой)
        if stage_hint and stage_hint != stage_num:
            continue

        # Пройдемся по задачам в пределах этапа
        for m_task in task_re.finditer(stage_body):
            title = _sanitize(m_task.group("title") or "")
            task_body = m_task.group("body") or ""

            if norm_title and title and norm_title.lower() != title.lower():
                continue

            # Рекомендации
            recs_m = recs_re.search(task_body)
            recs = (recs_m.group("rec") or "").strip() if recs_m else ""

            # Продукты (если есть)
            prod_m = products_re.search(task_body)
            prods = (prod_m.group("prod") or "").strip() if prod_m else ""

            fragment_lines: List[str] = []
            fragment_lines.append(f"Этап №{stage_num}")
            if title:
                fragment_lines.append(f"Задача: {title}")
            if recs:
                fragment_lines.append("Рекомендации:\n" + recs.strip())
            if prods:
                fragment_lines.append("Продукты:\n" + prods.strip())

            best_fragment = "\n\n".join(fragment_lines).strip()
            if best_fragment:
                return best_fragment

        # Если точной задачи не нашли, но есть тело этапа — вернём сокращённый контекст этапа
        if stage_body.strip() and not norm_title:
            snippet = stage_body.strip()
            return f"Этап №{stage_num}\n\n{snippet[:1200]}"

    return best_fragment


@log_event("products")
def compare_products_in_plan(
    docx_path: Optional[str],
    question: str,
    excel_path: Optional[str] = None,
    *,
    verbose: bool = False,
) -> str:
    """
    Сравнивает продукты из плана или возвращает атрибут продукта на основе вопроса.
    """
    real_xlsx = excel_path or settings.PRODUCTS_XLSX
    df = pd.read_excel(real_xlsx)[[NAME_COLUMN, DESC_COLUMN, CURATOR_COLUMN, GROUP_COLUMN]].set_index(NAME_COLUMN)

    intent = _product_intent(question, df)
    if intent not in {"attribute", "compare"}:
        raise ValueError("❌ Не удалось классифицировать запрос о продукте.")

    raw_names = llm.invoke(EXTRACT_PRODUCTS_PROMPT.format(question=question)).content.strip()
    product_names = list(dict.fromkeys(_parse_llm_products(raw_names)))[:2]

    if intent == "attribute":
        if not product_names:
            raise ValueError("❌ Не удалось определить название продукта.")
        if _product_answer_mode(question) == "reason":
            answer = _justify_product_for_plan(df, question, product_names[0], docx_path, verbose=verbose)
        else:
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
        row1 = df.loc[prod1]
        row2 = df.loc[prod2]
        descriptions = {
            prod1: _coerce_cell_to_str(row1, DESC_COLUMN),
            prod2: _coerce_cell_to_str(row2, DESC_COLUMN),
        }
        # Если путь к плану отсутствует, сравниваем только по описаниям продуктов
        task_text = ""
        try:
            if docx_path:
                task_text = _task_text(docx_path, _task_title_from_question(question))
        except Exception:
            if verbose:
                logging.exception("task_text extraction failed; fallback to descriptions only")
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