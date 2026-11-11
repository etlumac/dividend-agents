"""Общие структуры данных: компания, вердикт агента, итоговый отчёт."""
from __future__ import annotations

from dataclasses import dataclass, field

OK, WARN, BAD, NA = "ok", "warn", "bad", "na"
INCOME, WATCH, REJECT = "income", "watch", "reject"
CLASS_TITLES = {INCOME: "Акция дохода", WATCH: "Наблюдать", REJECT: "Отклонить"}

# Канонические имена показателей (fin[metric][year]).
# Деньги в млрд руб., доли и доходности в процентах, dps в рублях на акцию.
METRICS = [
    "revenue", "net_profit", "ebitda", "assets", "net_assets", "debt", "cash", "net_debt",
    "fcf", "capex", "dps", "div_yield", "payout", "roe", "roa", "pe", "ps", "pbv",
    "ev_ebitda", "nd_ebitda", "market_cap", "free_float",
]


@dataclass
class CompanyData:
    """Все данные по одной компании, собранные агентом-сборщиком."""

    ticker: str
    name: str
    sector: str
    sector_type: str = "default"
    fin: dict[str, dict[int, float]] = field(default_factory=dict)  # годовые значения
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

    def series(self, metric: str, n: int | None = None) -> list[tuple[int, float]]:
        """Годовой ряд показателя по возрастанию года, последние n лет."""
        items = sorted((y, v) for y, v in self.fin.get(metric, {}).items() if v is not None)
        return items[-n:] if n else items

    def last(self, metric: str) -> float | None:
        """Значение за последний годовой отчёт."""
        s = self.series(metric)
        return s[-1][1] if s else None

    def current(self, metric: str) -> float | None:
        """Самое свежее значение: LTM, если есть, иначе последний год."""
        v = self.ltm.get(metric)
        return v if v is not None else self.last(metric)


@dataclass
class Verdict:
    """Ответ одного агента по одной компании."""

    agent: str
    status: str            # ok / warn / bad / na
    title: str             # короткий вывод
    details: str           # объяснение с цифрами
    values: dict = field(default_factory=dict)


@dataclass
class Report:
    """Итог главного агента по компании."""

    company: CompanyData
    verdicts: dict[str, Verdict]
    cls: str               # income / watch / reject
    reason: str
    score: float
    pluses: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    summary: str = ""
    top_pick: bool = False
