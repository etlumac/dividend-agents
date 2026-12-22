"""Смарт-Лаб: годовая отчётность МСФО и готовые мультипликаторы со страницы компании.

Официального API нет, читаем HTML страниц:
- https://smart-lab.ru/q/<TICKER>/f/y/ — годовая отчётность (колонки — отчётные годы и LTM);
- https://smart-lab.ru/q/<TICKER>/dividend/ — список выплат с датой отсечки и периодом, за который начислены.
Строки таблицы ищем по названию показателя, поэтому порядок строк не важен.
Денежные показатели приводятся к млрд руб. по единице в названии строки.
"""
from __future__ import annotations

import re
from datetime import date

from bs4 import BeautifulSoup

from . import http
from .http import SourceError

URL = "https://smart-lab.ru/q/{ticker}/f/y/"
DIV_URL = "https://smart-lab.ru/q/{ticker}/dividend/"

# (начало названия строки в нижнем регистре, имя показателя). Порядок важен: первое совпадение.
LABELS = [
    ("выручка", "revenue"),
    ("чистый операц доход", "revenue"),      # банки
    ("чистая прибыль", "net_profit"),
    ("ebitda", "ebitda"),
    ("опер.денежный поток", "ocf"),
    ("операционный денежный поток", "ocf"),
    ("fcf,", "fcf"),
    ("capex,", "capex"),
    ("дивиденд, руб", "dps"),
    ("див доход, ао", "div_yield"),
    ("дивиденды/прибыль", "payout"),
    ("чистые активы", "net_assets"),
    ("капитал,", "net_assets"),               # банки
    ("активы,", "assets"),
    ("чистый долг", "net_debt"),
    ("долг/ebitda", "nd_ebitda"),
    ("долг,", "debt"),
    ("наличность", "cash"),
    ("цена акции ао", "price"),
    ("free float", "free_float"),
    ("капитализация", "market_cap"),
    ("ev/ebitda", "ev_ebitda"),
    ("roe", "roe"),
    ("roa", "roa"),
    ("p/e", "pe"),
    ("p/s", "ps"),
    ("p/bv", "pbv"),
    ("p/b", "pbv"),
]


def to_number(text: str) -> float | None:
    """'1 377' -> 1377.0, '11.2%' -> 11.2, '-1 499%' -> -1499.0, пустое -> None."""
    t = text.replace("\xa0", "").replace(" ", "").replace("%", "").replace(",", ".").replace("−", "-")
    if not re.fullmatch(r"-?\d+(\.\d+)?", t):
        return None
    return float(t)


def _metric(label: str) -> str | None:
    low = re.sub(r"\s+,", ",", label.lower().replace("\xa0", " ")).strip()   # «Активы , млрд руб» -> «активы, млрд руб»
    for prefix, name in LABELS:
        if low.startswith(prefix):
            return name
    return None


def _scale(label: str) -> float:
    """Множитель к млрд руб. по единице в названии строки: «млн руб» -> 0.001, «трлн руб» -> 1000."""
    low = label.lower()
    if "млн руб" in low:
        return 0.001
    if "трлн руб" in low:
        return 1000.0
    return 1.0


