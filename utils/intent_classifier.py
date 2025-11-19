"""Классификация интентов и промптовая оркестрация (только промпты, без эвристик)."""

from typing import Final, Set, Literal

from prompts.all_prompts import (
    CLASSIFIER_PROMPT,
    CLIENT_INTENT_PROMPT,
    PLAN_CONSULTATION_TYPE_PROMPT,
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
        llm.invoke(PLAN_CONSULTATION_TYPE_PROMPT.format(question=question))
        .content.strip()
        .lower()
    )
    return "consultation" if sub == "consultation" else "qa"