"""Мелкие общие функции агентов."""
from __future__ import annotations

from ..models import BAD, OK, WARN

_ORDER = {OK: 0, WARN: 1, BAD: 2}


def worst(*statuses: str) -> str:
    """Худший из статусов ok / warn / bad."""
    return max(statuses, key=lambda s: _ORDER.get(s, 0))


def fmt(v: float | None, digits: int = 1, suffix: str = "") -> str:
    """Число для текста: 1.8 -> '1,8', None -> 'нет данных'."""
    if v is None:
        return "нет данных"
    return f"{v:.{digits}f}".replace(".", ",") + suffix


def cap(text: str) -> str:
    """Заглавная первая буква без изменения остальных (в отличие от str.capitalize)."""
    return text[:1].upper() + text[1:]
