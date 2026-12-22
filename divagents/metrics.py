"""Расчёт финансовых показателей. Все формулы и их ограничения описаны в FINANCIAL_RULES.md.

Общие правила:
- отсутствующее значение (None, NaN, бесконечность) никогда не превращается в 0;
- показатели одной формулы берутся за один и тот же период (LTM с LTM, год с тем же годом);
- деление на ноль и отрицательный знаменатель дают None с пояснением, а не «хорошее» число.
"""
from __future__ import annotations

from statistics import median

from .models import CompanyData, finite


def pick_period(c: CompanyData, *metrics: str) -> tuple[str | None, list[float | None]]:
    """Общий период для нескольких показателей.

    LTM, если он есть у всех показателей, иначе последний отчётный год, за который известны все.
    Возвращает (период — 'LTM' или год строкой, значения). Если общего периода нет — (None, [None...]).
    """
    ltm = [finite(c.ltm.get(m)) for m in metrics]
    if all(v is not None for v in ltm):
        return "LTM", ltm
    years = None
    for m in metrics:
        ys = {y for y, v in c.fin.get(m, {}).items() if finite(v) is not None}
        years = ys if years is None else years & ys
    if not years:
        return None, [None] * len(metrics)
    y = max(years)
    return str(y), [finite(c.fin[m][y]) for m in metrics]


def la_info(c: CompanyData) -> dict:
    """L/A = обязательства / активы, где обязательства = активы − собственный капитал (чистые активы)."""
    period, (a, eq) = pick_period(c, "assets", "net_assets")
    if a is None or eq is None:
        return {"value": None, "period": None, "note": "нет активов или капитала за общий период"}
    if a <= 0:
        return {"value": None, "period": period, "note": "активы не положительные, L/A не считается"}
    note = "собственный капитал отрицательный: обязательства больше активов" if eq < 0 else ""
    return {"value": (a - eq) / a, "period": period, "note": note}


def la_ratio(c: CompanyData) -> float | None:
    """L/A как число (доля, 0.55 = 55%)."""
    return la_info(c)["value"]


def nd_ebitda_info(c: CompanyData) -> dict:
    """Чистый долг / EBITDA с разбором краевых случаев.

    kind:
      ratio           — обычное отношение (EBITDA > 0, чистый долг > 0);
      net_cash        — чистый долг ≤ 0: денег больше, чем долга, нагрузка отсутствует;
      negative_ebitda — долг есть, а EBITDA ≤ 0: долг нечем обслуживать (критично);
      missing         — данных не хватает.
    Готовое значение источника используется, только если нет чистого долга и EBITDA, и только
    если оно не отрицательное: отрицательный ND/EBITDA неоднозначен (денежная позиция или убыток).
    """
    period, (nd, e) = pick_period(c, "net_debt", "ebitda")
    if nd is None:                               # нет общего периода — смотрим чистый долг отдельно
        nd_last = finite(c.ltm.get("net_debt"))
        nd_last = nd_last if nd_last is not None else c.last("net_debt")
        if nd_last is not None and nd_last <= 0:
            return {"kind": "net_cash", "value": None, "period": None, "net_debt": nd_last, "ebitda": None,
                    "note": "чистый долг отрицательный"}
        src = c.current("nd_ebitda")
        if src is not None and src >= 0:
            return {"kind": "ratio", "value": src, "period": "источник", "net_debt": None, "ebitda": None,
                    "note": "готовое значение источника"}
        note = "отрицательный ND/EBITDA источника неоднозначен" if src is not None else "нет чистого долга и EBITDA"
        return {"kind": "missing", "value": None, "period": None, "net_debt": None, "ebitda": None, "note": note}
    if nd <= 0:
        return {"kind": "net_cash", "value": nd / e if e and e > 0 else None, "period": period,
                "net_debt": nd, "ebitda": e, "note": "чистый долг отрицательный"}
    if e <= 0:
        return {"kind": "negative_ebitda", "value": None, "period": period, "net_debt": nd, "ebitda": e,
                "note": "EBITDA не положительная, долг нечем обслуживать"}
    return {"kind": "ratio", "value": nd / e, "period": period, "net_debt": nd, "ebitda": e, "note": ""}


def nd_ebitda(c: CompanyData) -> float | None:
    """ND/EBITDA как число (None, если отношение не имеет смысла или не посчитано)."""
    return nd_ebitda_info(c)["value"]


def dps_history(c: CompanyData, n: int | None = None) -> list[tuple[int, float | None]]:
    """Дивиденд на акцию по отчётным годам подряд, последние n лет.

    Годы берутся из самого ряда дивидендов. Пропущенный год внутри периода возвращается как None
    («нет данных»), а не 0. 0 означает подтверждённое источником отсутствие выплаты.
    """
    years = [y for y, v in c.fin.get("dps", {}).items() if finite(v) is not None]
    if not years:
        return []
    first, last = min(years), max(years)
    items = c.window("dps", last - first + 1, last)          # от первого до последнего известного года
    return items[-n:] if n else items


