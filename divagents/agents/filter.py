"""Агент-фильтр: отсекает заведомо слабых эмитентов до остальных проверок."""
from __future__ import annotations

from ..models import BAD, OK, WARN, CompanyData, Verdict
from .common import cap, fmt


def run(c: CompanyData, ctx: dict) -> Verdict:
    """Отсев: убыток, отрицательная EBITDA, P/B < 0, free-float не выше порога, низкий оборот."""
    cfg = ctx["config"]["filter"]
    reasons, unknown = [], []
    profit, ebitda, pbv = c.last("net_profit"), c.last("ebitda"), c.current("pbv")
    ff, turn = c.current("free_float"), c.avg_turnover_mln
    if profit is not None and profit < 0:
        reasons.append(f"убыток {fmt(profit)} млрд руб.")
    if ebitda is not None and ebitda < 0:
        reasons.append("EBITDA отрицательная")
    if pbv is not None and pbv < 0:
        reasons.append("P/B отрицательный")
    if ff is None:
        unknown.append("free-float")
    elif ff <= cfg["min_free_float"]:
        reasons.append(f"free-float {fmt(ff)}% при пороге выше {cfg['min_free_float']}%")
    if turn is None:
        unknown.append("оборот торгов")
    elif turn < cfg["min_turnover_mln"]:
        reasons.append(f"оборот {fmt(turn)} млн руб. в день при пороге {cfg['min_turnover_mln']}")
    values = {"free_float": ff, "avg_turnover_mln": turn}
    if reasons:
        return Verdict("filter", BAD, "Отсев", cap("; ".join(reasons)) + ".", values)
    if unknown:
        return Verdict("filter", WARN, "Пройден частично", "Не удалось проверить: " + ", ".join(unknown) + ".", values)
    return Verdict("filter", OK, "Пройден",
                   f"Free-float {fmt(ff)}%, оборот {fmt(turn)} млн руб. в день, убытков нет.", values)
