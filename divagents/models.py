"""Общие структуры данных: компания, вердикт агента, итоговый отчёт."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

# Статусы заключений агентов.
#   ok      — проверка пройдена;
#   warn    — есть некритическое замечание;
#   bad     — подтверждённое нарушение (по фактическим данным);
#   missing — данных недостаточно, вывод сделать нельзя (это НЕ отрицательный результат);
#   na      — проверка к компании не применяется (например, ND/EBITDA для банков).
OK, WARN, BAD, MISSING, NA = "ok", "warn", "bad", "missing", "na"
STATUS_TITLES = {OK: "пройдена", WARN: "есть замечания", BAD: "нарушение", MISSING: "недостаточно данных",
                 NA: "не применяется"}

# Итоговые классы. Приоритет при конфликте: reject > insufficient > watch > income.
INCOME, WATCH, REJECT, INSUFFICIENT = "income", "watch", "reject", "insufficient"
CLASS_TITLES = {INCOME: "Акция дохода", WATCH: "Наблюдать", REJECT: "Отклонить",
                INSUFFICIENT: "Недостаточно данных"}

# Канонические имена показателей (fin[metric][year]).
# Деньги в млрд руб., доли и доходности в процентах, dps в рублях на акцию.
METRICS = [
    "revenue", "net_profit", "ebitda", "assets", "net_assets", "debt", "cash", "net_debt",
    "fcf", "ocf", "capex", "dps", "div_yield", "payout", "roe", "roa", "pe", "ps", "pbv",
    "ev_ebitda", "nd_ebitda", "market_cap", "free_float", "price",
]
UNITS = {
    "revenue": "млрд руб.", "net_profit": "млрд руб.", "ebitda": "млрд руб.", "assets": "млрд руб.",
    "net_assets": "млрд руб.", "debt": "млрд руб.", "cash": "млрд руб.", "net_debt": "млрд руб.",
    "fcf": "млрд руб.", "ocf": "млрд руб.", "capex": "млрд руб.", "market_cap": "млрд руб.",
    "dps": "руб. на акцию", "price": "руб.", "div_yield": "%", "payout": "%", "roe": "%", "roa": "%",
    "free_float": "%", "pe": "раз", "ps": "раз", "pbv": "раз", "ev_ebitda": "раз", "nd_ebitda": "раз",
}


def finite(v) -> float | None:
    """Число или None: None, NaN и бесконечность считаются отсутствием значения."""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


@dataclass
class CompanyData:
    """Все данные по одной компании, собранные агентом-сборщиком.

    Отсутствие значения — это отсутствие ключа (или None), а 0 — подтверждённый ноль.
    Например, fin['dps'][2023] == 0 означает «источник подтверждает: дивиденд не платили»,
    а отсутствие 2023 в fin['dps'] — «данных за 2023 год нет».
    """

    ticker: str
    name: str
    sector: str
    sector_type: str = "default"
    fin: dict[str, dict[int, float]] = field(default_factory=dict)  # годовые значения (отчётный год)
    ltm: dict[str, float] = field(default_factory=dict)             # последние 12 месяцев
    price: float | None = None
    avg_turnover_mln: float | None = None
    dsi: float | None = None
    dsi_source: str = ""
    expected_yield: float | None = None      # ожидаемая дивдоходность на 12 месяцев, % («Доходъ»)
    policy_text: str = ""                    # цитата о дивидендной политике
    news: list[str] = field(default_factory=list)       # заголовки новостей о делистинге и офертах
    div_check: list[str] = field(default_factory=list)  # результат сверки дивидендов между источниками
    warnings: list[str] = field(default_factory=list)
    # Происхождение данных: показатель -> {source, unit, period, fetched_at, status}.
    meta: dict[str, dict] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)  # источник -> «ok» или описание ошибки
    fetched_at: str = ""                                   # когда собраны данные (ISO 8601)
    other_dividends: dict[str, dict[int, float]] = field(default_factory=dict)  # выплаты по другим источникам
    # Противоречия в исходных данных между источниками (см. conflicts.py):
    # {metric, year, values: {источник: значение}, basis: {источник: период}, status, note}.
    # status: open — найдено, не проверено; resolved — объяснено; unresolved — проверить не удалось.
    conflicts: list[dict] = field(default_factory=list)

    @property
    def dsi_official(self) -> bool:
        """DSI взят из источника (УК «Доходъ» или демо-файл), а не посчитан нами."""
        return self.dsi is not None and not self.dsi_source.startswith("собственный")

    def open_conflicts(self, metric: str) -> dict[int, dict]:
        """Непроверенные или неразрешённые противоречия по показателю: {год: запись}."""
        return {k["year"]: k for k in self.conflicts if k["metric"] == metric and k["status"] != "resolved"}

    def warn(self, text: str) -> None:
        """Добавляет предупреждение без повторов."""
        if text not in self.warnings:
            self.warnings.append(text)

    def series(self, metric: str, n: int | None = None) -> list[tuple[int, float]]:
        """Годовой ряд показателя по возрастанию года, последние n лет (пропуски не заполняются)."""
        items = sorted((y, v) for y, v in self.fin.get(metric, {}).items() if finite(v) is not None)
        return items[-n:] if n else items

    def window(self, metric: str, n: int, end: int | None = None) -> list[tuple[int, float | None]]:
        """Ровно n последовательных лет, заканчивая годом end (по умолчанию — последним годом ряда).

        Пропущенный год возвращается как (год, None), поэтому пропуск нельзя не заметить.
        """
        data = {y: finite(v) for y, v in self.fin.get(metric, {}).items()}
        known = [y for y, v in data.items() if v is not None]
        if end is None:
            if not known:
                return []
            end = max(known)
        return [(y, data.get(y)) for y in range(end - n + 1, end + 1)]

    def last(self, metric: str) -> float | None:
        """Значение за последний годовой отчёт."""
        s = self.series(metric)
        return s[-1][1] if s else None

    def last_year(self, metric: str) -> int | None:
        """Последний год, за который есть значение показателя."""
        s = self.series(metric)
        return s[-1][0] if s else None

    def current(self, metric: str) -> float | None:
        """Самое свежее значение: LTM, если есть, иначе последний год."""
        v = finite(self.ltm.get(metric))
        return v if v is not None else self.last(metric)


@dataclass
class Verdict:
    """Ответ одного агента по одной компании."""

    agent: str
    status: str            # ok / warn / bad / missing / na
    title: str             # короткий вывод
    details: str           # объяснение с цифрами
    values: dict = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)   # каких данных не хватило
    requests: list[dict] = field(default_factory=list)  # запросы на уточнение к сборщику (см. feedback.py)


@dataclass
class Report:
    """Итог главного агента по компании."""

    company: CompanyData
    verdicts: dict[str, Verdict]
    cls: str               # income / watch / reject / insufficient
    reason: str
    score: float
    pluses: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    summary: str = ""
    top_pick: bool = False
    reasons: list[str] = field(default_factory=list)   # все причины решения по пунктам
    missing: list[str] = field(default_factory=list)   # каких данных не хватило для решения
    conflicts: list[dict] = field(default_factory=list)  # противоречия: в данных и между агентами
    explanation: dict = field(default_factory=dict)     # итоговое объяснение (LLM или шаблон), см. explainer.py
