"""Главный агент: объединяет заключения, присваивает класс, строит рейтинг отрасли.

Обязательные заключения: фильтр, долговой агент, агент эффективности, дивидендный агент.

Правила (по приоритету, первое сработавшее определяет класс):
1. «Отклонить» — хотя бы одно подтверждённое нарушение (статус bad) у фильтра или обязательного агента.
   Если при этом части данных нет, класс всё равно «отклонить»: нарушение уже доказано фактами,
   а недостающие данные перечисляются в причинах.
2. «Недостаточно данных» — нет заключения обязательного агента (не запускался или упал с ошибкой)
   или агент сообщил, что данных для вывода не хватает (статус missing).
3. «Наблюдать» — нарушений нет, данных хватает, но есть некритические замечания (статус warn).
4. «Акция дохода» — все обязательные проверки пройдены (ok; для банков долговая проверка — na).

Стоимостная оценка, форвардный и текстовый агенты класс не меняют: привлекательная цена не компенсирует
проблем с долгом, прибылью или дивидендами. Они влияют только на место в рейтинге и на пояснения.
"""
from __future__ import annotations

from .agents import TITLES
from .conflicts import analytic_conflicts, data_conflicts
from .models import BAD, INCOME, INSUFFICIENT, MISSING, NA, OK, REJECT, WARN, WATCH, CompanyData, Report, Verdict

MANDATORY = ("filter", "debt", "efficiency", "dividend")
_NAMES = {"filter": "фильтр", "debt": "долг", "efficiency": "прибыль", "dividend": "дивиденды"}
CLASS_PRIORITY = (REJECT, INSUFFICIENT, WATCH, INCOME)


def _na_allowed(agent: str, c: CompanyData) -> bool:
    """«Не применяется» допустимо только там, где правило это предусматривает."""
    return agent == "debt" and c.sector_type == "bank"


def decide(c: CompanyData, verdicts: dict[str, Verdict], cfg: dict | None = None) -> Report:
    """Класс акции и причины решения."""
    if cfg is None:
        from .config import load_config
        cfg = load_config()
    bad, insufficient, notes, ok = [], [], [], []
    missing: list[str] = []
    f = verdicts.get("filter")
    filtered_out = f is not None and f.status == BAD
    for a in MANDATORY:
        v = verdicts.get(a)
        title = TITLES[a]
        if v is None:
            if filtered_out:
                continue                      # после отсева остальные агенты не запускаются — это штатно
            insufficient.append(f"нет заключения обязательного агента «{title}»")
            missing.append(f"заключение агента «{title}»")
            continue
        if v.status == BAD:
            bad.append(a)
        elif v.status == MISSING:
            what = ", ".join(v.missing) if v.missing else v.title.lower()
            insufficient.append(f"{title}: не хватает данных ({what})")
        elif v.status == NA and not _na_allowed(a, c):
            insufficient.append(f"{title}: проверка не выполнена ({v.title.lower()})")
        elif v.status == WARN:
            notes.append(f"{title.lower()}: {v.title.lower()}")
        elif v.status in (OK, NA):
            ok.append(a)
        else:
            insufficient.append(f"{title}: неизвестный статус «{v.status}»")
    for v in verdicts.values():
        missing += [m for m in v.missing if m not in missing]

    reasons: list[str] = []
    if bad:
        cls = REJECT
        if filtered_out:
            reason = "Не прошла фильтр: " + f.details[0].lower() + f.details[1:]
        else:
            reason = "Не выполнено обязательное условие: " + ", ".join(_NAMES[a] for a in bad) + "."
        reasons += [f"{TITLES[a]}: {verdicts[a].title.lower()}. {verdicts[a].details}" for a in bad]
        if insufficient:
            reasons.append("Кроме того, не хватает данных: " + "; ".join(insufficient)
                           + ". На решение это не влияет: нарушение уже подтверждено.")
    elif insufficient:
        cls = INSUFFICIENT
        reason = "Недостаточно данных для решения: " + "; ".join(insufficient) + "."
        reasons += insufficient
        if notes:
            reasons.append("Замечания по остальным проверкам: " + "; ".join(notes) + ".")
    elif notes:
        cls = WATCH
        reason = "Нарушений нет, но есть замечания (" + "; ".join(notes) + ")."
        reasons += notes
    else:
        cls = INCOME
        reason = ("Прибыль и дивиденды в норме, долговые показатели к банкам не применяются."
                  if verdicts.get("debt") and verdicts["debt"].status == NA else "Долг, прибыль и дивиденды в норме.")
        reasons.append(reason)

    val = verdicts.get("valuation")
    if val and val.status == OK and cls == INCOME:
        reason += " Оценка ниже отраслевой."
    analytic = analytic_conflicts(c, verdicts, cfg)
    for k in analytic:
        reasons.append(f"{k['title']}: {k['resolution']}")
    if any(k["rule"] == "valuation_vs_debt" for k in analytic) and cls == REJECT:
        reasons.append("Акция дешевле отрасли, но низкая цена не компенсирует нарушения обязательных условий.")
    data = data_conflicts(c)
    pluses = [f"{TITLES[v.agent]}: {v.title.lower()}" for v in verdicts.values() if v.status == OK]
    risks = [f"{TITLES[v.agent]}: {v.title.lower()}" for v in verdicts.values() if v.status in (WARN, BAD, MISSING)]
    risks += [w for w in c.warnings if w not in risks]
    risks += [f"{k['title']} — {k['status']}" for k in data if k["status"] != "разрешено"]
    return Report(c, verdicts, cls, reason, _score(c, verdicts, cls), pluses, risks,
                  reasons=reasons, missing=missing, conflicts=data + analytic)


def _score(c: CompanyData, verdicts: dict[str, Verdict], cls: str) -> float:
    """Балл для сортировки: класс, затем число выполненных условий, DSI, оценка и доходность.

    Доходность добавляет не больше 3 баллов и только если дивидендная проверка не провалена:
    высокая доходность сама по себе не должна поднимать компанию.
    """
    base = {INCOME: 100, WATCH: 50, INSUFFICIENT: 25, REJECT: 0}[cls]
    ok = sum(1 for a in MANDATORY[1:] if a in verdicts and verdicts[a].status == OK)
    val = 5 if verdicts.get("valuation") and verdicts["valuation"].status == OK else 0
    div = verdicts.get("dividend")
    dy = min(c.current("div_yield") or 0, 15) / 5 if div and div.status in (OK, WARN) else 0
    return round(base + ok * 10 + val + (c.dsi or 0) * 10 + dy, 2)


def rank(reports: list[Report], top_n: int = 3) -> list[Report]:
    """Сортирует отчёты по баллу и отмечает до top_n лучших «акций дохода» в отрасли."""
    reports = sorted(reports, key=lambda r: (-r.score, r.company.ticker))
    picked = 0
    for r in reports:
        r.top_pick = r.cls == INCOME and picked < top_n
        picked += r.top_pick
    return reports
