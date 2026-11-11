"""Проверка источников на одном тикере: python -m divagents.check LKOH

Показывает, что вернул каждый источник. Удобно при первом запуске на реальных данных
и когда сайт поменял вёрстку.
"""
from __future__ import annotations

import sys

from .config import load_config
from .sources import dohod, moex_iss, news, smartlab


def _step(title: str, fn) -> None:
    try:
        print(f"[ OK ] {title}: {fn()}")
    except Exception as e:
        print(f"[FAIL] {title}: {type(e).__name__}: {e}")


def main() -> None:
    ticker = (sys.argv[1] if len(sys.argv) > 1 else "LKOH").upper()
    cfg = load_config()

    def smart():
        name, fin, ltm = smartlab.fetch_financials(ticker)
        last = {m: sorted(v.items())[-1] for m, v in fin.items() if v}
        return f"{name}; показателей {len(fin)}; LTM {len(ltm)}; последние значения: {last}"

    _step("Смарт-Лаб, отчётность", smart)
    _step("MOEX ISS, цена и оборот", lambda: moex_iss.fetch_market(ticker))
    _step("MOEX ISS, дивиденды по годам", lambda: moex_iss.fetch_dividends(ticker))
    _step("Доходъ, строка сводной таблицы", lambda: dohod.fetch_table().get(ticker, "тикер не найден"))
    _step("Доходъ, страница акции", lambda: dohod.fetch_stock(ticker))
    _step("MOEX ISS, новости (первые 3)", lambda: news.fetch_titles(1)[:3])
    print("\nОжидаемо: у Смарт-Лаба 15+ показателей (revenue, net_profit, dps, assets, pe, roe ...),"
          "\nу ISS цена и оборот не пустые, у «Доходъ» dsi от 0 до 1."
          f"\nКлючевые слова новостей: {cfg['news']['keywords']}")


if __name__ == "__main__":
    main()
