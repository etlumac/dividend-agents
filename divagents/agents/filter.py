"""Агент-фильтр: отсекает заведомо слабых эмитентов до остальных проверок.

Отсев только по подтверждённым фактам: убыток, отрицательная EBITDA, отрицательный капитал (P/B < 0),
free-float не выше порога, низкий оборот. Если free-float или оборот неизвестны, фильтр пройден
частично (замечание), а не провален: отсутствие данных не считается ни плюсом, ни минусом.
"""
from __future__ import annotations

from ..feedback import make_request
from ..models import BAD, OK, WARN, CompanyData, Verdict
from .common import cap, fmt


def run(c: CompanyData, ctx: dict) -> Verdict:
    cfg = ctx["config"]["filter"]
    reasons, unknown = [], []
    profit, ebitda, pbv = c.last("net_profit"), c.last("ebitda"), c.current("pbv")
    equity = c.current("net_assets")
    ff, turn = c.current("free_float"), c.avg_turnover_mln
    if profit is not None and profit < 0:
        reasons.append(f"убыток {fmt(profit)} млрд руб. за {c.last_year('net_profit')} год")
    if c.sector_type != "bank" and ebitda is not None and ebitda < 0:
        reasons.append(f"EBITDA отрицательная ({fmt(ebitda)} млрд руб.)")
    if (pbv is not None and pbv < 0) or (equity is not None and equity < 0):
        reasons.append("собственный капитал отрицательный (P/B < 0)")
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
        reqs = [make_request("filter", c.ticker, m, "missing", f"не удалось проверить {name}")
                for m, name in (("free_float", "free-float"), ("avg_turnover_mln", "оборот торгов")) if name in unknown]
        return Verdict("filter", WARN, "Пройден частично",
                       "Убытков и отрицательного капитала нет. Не удалось проверить: " + ", ".join(unknown) + ".",
                       values, unknown, reqs)
    return Verdict("filter", OK, "Пройден",
                   f"Free-float {fmt(ff)}%, оборот {fmt(turn)} млн руб. в день, убытков нет.", values)