def parse_financials(html: str) -> tuple[dict, dict]:
    """Разбирает страницу отчётности. Возвращает (fin, ltm).

    fin[metric][year] — годовые значения, ltm[metric] — колонка LTM.
    Колонки сопоставляются с заголовком по позиции от правого края строки:
    в строках данных бывает лишняя ячейка с подсказкой.
    """
    soup = BeautifulSoup(html, "lxml")
    fin: dict[str, dict[int, float]] = {}
    ltm: dict[str, float] = {}
    header: list[str] | None = None
    for tr in soup.find_all("tr"):
        cells = [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
        if not cells:
            continue
        if sum(1 for c in cells if re.fullmatch(r"(19|20)\d\d", c)) >= 2:
            header = cells
            continue
        if header is None:
            continue
        name = _metric(cells[0])
        if not name or name in fin or name in ltm:
            continue
        k = _scale(cells[0])
        for i, h in enumerate(header):
            pos = len(cells) - (len(header) - i)
            if pos <= 0 or pos >= len(cells):
                continue
            val = to_number(cells[pos])
            if val is None:
                continue
            val = round(val * k, 6) if k != 1 else val
            if re.fullmatch(r"(19|20)\d\d", h):
                fin.setdefault(name, {})[int(h)] = val
            elif h.upper().startswith("LTM"):
                ltm[name] = val
    return fin, ltm


def parse_name(html: str) -> str | None:
    """Название компании из заголовка страницы: 'Лукойл (LKOH): годовая ...' -> 'Лукойл'."""
    soup = BeautifulSoup(html, "lxml")
    h1 = soup.find("h1")
    if not h1:
        return None
    return re.split(r"\s*\(", h1.get_text(" ", strip=True))[0].strip() or None


def fetch_financials(ticker: str, pause: float = 1.5) -> tuple[str | None, dict, dict]:
    """Скачивает и разбирает страницу компании. Возвращает (название, fin, ltm)."""
    html = http.get(URL.format(ticker=ticker), pause=pause).text
    fin, ltm = parse_financials(html)
    if not fin:
        raise SourceError(f"Смарт-Лаб: таблица отчётности для {ticker} не найдена (страница пустая или изменилась)")
    return parse_name(html), fin, ltm


def _fiscal_year(period: str) -> int | None:
    """'3кв 2025' -> 2025, '2023 год' -> 2023, '2021 н/расп' -> 2021 (нераспределённая прибыль за 2021)."""
    m = re.search(r"(19|20)\d\d", period)
    return int(m.group(0)) if m else None


def parse_dividends(html: str) -> list[dict]:
    """Страница дивидендов -> список выплат {record_date, period, fiscal_year, value}.

    Берутся только состоявшиеся выплаты (дата отсечки не позже сегодняшнего дня).
    Повторяющиеся строки (та же дата отсечки, период и сумма) учитываются один раз.
    """
    soup = BeautifulSoup(html, "lxml")
    out, seen = [], set()
    for table in soup.find_all("table"):
        rows = [[td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])] for tr in table.find_all("tr")]
        head = next((r for r in rows if any(c.lower() == "дата отсечки" for c in r)), None)
        if not head:
            continue
        low = [c.lower() for c in head]
        i_date, i_period = low.index("дата отсечки"), next((i for i, c in enumerate(low) if c == "период"), None)
        i_val = next((i for i, c in enumerate(low) if c == "дивиденд"), None)
        if i_period is None or i_val is None:
            continue
        for r in rows:
            if len(r) <= max(i_date, i_period, i_val):
                continue
            m = re.fullmatch(r"(\d\d)\.(\d\d)\.(\d{4})", r[i_date])
            val = to_number(r[i_val].replace("₽", ""))
            if not m or val is None:
                continue
            d = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            key = (d, r[i_period], val)
            if d > date.today() or key in seen:
                continue
            seen.add(key)
            out.append({"record_date": d.isoformat(), "period": r[i_period],
                        "fiscal_year": _fiscal_year(r[i_period]), "value": val})
    return sorted(out, key=lambda p: p["record_date"])


def sum_by(payments: list[dict], by: str = "fiscal_year") -> dict[int, float]:
    """Сумма выплат по отчётному году (by='fiscal_year') или по календарному году отсечки (by='record_year')."""
    out: dict[int, float] = {}
    for p in payments:
        y = p["fiscal_year"] if by == "fiscal_year" else int(p["record_date"][:4])
        if y is not None:
            out[y] = round(out.get(y, 0) + p["value"], 4)
    return out


def fetch_dividends(ticker: str, pause: float = 1.5) -> list[dict]:
    """Скачивает и разбирает страницу дивидендов."""
    return parse_dividends(http.get(DIV_URL.format(ticker=ticker), pause=pause).text)