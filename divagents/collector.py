"""Агент-сборщик: собирает данные из источников в CompanyData и проверяет их на разумность."""
from __future__ import annotations

from .config import load_sectors
from .metrics import crosscheck_dividends, dps_history, own_dsi
from .models import CompanyData
from .sources import cache, dohod, moex_iss, news, sample, smartlab

ZERO_IS_MISSING = ("ebitda", "ev_ebitda", "nd_ebitda", "free_float", "pe", "ps", "pbv", "market_cap", "assets")


def sanitize(c: CompanyData, cfg: dict) -> CompanyData:
    """Проверка данных: нули считаем пропусками, аномалии убираем и записываем в warnings."""
    s = cfg["sanity"]
    for m in ZERO_IS_MISSING:
        c.fin[m] = {y: v for y, v in c.fin.get(m, {}).items() if v != 0}
        if c.ltm.get(m) == 0:
            c.ltm.pop(m)
    for y, v in list(c.fin.get("div_yield", {}).items()):
        if v > s["div_yield_max"]:
            c.warnings.append(f"Дивидендная доходность {v:g}% за {y} похожа на аномалию, не учитывается")
            c.fin["div_yield"].pop(y)
    if c.ltm.get("div_yield", 0) > s["div_yield_max"]:
        c.warnings.append(f"Дивидендная доходность {c.ltm['div_yield']:g}% за LTM похожа на аномалию, не учитывается")
        c.ltm.pop("div_yield")
    for y, v in list(c.fin.get("payout", {}).items()):
        if abs(v) > s["payout_abs_max"]:
            c.warnings.append(f"Доля прибыли на дивиденды {v:g}% за {y} похожа на аномалию, не учитывается")
            c.fin["payout"].pop(y)
    if abs(c.ltm.get("payout", 0)) > s["payout_abs_max"]:
        c.ltm.pop("payout")
    if c.dsi is None:
        years = cfg["dividend"]["years"]
        dsi, n = own_dsi(dps_history(c), max_years=7)
        if dsi is not None:
            c.dsi, c.dsi_source = dsi, f"собственный расчёт по {n} годам"
            if n < years:
                c.warnings.append(f"DSI посчитан по короткой истории ({n} лет)")
    if not c.fin.get("net_profit"):
        c.warnings.append("Нет данных о чистой прибыли")
    return c


def collect_sample(sector: str, cfg: dict) -> list[CompanyData]:
    """Демо-режим: вымышленные компании из data/sample."""
    return [sanitize(c, cfg) for c in sample.load_sector(sector)]


def collect_live(sector: str, cfg: dict, log=print) -> list[CompanyData]:
    """Боевой режим: Смарт-Лаб (отчётность), MOEX ISS (цена, оборот), «Доходъ» (DSI).

    Результат кэшируется в data/cache на cfg['sources']['cache_days'] дней.
    Сбой одного источника не останавливает сбор: проблема попадает в warnings компании.
    """
    src = cfg["sources"]
    key = "sector_" + "".join(ch if ch.isalnum() else "_" for ch in sector)
    info, fin = cache.load(key + "_companies", src["cache_days"]), cache.load(key + "_financials", src["cache_days"])
    if info is not None and fin is not None:
        log(f"Данные по отрасли «{sector}» взяты из кэша")
        fin["year"] = fin["year"].astype(str)
        return [sanitize(c, cfg) for c in sample.companies_from_frames(info, fin)]

    spec = load_sectors().get(sector)
    if not spec:
        raise ValueError(f"Отрасль «{sector}» не описана в sectors.yaml")
    try:
        table = dohod.fetch_table(src["pause_sec"])
    except Exception as e:  # сайт недоступен или сменил вёрстку
        table = {}
        log(f"Таблица «Доходъ» недоступна ({e}); DSI будет взят со страниц акций или посчитан")
    try:
        titles = news.fetch_titles(cfg["news"]["pages"])
    except Exception as e:
        titles = []
        log(f"Новости биржи недоступны ({e})")

    companies = []
    for ticker in spec["tickers"]:
        c = CompanyData(ticker=ticker, name=ticker, sector=sector, sector_type=spec.get("type", "default"))
        try:
            name, c.fin, c.ltm = smartlab.fetch_financials(ticker, src["pause_sec"])
            c.name = name or ticker
        except Exception as e:
            log(f"{ticker}: Смарт-Лаб не прочитан ({e}), компания пропущена")
            continue
        _add_market(c)
        _add_dohod(c, table.get(ticker, {}), cfg)
        c.news = news.match(titles, [c.name, ticker], cfg["news"]["keywords"])
        companies.append(c)
        log(f"{ticker}: собрано показателей {len(c.fin)}; {'; '.join(c.div_check) or 'сверка не выполнялась'}")
    if companies:
        raw_info, raw_fin = sample.frames_from_companies(companies)
        cache.save(key + "_companies", raw_info)
        cache.save(key + "_financials", raw_fin)
    return [sanitize(c, cfg) for c in companies]


def _add_market(c: CompanyData) -> None:
    """Цена и оборот из MOEX ISS."""
    try:
        market = moex_iss.fetch_market(c.ticker)
        c.price, c.avg_turnover_mln = market["price"], market["avg_turnover_mln"]
    except Exception as e:
        c.warnings.append(f"MOEX ISS недоступен, ликвидность не проверена ({e})")


def _add_dohod(c: CompanyData, row: dict, cfg: dict) -> None:
    """DSI, ожидаемая доходность, политика и сверка дивидендов с «Доходъ» и MOEX ISS."""
    tol = cfg["crosscheck"]["tolerance"]
    try:
        page = dohod.fetch_stock(c.ticker, cfg["sources"]["pause_sec"])
    except Exception:
        page = {"dsi": None, "policy": "", "dividends": {}}
    dsi = row.get("dsi") if row.get("dsi") is not None else page["dsi"]
    if dsi is not None:
        c.dsi, c.dsi_source = dsi, "УК «Доходъ»"
    c.expected_yield, c.policy_text = row.get("expected_yield"), page["policy"]
    try:
        iss = moex_iss.fetch_dividends(c.ticker)
    except Exception:
        iss = {}
    for other, name in ((page["dividends"], "«Доходъ»"), (iss, "MOEX ISS")):
        summary, diff = crosscheck_dividends(c, other, name, tol)
        c.div_check += summary
        c.warnings += diff


def collect(sector: str, source: str, cfg: dict, log=print) -> list[CompanyData]:
    """Точка входа сборщика. source: 'sample' или 'live'."""
    return collect_sample(sector, cfg) if source == "sample" else collect_live(sector, cfg, log)
