import time
import asyncio
from typing import Any

from aiolimiter import AsyncLimiter
import logging
from pydantic import PrivateAttr, ConfigDict
from tenacity import retry, wait_exponential, RetryCallState, retry_if_exception

from langchain_core.messages import BaseMessage
from langchain_gigachat import GigaChat, GigaChatEmbeddings

import httpx, httpcore

#default config
MAX_ATTEMPTS_DEFAULT    = 5
MAX_ATTEMPTS_429        = 15
MAX_CONCURRENT_REQUESTS = 10
MAX_RPS                 = 3


def exc_chain(e: BaseException) -> str:
    chain = []
    cur = e
    while cur is not None:
        chain.append(f"{cur.__class__.__module__}.{cur.__class__.__name__}")
        cur = cur.__cause__ or cur.__context__
    return " -> ".join(chain)


def is_http_429(exc: BaseException) -> bool:
    try:
        if getattr(exc, "status_code", None) == 429:
            return True
        resp = getattr(exc, "response", None)
        if getattr(resp, "status_code", None) == 429:
            return True
        if getattr(exc, "code", None) == 429 or getattr(exc, "status", None) == 429:
            return True
        if 429 in getattr(exc, "args", ()):
            return True
    except Exception:
        pass
    return False


RETRYABLE_EXC = (
    httpx.ReadTimeout, httpx.ConnectTimeout, httpx.TimeoutException,
    httpx.ConnectError, httpx.RemoteProtocolError,
    httpcore.ReadTimeout, httpcore.ConnectTimeout,
)

def is_retryable(exc: BaseException) -> bool:
    return isinstance(exc, RETRYABLE_EXC) or is_http_429(exc)


def stop_dynamic(retry_state: RetryCallState) -> bool:
    # guard на случай, если outcome ещё None
    exc = retry_state.outcome.exception() if retry_state.outcome else None
    limit = MAX_ATTEMPTS_429 if (exc and is_http_429(exc)) else MAX_ATTEMPTS_DEFAULT
    return retry_state.attempt_number >= limit


def _log_retry_exhausted(retry_state: RetryCallState):
    inst: Any = retry_state.args[0] if retry_state.args else None
    lg: logging.Logger = getattr(inst, "_logger", logging.getLogger(__name__))
    lg.error(
        "Все попытки ({} шт.) для «{}» исчерпаны – пробрасываю последнее исключение.",
        retry_state.attempt_number,
        retry_state.fn.__name__,
    )
    # отдаём последнее исключение наверх
    raise retry_state.outcome.exception()


BASE_RETRY_CFG = dict(
    retry               = retry_if_exception(is_retryable),
    wait                 = wait_exponential(multiplier=0.6, min=0.3, max=9), # @TODO: Поменять на ПРОМ
    stop                 = stop_dynamic,
    retry_error_callback = _log_retry_exhausted,
    reraise              = False,
)


