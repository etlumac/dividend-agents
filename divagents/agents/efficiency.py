"""Агент эффективности: динамика выручки и прибыли за N лет подряд, ROE или ROA против отрасли.

Обязательное условие стратегии: прибыль не падает.
- Убыток в последнем году или падение прибыли по фактическим данным — нарушение.
- Пропущенный год внутри периода или устаревшая отчётность — «недостаточно данных».
"""
from __future__ import annotations

from ..feedback import make_request
from ..metrics import return_metric
from ..models import BAD, MISSING, OK, WARN, CompanyData, Verdict, finite
from .common import as_of_year, fmt, is_stale, years_text


def run(c: CompanyData, ctx: dict) -> Verdict:
    cfg = ctx["config"]["efficiency"]
    n = cfg["years"]
    profit = c.window("net_profit", n)
    name, ret = return_metric(c, cfg["la_switch"])
    med = ctx["medians"].get(name.lower())
    values = {"return_metric": name, "return": ret, "sector_median": med}
    if not profit:
        last = as_of_year(ctx) - 1
        return Verdict("efficiency", MISSING, "Недостаточно данных", "Нет данных о чистой прибыли.", values,
                       ["чистая прибыль"], [make_request("efficiency", c.ticker, "net_profit", "missing",
                                                         "нет данных о прибыли", range(last - n + 1, last + 1))])
    known = [(y, v) for y, v in profit if v is not None]
    gaps = [y for y, v in profit if v is None]
    first, last = known[0], known[-1]
    period = f"{profit[0][0]}–{profit[-1][0]}"
    path = " → ".join("нет данных" if v is None else fmt(v) for _, v in profit)
    text = f"Чистая прибыль за {period}: {path} млрд руб."
    missing, requests = [], []
    if gaps:
        requests.append(make_request("efficiency", c.ticker, "net_profit", "missing", "пропуск года прибыли", gaps))
        missing.append(f"чистая прибыль за {years_text(gaps)}")
        text += f" Нет данных за {years_text(gaps)}."
    if is_stale(last[0], ctx):
        missing.append(f"отчётность после {last[0]} года")
        text += f" Последняя годовая отчётность за {last[0]} год — устарела."
        requests.append(make_request("efficiency", c.ticker, "net_profit", "missing", "отчётность устарела",
                                     range(last[0] + 1, as_of_year(ctx))))

    if last[1] < 0:
        status, title = BAD, "Убыток"
    elif len(known) >= 2 and last[1] < first[1]:
        status, title = BAD, "Прибыль падает"
    elif missing or len(known) < 2:
        if len(known) < 2:
            missing.append(f"чистая прибыль минимум за 2 года из {n}")
        status, title = MISSING, "Недостаточно данных"
    elif all(b >= a for (_, a), (_, b) in zip(known, known[1:])):
        status, title = OK, "Прибыль растёт"
    else:
        status, title = WARN, "Прибыль нестабильна"
        text += " Внутри периода был спад."

    revenue = [(y, v) for y, v in c.window("revenue", n, profit[-1][0]) if v is not None]
    if len(revenue) >= 2 and revenue[-1][1] < revenue[0][1]:
        text += f" Выручка снизилась с {fmt(revenue[0][1])} до {fmt(revenue[-1][1])} млрд руб."
        if status == OK:
            status, title = WARN, "Прибыль растёт, выручка падает"
    ltm = finite(c.ltm.get("net_profit"))
    if ltm is not None and ltm < 0 and status in (OK, WARN):
        status, title = WARN, "Убыток за последние 12 месяцев"
        text += f" За последние 12 месяцев (LTM) убыток {fmt(ltm)} млрд руб."
    if ret is not None:
        text += f" {name} {fmt(ret)}%"
        text += f", медиана отрасли {fmt(med)}%." if med is not None else " (медиана отрасли не посчитана)."
    return Verdict("efficiency", status, title, text, values, missing, requests)