def own_dsi(dps: list[tuple[int, float | None]], max_years: int = 7) -> tuple[float | None, int]:
    """Собственный индекс стабильности дивидендов, построенный по аналогии с DSI УК «Доходъ».

    Индекс = (доля лет с выплатой + доля лет, когда дивиденд вырос к прошлому году) / 2,
    на последних max_years годах. Это НЕ официальный DSI: «Доходъ» считает по своей базе выплат
    (по календарю закрытия реестра), мы — по отчётным годам источника отчётности.
    Если внутри периода есть пропуск данных, индекс не считается.
    Возвращает (индекс, сколько лет использовано).
    """
    dps = dps[-(max_years + 1):]
    if len(dps) < 2 or any(v is None for _, v in dps):
        return None, len(dps)
    vals = [float(v) for _, v in dps]
    tail = vals[1:] if len(vals) > max_years else vals
    paid = sum(1 for v in tail if v > 0) / len(tail)
    grew = sum(1 for prev, cur in zip(vals, vals[1:]) if cur > prev) / (len(vals) - 1)
    return round((paid + grew) / 2, 2), len(tail)


def _avg_return(c: CompanyData, base: str) -> tuple[float | None, str]:
    """Прибыль / среднее значение базы (активы или капитал) за год, в процентах.

    Среднее = (на конец года + на конец прошлого года) / 2. Если прошлого года нет — база на конец года.
    """
    for y, profit in reversed(c.series("net_profit")):
        end = finite(c.fin.get(base, {}).get(y))
        if end is None:
            continue
        prev = finite(c.fin.get(base, {}).get(y - 1))
        avg = (end + prev) / 2 if prev is not None else end
        if avg <= 0:
            return None, f"{y}: база отрицательная, показатель не имеет смысла"
        how = "средняя за год" if prev is not None else "на конец года"
        return profit / avg * 100, f"{y}, {how}"
    return None, ""


def roe(c: CompanyData) -> tuple[float | None, str]:
    """ROE = чистая прибыль / средний собственный капитал × 100%. Если посчитать нельзя — значение источника."""
    v, note = _avg_return(c, "net_assets")
    if v is not None or note:
        return v, note
    src = c.current("roe")
    return src, "значение источника" if src is not None else ""


def roa(c: CompanyData) -> tuple[float | None, str]:
    """ROA = чистая прибыль / средние активы × 100%. Если посчитать нельзя — значение источника."""
    v, note = _avg_return(c, "assets")
    if v is not None or note:
        return v, note
    src = c.current("roa")
    return src, "значение источника" if src is not None else ""


def return_metric(c: CompanyData, la_switch: float = 0.5) -> tuple[str, float | None]:
    """Какую рентабельность смотреть: ROA при высокой долговой нагрузке, иначе ROE. Банки: ROE."""
    la = la_ratio(c)
    if c.sector_type != "bank" and la is not None and la > la_switch:
        return "ROA", roa(c)[0]
    return "ROE", roe(c)[0]


MULTIPLES = ("pe", "ev_ebitda", "pbv", "ps")


def _median_value(c: CompanyData, m: str) -> float | None:
    if m == "roe":
        return roe(c)[0]
    if m == "roa":
        return roa(c)[0]
    v = c.current(m)
    return v if v is not None and v > 0 else None    # отрицательный мультипликатор не сопоставим


def sector_medians(companies: list[CompanyData], metrics=("pe", "ev_ebitda", "pbv", "ps", "roe", "roa"),
                   min_companies: int = 3) -> dict:
    """Медианы по отрасли.

    Мультипликаторы — только положительные значения (при убытке P/E не сопоставим).
    ROE и ROA считаются той же формулой, что и у агента эффективности.
    Если сопоставимых компаний меньше min_companies, медиана не считается (None).
    В ключе '_counts' — по скольким компаниям посчитана каждая медиана.
    """
    out, counts = {}, {}
    for m in metrics:
        vals = [v for v in (_median_value(c, m) for c in companies) if v is not None]
        counts[m] = len(vals)
        out[m] = round(median(vals), 2) if len(vals) >= min_companies else None
    out["_counts"] = counts
    return out


def crosscheck_dividends(c: CompanyData, other: dict[int, float], source: str,
                         tolerance: float = 0.10, years: int = 3) -> tuple[list[str], list[str]]:
    """Сверяет дивиденды источника отчётности с другим источником за последние годы.

    Источник отчётности относит выплату к отчётному году, «Доходъ» и MOEX ISS — к году закрытия реестра,
    а дивиденд за год часто выплачивается в следующем. Поэтому совпадением считается близкое значение
    в том же или следующем календарном году. Годы без данных не сверяются.
    Возвращает (итог сверки, расхождения).
    """
    if not other:
        return [f"Сверка с {source} не выполнена: источник не дал данных"], []
    checked = [(y, v) for y, v in dps_history(c, years) if v is not None and v > 0]
    mism = dividend_mismatches(c, other, tolerance, years)
    diff = [f"Дивиденд за {year}: Смарт-Лаб {value:g} руб., {source} "
            + (f"{seen:g} руб." if seen else "не показывает выплату") for year, value, seen in mism]
    return [f"Сверка с {source}: совпало лет {len(checked) - len(mism)}, расхождений {len(diff)}"], diff


def dividend_mismatches(c: CompanyData, other: dict[int, float], tolerance: float = 0.10,
                        years: int = 3) -> list[tuple[int, float, float | None]]:
    """Годы, где дивиденд источника отчётности не нашёлся в другом источнике: [(год, значение, что видно там)]."""
    out = []
    for year, value in dps_history(c, years):
        if value is None or value <= 0:
            continue
        candidates = [other.get(year), other.get(year + 1)]
        if not any(v and abs(v - value) <= tolerance * value for v in candidates):
            out.append((year, value, next((v for v in candidates if v), None)))
    return out
