"""Интеграционные проверки реальных источников. Нужен интернет. Запуск: pytest -m live

Проверяют, что сайты отвечают и вёрстка всё ещё разбирается: если тест упал, источник изменился
или недоступен — это сигнал обновить парсер, а не ошибка логики системы.
"""
import pytest

from divagents.sources import dohod, http, moex_iss, news, smartlab

pytestmark = pytest.mark.live
TICKER = "LKOH"


def test_smartlab_financials():
    name, fin, ltm = smartlab.fetch_financials(TICKER)
    assert name and len(fin) >= 15
    for m in ("revenue", "net_profit", "dps", "assets", "net_assets", "net_debt", "ebitda", "pe"):
        assert fin.get(m), m
    assert ltm


def test_smartlab_dividend_payments():
    pays = smartlab.fetch_dividends(TICKER)
    assert len(pays) >= 4 and all(p["fiscal_year"] and p["value"] > 0 for p in pays)


def test_moex_market():
    m = moex_iss.fetch_market(TICKER)
    assert m["price"] and m["avg_turnover_mln"]


def test_moex_dividends_endpoint_state():
    """На декабрь 2026 эндпоинт дивидендов ISS возвращает описание бумаги — фиксируем это поведение."""
    try:
        divs = moex_iss.fetch_dividends(TICKER)
    except http.SourceError as e:
        pytest.skip(f"эндпоинт дивидендов ISS недоступен, как и ожидалось: {e}")
    assert divs


def test_dohod_table_and_page():
    table = dohod.fetch_table()
    assert TICKER in table and table[TICKER]["dsi"] is not None
    page = dohod.fetch_stock(TICKER)
    assert page["dividends"] and page["policy"]


def test_moex_news():
    assert news.fetch_titles(1)
