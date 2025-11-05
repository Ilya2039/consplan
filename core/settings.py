"""Загрузка конфигурации из .env и config.yaml. Экспорт объекта settings.

Приоритет: os.environ → .env → YAML. Включает параметры GigaChat, пути
к данным и настройку температуры модели.
"""

# core/settings.py
import os
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Any

# Абсолютные пути проекта и .env
ROOT_DIR: Path = Path(__file__).resolve().parents[1]
ENV_PATH: Path = ROOT_DIR / ".env"
CONFIG_PATH: str = os.getenv("CONFIG_PATH", str(ROOT_DIR / "config" / "config.yaml"))

# Пытаемся загрузить .env (и одновременно прочитать его как словарь)
_ENV_FILE_MAP: Dict[str, str] = {}
try:
    from dotenv import load_dotenv, dotenv_values  # type: ignore
    if ENV_PATH.exists():
        # Не перезаписываем уже выставленные переменные окружения
        load_dotenv(dotenv_path=ENV_PATH, override=False)
        raw_map = dotenv_values(ENV_PATH) or {}
        _ENV_FILE_MAP = {k: str(v) for k, v in raw_map.items() if v is not None}
    else:
        logging.warning(".env не найден по пути: %s", ENV_PATH)
except Exception:
    logging.exception("Не удалось загрузить .env через python-dotenv — продолжим без него")
    _ENV_FILE_MAP = {}

@dataclass(frozen=True)
class Settings:
    # Telegram
    BOT_TOKEN: str = ""

    # GigaChat
    GIGACHAT_AUTH: str = ""     # основной ключ (есть фоллбек на AUTH)
    GIGACHAT_MODEL: str = "GigaChat-2-Reasoning"
    GIGACHAT_SCOPE: str = "GIGACHAT_API_CORP"
    GIGACHAT_VERIFY_SSL: bool = False
    GIGACHAT_TIMEOUT: int = 999
    GIGACHAT_TEMPERATURE: float = 0.8

    # Paths
    DATASET_CSV: str = "data/fake_clients_dataset.csv"
    PRODUCTS_XLSX: str = "data/all_products.xlsx"
    SCHEMA_PATH: str = "config/schema_products.yaml"
    LOG_DIR: str = "logs"

def _read_yaml(path: str) -> Dict[str, Any]:
    try:
        import yaml  # type: ignore
    except Exception:
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        logging.warning("config.yaml не найден (%s) — используем только ENV/дефолты", path)
        return {}
    except Exception:
        logging.exception("Ошибка чтения config.yaml")
        return {}

def _get_env(name: str) -> str | None:
    """
    Сначала берём из os.environ; если там пусто/пустая строка — считаем, что нет.
    Затем пробуем взять из прочитанного .env (dotenv_values).
    """
    v = os.getenv(name)
    if v is not None and isinstance(v, str) and v.strip() != "":
        return v
    v = _ENV_FILE_MAP.get(name)
    if v is not None and isinstance(v, str) and v.strip() != "":
        return v
    return None

def _merge_cfg(yaml_cfg: Dict[str, Any]) -> Dict[str, Any]:
    cfg = dict(yaml_cfg)

    def put(name: str, cast=None):
        val = _get_env(name)
        if val is None:
            return
        cfg[name] = cast(val) if cast else val

    # секреты и параметры
    put("BOT_TOKEN")
    put("GIGACHAT_AUTH")

    # 🔁 фоллбек: если в .env остался старый ключ AUTH и GIGACHAT_AUTH ещё не задан
    if not cfg.get("GIGACHAT_AUTH"):
        legacy = _get_env("AUTH")
        if legacy:
            cfg["GIGACHAT_AUTH"] = legacy

    put("GIGACHAT_MODEL")
    put("GIGACHAT_SCOPE")
    put("GIGACHAT_VERIFY_SSL", lambda s: str(s).lower() == "true")
    put("GIGACHAT_TIMEOUT", int)
    put("GIGACHAT_TEMPERATURE", float)

    put("DATASET_CSV")
    put("PRODUCTS_XLSX")
    put("SCHEMA_PATH")
    put("LOG_DIR")

    # дефолты
    cfg.setdefault("GIGACHAT_MODEL", "GigaChat-2-Max")
    cfg.setdefault("GIGACHAT_SCOPE", "GIGACHAT_API_CORP")
    cfg["GIGACHAT_VERIFY_SSL"] = bool(cfg.get("GIGACHAT_VERIFY_SSL", False))
    cfg["GIGACHAT_TIMEOUT"] = int(cfg.get("GIGACHAT_TIMEOUT", 999))
    cfg["GIGACHAT_TEMPERATURE"] = float(cfg.get("GIGACHAT_TEMPERATURE", 0.8))
    cfg.setdefault("DATASET_CSV", "data/fake_clients_dataset.csv")
    cfg.setdefault("PRODUCTS_XLSX", "data/all_products.xlsx")
    cfg.setdefault("SCHEMA_PATH", "config/schema_products.yaml")
    cfg.setdefault("LOG_DIR", "logs")

    # финальный санитайз секретов
    for key in ("BOT_TOKEN", "GIGACHAT_AUTH"):
        if isinstance(cfg.get(key), str):
            val = (
                cfg[key]
                .strip()
                .strip("'")
                .strip('"')
                .replace("\r", "")
                .replace("\n", "")
                .strip()
            )
            cfg[key] = val

    return cfg

def _build_settings() -> Settings:
    yaml_cfg = _read_yaml(CONFIG_PATH)
    merged = _merge_cfg(yaml_cfg)
    return Settings(**merged)

# Экспорт готовых настроек и путей (полезно для отладки)
settings = _build_settings()