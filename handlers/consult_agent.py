import json
import os
import logging
import hashlib
from uuid import uuid4
from typing import Any, Dict, List, Optional, Tuple
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.text.paragraph import Paragraph
from langchain_gigachat import GigaChat

from prompts.all_prompts import CONSULT_PLAN_PROMPT, PATCH_PROMPT
from config import AUTH
from utils.logger import log_event, _append

llm: GigaChat = GigaChat(
    credentials=AUTH,
    verify_ssl_certs=False,
    scope="GIGACHAT_API_CORP",
    model="GigaChat-2-Max",
    profanity_check=False,
    timeout=999,
)

@log_event("qa")
def question_about_plan(plan_text: str, question: str) -> str:
    """
    Отвечает на вопрос о плане, используя текст плана и вопрос.

    Args:
        plan_text (str): Полный текст плана.
        question (str): Вопрос пользователя.

    Returns:
        str: Ответ от LLM.
    """
    prompt: str = CONSULT_PLAN_PROMPT.format(plan_text=plan_text, question=question)
    print(f"\n\n======= PROMPT =======\n{prompt}\n=======================\n\n")
    return llm.invoke(prompt).content

def _normalize_items(raw: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Приводит элементы replace/insert к корректной структуре.
    """
    normalized: List[Dict[str, Any]] = []
    for item in raw:
        idx = item.get("index")
        txt = item.get("text") or item.get("new_text")
        if isinstance(idx, int) and isinstance(txt, str):
            normalized.append({"index": idx, "text": txt})
    return normalized


def validate_patch(patch: Dict[str, Any]) -> Dict[str, Any]:
    """
    Проверяет структуру patch и нормализует replace/insert.

    Args:
        patch (Dict[str, Any]): Patch от LLM.

    Returns:
        Dict[str, Any]: Проверенный и нормализованный patch.

    Raises:
        ValueError: Если структура некорректна.
    """
    patch.setdefault("delete", [])
    patch.setdefault("replace", [])
    patch.setdefault("insert", [])

    if not all(isinstance(patch[k], list) for k in patch):
        raise ValueError("patch поля должны быть списками")

    patch["replace"] = _normalize_items(patch["replace"])
    patch["insert"] = _normalize_items(patch["insert"])
    return patch

def _delete_paragraph(paragraph: Paragraph) -> None:
    """
    Удаляет параграф из документа.
    """
    element = paragraph._element
    element.getparent().remove(element)
    paragraph._p = paragraph._element = None


def apply_patch(doc: Document, patch: Dict[str, Any]) -> None:
    """
    Применяет patch к документу DOCX.

    Args:
        doc (Document): Объект документа.
        patch (Dict[str, Any]): Нормализованный patch.
    """
    # Замена текста
    for repl in patch["replace"]:
        if repl["index"] < len(doc.paragraphs):
            para = doc.paragraphs[repl["index"]]
            for run in para.runs[::-1]:
                para._element.remove(run._element)
            para.add_run(repl["text"])

    # Удаление параграфов
    for idx in sorted(set(patch["delete"]), reverse=True):
        if idx < len(doc.paragraphs):
            _delete_paragraph(doc.paragraphs[idx])

    # Вставка параграфов
    for ins in sorted(patch["insert"], key=lambda x: x["index"]):
        if ins["index"] >= len(doc.paragraphs):
            doc.add_paragraph(ins["text"])
        else:
            doc.paragraphs[ins["index"]].insert_paragraph_before(ins["text"])

@log_event("patch")
def modify_plan_file(path: str, instruction: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """
    Модифицирует DOCX-документ в соответствии с инструкцией.

    Args:
        path (str): Путь к исходному DOCX.
        instruction (str): Инструкция для модификации.

    Returns:
        Tuple[Optional[str], Optional[str], Optional[str]]:
            Путь к модифицированному DOCX, путь к JSON-патчу, сообщение об ошибке.
    """
    doc = Document(path)

    # Абзацы → JSON для LLM
    para_json = [
        {"index": i, "text": p.text.strip()}
        for i, p in enumerate(doc.paragraphs) if p.text.strip()
    ]
    prompt = PATCH_PROMPT.format(
        para_json=json.dumps(para_json, ensure_ascii=False, indent=2),
        instruction=instruction,
    )

    raw = llm.invoke(prompt).content
    try:
        patch = validate_patch(json.loads(raw[raw.find("{"): raw.rfind("}") + 1]))
    except Exception as exc:
        return None, None, f"❌ Невалидный JSON от модели: {exc}"

    # Лог изменений
    for ins in patch["insert"]:
        logging.info("🆕 INSERT  : %s → %s", ins["index"], ins["text"])
    for repl in patch["replace"]:
        logging.info("🔄 REPLACE : %s → %s", repl["index"], repl["text"])
    if patch["delete"]:
        logging.info("❌ DELETE  : %s", patch["delete"])

    # Применение патча
    try:
        apply_patch(doc, patch)
    except Exception as exc:
        return None, None, f"❌ Не удалось применить патч: {exc}"

    # Сохранение результатов
    base_name = os.path.splitext(path)[0]
    out_path = f"{base_name}_modified.docx"
    diff_path = f"{base_name}_patch_{uuid4().hex[:8]}.json"

    doc.save(out_path)
    with open(diff_path, "w", encoding="utf-8") as file:
        json.dump(patch, file, ensure_ascii=False, indent=2)

    # Лог-файл с результатом
    preview_text = "\n".join(p.text for p in doc.paragraphs)[:50_000]
    md5_hash = hashlib.md5(Path(out_path).read_bytes()).hexdigest()
    _append(
        {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "event": "docx_modified",
            "base": path,
            "new": out_path,
            "md5": md5_hash,
            "patch": patch,
            "text": preview_text,
        },
        "files.json",
    )

    return out_path, diff_path, None

@log_event("patch_json")
def modify_json_file(path: str, instruction: str) -> Tuple[Optional[str], Optional[Dict[str, Any]], Optional[str]]:
    """
    Модифицирует JSON-документ в соответствии с инструкцией.

    Args:
        path (str): Путь к исходному JSON.
        instruction (str): Инструкция для модификации.

    Returns:
        Tuple[Optional[str], Optional[Dict[str, Any]], Optional[str]]:
            Путь к модифицированному JSON, изменённые данные, сообщение об ошибке.
    """
    try:
        with open(path, "r", encoding="utf-8") as file:
            original_json = json.load(file)
    except Exception as exc:
        return None, None, f"❌ Не удалось прочитать JSON: {exc}"

    prompt = (
        f"Вот JSON-документ:\n{json.dumps(original_json, ensure_ascii=False, indent=2)}\n\n"
        f"Инструкция: {instruction}\n\n"
        "Верни изменённый JSON целиком, без форматирования, без комментариев. Только JSON."
    )

    try:
        raw = llm.invoke(prompt).content
        json_start = raw.find("{")
        json_end = raw.rfind("}")
        result = json.loads(raw[json_start: json_end + 1])
    except Exception as exc:
        return None, None, f"❌ Ошибка при разборе ответа LLM: {exc}"

    out_path = f"{os.path.splitext(path)[0]}_modified.json"
    with open(out_path, "w", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)

    # Лог
    md5_hash = hashlib.md5(Path(out_path).read_bytes()).hexdigest()
    _append(
        {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "event": "json_modified",
            "base": path,
            "new": out_path,
            "md5": md5_hash,
            "text": json.dumps(result, ensure_ascii=False)[:50_000],
        },
        "files.json",
    )

    return out_path, result, None


