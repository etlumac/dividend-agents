"""MOEX ISS: официальный бесплатный API биржи. Берём цену и средний дневной оборот.

Данные с задержкой 15 минут, разрешены только для внутреннего некоммерческого использования.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import http
from .http import SourceError

BASE = "https://iss.moex.com/iss"
BOARD = "engines/stock/markets/shares/boards/TQBR"


def _rows(block: dict) -> list[dict]:
    """Блок ISS {columns, data} превращает в список словарей."""
    return [dict(zip(block["columns"], row)) for row in block.get("data", [])]


def parse_history(payload: dict) -> dict:
    """Из ответа history достаёт последнюю цену закрытия и средний оборот в млн руб."""
    if "history" not in payload:
        raise SourceError("MOEX ISS: в ответе нет блока history")
    rows = [r for r in _rows(payload["history"]) if r.get("VALUE")]
    if not rows:
        return {"price": None, "avg_turnover_mln": None}
    closes = [r["CLOSE"] for r in rows if r.get("CLOSE")]
    return {
        "price": closes[-1] if closes else None,
        "avg_turnover_mln": round(sum(r["VALUE"] for r in rows) / len(rows) / 1e6, 1),
    }


def fetch_market(ticker: str, days: int = 30, pause: float = 1.0) -> dict:
    """Цена и средний дневной оборот тикера за последние days дней (режим TQBR)."""
    start = (date.today() - timedelta(days=days)).isoformat()
    url = f"{BASE}/history/{BOARD}/securities/{ticker}.json"
    r = http.get(url, pause=pause, params={"from": start, "iss.meta": "off", "limit": 100})
    return parse_history(r.json())


def parse_dividends(payload: dict) -> dict[int, float]:
    """Сумма дивидендов по годам закрытия реестра. Используется для сверки со Смарт-Лабом.

    Одинаковые выплаты (та же дата и сумма) учитываются один раз.
    Если в ответе нет блока dividends, это ошибка источника, а не «дивидендов не было».
    """
    if "dividends" not in payload:
        raise SourceError("MOEX ISS: эндпоинт дивидендов не вернул блок dividends "
                          f"(получены блоки: {', '.join(payload) or 'нет'})")
    out: dict[int, float] = {}
    seen = set()
    for r in _rows(payload["dividends"]):
        d, v = r.get("registryclosedate"), r.get("value")
        if (d, v) in seen:
            continue
        seen.add((d, v))
        if d and v is not None:
            out[int(d[:4])] = round(out.get(int(d[:4]), 0) + float(v), 4)
    return out


def fetch_dividends(ticker: str, pause: float = 1.0) -> dict[int, float]:
    """Дивиденды из ISS. Эндпоинт не документирован; в декабре 2026 года вместо дивидендов он возвращает
    описание бумаги, поэтому сейчас источник сообщает об ошибке и сверка идёт по другим источникам."""
    r = http.get(f"{BASE}/securities/{ticker}/dividends.json", pause=pause, params={"iss.meta": "off"})
    return parse_dividends(r.json())
