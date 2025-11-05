"""Ответы по витрине клиента: генерируем и исполняем pandas-код под вопрос,
логируем попытки и нормализуем результат."""

import io
import re
import contextlib
import logging
from typing import Optional, Tuple

import pandas as pd

from core.llm import get_llm
from core.settings import settings
from prompts.all_prompts import _PROMPT, _REFINE_PROMPT
from utils.logger import log_gigachat_response
from utils.logger import log_dialog_line

llm = get_llm()

_FENCE_RE = re.compile(r"^```(?:python)?\s*|\s*```$", re.IGNORECASE)

def _strip_code_fences(code: str) -> str:
    """Убирает Markdown-кодовые блоки из текста."""
    if code.strip().startswith("```"):
        return _FENCE_RE.sub("", code.strip())
    return code


def _infer_column_types(df: pd.DataFrame) -> list[str]:
    """
    Определяет тип каждой колонки по первым непустым значениям (до 5 строк).
    Возвращает строки вида: - column_name (тип, подсказка).
    """
    column_info = []
    for col in df.columns:
        sample_values = df[col].dropna().astype(str).head(5).tolist()
        inferred_type = "string"
        for val in sample_values:
            v = val.strip().replace(",", ".")
            if v.replace(".", "", 1).isdigit():
                inferred_type = "number (convert with pd.to_numeric)"
                break
            try:
                pd.to_datetime(v)
                inferred_type = "date (convert with pd.to_datetime)"
                break
            except Exception:
                continue
        column_info.append(f"- {col} ({inferred_type})")
    return column_info


def _exec_user_code(code: str, df: pd.DataFrame, epk_id: str) -> Tuple[Optional[str], Optional[Exception]]:
    """Выполняет сгенерированный Python-код и возвращает (stdout|None, error|None)."""
    buffer = io.StringIO()
    globals_scope = {"pd": pd}
    locals_scope = {"df": df, "epk_id": epk_id}
    try:
        with contextlib.redirect_stdout(buffer):
            exec(code, globals_scope, locals_scope)
        output = (buffer.getvalue() or "").strip()
        return (output or None), None
    except Exception as exc:
        return None, exc


def _normalize_answer(answer: Optional[str]) -> str:
    """Нормализует пустые/служебные значения в «Информация отсутствует»."""
    if not answer:
        return "Информация отсутствует"
    low = answer.strip().lower()
    if low in {"nan", "none", "null", "[]", "{}", ""}:
        return "Информация отсутствует"
    return answer.strip()


def answer_about_client_data(
    question: str,
    csv_path: Optional[str],
    epk_id: str,
    *,
    max_retries: int = 2,
) -> str:
    """
    Отвечает на вопрос о данных клиента на основе CSV-таблицы.
    csv_path: можно передать None — тогда возьмём путь из настроек (settings.DATASET_CSV).
    """
    # читаем CSV только здесь, не на импорте
    real_csv_path = csv_path or settings.DATASET_CSV
    try:
        df = pd.read_csv(real_csv_path, dtype=str)
    except Exception as e:
        logging.exception(f"Не удалось прочитать CSV: {real_csv_path}")
        return "Информация отсутствует"

    # Логи для отладки
    logging.debug(f"epk_id: {epk_id}")
    try:
        logging.debug(f"first epk_id: {df['epk_id'].unique()[:10]}")
    except Exception:
        pass

    # Типы колонок → в промпт
    column_info = _infer_column_types(df)

    # Первый запрос к модели
    prompt = _PROMPT.format(
        all_columns="\n".join(column_info),
        question=question,
    )
    code = llm.invoke(prompt).content.strip()
    # Логи в logs.txt: промпт и сгенерированный код
    try:
        log_dialog_line("bot", prompt, context="client_data/prompt")
        log_dialog_line("bot", code, context="client_data/code_gen")
    except Exception:
        pass
    log_gigachat_response(code, context="client_data_code_gen")
    code = _strip_code_fences(code)

    logging.info("PROMPT(client_data) prepared; code generated (try 1)")
    # Терминал: печать промпта и кода (try 1)
    try:
        print("===== PROMPT (client_data) =====", flush=True)
        print(prompt, flush=True)
        print("===== PYTHON CODE FROM GIGACHAT (try 1) =====", flush=True)
        print(code, flush=True)
        print("=============================================", flush=True)
    except Exception:
        pass

    output, error = _exec_user_code(code, df, epk_id)

    # Повторные попытки при ошибках
    attempt = 0
    while error and attempt < max_retries:
        attempt += 1
        error_text = f"{type(error).__name__}: {error}"
        logging.warning(f"Ошибка выполнения кода (try {attempt}): {error_text}")

        refine_prompt = _REFINE_PROMPT.format(
            bad_code=code,
            error_text=error_text,
            question=question
        )
        code = llm.invoke(refine_prompt).content.strip()
        try:
            log_dialog_line("bot", code, context="client_data/code_refine")
        except Exception:
            pass
        log_gigachat_response(code, context=f"client_data_code_refine_try{attempt+1}")
        code = _strip_code_fences(code)

        logging.info("PROMPT(client_data refine) prepared; code regenerated")

        # Терминал: печать refine-промпта и кода
        try:
            print("===== PROMPT (client_data refine) =====", flush=True)
            print(refine_prompt, flush=True)
            print(f"===== PYTHON CODE FROM GIGACHAT (try {attempt+1}) =====", flush=True)
            print(code, flush=True)
            print("=======================================================", flush=True)
        except Exception:
            pass

        output, error = _exec_user_code(code, df, epk_id)

    if error:
        logging.error(f"Не удалось выполнить код после {max_retries+1} попыток: {type(error).__name__}: {error}")
        return "Информация отсутствует"

    return _normalize_answer(output)