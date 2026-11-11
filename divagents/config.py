"""Загрузка порогов (config.yaml) и списка отраслей (sectors.yaml)."""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_config(path: str | Path | None = None) -> dict:
    """Читает пороги алгоритма."""
    with open(path or ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_sectors(path: str | Path | None = None) -> dict:
    """Читает отрасли: {название: {type, tickers}}."""
    with open(path or ROOT / "sectors.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def sector_type(sector: str, sectors: dict | None = None) -> str:
    """Тип отрасли: default, bank или sales."""
    sectors = sectors if sectors is not None else load_sectors()
    return (sectors.get(sector) or {}).get("type", "default")
