"""Форвардный агент (справочный): оценка P/E на год вперёд и ожидаемая дивдоходность.

Бесплатных прогнозов аналитиков нет, поэтому форвардный P/E оценивается самостоятельно:
текущий P/E делится на (1 + средний темп роста прибыли за 3 года), темп ограничен порогом.
Это грубая оценка, а не прогноз цены. На класс акции агент не влияет.
"""
from __future__ import annotations

from ..models import NA, OK, WARN, CompanyData, Verdict
from .common import cap, fmt


def profit_growth(c: CompanyData, years: int = 3, limit: float = 0.3) -> float | None:
    """Среднегодовой темп роста чистой прибыли (CAGR), ограниченный по модулю."""
    s = c.series("net_profit", years)
    if len(s) < 2 or s[0][1] <= 0 or s[-1][1] <= 0:
        return None
    g = (s[-1][1] / s[0][1]) ** (1 / (len(s) - 1)) - 1
    return max(-limit, min(limit, g))


def run(c: CompanyData, ctx: dict) -> Verdict:
    """Возвращает форвардный P/E и ожидаемую дивдоходность, если данные есть."""
    cfg = ctx["config"]
    pe = c.current("pe")
    g = profit_growth(c, cfg["efficiency"]["years"], cfg["forward"]["growth_cap"])
    fpe = round(pe / (1 + g), 1) if pe and pe > 0 and g is not None else None
    values = {"forward_pe": fpe, "growth": g, "expected_yield": c.expected_yield}
    parts = []
    if fpe is not None:
        parts.append(f"форвардный P/E {fmt(fpe)} при текущем {fmt(pe)} "
                     f"(рост прибыли {fmt(g * 100, 0)}% в год, собственная оценка)")
    if c.expected_yield is not None:
        parts.append(f"ожидаемая дивидендная доходность на 12 месяцев {fmt(c.expected_yield)}%")
    if not parts:
        return Verdict("forward", NA, "Нет оценки", "Недостаточно данных для оценки на год вперёд.", values)
    if fpe is not None and fpe > pe:
        return Verdict("forward", WARN, "Прибыль снижается", cap("; ".join(parts)) + ".", values)
    return Verdict("forward", OK, "Ожидания не хуже текущих", cap("; ".join(parts)) + ".", values)
