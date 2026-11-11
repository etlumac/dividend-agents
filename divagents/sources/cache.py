"""Кэш в CSV-файлах внутри проекта (data/cache). Базы данных нет."""
from __future__ import annotations

import time
from pathlib import Path

import pandas as pd

from ..config import ROOT

CACHE_DIR = ROOT / "data" / "cache"


def _path(name: str) -> Path:
    return CACHE_DIR / f"{name}.csv"


def load(name: str, max_age_days: float) -> pd.DataFrame | None:
    """Возвращает таблицу из кэша, если файл есть и не старше max_age_days."""
    p = _path(name)
    if not p.exists() or time.time() - p.stat().st_mtime > max_age_days * 86400:
        return None
    return pd.read_csv(p)


def save(name: str, df: pd.DataFrame) -> None:
    """Сохраняет таблицу в data/cache/<name>.csv."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    df.to_csv(_path(name), index=False)
