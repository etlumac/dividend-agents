"""Агент эффективности: динамика выручки и прибыли за 3 года, ROE или ROA против отрасли."""
from __future__ import annotations

from ..metrics import return_metric
from ..models import BAD, OK, WARN, CompanyData, Verdict
from .common import fmt


def run(c: CompanyData, ctx: dict) -> Verdict:
    """Обязательное условие стратегии: прибыль не падает."""
    cfg = ctx["config"]["efficiency"]
    profit = c.series("net_profit", cfg["years"])
    revenue = c.series("revenue", cfg["years"])
    name, ret = return_metric(c, cfg["la_switch"])
    med = ctx["medians"].get(name.lower())
    values = {"return_metric": name, "return": ret, "sector_median": med}
    if len(profit) < 2:
        return Verdict("efficiency", WARN, "Нет данных", "Недостаточно данных о прибыли.", values)
    vals = [v for _, v in profit]
    path = " → ".join(fmt(v) for v in vals)
    period = f"{profit[0][0]}–{profit[-1][0]}"
    if vals[-1] < 0:
        status, title, text = BAD, "Убыток", f"Чистая прибыль за {period}: {path} млрд руб."
    elif vals[-1] < vals[0]:
        status, title, text = BAD, "Прибыль падает", f"Чистая прибыль за {period}: {path} млрд руб."
    elif all(b >= a for a, b in zip(vals, vals[1:])):
        status, title, text = OK, "Прибыль растёт", f"Чистая прибыль за {period}: {path} млрд руб."
    else:
        status, title, text = WARN, "Прибыль нестабильна", f"Чистая прибыль за {period}: {path} млрд руб., был спад внутри периода."
    if len(revenue) >= 2 and revenue[-1][1] < revenue[0][1]:
        text += f" Выручка снизилась с {fmt(revenue[0][1])} до {fmt(revenue[-1][1])} млрд руб."
        if status == OK:
            status, title = WARN, "Прибыль растёт, выручка падает"
    if ret is not None:
        text += f" {name} {fmt(ret)}%"
        text += f", медиана отрасли {fmt(med)}%." if med is not None else "."
    return Verdict("efficiency", status, title, text, values)
