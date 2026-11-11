"""Долговой агент: чистый долг / EBITDA и доля обязательств в активах (L/A)."""
from __future__ import annotations

from ..metrics import la_ratio, nd_ebitda
from ..models import BAD, NA, OK, WARN, CompanyData, Verdict
from .common import cap, fmt, worst


def run(c: CompanyData, ctx: dict) -> Verdict:
    """Долг в норме, если ND/EBITDA и L/A не выше порогов. Для банков метрики не применяются."""
    cfg = ctx["config"]["debt"]
    if c.sector_type == "bank":
        return Verdict("debt", NA, "Не применяется",
                       "Для банков ND/EBITDA и L/A не используются: обязательства — это вклады клиентов.")
    nd, la = nd_ebitda(c), la_ratio(c)
    net_debt = c.last("net_debt")
    la_max = cfg.get("la_max_by_sector", {}).get(c.sector, cfg["la_max"])
    parts, statuses = [], []
    if net_debt is not None and net_debt <= 0:
        parts.append("чистый долг отрицательный, денег больше, чем долга")
        statuses.append(OK)
    elif nd is not None:
        ok = nd <= cfg["nd_ebitda_max"]
        parts.append(f"ND/EBITDA {fmt(nd)} при пороге {fmt(cfg['nd_ebitda_max'])}")
        statuses.append(OK if ok else BAD)
    if la is not None:
        ok = la <= la_max
        parts.append(f"L/A {fmt(la * 100, 0)}% при пороге {fmt(la_max * 100, 0)}%")
        statuses.append(OK if ok else BAD)
    values = {"nd_ebitda": nd, "la": la}
    if not statuses:
        return Verdict("debt", WARN, "Нет данных", "Нет данных для расчёта ND/EBITDA и L/A.", values)
    status = worst(*statuses)
    if status == OK and len(statuses) < 2:
        return Verdict("debt", WARN, "Проверен частично", cap("; ".join(parts)) + "; второй показатель не посчитан.", values)
    title = "Долг в норме" if status == OK else "Долг высокий"
    return Verdict("debt", status, title, cap("; ".join(parts)) + ".", values)
