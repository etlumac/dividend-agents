"""Смарт-Лаб: годовая отчётность МСФО и готовые мультипликаторы со страницы компании.

Официального API нет, читаем HTML страницы https://smart-lab.ru/q/<TICKER>/f/y/.
Строки таблицы ищем по названию показателя, поэтому порядок строк не важен.
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

from . import http

URL = "https://smart-lab.ru/q/{ticker}/f/y/"

# (начало названия строки в нижнем регистре, имя показателя). Порядок важен: первое совпадение.
LABELS = [
    ("выручка", "revenue"),
    ("чистый операц доход", "revenue"),      # банки
    ("чистая прибыль", "net_profit"),
    ("ebitda", "ebitda"),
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
        for i, h in enumerate(header):
            pos = len(cells) - (len(header) - i)
            if pos <= 0 or pos >= len(cells):
                continue
            val = to_number(cells[pos])
            if val is None:
                continue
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
        raise ValueError(f"Смарт-Лаб: таблица отчётности для {ticker} не найдена")
    return parse_name(html), fin, ltm