class RetryGigaChat(GigaChat):
    _retry_cfg  = BASE_RETRY_CFG
    model_config = ConfigDict(extra="forbid")
    
    _logger: logging.Logger = PrivateAttr(default_factory=lambda: logging.getLogger(__name__))
    _semaphore: asyncio.Semaphore = PrivateAttr(default_factory=lambda: asyncio.Semaphore(MAX_CONCURRENT_REQUESTS))
    _rate_limiter: AsyncLimiter = PrivateAttr(default_factory=lambda: AsyncLimiter(max_rate=MAX_RPS, time_period=1))

    def __init__(self, *args, 
                 logger: logging.Logger | None = None, 
                 semaphore: asyncio.Semaphore | None = None, 
                 rate_limiter: AsyncLimiter | None = None, 
                 **kwargs):
        super().__init__(*args, **kwargs)
        if semaphore:    self._semaphore    = semaphore
        if rate_limiter: self._rate_limiter = rate_limiter
        if logger:       self._logger       = logger

    
    @retry(**_retry_cfg)
    async def ainvoke(self, *args, **kwargs):
        try:
            start_time = time.perf_counter()
            res = await super().ainvoke(*args, **kwargs)
            blocker = res.response_metadata["finish_reason"]
            if blocker == "blacklist":
                self._logger.warning(f"Giga chat generated blacklist with query: {args[0]}")
                self._logger.warning(f"Giga chat generated blacklist response: {res}")
            return res
        except Exception as e:
            self._logger.warning(f"ainvoke failed after {time.perf_counter() - start_time:.2f}s with {e}", exc_info=True) 
            raise

    @retry(**_retry_cfg)
    def invoke(self, *args, **kwargs):
        try:
            start_time = time.perf_counter()
            res = super().invoke(*args, **kwargs)
            return res
        except Exception as e:
            self._logger.warning(f"invoke failed after {time.perf_counter() - start_time:.2f}s with {e}", exc_info=True) 
            raise
    
    @retry(**_retry_cfg)
    async def agenerate(
        self,
        messages: list[list[BaseMessage]],
        *args,
        **kwargs
    ):

        async with self._semaphore, self._rate_limiter:
            start_time = time.perf_counter()
            try:
                result = await super().agenerate(messages, *args, **kwargs)
                return result
            except Exception as e:
                elapsed = time.perf_counter() - start_time
                etype   = f"{e.__class__.__module__}.{e.__class__.__name__}"
                chain   = exc_chain(e)

                self._logger.error(
                    "agenerate failed: type={} elapsed={:.2f}s chain={} repr={!r}",
                    etype, elapsed, chain, e
                )

                req  = getattr(e, "request",  None)
                resp = getattr(e, "response", None)
                if req:
                    self._logger.debug("HTTPX request: %s %s", getattr(req, "method", "?"), getattr(req, "url", "?"))
                if resp:
                    self._logger.debug("HTTPX response: %s", getattr(resp, "status_code", "?"))

                try:
                    ra = getattr(resp, "headers", {}).get("Retry-After") if resp else None
                    if ra:
                        try:
                            await asyncio.sleep(float(ra))
                        except Exception:
                            pass
                except Exception:
                    pass
                raise


class RetryGigaChatEmbeddings(GigaChatEmbeddings):
    _retry_cfg  = BASE_RETRY_CFG
    model_config = ConfigDict(extra="forbid")
    _logger: logging.Logger = PrivateAttr(default_factory=lambda: logging.getLogger(__name__))
    _semaphore: asyncio.Semaphore = PrivateAttr(default_factory=lambda: asyncio.Semaphore(MAX_CONCURRENT_REQUESTS))
    _rate_limiter: AsyncLimiter = PrivateAttr(default_factory=lambda: AsyncLimiter(max_rate=MAX_RPS, time_period=1))

    def __init__(self, *args, 
                 logger: logging.Logger | None = None, 
                 semaphore: asyncio.Semaphore | None = None, 
                 rate_limiter: AsyncLimiter | None = None, 
                 **kwargs):
        super().__init__(*args, **kwargs)
        if semaphore:    self._semaphore    = semaphore
        if rate_limiter: self._rate_limiter = rate_limiter
        if logger:       self._logger       = logger

    @retry(**_retry_cfg)
    async def aembed_query(self, *args, **kwargs):
        async with self._semaphore, self._rate_limiter:
            try:
                start_time = time.perf_counter()
                res = await super().aembed_query(*args, **kwargs)
                return res
            except Exception as e:
                self._logger.warning(f"aembed failed after {time.perf_counter() - start_time:.2f} with {e}", exc_info=True) 
                raise

    @retry(**_retry_cfg)
    def embed_query(self, *args, **kwargs):
        try:
            start_time = time.perf_counter()
            res = super().embed_query(*args, **kwargs)
            return res
        except Exception as e:
            self._logger.warning(f"embed failed after {time.perf_counter() - start_time:.2f}s with {e}", exc_info=True) 
            raise

