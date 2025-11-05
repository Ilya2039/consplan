"""Нормализация текста для Telegram: удаление * и заголовков Markdown (#)."""

import re

def remove_asterisks(text: str) -> str:
    """Удаляет все одинарные и двойные звездочки (markdown) из текста."""
    return re.sub(r"\*+", "", text)


def strip_md_headers(text: str) -> str:
    """Удаляет заголовочные маркеры Markdown (#, ##, ### в начале строк)."""
    # Удаляем символы # в начале строк и лишние пробелы после них
    return re.sub(r"(?m)^\s*#+\s*", "", text)
