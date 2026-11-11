"""Расчёт показателей, которых нет в готовом виде в источниках."""
from __future__ import annotations

from statistics import median

from .models import CompanyData


def la_ratio(c: CompanyData) -> float | None:
    """L/A = обязательства / активы. Обязательства = активы минус чистые активы."""
    a, na = c.current("assets"), c.current("net_assets")
    if a is None or na is None or a <= 0:
        return None
    return (a - na) / a


def nd_ebitda(c: CompanyData) -> float | None:
    """Чистый долг / EBITDA. Считаем сами, если есть оба числа, иначе берём из источника."""
    nd, e = c.last("net_debt"), c.last("ebitda")
    if nd is not None and e is not None and e > 0:
        return nd / e
    return c.current("nd_ebitda")


def dps_history(c: CompanyData, n: int | None = None) -> list[tuple[int, float]]:
    """Дивиденд на акцию по всем отчётным годам. Год без записи считается годом без выплаты."""
    years = sorted(c.fin.get("net_profit") or c.fin.get("dps") or {})
    dps = c.fin.get("dps", {})
    items = [(y, dps.get(y) or 0.0) for y in years]
    return items[-n:] if n else items


def own_dsi(dps: list[tuple[int, float]], max_years: int = 7) -> tuple[float | None, int]:
    """DSI по методике УК «Доходъ»: (Y + G) / 14 на истории в 7 лет.

    Y — число лет с выплатой, G — число лет, когда дивиденд вырос к прошлому году.
    Если истории меньше 7 лет, доли считаются по доступным годам.
    Возвращает (dsi, сколько лет использовано).
    """
    dps = dps[-(max_years + 1):]
    if len(dps) < 2:
        return None, len(dps)
    vals = [v or 0 for _, v in dps]
    tail = vals[1:] if len(vals) > max_years else vals
    paid = sum(1 for v in tail if v > 0) / len(tail)
    grew = sum(1 for prev, cur in zip(vals, vals[1:]) if cur > prev) / (len(vals) - 1)
    return round((paid + grew) / 2, 2), len(tail)


def return_metric(c: CompanyData, la_switch: float = 0.5) -> tuple[str, float | None]:
    """Какую рентабельность смотреть: ROA при высокой долговой нагрузке, иначе ROE. Банки: ROE."""
    la = la_ratio(c)
    if c.sector_type != "bank" and la is not None and la > la_switch:
        return "ROA", c.current("roa")
    return "ROE", c.current("roe")


def sector_medians(companies: list[CompanyData], metrics=("pe", "ev_ebitda", "pbv", "ps", "roe", "roa")) -> dict:
    """Медианы по отрасли. Для мультипликаторов берём только положительные значения."""
    out = {}
    for m in metrics:
        vals = [c.current(m) for c in companies]
        vals = [v for v in vals if v is not None and (v > 0 or m in ("roe", "roa"))]
        out[m] = round(median(vals), 2) if vals else None
    return out


def crosscheck_dividends(c: CompanyData, other: dict[int, float], source: str,
                         tolerance: float = 0.10, years: int = 3) -> tuple[list[str], list[str]]:
    """Сверяет дивиденды Смарт-Лаба с другим источником за последние годы.

    Источники относят выплату к разным годам (отчётный год или год закрытия реестра),
    поэтому совпадением считается близкое значение в том же или следующем году.
    Возвращает (итог сверки, расхождения).
    """
    if not other:
        return [f"Сверка с {source} не выполнена: источник не дал данных"], []
    ok, diff = 0, []
    for year, value in dps_history(c, years):
        if value <= 0:
            continue
        candidates = [other.get(year), other.get(year + 1)]
        if any(v and abs(v - value) <= tolerance * value for v in candidates):
            ok += 1
        else:
            seen = next((v for v in candidates if v), None)
            diff.append(f"Дивиденд за {year}: Смарт-Лаб {value:g} руб., {source} "
                        + (f"{seen:g} руб." if seen else "не показывает выплату"))
    return [f"Сверка с {source}: совпало лет {ok}, расхождений {len(diff)}"], diff
