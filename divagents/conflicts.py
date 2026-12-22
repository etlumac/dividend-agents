"""Разрешение противоречий. Два разных типа:

1. Противоречия в исходных данных (kind='data'): источники дают разные значения одного показателя.
   Их находит сборщик при сверке. Агент запрашивает уточнение, сборщик сверяет данные на одинаковой основе
   (тот же период, те же единицы, состав выплат). Итог: resolved (расхождение объяснено),
   unresolved (данные ненадёжны — недостаточно данных) или open (проверка не выполнялась).
   Повторный сбор нужен только этому типу.

2. Разные аналитические оценки одной компании (kind='analytic'): данные верны, но агенты смотрят
   с разных сторон (дёшево, но много долга). Повторный сбор не нужен. Главный агент сохраняет оба заключения
   и применяет одно из правил RULES — детерминированно и с объяснением.
   Правила не повышают класс: они объясняют, почему плюс одного агента не компенсирует минус другого.
"""
from __future__ import annotations

from .models import BAD, OK, WARN, CompanyData, Verdict

NAMES = {"dps": "дивиденд на акцию"}

RULES = {
    "valuation_vs_debt": "Низкая оценка против высокого долга",
    "valuation_vs_profit": "Низкая оценка против падения прибыли",
    "yield_vs_sustainability": "Высокая доходность против устойчивости выплат",
    "dividend_vs_profit": "Стабильные выплаты против падения прибыли",
}


def data_conflicts(c: CompanyData) -> list[dict]:
    """Противоречия в исходных данных компании в едином формате."""
    out = []
    for k in c.conflicts:
        status = {"open": "не проверено", "resolved": "разрешено", "unresolved": "не разрешено"}[k["status"]]
        out.append({"kind": "data", "rule": "sources", "agents": ["collector", "dividend"] if k["metric"] == "dps"
                    else ["collector"], "title": f"Источники расходятся: {NAMES.get(k['metric'], k['metric'])} за {k['year']}",
                    "description": k["note"], "status": status,
                    "resolution": k.get("resolution") or (
                        "Сверка не выполнялась: перепроверка отключена или не запрошена." if k["status"] == "open"
                        else "Данные за этот год считаются ненадёжными.")})
    return out


def _s(verdicts: dict[str, Verdict], agent: str) -> str | None:
    v = verdicts.get(agent)
    return v.status if v else None


def analytic_conflicts(c: CompanyData, verdicts: dict[str, Verdict], cfg: dict) -> list[dict]:
    """Противоречия между заключениями агентов и их разрешение по правилам RULES."""
    out = []
    val, debt, eff, div = (_s(verdicts, a) for a in ("valuation", "debt", "efficiency", "dividend"))

    def add(rule: str, agents: list[str], description: str, resolution: str) -> None:
        out.append({"kind": "analytic", "rule": rule, "agents": agents, "title": RULES[rule],
                    "description": description, "status": "разрешено правилом", "resolution": resolution})

    if val == OK and debt == BAD:
        add("valuation_vs_debt", ["valuation", "debt"],
            f"Стоимостной агент: {verdicts['valuation'].details} Долговой агент: {verdicts['debt'].details}",
            "Низкая цена не компенсирует долговой риск: при высоком долге прибыль в первую очередь идёт "
            "на обслуживание долга, а не на дивиденды, и рынок закладывает этот риск в цену. Долговая проверка "
            "обязательна, оценка — нет, поэтому класс определяет долг. Оба заключения сохранены.")
    if val == OK and eff == BAD:
        add("valuation_vs_profit", ["valuation", "efficiency"],
            f"Стоимостной агент: {verdicts['valuation'].details} Агент эффективности: {verdicts['efficiency'].title}.",
            "Дешевизна может исчезнуть уже в следующем отчёте: мультипликаторы считаются от прошлой прибыли, "
            "а она падает. Класс определяет обязательная проверка прибыли. Оба заключения сохранены.")
    dy = c.current("div_yield")
    high = cfg["dividend"].get("high_yield", 15)
    fcf = c.series("fcf")
    fcf_neg = bool(fcf) and fcf[-1][1] < 0
    if dy is not None and dy >= high and (eff in (BAD, WARN) or fcf_neg):
        why = []
        if eff in (BAD, WARN):
            why.append(f"агент эффективности: {verdicts['efficiency'].title.lower()}")
        if fcf_neg:
            why.append(f"свободный денежный поток за {fcf[-1][0]} год отрицательный ({fcf[-1][1]:g} млрд руб.)")
        add("yield_vs_sustainability", ["dividend", "efficiency"],
            f"Дивидендная доходность {dy:g}% — высокая, но " + "; ".join(why) + ".",
            "Высокая доходность не гарантирует будущих выплат: она рассчитана по прошлым дивидендам. Будущие выплаты зависят от прибыли и денежного "
            "потока: если они снижаются, дивиденд, скорее всего, тоже снизится, а высокая доходность может "
            "отражать падение цены. Поэтому доходность не повышает класс.")
    if div in (OK, WARN) and eff == BAD:
        add("dividend_vs_profit", ["dividend", "efficiency"],
            f"Дивидендный агент: {verdicts['dividend'].title.lower()}. "
            f"Агент эффективности: {verdicts['efficiency'].title.lower()}.",
            "Падение прибыли угрожает будущим выплатам, даже если история хорошая: дивиденды платятся из прибыли. При её падении сохранить выплаты "
            "можно только за счёт большей доли прибыли или долга, поэтому обязательное условие по прибыли важнее.")
    return out
