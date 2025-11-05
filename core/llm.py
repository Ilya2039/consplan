"""Инициализация клиента GigaChat (ленивый синглтон) с конфигом из settings."""

from __future__ import annotations
import logging
from typing import Optional
from langchain_gigachat import GigaChat
from core.settings import settings

__all__ = ["get_llm"]

_LLM_INSTANCE: Optional[GigaChat] = None

def get_llm() -> GigaChat:
    """
    Ленивый синглтон. Создаём один раз и шарим по всем модулям.
    Безопасно падаем с понятным логом, если конфиг не задан.
    """
    global _LLM_INSTANCE
    if _LLM_INSTANCE is not None:
        return _LLM_INSTANCE

    try:
        _LLM_INSTANCE = GigaChat(
            credentials=settings.GIGACHAT_AUTH,
            verify_ssl_certs=settings.GIGACHAT_VERIFY_SSL,
            scope=settings.GIGACHAT_SCOPE,
            model=settings.GIGACHAT_MODEL,
            temperature=settings.GIGACHAT_TEMPERATURE,
            profanity_check=False,
            timeout=settings.GIGACHAT_TIMEOUT,
        )
        return _LLM_INSTANCE
    except Exception as e:
        logging.exception("LLM init failed")
        raise RuntimeError(
            "Не удалось инициализировать GigaChat. "
            "Проверь переменные окружения / config.yaml"
        ) from e