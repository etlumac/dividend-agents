"""Дивидендный агент: история выплат, индекс DSI, покрытие дивидендов прибылью и FCF."""
from __future__ import annotations

from ..metrics import dps_history
from ..models import BAD, OK, WARN, CompanyData, Verdict
from .common import cap, fmt, worst


def run(c: CompanyData, ctx: dict) -> Verdict:
    """Обязательное условие стратегии: дивидендная история стабильна."""
    cfg = ctx["config"]["dividend"]
    hist = dps_history(c, cfg["years"])
    values = {"dsi": c.dsi, "dps": dict(hist), "div_yield": c.current("div_yield")}
    if not hist:
        return Verdict("dividend", WARN, "Нет данных", "Нет истории дивидендов.", values)
    vals = [v for _, v in hist]
    path = " → ".join(fmt(v, 1) for v in vals)
    text = f"Дивиденд на акцию за {hist[0][0]}–{hist[-1][0]}: {path} руб."
    recent = vals[-cfg["required_years"]:]
    notes, statuses = [], []
    if any(v <= 0 for v in recent):
        statuses.append(BAD)
        notes.append(f"за последние {len(recent)} года были годы без выплат")
    elif any(v <= 0 for v in vals):
        statuses.append(WARN)
        notes.append("в истории есть год без выплат")
    elif vals[-1] < vals[0]:
        statuses.append(WARN)
        notes.append("дивиденд снизился за период")
    else:
        statuses.append(OK)
    if c.dsi is None:
        statuses.append(WARN)
        notes.append("DSI неизвестен")
    else:
        level = "высокий" if c.dsi >= cfg["dsi_high"] else "средний" if c.dsi >= cfg["dsi_mid"] else "низкий"
        statuses.append(OK if c.dsi >= cfg["dsi_high"] else WARN if c.dsi >= cfg["dsi_mid"] else BAD)
        src = f", источник: {c.dsi_source}" if c.dsi_source else ""
        notes.append(f"DSI {fmt(c.dsi, 2)} ({level}{src})")
    payout, fcf = c.last("payout"), c.last("fcf")
    if payout is not None and payout > cfg["payout_max"]:
        statuses.append(WARN)
        notes.append(f"на дивиденды ушло {fmt(payout, 0)}% прибыли")
    if fcf is not None and fcf < 0 and vals[-1] > 0:
        statuses.append(WARN)
        notes.append("свободный денежный поток отрицательный, выплаты им не покрыты")
    dy = c.current("div_yield")
    if dy is not None:
        notes.append(f"дивидендная доходность {fmt(dy)}%")
    if c.div_check:
        notes.append("; ".join(s[0].lower() + s[1:] for s in c.div_check))
    status = worst(*statuses)
    title = {OK: "Выплаты стабильны", WARN: "Есть замечания", BAD: "Выплаты нестабильны"}[status]
    return Verdict("dividend", status, title, text + " " + cap("; ".join(notes)) + ".", values)
