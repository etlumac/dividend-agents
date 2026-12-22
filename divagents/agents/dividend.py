"""Дивидендный агент: история выплат, индекс стабильности DSI, покрытие выплат прибылью и FCF.

Обязательное условие стратегии: выплаты были все последние N завершённых отчётных лет
(N = dividend.required_years в config.yaml), причём каждый год подтверждён данными.

- 0 в источнике — подтверждённое отсутствие выплаты: это нарушение («отклонить»).
- Пропуск года — нехватка данных: вывод «недостаточно данных», а не «выплат не было».
- Высокий DSI и высокая доходность не заменяют историю выплат.
"""
from __future__ import annotations

from ..feedback import make_request
from ..metrics import dps_history, nd_ebitda_info
from ..models import BAD, MISSING, OK, WARN, CompanyData, Verdict, finite
from .common import as_of_year, cap, fmt, is_stale, worst, years_text

TITLES = {OK: "Выплаты стабильны", WARN: "Есть замечания", BAD: "Выплаты нестабильны",
          MISSING: "Недостаточно данных"}


def _dsi(c: CompanyData, cfg: dict) -> tuple[str, str]:
    """Статус и текст по индексу стабильности."""
    name = f"DSI ({c.dsi_source or 'источник не указан'})" if c.dsi_official \
        else "собственный индекс стабильности (аналог DSI, не официальный)"
    if c.dsi is None:
        return WARN, "индекс стабильности дивидендов (DSI) неизвестен"
    if c.dsi >= cfg["dsi_high"]:
        level, status = "высокий", OK
    elif c.dsi >= cfg["dsi_mid"]:
        level, status = "средний", WARN
    else:
        level, status = "низкий", BAD
    src = "" if c.dsi_official or not c.dsi_source else f", {c.dsi_source}"
    return status, f"{name} {fmt(c.dsi, 2)} — {level}{src}"


def _payout(c: CompanyData, year: int, cfg: dict) -> tuple[str | None, str | None]:
    """Доля прибыли на дивиденды за тот же отчётный год, что и последний дивиденд."""
    p = finite(c.fin.get("payout", {}).get(year))
    if p is None:
        return None, None
    if p > cfg["payout_max"]:
        return WARN, f"на дивиденды за {year} ушло {fmt(p, 0)}% прибыли — больше, чем заработано"
    if p < 0:
        return WARN, f"доля прибыли на дивиденды за {year} отрицательная ({fmt(p, 0)}%): выплаты при убытке"
    return OK, f"на дивиденды за {year} направлено {fmt(p, 0)}% прибыли"


def _fcf(c: CompanyData, ctx: dict, payout_bad: bool) -> tuple[str | None, str | None]:
    """Отрицательный FCF оценивается вместе с долгом, прибылью и долей выплат, а не сам по себе."""
    cfg = ctx["config"]["dividend"]
    fcf = c.series("fcf")
    if not fcf or fcf[-1][1] >= 0:
        return None, None
    k = cfg.get("fcf_negative_years", 2)
    last_year = fcf[-1][0]
    streak = c.window("fcf", k, last_year)
    if all(v is not None and v < 0 for _, v in streak):
        return WARN, (f"свободный денежный поток отрицательный {k} года подряд ({streak[0][0]}–{last_year}): "
                      "выплаты идут не из заработанных денег, а из долга или запасов")
    debt = nd_ebitda_info(c)
    debt_high = debt["kind"] == "negative_ebitda" or (
        debt["kind"] == "ratio" and debt["value"] > ctx["config"]["debt"]["nd_ebitda_max"])
    profit = c.window("net_profit", 2)
    profit_down = len(profit) == 2 and all(v is not None for _, v in profit) and profit[1][1] < profit[0][1]
    if debt_high or profit_down or payout_bad:
        why = ", ".join(w for w, f in (("долг высокий", debt_high), ("прибыль снизилась", profit_down),
                                       ("выплаты больше прибыли", payout_bad)) if f)
        return WARN, f"FCF за {last_year} отрицательный и при этом {why}: устойчивость выплат под вопросом"
    return None, (f"FCF за {last_year} отрицательный, но долг и прибыль в норме — вероятно, разовые инвестиции; "
                  "на вывод не влияет")


