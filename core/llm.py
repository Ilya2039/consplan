"""Инициализация клиента GigaChat (ленивый синглтон).

Поддерживает два режима:
- Стандартный langchain_gigachat.GigaChat на основе local settings.
- Банковский «durable» клиент из new_giga/* при наличии переменной окружения NEW_GIGA=1
  и корректно заданных env для GIGACHAT_HOST/PORT/… (см. new_giga/config.py).
"""

from __future__ import annotations
import logging
import os
from typing import Optional, Any
from langchain_gigachat import GigaChat
from core.settings import settings

__all__ = ["get_llm"]

_LLM_INSTANCE: Optional[Any] = None

def get_llm():
    """
    Ленивый синглтон. Создаём один раз и шарим по всем модулям.
    Безопасно падаем с понятным логом, если конфиг не задан.
    """
    global _LLM_INSTANCE
    if _LLM_INSTANCE is not None:
        return _LLM_INSTANCE

    try:
        if os.getenv("NEW_GIGA") == "1":
            # Используем «durable»-клиент из core.new_giga через контекст
            from core.new_giga.context import APP_CTX
            _LLM_INSTANCE = APP_CTX.get_gigachat()
        else:
            # Стандартный клиент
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