"""Стоимостной агент: мультипликаторы компании против медианы отрасли.

Оценка только уточняет рейтинг и не отсеивает компанию. Низкая оценка не компенсирует
нарушений по долгу, прибыли и дивидендам: это правило главного агента.
Отрицательные мультипликаторы (при убытке или отрицательной EBITDA) не сравниваются — они не сопоставимы.
"""
from __future__ import annotations

from ..models import NA, OK, WARN, CompanyData, Verdict
from .common import cap, fmt

# Какие мультипликаторы сравнивать в зависимости от типа отрасли.
MULTIPLES = {"default": ("pe", "ev_ebitda"), "bank": ("pe", "pbv"), "sales": ("pe", "ps")}
NAMES = {"pe": "P/E", "ev_ebitda": "EV/EBITDA", "pbv": "P/B", "ps": "P/S"}


def run(c: CompanyData, ctx: dict) -> Verdict:
    """Дешевле отрасли, если все доступные мультипликаторы не выше медианы."""
    parts, skipped, cheaper, total = [], [], 0, 0
    values = {}
    counts = ctx["medians"].get("_counts", {})
    for m in MULTIPLES.get(c.sector_type, MULTIPLES["default"]):
        v, med = c.current(m), ctx["medians"].get(m)
        values[m], values[m + "_median"] = v, med
        if v is None:
            skipped.append(f"{NAMES[m]}: нет данных")
            continue
        if v <= 0:
            skipped.append(f"{NAMES[m]} {fmt(v)} не сравнивается (отрицательный)")
            continue
        if med is None:
            skipped.append(f"{NAMES[m]}: медиана отрасли не посчитана (сопоставимых компаний {counts.get(m, 0)})")
            continue
        total += 1
        cheaper += v <= med
        d = 2 if m in ("pbv", "ps") else 1
        parts.append(f"{NAMES[m]} {fmt(v, d)} против {fmt(med, d)} по отрасли")
    tail = (" " + cap("; ".join(skipped)) + ".") if skipped else ""
    if not total:
        return Verdict("valuation", NA, "Нет оценки", "Мультипликаторы не сравнить." + tail, values)
    text = cap("; ".join(parts)) + "." + tail
    if cheaper == total:
        return Verdict("valuation", OK, "Дешевле отрасли", text, values)
    if cheaper:
        return Verdict("valuation", WARN, "На уровне отрасли", text, values)
    return Verdict("valuation", WARN, "Дороже отрасли", text, values)
