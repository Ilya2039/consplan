"""Утилиты логирования: JSON-логи, строки диалога в logs/logs.txt,
декоратор для логов вызовов функций."""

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


def log_gigachat_response(response_text: str, context: str = "") -> None:
    """
    Логирует ответ от GigaChat в logs/logs.txt.
    
    Args:
        response_text: Текст ответа от GigaChat
        context: Опциональный контекст (например, "plan_qa", "consultation", "products")
    """
    # Фильтруем: в logs.txt пишем только финальные ответы, остальное — игнор
    allowed = {"final_answer"}
    if context not in allowed:
        return
    log_path = _LOG_DIR / "logs.txt"
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] [final_answer] {response_text}\n"
    with log_path.open("a", encoding="utf-8") as f:
        f.write(line)


def log_dialog_line(role: str, text: str, context: str = "") -> None:
    """
    Логирует строку диалога в logs/logs.txt с указанием роли (user|bot) и контекста.
    Пишем ТОЛЬКО определённые контексты, остальное игнорируем (для лаконичных логов).
    """
    allowed_contexts = {
        "user_question",
        "products_prompt",
        "products_top10_raw",
        "products_top10",
        "prompt/products_top5",
        "products_top5_raw",
        "products_block5",
        "decision/products_include",
        "decision/products_include_flag",
        "prompt/products_pick_best",
        "products_best",
        "products_best_desc",
        "final/prompt_product_name",
        "final/prompt_product_desc",
        "final/prompt_preview",
        "client_data/prompt",
        "client_data/code_gen",
        "client_data/code_refine",
        "followup_question",
        "changes/saved",
        "final_answer",
    }
    if context not in allowed_contexts:
        return
    log_path = _LOG_DIR / "logs.txt"
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    role_tag = role.strip().lower()
    prefix = "USER" if role_tag in {"user", "u"} else "BOT"
    line = f"[{timestamp}] [{prefix}/{context}] {text}\n"
    with log_path.open("a", encoding="utf-8") as f:
        f.write(line)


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