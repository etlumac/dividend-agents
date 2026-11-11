"""УК «Доходъ»: DSI, ожидаемая дивдоходность, дивидендная политика и история выплат.

Официального API нет. Используются две страницы:
- сводная таблица dohod.ru/ik/analytics/dividend (DSI и ожидаемая доходность на 12 месяцев);
- страница акции dohod.ru/ik/analytics/dividend/<тикер> (политика, выплаты по годам, DSI).
Если прочитать не удалось, DSI считается самостоятельно (metrics.own_dsi).
"""
from __future__ import annotations

import re
from datetime import date

from bs4 import BeautifulSoup

from . import http

URL = "https://www.dohod.ru/ik/analytics/dividend"
_LINK = re.compile(r"/ik/analytics/dividend/([a-z0-9_-]+)/?$")


def _float(text: str) -> float | None:
    t = text.replace("\xa0", "").replace(" ", "").replace("%", "").replace(",", ".")
    m = re.fullmatch(r"-?\d+(\.\d+)?", t)
    return float(t) if m else None


def parse_table(html: str) -> dict[str, dict]:
    """Сводная таблица -> {тикер: {'dsi': ..., 'expected_yield': ...}}.

    У акции несколько строк (по периодам). DSI одинаков во всех, ожидаемая доходность
    берётся из строки периода «всего 12м». Колонки находятся по названиям в заголовке.
    """
    soup = BeautifulSoup(html, "lxml")
    out: dict[str, dict] = {}
    for table in soup.find_all("table"):
        head = [th.get_text(" ", strip=True).upper() for th in table.find_all("th")]
        i_dsi = next((i for i, h in enumerate(head) if h == "DSI"), None)
        if i_dsi is None:
            continue
        i_yield = next((i for i, h in enumerate(head) if h.startswith("ДОХОДНОСТЬ")), None)
        i_period = next((i for i, h in enumerate(head) if h.startswith("ПЕРИОД")), None)
        for tr in table.find_all("tr"):
            tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            link = tr.find("a", href=_LINK)
            if not link or len(tds) <= i_dsi:
                continue
            ticker = _LINK.search(link["href"]).group(1).upper()
            rec = out.setdefault(ticker, {"dsi": None, "expected_yield": None})
            dsi = _float(tds[i_dsi])
            if dsi is not None and 0 <= dsi <= 1:
                rec["dsi"] = dsi
            if i_yield is not None and i_period is not None and "12" in tds[i_period]:
                rec["expected_yield"] = _float(tds[i_yield])
    return out


def parse_stock_page(html: str) -> dict:
    """Страница акции -> {'dsi', 'policy', 'dividends'}.

    dividends — выплаты по годам из таблицы «Совокупные выплаты по годам» (только завершённые годы).
    policy — предложения, где упоминается дивидендная политика.
    """
    soup = BeautifulSoup(html, "lxml")
    dividends: dict[int, float] = {}
    for table in soup.find_all("table"):
        head = [th.get_text(" ", strip=True).lower() for th in table.find_all("th")]
        if len(head) < 2 or not head[0].startswith("год") or "дивиденд" not in head[1]:
            continue
        for tr in table.find_all("tr"):
            tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if len(tds) >= 2 and re.fullmatch(r"(19|20)\d\d", tds[0]):
                v = _float(tds[1])
                if v is not None and int(tds[0]) < date.today().year:
                    dividends[int(tds[0])] = v
    for tag in soup(["script", "style", "table"]):
        tag.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    found = {m for m in re.findall(r"индекс\s+DSI\D{0,30}?([01][.,]\d{1,2})", text, flags=re.I)}
    found |= {m for m in re.findall(r"([01][.,]\d{1,2})\D{0,30}?индекс\s+DSI", text, flags=re.I)}
    dsi = _float(found.pop()) if len(found) == 1 else None      # при неоднозначности не гадаем
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|Комментарий:\s*", text)
                 if re.search(r"дивидендн\w*\s+политик", s, flags=re.I) and 30 < len(s) < 500]
    return {"dsi": dsi, "policy": " ".join(sentences[:2])[:600], "dividends": dividends}


def fetch_table(pause: float = 1.5) -> dict[str, dict]:
    """Скачивает сводную таблицу."""
    return parse_table(http.get(URL, pause=pause).text)


def fetch_stock(ticker: str, pause: float = 1.5) -> dict:
    """Скачивает страницу акции."""
    return parse_stock_page(http.get(f"{URL}/{ticker.lower()}", pause=pause).text)