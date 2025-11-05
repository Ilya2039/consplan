"""Консалтинг плана: QA по тексту, модификации DOCX/JSON,
выбор продуктов (топ-3 → лучший), решение про финвитрину и сборка короткого ответа."""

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

from prompts.all_prompts import (
    CONSULT_PLAN_PROMPT,
    PATCH_PROMPT,
    CONSULTATION_PROMPT,
    PRODUCT_RELEVANCE_PROMPT,
    PRODUCTS_TOP5_PROMPT,
    PRODUCTS_INCLUDE_PROMPT,
    PICK_BEST_OF_FIVE_WITH_DESCRIPTIONS_PROMPT,
    PICK_MUST_ONE_OF_FIVE_PROMPT,
    FINANCE_USAGE_PROMPT,
    CODE_DESCRIPTION_PROMPT,
)
from utils.logger import log_event, _append, log_gigachat_response

from core.llm import get_llm
from core.settings import settings
llm = get_llm()

def _catalog_lookup_with_fuzzy(
    df_prod, name_col: str, desc_col: str, picked_name: str
) -> tuple[str, str]:
    """Возвращает (каноническое_название_из_каталога, описание) по выбранному имени.
    Стратегия: exact (case-insensitive) → contains (оба направления) → difflib.
    """
    try:
        import difflib as _difflib
        pn = (picked_name or "").strip()
        if not pn:
            return "", ""

        names = [str(x).strip() for x in df_prod[name_col].dropna().tolist() if str(x).strip()]
        lower_map = {n.lower(): n for n in names}
        pn_low = pn.lower()

        # 1) exact (case-insensitive)
        if pn_low in lower_map:
            canon = lower_map[pn_low]
            row = df_prod[df_prod[name_col] == canon].iloc[0]
            try:
                desc = (
                    str(row["Описание продукта"]) if "Описание продукта" in row else str(row[desc_col])
                ).strip()
            except Exception:
                desc = str(row[desc_col]).strip()
            return canon, desc

        # 2) contains (picked in catalog) или (catalog in picked)
        contains = [n for n in names if pn_low in n.lower() or n.lower() in pn_low]
        if contains:
            # берём самое длинное совпадение (ближайшее по смыслу)
            canon = sorted(contains, key=len, reverse=True)[0]
            row = df_prod[df_prod[name_col] == canon].iloc[0]
            try:
                desc = (
                    str(row["Описание продукта"]) if "Описание продукта" in row else str(row[desc_col])
                ).strip()
            except Exception:
                desc = str(row[desc_col]).strip()
            return canon, desc

        # 3) difflib closest
        match = _difflib.get_close_matches(pn, names, n=1, cutoff=0.6)
        if match:
            canon = match[0]
            row = df_prod[df_prod[name_col] == canon].iloc[0]
            try:
                desc = (
                    str(row["Описание продукта"]) if "Описание продукта" in row else str(row[desc_col])
                ).strip()
            except Exception:
                desc = str(row[desc_col]).strip()
            return canon, desc
    except Exception:
        pass
    return "", ""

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
    # Не выводим текст плана в терминал
    # (подавляем печать в терминал; логируем отдельно через logger)
    response = llm.invoke(prompt).content
    log_gigachat_response(response, context="plan_qa")
    return response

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
    log_gigachat_response(raw, context="patch_modify_plan")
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
        log_gigachat_response(raw, context="patch_modify_json")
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


