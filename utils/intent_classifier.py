"""Классификация интентов и промптовая оркестрация (подветка плана и продукт-линк)."""

import re
from typing import Final, Set, Tuple, Literal

from prompts.all_prompts import (
    CLIENT_INTENT_PROMPT,
    CLASSIFIER_PROMPT,
    HUMAN_READABLE,
    PLAN_SUBROUTE_PROMPT,
    EXTRACT_PRODUCTS_PROMPT,
    _ATTR_PROMPT,
)

from core.llm import get_llm
llm = get_llm()

# Допустимые категории классификации
_ALLOWED_CATEGORIES: Final[Set[str]] = {
    "plan_question",
    "modify_plan",
    "product_question",
    "finance_question",
}


def classify_question(question: str) -> str:
    """
    Классифицирует вопрос пользователя по заданным категориям.

    Логика:
        1. Если вопрос содержит ИНН (10 цифр подряд) → "plan_question".
        2. Если в вопросе упоминается одно из читаемых названий витрины → "plan_question".
        3. Иначе вопрос отправляется в GigaChat для классификации.
        4. Если ответ от LLM не входит в допустимые категории → возвращается "general".

    Args:
        question (str): Вопрос пользователя.

    Returns:
        str: Категория вопроса.
    """
    # Классификация через LLM (без предварительных эвристик)
    category: str = (
        llm.invoke(CLASSIFIER_PROMPT.format(question=question))
        .content.strip()
        .lower()
    )
    # Если модель вернула что-то вне разрешённого списка — считаем как plan_question
    return category if category in _ALLOWED_CATEGORIES else "plan_question"


def classify_company_question_intent(question: str) -> str:
    """
    Определяет намерение пользователя при вопросе о компании.

    Возможные результаты:
        - "plan_info": Запрос информации о плане.
        - "external_info": Запрос внешней информации.
        - "none": Если категория не распознана.

    Args:
        question (str): Вопрос пользователя.

    Returns:
        str: Намерение ("plan_info", "external_info" или "none").
    """
    intent: str = (
        llm.invoke(CLIENT_INTENT_PROMPT.format(question=question))
        .content.strip()
        .lower()
    )
    return intent if intent in {"plan_info", "external_info"} else "none"


def classify_plan_subroute(question: str) -> Literal["qa", "consultation"]:
    """Подветка для plan_question: qa | consultation (решает LLM)."""
    sub = (
        llm.invoke(PLAN_SUBROUTE_PROMPT.format(question=question))
        .content.strip()
        .lower()
    )
    return "consultation" if sub == "consultation" else "qa"


def product_attr_gate(question: str) -> bool:
    """
    True если вопрос про ОДИН продукт и атрибут curator|describe (решает LLM), иначе False.
    """
    raw = llm.invoke(EXTRACT_PRODUCTS_PROMPT.format(question=question)).content.strip()
    names: list[str] = []
    try:
        import json as _json
        arr = _json.loads(raw)
        if isinstance(arr, list):
            names = [str(x).strip() for x in arr if str(x).strip()]
    except Exception:
        pass
    if not names:
        return False
    attr = llm.invoke(_ATTR_PROMPT.format(question=question)).content.strip().lower()
    return attr in {"curator", "describe"}


def orchestrate(question: str) -> Tuple[str, str]:
    """
    Возвращает (intent, subroute). subroute задан только для plan_question.
    Всё решается промптами; без эвристик.
    """
    intent = classify_question(question)
    if intent == "plan_question":
        return intent, classify_plan_subroute(question)
    return intent, ""