def run(c: CompanyData, ctx: dict) -> Verdict:
    """Проверка дивидендной истории."""
    cfg = ctx["config"]["dividend"]
    need = cfg["required_years"]
    hist = dps_history(c, max(cfg["years"], need))
    values = {"dsi": c.dsi, "dsi_official": c.dsi_official, "dps": dict(hist), "div_yield": c.current("div_yield")}
    requests: list[dict] = []

    def ask(kind: str, years, reason: str) -> None:
        requests.append(make_request("dividend", c.ticker, "dps", kind, reason, years))

    if not hist:
        last = as_of_year(ctx) - 1
        ask("missing", range(last - need + 1, last + 1), "нет истории дивидендов")
        return Verdict("dividend", MISSING, TITLES[MISSING], "Нет истории дивидендов в источнике отчётности.",
                       values, ["история дивидендов"], requests)
    path = " → ".join("нет данных" if v is None else fmt(v, 2) for _, v in hist)
    text = f"Дивиденд на акцию за {hist[0][0]}–{hist[-1][0]}: {path} руб."
    notes, statuses, missing = [], [], []

    # 1. Обязательное условие: последние need лет подряд с подтверждёнными выплатами.
    last_year = hist[-1][0]
    required = hist[-need:]
    conflicts = c.open_conflicts("dps")
    disputed = [y for y, _ in required if y in conflicts]
    zeros = [y for y, v in required if v is not None and v <= 0 and y not in disputed]
    gaps = [y for y, v in required if v is None]
    if disputed:
        missing.append(f"согласованные дивиденды за {years_text(disputed)}")
        for y in disputed:
            notes.append(conflicts[y].get("resolution") or conflicts[y]["note"])
        to_check = [y for y in disputed if conflicts[y]["status"] == "open"]
        if to_check:
            ask("conflict", to_check, "источники расходятся, нужна сверка по отдельным выплатам")
    for k in c.conflicts:
        if k["metric"] == "dps" and k["status"] == "resolved" and k.get("resolution"):
            notes.append("противоречие разрешено — " + k["resolution"])
    if gaps:
        ask("missing", gaps, "пропуск года в обязательном периоде")
    if zeros:
        statuses.append(BAD)
        notes.append(f"за {years_text(zeros)} выплат не было (подтверждено источником)")
    if gaps:
        missing.append(f"дивиденды за {years_text(gaps)}")
        notes.append(f"нет данных о дивидендах за {years_text(gaps)} — пропуск не считается ни выплатой, ни отказом")
    if len(required) < need:
        missing.append(f"история дивидендов минимум за {need} года")
        notes.append(f"история выплат короче {need} лет (есть {len(required)})")
        first = hist[0][0]
        ask("missing", range(first - (need - len(required)), first), "история короче обязательного периода")
    if is_stale(last_year, ctx):
        missing.append(f"дивиденды за годы после {last_year}")
        notes.append(f"последние данные о дивидендах за {last_year} год — устарели")
        ask("missing", range(last_year + 1, as_of_year(ctx)), "данные о дивидендах устарели")
    if not zeros and not gaps and not disputed and len(required) >= need:
        known = [v for _, v in hist if v is not None]
        earlier_zero = [y for y, v in hist[:-need] if v is not None and v <= 0]
        if earlier_zero:
            statuses.append(WARN)
            notes.append(f"в {years_text(earlier_zero)} выплат не было, последние {need} года выплаты есть")
        elif known[-1] < known[0]:
            statuses.append(WARN)
            notes.append("дивиденд снизился за период")
        else:
            statuses.append(OK)
            notes.append(f"выплаты все последние {need} года, дивиденд не снижался")
    older_gaps = [y for y, v in hist[:-need] if v is None]
    if older_gaps:
        notes.append(f"за {years_text(older_gaps)} данных нет")

    # 2. Индекс стабильности.
    if c.dsi is None:
        requests.append(make_request("dividend", c.ticker, "dsi", "missing", "индекс стабильности неизвестен"))
    s, t = _dsi(c, cfg)
    statuses.append(s)
    notes.append(t)

    # 3. Покрытие выплат: доля от прибыли и свободный денежный поток (за последний год выплат).
    s, t = _payout(c, last_year, cfg)
    if s:
        statuses.append(s)
        notes.append(t)
    s, t = _fcf(c, ctx, payout_bad=s == WARN)
    if t:
        notes.append(t)
    if s:
        statuses.append(s)

    # 4. Доходность — только справочно: сама по себе плюсом не является.
    dy = c.current("div_yield")
    if dy is not None:
        if dy >= cfg.get("high_yield", 15):
            known = [v for _, v in hist if v is not None]
            one_off = len(known) >= 2 and known[-2] > 0 and known[-1] > 2 * known[-2]
            notes.append(f"дивидендная доходность {fmt(dy)}% — высокая; "
                         + ("последняя выплата больше прошлой в 2+ раза, возможно, разовая; " if one_off else "")
                         + "высокая доходность бывает из-за падения цены и сама по себе не плюс")
        else:
            notes.append(f"дивидендная доходность {fmt(dy)}%")
    if c.div_check:
        notes.append("; ".join(s[0].lower() + s[1:] for s in c.div_check))

    status = worst(*statuses)
    if status != BAD and missing:
        status = MISSING
    return Verdict("dividend", status, TITLES[status], text + " " + cap("; ".join(notes)) + ".", values, missing,
                   requests)
