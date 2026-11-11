"""Главный агент: объединяет вердикты, присваивает класс, строит рейтинг отрасли."""
from __future__ import annotations

from .agents import TITLES
from .models import BAD, INCOME, NA, OK, REJECT, WATCH, CompanyData, Report, Verdict

MANDATORY = ("debt", "efficiency", "dividend")   # три обязательных условия стратегии
_NAMES = {"debt": "долг", "efficiency": "прибыль", "dividend": "дивиденды"}


def decide(c: CompanyData, verdicts: dict[str, Verdict]) -> Report:
    """Логика решения.

    1. Фильтр не пройден — «отклонить».
    2. Любое обязательное условие нарушено — «отклонить».
    3. Все обязательные условия выполнены — «акция дохода».
    4. Иначе (есть замечания без нарушений) — «наблюдать».
    Оценка стоимости на класс не влияет, только на место в рейтинге.
    """
    f = verdicts["filter"]
    must = [verdicts[a] for a in MANDATORY if a in verdicts]
    if f.status == BAD:
        cls, reason = REJECT, "Не прошла фильтр: " + f.details[0].lower() + f.details[1:]
    elif any(v.status == BAD for v in must):
        failed = [_NAMES[v.agent] for v in must if v.status == BAD]
        cls, reason = REJECT, "Не выполнено обязательное условие: " + ", ".join(failed) + "."
    elif all(v.status in (OK, NA) for v in must) and f.status == OK:
        cls, reason = INCOME, "Долг, прибыль и дивиденды в норме."
        if verdicts.get("valuation") and verdicts["valuation"].status == OK:
            reason += " Оценка ниже отраслевой."
    else:
        notes = [TITLES[v.agent].lower() + ": " + v.title.lower() for v in [f, *must] if v.status not in (OK, NA)]
        cls, reason = WATCH, "Нарушений нет, но есть замечания (" + "; ".join(notes) + ")."
    pluses = [f"{TITLES[v.agent]}: {v.title.lower()}" for v in verdicts.values() if v.status == OK]
    risks = [f"{TITLES[v.agent]}: {v.title.lower()}" for v in verdicts.values() if v.status not in (OK, NA)]
    risks += c.warnings
    return Report(c, verdicts, cls, reason, _score(c, verdicts, cls), pluses, risks)


def _score(c: CompanyData, verdicts: dict[str, Verdict], cls: str) -> float:
    """Балл для сортировки: класс, затем число выполненных условий, DSI, оценка и доходность."""
    base = {INCOME: 100, WATCH: 50, REJECT: 0}[cls]
    ok = sum(1 for a in MANDATORY if a in verdicts and verdicts[a].status == OK)
    val = 5 if verdicts.get("valuation") and verdicts["valuation"].status == OK else 0
    dy = min(c.current("div_yield") or 0, 25) / 5
    return round(base + ok * 10 + val + (c.dsi or 0) * 10 + dy, 2)


def rank(reports: list[Report], top_n: int = 3) -> list[Report]:
    """Сортирует отчёты по баллу и отмечает до top_n лучших «акций дохода» в отрасли."""
    reports = sorted(reports, key=lambda r: r.score, reverse=True)
    picked = 0
    for r in reports:
        r.top_pick = r.cls == INCOME and picked < top_n
        picked += r.top_pick
    return reports
