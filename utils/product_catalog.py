"""Вспомогательные функции для работы с Excel-каталогом продуктов.

Функции:
- resolve_product_columns: определяет колонки названия/описания/куратора по эвристикам.
- catalog_fuzzy_lookup: возвращает (канон.название, описание) по целевому имени (точный/похожий).
"""

from __future__ import annotations
from typing import Tuple
import difflib as _difflib
import pandas as pd


def resolve_product_columns(df: pd.DataFrame) -> Tuple[str, str, str]:
    """Возвращает (name_col, desc_col, curator_col) по эвристикам названий колонок."""
    cols_lower = {c.lower(): c for c in df.columns}

    def _resolve(col_hints: list[str], fallback: str) -> str:
        for hint in col_hints:
            for key_lower, orig in cols_lower.items():
                if hint.lower() == key_lower:
                    return orig
        for hint in col_hints:
            for key_lower, orig in cols_lower.items():
                if hint.lower() in key_lower:
                    return orig
        return fallback

    name_col = _resolve(
        ["наименование продукта для консалт. плана", "наименование продукта", "product name"],
        df.columns[0],
    )
    desc_col = _resolve(
        ["описание продукта", "описание", "description"],
        df.columns[1] if df.shape[1] > 1 else df.columns[0],
    )
    curator_col = _resolve(
        ["куратор", "responsible", "owner"],
        df.columns[-1],
    )
    return name_col, desc_col, curator_col


def catalog_fuzzy_lookup(
    df: pd.DataFrame,
    name_col: str,
    desc_col: str,
    target_name: str,
) -> tuple[str, str]:
    """Находит ближайшее название и возвращает (канон.название, описание)."""
    pn = (target_name or "").strip()
    if not pn:
        return "", ""
    product_names = [str(x).strip() for x in df[name_col].dropna().tolist() if str(x).strip()]

    exact = next((p for p in product_names if p.lower() == pn.lower()), None)
    match = exact or (_difflib.get_close_matches(pn, product_names, n=1, cutoff=0.6)[0] if product_names else None)
    if not match:
        return "", ""
    row = df[df[name_col] == match].iloc[0]
    try:
        desc = str(row.get("Описание продукта", row.get(desc_col, ""))).strip()
    except Exception:
        desc = ""
    return match, desc


