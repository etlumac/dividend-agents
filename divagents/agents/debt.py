"""Долговой агент: чистый долг / EBITDA и доля обязательств в активах (L/A).

Обязательное условие стратегии: долговая нагрузка не выше порогов.
- Положительный долг при EBITDA ≤ 0 — критично (долг нечем обслуживать).
- Отрицательный чистый долг — нагрузки нет.
- Оба показателя неизвестны — «недостаточно данных»; известен только один и он в норме — замечание.
Для банков показатели не применяются: их обязательства — это деньги клиентов.
"""
from __future__ import annotations

from ..feedback import make_request
from ..metrics import la_info, nd_ebitda_info
from ..models import BAD, MISSING, NA, OK, WARN, CompanyData, Verdict
from .common import cap, fmt, is_stale, worst


def run(c: CompanyData, ctx: dict) -> Verdict:
    cfg = ctx["config"]["debt"]
    if c.sector_type == "bank":
        return Verdict("debt", NA, "Не применяется",
                       "Для банков ND/EBITDA и L/A не используются: обязательства — это вклады клиентов.")
    nd, la = nd_ebitda_info(c), la_info(c)
    la_max = cfg.get("la_max_by_sector", {}).get(c.sector, cfg["la_max"])
    parts, statuses, missing = [], [], []

    if nd["kind"] == "net_cash":
        parts.append("чистый долг отрицательный — денег больше, чем долга")
        statuses.append(OK)
    elif nd["kind"] == "negative_ebitda":
        parts.append(f"долг {fmt(nd['net_debt'])} млрд руб. при EBITDA {fmt(nd['ebitda'])} млрд руб. — "
                     "долг нечем обслуживать")
        statuses.append(BAD)
    elif nd["kind"] == "ratio":
        if is_stale(nd["period"], ctx):
            missing.append(f"ND/EBITDA новее {nd['period']} года")
            parts.append(f"ND/EBITDA посчитан только за {nd['period']} год — устарел")
        else:
            ok = nd["value"] <= cfg["nd_ebitda_max"]
            parts.append(f"ND/EBITDA {fmt(nd['value'])} при пороге {fmt(cfg['nd_ebitda_max'])}"
                         + (f" ({nd['period']})" if nd["period"] else ""))
            statuses.append(OK if ok else BAD)
    else:
        missing.append("чистый долг и EBITDA")
        parts.append(f"ND/EBITDA не посчитан: {nd['note']}")

    if la["value"] is not None and not is_stale(la["period"], ctx):
        ok = la["value"] <= la_max
        parts.append(f"L/A {fmt(la['value'] * 100, 0)}% при пороге {fmt(la_max * 100, 0)}% ({la['period']})"
                     + (f"; {la['note']}" if la["note"] else ""))
        statuses.append(OK if ok else BAD)
    else:
        missing.append("активы и собственный капитал")
        parts.append("L/A не посчитан: " + (la["note"] or f"данные за {la['period']} устарели"))

    requests = []
    if any(m.startswith("ND/EBITDA") or m.startswith("чистый долг") for m in missing):
        requests.append(make_request("debt", c.ticker, "net_debt", "missing", "не посчитан ND/EBITDA"))
    if "активы и собственный капитал" in missing:
        requests.append(make_request("debt", c.ticker, "net_assets", "missing", "не посчитан L/A"))
    values = {"nd_ebitda": nd["value"], "nd_kind": nd["kind"], "la": la["value"],
              "nd_period": nd["period"], "la_period": la["period"]}
    text = cap("; ".join(parts)) + "."
    status = worst(*statuses) if statuses else MISSING
    if status == BAD:
        return Verdict("debt", BAD, "Долг высокий", text, values, missing)
    if not statuses:
        return Verdict("debt", MISSING, "Недостаточно данных", text, values, missing, requests)
    if missing:
        return Verdict("debt", WARN, "Проверен частично", text, values, missing, requests)
    return Verdict("debt", OK, "Долг в норме", text, values)
