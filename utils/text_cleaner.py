import re

def remove_asterisks(text: str) -> str:
    """Удаляет все одинарные и двойные звездочки (markdown) из текста."""
    return re.sub(r"\*+", "", text)
