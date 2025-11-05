"""Загрузка текста из файлов JSON/DOCX/PDF в строку для подачи в LLM."""

import json
import os
from pathlib import Path
from typing import Union

from docx import Document
from PyPDF2 import PdfReader


def load_text_from_file(path: Union[str, Path]) -> str:
    """
    Загружает текст из файла поддерживаемых форматов: JSON, DOCX, PDF.

    Args:
        path (Union[str, Path]): Путь к файлу.

    Returns:
        str: Извлечённый текст.

    Raises:
        ValueError: Если произошла ошибка чтения или формат файла не поддерживается.
    """
    file_path = Path(path)
    extension = file_path.suffix.lower()

    if extension == ".json":
        return _load_json(file_path)

    if extension == ".docx":
        return _load_docx(file_path)

    if extension == ".pdf":
        return _load_pdf(file_path)

    raise ValueError(f"Неподдерживаемый формат файла: {extension}")


def _load_json(file_path: Path) -> str:
    """Читает JSON-файл и возвращает его содержимое в отформатированном виде."""
    try:
        with file_path.open("r", encoding="utf-8") as file:
            data = json.load(file)
        return json.dumps(data, ensure_ascii=False, indent=2)
    except Exception as exc:
        raise ValueError(f"Ошибка при чтении JSON: {exc}") from exc


def _load_docx(file_path: Path) -> str:
    """Извлекает текст из DOCX-документа."""
    try:
        doc = Document(file_path)
        paragraphs = (p.text.strip() for p in doc.paragraphs if p.text.strip())
        return "\n".join(paragraphs)
    except Exception as exc:
        raise ValueError(f"Ошибка при чтении DOCX: {exc}") from exc


def _load_pdf(file_path: Path) -> str:
    """Извлекает текст из PDF-документа."""
    try:
        reader = PdfReader(file_path)
        pages_text = (page.extract_text() or "" for page in reader.pages)
        return "\n".join(pages_text)
    except Exception as exc:
        raise ValueError(f"Ошибка при чтении PDF: {exc}") from exc
