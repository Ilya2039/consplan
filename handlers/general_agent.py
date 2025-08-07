from langchain_gigachat import GigaChat
from config import AUTH
from utils.logger import log_event
from prompts.all_prompts import GENERAL_QUESTION_PROMPT
from typing import Final

llm: Final[GigaChat] = GigaChat(
    credentials=AUTH,
    verify_ssl_certs=False,
    scope="GIGACHAT_API_CORP",
    model="GigaChat-2-Max",
    profanity_check=False,
    timeout=999,
)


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

