from pathlib import Path
from typing import Any, Dict, List

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.text.paragraph import Paragraph

# Разрешенные стили для генерации DOCX
ALLOWED_STYLES: List[str] = ["Normal", "List Bullet", "Heading 1", "Heading 2", "Heading 3"]


def docx_to_structured_json(path: str) -> List[Dict[str, Any]]:
    """
    Конвертирует DOCX-документ в структурированный JSON.

    Args:
        path (str): Путь к файлу DOCX.

    Returns:
        List[Dict[str, Any]]: Список блоков с текстом и стилями.
    """
    document = Document(path)
    structured_content: List[Dict[str, Any]] = []

    for para in document.paragraphs:
        text: str = para.text.strip()
        if not text:
            continue

        style: str = para.style.name
        alignment: str = getattr(para.alignment, "_name_", "LEFT")

        element: Dict[str, Any] = {
            "text": text,
            "style": style,
            "bold": any(run.bold for run in para.runs if run.text.strip()),
            "italic": any(run.italic for run in para.runs if run.text.strip()),
            "underline": any(run.underline for run in para.runs if run.text.strip()),
            "alignment": alignment,
        }

        if style.startswith("Heading"):
            element["type"] = "heading"
            try:
                element["level"] = int(style.replace("Heading", "").strip())
            except ValueError:
                element["level"] = 1
        elif style in {"List Bullet", "List Paragraph"}:
            element["type"] = "list_item"
        else:
            element["type"] = "paragraph"

        structured_content.append(element)

    return structured_content


def structured_json_to_docx(structured_json: List[Dict[str, Any]], output_path: str) -> None:
    """
    Преобразует структурированный JSON обратно в DOCX-документ.

    Args:
        structured_json (List[Dict[str, Any]]): Структурированные данные.
        output_path (str): Путь для сохранения результата.
    """
    document = Document()

    for item in structured_json:
        text: str = item.get("text", "")
        style: str = item.get("style", "Normal")
        if style not in ALLOWED_STYLES:
            style = "Normal"

        if not text:
            continue

        alignment: str = item.get("alignment", "LEFT")
        bold: bool = item.get("bold", False)
        italic: bool = item.get("italic", False)
        underline: bool = item.get("underline", False)

        if item.get("type") == "heading":
            para = document.add_heading(text, level=item.get("level", 1))
        elif item.get("type") == "list_item":
            para = document.add_paragraph(style="List Bullet")
            run = para.add_run(text)
        else:
            para = document.add_paragraph()
            run = para.add_run(text)

        if item.get("type") != "heading":
            para.style = style
            run.bold = bold
            run.italic = italic
            run.underline = underline

        try:
            para.alignment = getattr(WD_ALIGN_PARAGRAPH, alignment)
        except AttributeError:
            para.alignment = WD_ALIGN_PARAGRAPH.LEFT

    document.save(output_path)


def remove_block_by_text(json_data: List[Dict[str, Any]], target_text: str) -> List[Dict[str, Any]]:
    """
    Удаляет блоки из JSON по вхождению текста.

    Args:
        json_data (List[Dict[str, Any]]): Исходные структурированные данные.
        target_text (str): Текст для поиска и удаления.

    Returns:
        List[Dict[str, Any]]: Отфильтрованные данные.
    """
    return [
        block for block in json_data
        if target_text.lower() not in block.get("text", "").lower()
    ]


def delete_paragraph(paragraph: Paragraph) -> None:
    """
    Полностью удаляет параграф из документа.

    Args:
        paragraph (Paragraph): Параграф для удаления.
    """
    element = paragraph._element
    parent = element.getparent()
    parent.remove(element)
    paragraph._p = paragraph._element = None


def apply_patch(document: Document, patch: Dict[str, Any]) -> None:
    """
    Применяет патч (замены и удаления) к DOCX-документу.

    Args:
        document (Document): Документ для модификации.
        patch (Dict[str, Any]): Патч с ключами:
            - "replace": список {index, text} для замены параграфов
            - "delete": список индексов параграфов для удаления
    """
    # Замены
    for repl in patch.get("replace", []):
        idx, new_text = repl.get("index"), repl.get("text")
        if idx is None or idx >= len(document.paragraphs):
            continue
        paragraph = document.paragraphs[idx]

        for run in paragraph.runs[::-1]:
            paragraph._element.remove(run._element)
        paragraph.add_run(new_text)

    # Удаления
    for idx in sorted(set(patch.get("delete", [])), reverse=True):
        if idx < len(document.paragraphs):
            delete_paragraph(document.paragraphs[idx])