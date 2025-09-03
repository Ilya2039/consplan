from utils.logger import log_event
from prompts.all_prompts import GENERAL_QUESTION_PROMPT
from typing import Final

from core.llm import get_llm
llm = get_llm()

@log_event("general")
def answer_general_question(question: str) -> str:
    """
    Отвечает на общий вопрос, используя GigaChat.

    Args:
        question (str): Вопрос пользователя.

    Returns:
        str: Ответ, сгенерированный моделью.
    """
    prompt: str = GENERAL_QUESTION_PROMPT.format(question=question)
    response = llm.invoke(prompt).content
    return response