@log_event("consultation")
def answer_consultation_question(
    plan_text: str,
    question: str,
    epk_id: Optional[str] = None,
    csv_path: Optional[str] = None,
    excluded_products: Optional[List[str]] = None,
) -> dict:
    """
    Отвечает на консультационный вопрос, используя план и данные витрины.
    
    Args:
        plan_text: Текст консалтингового плана
        question: Вопрос клиента
        epk_id: ИД компании для доступа к витрине
        csv_path: Путь к CSV с данными клиента
        
    Returns:
        Консультационный ответ
    """
    client_data_str = "Данные о компании недоступны."
    products_context = ""
    best_product_name = ""
    best_product_desc = ""
    include_product_flag = "no"
    
    # Пытаемся получить данные из витрины, если есть epk_id
    if epk_id and csv_path:
        try:
            import pandas as pd
            
            df = pd.read_csv(csv_path, dtype=str)
            row = df[df["epk_id"] == epk_id]
            
            if not row.empty:
                # Формируем краткую сводку по ключевым показателям
                key_cols = [
                    "14_revenue_2023", "14_EBIT_2023", "14_fns_liquidity_2023",
                    "14_fns_net_profit_2023", "3_financial_condition",
                    "1_sub_industry", "1_macro_industry", "segment"
                ]
                available_cols = [c for c in key_cols if c in df.columns]
                
                data_parts = []
                for col in available_cols[:10]:  # Ограничиваем до 10 показателей
                    val = row[col].values[0] if len(row) > 0 else None
                    if pd.notna(val) and str(val).strip():
                        data_parts.append(f"{col}: {val}")
                
                if data_parts:
                    client_data_str = "\n".join(data_parts)
        except Exception as e:
            logging.warning(f"Не удалось загрузить данные из витрины: {e}")
            client_data_str = "Данные о компании недоступны."

    # Всегда: подберём 10 → затем 5 продуктов; затем решим, включать ли продукт в ответ
    try:
        import pandas as pd
        real_xlsx = settings.PRODUCTS_XLSX
        df_prod = pd.read_excel(real_xlsx, dtype=str)
        # Найдём точные колонки по имени (русские названия из каталога)
        cols_lower = {c.lower(): c for c in df_prod.columns}
        def _resolve(col_hints: list[str], fallback: str) -> str:
            for hint in col_hints:
                for key_lower, orig in cols_lower.items():
                    if hint.lower() == key_lower:
                        return orig
            # мягкий contains
            for hint in col_hints:
                for key_lower, orig in cols_lower.items():
                    if hint.lower() in key_lower:
                        return orig
            return fallback

        name_col = _resolve([
            "наименование продукта для консалт. плана",
            "наименование продукта",
            "product name"
        ], df_prod.columns[0])
        desc_col = _resolve([
            "описание продукта",
            "описание",
            "description"
        ], df_prod.columns[1] if df_prod.shape[1] > 1 else df_prod.columns[0])

        product_names = [str(x).strip() for x in df_prod[name_col].dropna().tolist() if str(x).strip()]
        # Исключим уже предложенные продукты из сессии
        try:
            if excluded_products:
                ex_set = {str(n).strip().lower() for n in excluded_products if str(n).strip()}
                product_names = [p for p in product_names if p.lower() not in ex_set]
        except Exception:
            pass
        try:
            from utils.logger import log_dialog_line
            log_dialog_line("bot", f"catalog_columns: name='{name_col}', desc='{desc_col}'", context="products/catalog_columns")
            log_dialog_line("bot", ", ".join(product_names), context="products/all")
        except Exception:
            pass
        # Ровно 5 лучших по названиям
        prod_list_text = "\n".join(product_names)
        products_prompt = PRODUCTS_TOP5_PROMPT.format(product_list=prod_list_text[:15000], question=question)
        try:
            from utils.logger import log_dialog_line
            log_dialog_line("bot", products_prompt, context="products_prompt")
        except Exception:
            pass
        top_raw = llm.invoke(products_prompt).content.strip()
        # Логируем сырой ответ модели по топ-5
        try:
            from utils.logger import log_dialog_line
            log_dialog_line("bot", top_raw, context="products_top5_raw")
        except Exception:
            pass
        # Безопасный парс массива названий (удаляем ``` и берём содержимое между [ ... ])
        def _parse_array_safe(text: str) -> list[str]:
            s = text.strip()
            if s.startswith("```"):
                s = s.strip().lstrip("`")
                # уберём первую строку с ```json
                s = "\n".join(s.splitlines()[1:])
                if s.endswith("```"):
                    s = "\n".join(s.splitlines()[:-1])
            # извлечь между первой [ и последней ]
            lb = s.find("[")
            rb = s.rfind("]")
            if lb != -1 and rb != -1 and rb > lb:
                s = s[lb: rb + 1]
            try:
                import json as _json
                arr = _json.loads(s)
                return [str(x) for x in arr] if isinstance(arr, list) else []
            except Exception:
                # fallback: каждая строка в кавычках
                import re as _re
                return [m.strip() for m in _re.findall(r'"([^"]+)"', text)]

        top_list = _parse_array_safe(top_raw)
        # Маппинг к ближайшим названиям каталога (если модель вернула неточные строки)
        try:
            import difflib as _difflib
            selected: list[str] = []
            for raw_name in top_list:
                if not isinstance(raw_name, str):
                    continue
                rn = raw_name.strip()
                if not rn:
                    continue
                # сначала точное и case-insensitive совпадение
                exact = next((p for p in product_names if p.lower() == rn.lower()), None)
                if exact and exact not in selected:
                    selected.append(exact)
                    continue
                # затем ближайшее по схожести
                match = _difflib.get_close_matches(rn, product_names, n=1, cutoff=0.6)
                if match:
                    m = match[0]
                    if m not in selected:
                        selected.append(m)
                if len(selected) >= 5:
                    break
        except Exception:
            selected = [p for p in top_list if isinstance(p, str)][:5]
        # ограничим ровно 5
        selected = selected[:5]
        try:
            from utils.logger import log_dialog_line
            log_dialog_line("bot", ", ".join(selected), context="products_top5")
        except Exception:
            pass
        # Описания для 5
        if selected:
            sub5 = df_prod[df_prod[name_col].isin(selected)][[name_col, desc_col]].dropna()
            lines5 = []
            block5_map: Dict[str, str] = {}
            for _, r in sub5.iterrows():
                nm = str(r[name_col]).strip()
                try:
                    desc_val = r["Описание продукта"] if "Описание продукта" in r else r[desc_col]
                except Exception:
                    desc_val = r[desc_col]
                ds = str(desc_val).strip()
                block5_map[nm] = ds
                lines5.append(f"- {nm}: {ds[:600]}")
            products_block5 = "\n".join(lines5)
            try:
                from utils.logger import log_dialog_line
                log_dialog_line("bot", products_block5, context="products_block5")
            except Exception:
                pass
            # Решаем, включать ли продуктовую рекомендацию
            include_prompt = PRODUCTS_INCLUDE_PROMPT.format(question=question, products_block=products_block5)
            include_raw = "no"
            try:
                include_raw = llm.invoke(include_prompt).content.strip()
            except Exception:
                include_raw = "no"
            _inc_txt = str(include_raw or "").strip().lower()
            include_products = (_inc_txt == "yes") or _inc_txt.startswith("yes") or ("yes" in _inc_txt)
            try:
                from utils.logger import log_dialog_line
                log_dialog_line("bot", include_raw, context="decision/products_include")
            except Exception:
                pass
            # Выведем решение в терминал (yes|no)
            try:
                print(f"Продукт (include): {'yes' if include_products else 'no'}", flush=True)
            except Exception:
                pass
            if include_products:
                include_product_flag = "yes"
                # Выбираем один лучший из 5
                pick5_prompt = PICK_BEST_OF_FIVE_WITH_DESCRIPTIONS_PROMPT.format(question=question, products_block=products_block5)
                picked = ""
                try:
                    picked = llm.invoke(pick5_prompt).content.strip()
                except Exception:
                    picked = ""
                try:
                    from utils.logger import log_dialog_line
                    log_dialog_line("bot", picked, context="products_best")
                except Exception:
                    pass
                if picked:
                    # Приведём к канону и заберём описание с учётом "TRUCKER: ..."
                    canon, desc = _catalog_lookup_with_fuzzy(df_prod, name_col, desc_col, picked)
                    best_product_name = canon or picked
                    best_product_desc = desc or ""
                    # Fallback на блок 5, если описание пустое
                    if not best_product_desc and best_product_name in block5_map:
                        best_product_desc = block5_map.get(best_product_name, "")
                    # Терминал + логи о выбранном продукте
                    try:
                        print(f"Продукт выбран: {best_product_name}", flush=True)
                        print(f"Описание продукта: {(best_product_desc or '')}", flush=True)
                    except Exception:
                        pass
                    try:
                        from utils.logger import log_dialog_line
                        log_dialog_line("bot", best_product_name, context="final/prompt_product_name")
                        log_dialog_line("bot", (best_product_desc or "")[:200], context="final/prompt_product_desc")
                    except Exception:
                        pass
                else:
                    # Повторная попытка: ЖЁСТКИЙ промпт — выбрать обязательно одно название
                    from prompts.all_prompts import PICK_MUST_ONE_OF_FIVE_PROMPT
                    try:
                        pick_strict = llm.invoke(
                            PICK_MUST_ONE_OF_FIVE_PROMPT.format(question=question, products_block=products_block5)
                        ).content.strip()
                    except Exception:
                        pick_strict = ""
                    if pick_strict:
                        canon, desc = _catalog_lookup_with_fuzzy(df_prod, name_col, desc_col, pick_strict)
                        best_product_name = canon or pick_strict
                        best_product_desc = desc or ""
                        if not best_product_desc and best_product_name in block5_map:
                            best_product_desc = block5_map.get(best_product_name, "")
                        try:
                            print(f"Продукт выбран: {best_product_name}", flush=True)
                            print(f"Описание продукта: {(best_product_desc or '')}", flush=True)
                        except Exception:
                            pass
                        try:
                            from utils.logger import log_dialog_line
                            log_dialog_line("bot", best_product_name, context="final/prompt_product_name")
                            log_dialog_line("bot", (best_product_desc or "")[:200], context="final/prompt_product_desc")
                        except Exception:
                            pass
                    else:
                        # Совсем не удалось выбрать продукт — считаем, что продукта нет
                        include_product_flag = "no"
                        best_product_name = ""
                        best_product_desc = ""
                        try:
                            print("Продукт выбран: нет", flush=True)
                        except Exception:
                            pass
            # Лог нормализованного флага
            try:
                from utils.logger import log_dialog_line
                log_dialog_line("bot", f"include_product_flag={include_product_flag}", context="decision/products_include_flag")
            except Exception:
                pass
            
    except Exception:
        products_context = ""
    
    # Подготовим параметры для консультационного промпта (всё в prompts/all_prompts.py)
    prompt = CONSULTATION_PROMPT.format(
        plan_text=plan_text,
        client_data=client_data_str,
        question=question,
        product_name=best_product_name or "",
        product_description=(best_product_desc or ""),
        include_product_flag=include_product_flag,
    )
    # Если нужен продукт — добавим явную инструкцию учесть его естественно в тексте
    if include_product_flag == "yes" and best_product_name:
        prompt += (
            "\nИнструкция: если продукт уместен — начни ответ со слов 'Продукт {product_name} —', "
            "без двоеточия после слова 'Продукт'. Кратко объясни, как он помогает клиенту и какой даёт измеримый эффект. "
            "Если продукт неуместен — не упоминай его вовсе. Ответ должен быть деловым, содержать 2–4 конкретных шага "
            "и одну понятную метрику (KPI + число + горизонт). Максимум 80 слов, без markdown и списков."
        )



        # Терминал + логи превью финального промпта (только по продукту)
        try:
            print(f"Final prompt product: {best_product_name}\nОписание: {(best_product_desc or '')}", flush=True)
        except Exception:
            pass
        try:
            from utils.logger import log_dialog_line
            log_dialog_line("bot", best_product_name, context="final/prompt_product_name")
            log_dialog_line("bot", (best_product_desc or "")[:200], context="final/prompt_product_desc")
            log_dialog_line("bot", f"include={include_product_flag}", context="final/prompt_preview")
        except Exception:
            pass
        # Печать в терминал санитизированного финального промпта (без текста плана)
        try:
            sanitized = prompt.replace(plan_text, "[omitted]") if isinstance(plan_text, str) and plan_text else prompt
            print("===== FINAL PROMPT (sanitized) =====", flush=True)
            print(sanitized, flush=True)
            print("====================================", flush=True)
        except Exception:
            pass
    # Формат и ограничения теперь заданы в CONSULTATION_PROMPT
    
    # (подавляем печать в терминал; логируем отдельно через logger)
    
    raw = llm.invoke(prompt).content.strip()

    # Сформируем нужный формат ответа: короткий ответ (без префикса) + опционально строка "Продукт: ..."
    answer_line = raw.strip()
    # Убираем потенциальные маркеры, заголовки и лишние переносы
    answer_line = answer_line.replace("Краткий анализ:", "").replace("Рекомендации:", "").strip()
    answer_line = " ".join(answer_line.split())

    lines = [answer_line]

    response = "\n".join(lines).strip()
    # Длину регулирует промпт (≤50 слов). Не режем в коде.

    # Лог финального ответа в нужный канал
    try:
        from utils.logger import log_dialog_line
        log_dialog_line("bot", response, context="final_answer")
    except Exception:
        pass

    log_gigachat_response(response, context="consultation")
    # Возвращаем и ответ, и выбранный продукт (если был)
    return {"answer": response, "selected_product": best_product_name if include_product_flag == "yes" and best_product_name else ""}
