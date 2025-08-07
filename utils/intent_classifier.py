import re
from typing import Final, Set

from langchain_gigachat import GigaChat
from config import AUTH
from prompts.all_prompts import CLIENT_INTENT_PROMPT, CLASSIFIER_PROMPT, HUMAN_READABLE

llm: GigaChat = GigaChat(
    credentials=AUTH,
    verify_ssl_certs=False,
    scope="GIGACHAT_API_CORP",
    model="GigaChat-2-Max",
    profanity_check=False,
    timeout=999,
)

# Допустимые категории классификации
_ALLOWED_CATEGORIES: Final[Set[str]] = {
    "plan_question",
    "modify_plan",
    "product_question",
    "general",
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
    # Проверка ИНН
    if re.search(r"\b\d{10}\b", question):
        return "plan_question"

    # Проверка терминов из HUMAN_READABLE
    normalized_question: str = question.lower()
    if any(human_term.lower() in normalized_question
           for human_term in HUMAN_READABLE.values()):
        return "plan_question"

    # Классификация через LLM
    category: str = (
        llm.invoke(CLASSIFIER_PROMPT.format(question=question))
        .content.strip()
        .lower()
    )
    return category if category in _ALLOWED_CATEGORIES else "general"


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