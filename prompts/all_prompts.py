"""YAML prompts loader: exports keys from config/prompts.yaml as module variables.
No prompt texts are hardcoded here; edit config/prompts.yaml to change behavior.
"""
from __future__ import annotations
import os
import yaml
from core.settings import ROOT_DIR

_CFG_PATH = os.path.join(str(ROOT_DIR), "config", "prompts.yaml")
if not os.path.exists(_CFG_PATH):
    raise RuntimeError(f"Не найден файл промптов: {_CFG_PATH}")

with open(_CFG_PATH, "r", encoding="utf-8") as _f:
    _PROMPTS = yaml.safe_load(_f) or {}

if not isinstance(_PROMPTS, dict) or not _PROMPTS:
    raise RuntimeError("config/prompts.yaml пуст или содержит неверный формат (ожидается mapping).")

globals().update(_PROMPTS)
__all__ = list(_PROMPTS.keys())


