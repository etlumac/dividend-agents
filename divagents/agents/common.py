"""Мелкие общие функции агентов."""
from __future__ import annotations

from datetime import date

from ..models import BAD, MISSING, NA, OK, WARN

# Порядок «тяжести» статусов внутри одного агента: подтверждённое нарушение важнее нехватки данных,
# нехватка данных важнее замечания.
_ORDER = {OK: 0, NA: 0, WARN: 1, MISSING: 2, BAD: 3}


def worst(*statuses: str) -> str:
    """Худший из статусов ok / warn / missing / bad."""
    return max(statuses, key=lambda s: _ORDER.get(s, 0)) if statuses else MISSING


def fmt(v: float | None, digits: int = 1, suffix: str = "") -> str:
    """Число для текста: 1.8 -> '1,8', None -> 'нет данных'."""
    if v is None:
        return "нет данных"
    return f"{v:.{digits}f}".replace(".", ",") + suffix


def cap(text: str) -> str:
    """Заглавная первая буква без изменения остальных (в отличие от str.capitalize)."""
    return text[:1].upper() + text[1:]


def years_text(years: list[int]) -> str:
    """[2023, 2024] -> '2023, 2024'."""
    return ", ".join(str(y) for y in years)


def as_of_year(ctx: dict) -> int:
    """Год, на который делается анализ. В демо-режиме фиксирован, чтобы результат был воспроизводимым."""
    return int(ctx.get("as_of_year") or date.today().year)


def is_stale(year: int | str | None, ctx: dict) -> bool:
    """Отчётный год слишком старый: раньше (год анализа − data.max_age_years). LTM и None не устаревают."""
    if year is None or not str(year).isdigit():
        return False
    max_age = ctx["config"].get("data", {}).get("max_age_years", 2)
    return int(year) < as_of_year(ctx) - max_age
