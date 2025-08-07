import json
import os
import hashlib
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Dict, List, TypeVar

# Директория для логов
_LOG_DIR: Path = Path("logs")
_LOG_DIR.mkdir(parents=True, exist_ok=True)

# Тип для декораторов
F = TypeVar("F", bound=Callable[..., Any])


def _append(entry: Dict[str, Any], fname: str) -> None:
    """
    Добавляет запись в JSON-лог.

    Args:
        entry (Dict[str, Any]): Запись для сохранения.
        fname (str): Имя файла лога (без пути).
    """
    path: Path = _LOG_DIR / fname
    log_data: List[Dict[str, Any]] = []

    if path.exists():
        with path.open(encoding="utf-8") as file:
            try:
                log_data = json.load(file)
            except json.JSONDecodeError:
                log_data = []

    log_data.append(entry)

    with path.open("w", encoding="utf-8") as file:
        json.dump(log_data, file, ensure_ascii=False, indent=2)


def log_event(file_stub: str) -> Callable[[F], F]:
    """
    Декоратор для логирования вызовов функций в JSON-файл.

    Пример использования:
        @log_event("qa")
        def question_about_plan(...): ...

    Args:
        file_stub (str): Префикс имени файла лога (файл будет сохранен как logs/{file_stub}.json).

    Returns:
        Callable[[F], F]: Декоратор.
    """

    def decorator(func: F) -> F:
        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            response = func(*args, **kwargs)

            log_entry: Dict[str, Any] = {
                "timestamp": datetime.now().isoformat(timespec="seconds"),
                "function": func.__name__,
                "args": [repr(arg) for arg in args],
                "kwargs": {k: repr(v) for k, v in kwargs.items()},
                "response": repr(response),
            }

            _append(log_entry, f"{file_stub}.json")
            return response

        return wrapper 

    return decorator