"""Загрузка схемы колонок для Excel-каталога продуктов из YAML с дефолтом."""

# services/schema_loader.py
import logging
from typing import Dict
from core.settings import settings

try:
    import yaml
except Exception:
    yaml = None

DEFAULT_SCHEMA = {
    "excel_columns": {
        "name": "НАИМЕНОВАНИЕ ПРОДУКТА ДЛЯ КОНСАЛТ. ПЛАНА",
        "description": "Описание продукта",
        "curator": "КУРАТОР",
        "group": "ГРУППА ПРОДУКТОВ",
    }
}

def load_product_schema() -> Dict[str, Dict[str, str]]:
    """
    Пытаемся загрузить схему из YAML.
    При любом фейле — используем дефолт.
    """
    if not yaml:
        logging.warning("pyyaml не установлен — используем дефолтную схему")
        return DEFAULT_SCHEMA

    try:
        with open(settings.SCHEMA_PATH, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
            if not isinstance(data, dict) or "excel_columns" not in data:
                logging.warning("Некорректная schema_products.yaml — используем дефолт")
                return DEFAULT_SCHEMA
            return data
    except FileNotFoundError:
        logging.warning("schema_products.yaml не найден — используем дефолт")
        return DEFAULT_SCHEMA
    except Exception:
        logging.exception("Ошибка чтения schema_products.yaml — используем дефолт")
        return DEFAULT_SCHEMA