"""Лёгкий контекст приложения для new_giga-режима.

Назначение:
- единый logger;
- семафоры/лимитер для GigaChat;
- синглтон-инстанс RetryGigaChat;
- хуки on_startup/on_shutdown.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Optional
from aiolimiter import AsyncLimiter

from .config import APP_CONFIG
from .gigachat_durable import RetryGigaChat


class AppContext:
    _instance: "AppContext" | None = None

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if getattr(self, "_initialized", False):
            return
        self._initialized = True
        # logger
        self.logger = logging.getLogger("new_giga")
        # лимиты
        self.gigachat_semaphore = asyncio.Semaphore(10)
        self.gigachat_rate_limiter = AsyncLimiter(50, 1)
        # клиент LLM
        self._gigachat: Optional[RetryGigaChat] = None

    def get_gigachat(self) -> RetryGigaChat:
        if self._gigachat is not None:
            return self._gigachat
        base = APP_CONFIG.gigachat.base_params
        self._gigachat = RetryGigaChat(
            **base,
            model=os.getenv("GIGACHAT_MODEL", "GigaChat-2"),
            profanity_check=False,
            timeout=int(os.getenv("GIGACHAT_TIMEOUT", "200")),
            temperature=float(os.getenv("GIGACHAT_TEMPERATURE", "0")),
            semaphore=self.gigachat_semaphore,
            rate_limiter=self.gigachat_rate_limiter,
            logger=self.logger,
        )
        return self._gigachat

    async def on_startup(self):
        # можно добавить тестовый запрос / проверку модели, здесь ограничимся созданием клиента
        self.get_gigachat()
        self.logger.info("new_giga context started")

    async def on_shutdown(self):
        # явного закрытия у клиента нет; оставляем лог
        self.logger.info("new_giga context stopped")


APP_CTX = AppContext()

__all__ = ["APP_CTX", "AppContext"]


