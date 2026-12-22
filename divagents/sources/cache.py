"""Кэш и снимки собранных данных в JSON-файлах внутри проекта. Базы данных нет.

- data/cache/<отрасль>.json    — рабочий кэш режима «реальные данные», живёт sources.cache_days дней;
- data/snapshot/<отрасль>.json — сохранённый снимок реальных данных для демонстрации без интернета.

В файл сохраняются все поля CompanyData, включая предупреждения, источники, даты и единицы.
Отсутствующее значение хранится как отсутствие ключа, 0 — как 0, поэтому различие «ноль / нет данных»
после загрузки сохраняется. Сохраняются «сырые» данные до проверки (sanitize), поэтому анализ
загруженных данных даёт тот же результат, что и анализ свежесобранных.
"""
from __future__ import annotations

import json
from dataclasses import asdict, fields
from datetime import datetime
from pathlib import Path

from ..config import ROOT
from ..models import CompanyData, finite

CACHE_DIR = ROOT / "data" / "cache"
SNAPSHOT_DIR = ROOT / "data" / "snapshot"
VERSION = 2


def key(sector: str) -> str:
    """Имя файла для отрасли: 'Нефть и газ' -> 'sector_Нефть_и_газ'."""
    return "sector_" + "".join(ch if ch.isalnum() else "_" for ch in sector)


def _years(d: dict) -> dict[int, float]:
    return {int(y): v for y, v in ((y, finite(v)) for y, v in d.items()) if v is not None}


def to_dict(c: CompanyData) -> dict:
    """CompanyData -> словарь для JSON (NaN и бесконечности отбрасываются)."""
    d = asdict(c)
    d["fin"] = {m: {str(y): v for y, v in _years(ys).items()} for m, ys in c.fin.items()}
    d["ltm"] = {m: v for m, v in ((m, finite(v)) for m, v in c.ltm.items()) if v is not None}
    d["other_dividends"] = {s: {str(y): v for y, v in _years(ys).items()} for s, ys in c.other_dividends.items()}
    for f in ("price", "avg_turnover_mln", "dsi", "expected_yield"):
        d[f] = finite(d[f])
    return d


def from_dict(d: dict) -> CompanyData:
    """Словарь из JSON -> CompanyData. Неизвестные поля пропускаются, отсутствующие берут значение по умолчанию."""
    known = {f.name for f in fields(CompanyData)}
    c = CompanyData(**{k: v for k, v in d.items() if k in known})
    c.fin = {m: _years(ys) for m, ys in (d.get("fin") or {}).items()}
    c.ltm = {m: v for m, v in ((m, finite(v)) for m, v in (d.get("ltm") or {}).items()) if v is not None}
    c.other_dividends = {s: _years(ys) for s, ys in (d.get("other_dividends") or {}).items()}
    return c


def save(name: str, companies: list[CompanyData], directory: Path | None = None,
         saved_at: str | None = None) -> Path:
    """Сохраняет компании в <directory>/<name>.json (по умолчанию — в data/cache)."""
    directory = directory or CACHE_DIR
    directory.mkdir(parents=True, exist_ok=True)
    payload = {"version": VERSION, "saved_at": saved_at or datetime.now().isoformat(timespec="seconds"),
               "companies": [to_dict(c) for c in companies]}
    path = directory / f"{name}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8")
    return path


def load(name: str, max_age_days: float | None = None,
         directory: Path | None = None) -> tuple[list[CompanyData], str] | None:
    """Загружает компании и дату сохранения. None, если файла нет, он повреждён или старше max_age_days."""
    path = (directory or CACHE_DIR) / f"{name}.json"
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        saved_at = payload["saved_at"]
        age_days = (datetime.now() - datetime.fromisoformat(saved_at)).total_seconds() / 86400
        if max_age_days is not None and age_days > max_age_days:
            return None
        return [from_dict(d) for d in payload["companies"]], saved_at
    except (ValueError, KeyError, TypeError):
        return None
