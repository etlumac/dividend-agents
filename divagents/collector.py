"""Агент-сборщик: собирает данные из источников в CompanyData и проверяет их на разумность.

Три режима:
- sample   — демо-данные (вымышленные компании из data/sample), работает без интернета;
- live     — реальные данные: Смарт-Лаб (отчётность), MOEX ISS (цена, оборот, новости), «Доходъ» (DSI, политика,
             выплаты). Результат кэшируется в data/cache на sources.cache_days дней; refresh=True — обновить;
- snapshot — сохранённый снимок реальных данных (data/snapshot) для демонстрации без интернета.

Реальные данные никогда не подменяются демонстрационными. Если источник недоступен, сбор продолжается,
а проблема записывается в sources и warnings компании.
"""
from __future__ import annotations

import copy
from datetime import datetime

from .config import load_sectors
from .metrics import crosscheck_dividends, dividend_mismatches, dps_history, own_dsi
from .models import UNITS, CompanyData, finite
from .sources import cache, dohod, http, moex_iss, news, sample, smartlab

# Источники иногда пишут 0 вместо «нет данных». Для этих показателей 0 не бывает настоящим значением.
# dps здесь нет: 0 дивидендов — это подтверждённое отсутствие выплаты.
ZERO_IS_MISSING = ("ebitda", "ev_ebitda", "nd_ebitda", "free_float", "pe", "ps", "pbv", "market_cap", "assets",
                   "net_debt", "debt")   # Смарт-Лаб пишет «0.00», когда долга нет в отчёте (например, ROSN за 2025)
SMARTLAB, ISS, DOHOD = "Смарт-Лаб", "MOEX ISS", "УК «Доходъ»"


def sanitize(c: CompanyData, cfg: dict) -> CompanyData:
    """Проверка данных: пропуски, аномалии, расчёт недостающих показателей. Повторный вызов ничего не меняет."""
    s = cfg["sanity"]
    for m in list(c.fin):
        c.fin[m] = {y: float(v) for y, v in c.fin[m].items() if finite(v) is not None}
    c.ltm = {m: float(v) for m, v in c.ltm.items() if finite(v) is not None}
    for m in ZERO_IS_MISSING:
        c.fin[m] = {y: v for y, v in c.fin.get(m, {}).items() if v != 0}
        if c.ltm.get(m) == 0:
            c.ltm.pop(m)
    # FCF = операционный денежный поток − капитальные затраты, если источник не дал готового FCF.
    for y, ocf in c.fin.get("ocf", {}).items():
        capex = c.fin.get("capex", {}).get(y)
        if y not in c.fin.get("fcf", {}) and capex is not None:
            c.fin.setdefault("fcf", {})[y] = round(ocf - abs(capex), 4)
            c.meta.setdefault("fcf", {"source": "расчёт: операционный денежный поток − CAPEX",
                                      "unit": UNITS["fcf"], "period": "отчётный год"})
    for y, v in list(c.fin.get("div_yield", {}).items()):
        if v > s["div_yield_max"]:
            c.warn(f"Дивидендная доходность {v:g}% за {y} похожа на аномалию, не учитывается")
            c.fin["div_yield"].pop(y)
    if c.ltm.get("div_yield", 0) > s["div_yield_max"]:
        c.warn(f"Дивидендная доходность {c.ltm['div_yield']:g}% за LTM похожа на аномалию, не учитывается")
        c.ltm.pop("div_yield")
    for y, v in list(c.fin.get("payout", {}).items()):
        if abs(v) > s["payout_abs_max"]:
            c.warn(f"Доля прибыли на дивиденды {v:g}% за {y} похожа на аномалию, не учитывается")
            c.fin["payout"].pop(y)
    if abs(c.ltm.get("payout", 0)) > s["payout_abs_max"]:
        c.ltm.pop("payout")
    if c.dsi is None:
        hist = dps_history(c)
        dsi, n = own_dsi(hist, max_years=7)
        if dsi is not None and n >= cfg["dividend"]["required_years"]:
            c.dsi, c.dsi_source = dsi, f"собственный расчёт по {n} годам"
            if n < 7:
                c.warn(f"Индекс стабильности дивидендов посчитан самостоятельно по {n} годам вместо 7 — "
                       "это приближённая оценка")
        elif hist:
            c.warn("Индекс стабильности дивидендов не посчитан: история выплат короткая или с пропусками")
    if not c.fin.get("net_profit"):
        c.warn("Нет данных о чистой прибыли")
    return c


def collect_sample(sector: str, cfg: dict) -> list[CompanyData]:
    """Демо-режим: вымышленные компании из data/sample."""
    return [sanitize(c, cfg) for c in sample.load_sector(sector)]


def collect_snapshot(sector: str, cfg: dict, log=print) -> list[CompanyData]:
    """Сохранённый снимок реальных данных (без интернета)."""
    hit = cache.load(cache.key(sector), None, cache.SNAPSHOT_DIR)
    if hit is None:
        raise FileNotFoundError(
            f"Снимок реальных данных для отрасли «{sector}» не найден в data/snapshot. Создайте его при доступном "
            f"интернете: python -m divagents.cli --sector \"{sector}\" --source live --refresh --save-snapshot")
    companies, saved_at = hit
    log(f"Сборщик: снимок реальных данных отрасли «{sector}» от {saved_at}, компаний {len(companies)}")
    return [sanitize(c, cfg) for c in companies]


def _set_meta(c: CompanyData, metrics, source: str, period: str, now: str) -> None:
    for m in metrics:
        c.meta[m] = {"source": source, "unit": UNITS.get(m, ""), "period": period, "fetched_at": now}


def collect_live(sector: str, cfg: dict, log=print, refresh: bool = False,
                 save_snapshot: bool = False) -> list[CompanyData]:
    """Реальные данные с кэшем. Сбой одного источника не останавливает сбор."""
    src = cfg["sources"]
    http.configure(src)
    name = cache.key(sector)
    if not refresh:
        hit = cache.load(name, src["cache_days"])
        if hit is not None:
            companies, saved_at = hit
            log(f"Сборщик: данные отрасли «{sector}» взяты из кэша (собраны {saved_at})")
            if save_snapshot:
                cache.save(name, companies, cache.SNAPSHOT_DIR, saved_at)
                log("Сборщик: снимок сохранён в data/snapshot")
            return [sanitize(c, cfg) for c in companies]

    spec = load_sectors().get(sector)
    if not spec:
        raise ValueError(f"Отрасль «{sector}» не описана в sectors.yaml")
    now = datetime.now().isoformat(timespec="seconds")
    table, table_error = {}, ""
    try:
        table = dohod.fetch_table(src["pause_sec"])
    except Exception as e:  # сайт недоступен или сменил вёрстку
        table_error = str(e)
        log(f"Сборщик: таблица «Доходъ» недоступна ({e}); DSI будет взят со страниц акций или посчитан")
    try:
        titles = news.fetch_titles(cfg["news"]["pages"])
    except Exception as e:
        titles = []
        log(f"Сборщик: новости биржи недоступны ({e})")

    companies, with_reports = [], 0
    for ticker in spec["tickers"]:
        c = CompanyData(ticker=ticker, name=ticker, sector=sector, sector_type=spec.get("type", "default"),
                        fetched_at=now)
        try:
            title, c.fin, c.ltm = smartlab.fetch_financials(ticker, src["pause_sec"])
            c.name = title or ticker
            c.sources[f"{SMARTLAB}, отчётность МСФО"] = "ok"
            _set_meta(c, set(c.fin) | set(c.ltm), f"{SMARTLAB}, отчётность МСФО", "отчётный год; LTM отдельно", now)
            with_reports += 1
        except Exception as e:
            c.sources[f"{SMARTLAB}, отчётность МСФО"] = f"недоступен: {e}"
            c.warn(f"Отчётность не получена ({SMARTLAB}: {e}); финансовые проверки невозможны")
            log(f"Сборщик: {ticker} — отчётность не получена ({e})")
        _add_market(c, now)
        _add_dividends(c, table.get(ticker, {}), table_error, cfg, now)
        c.news = news.match(titles, [c.name, ticker], cfg["news"]["keywords"])
        companies.append(c)
        log(f"Сборщик: {ticker} — показателей {len(c.fin)}; {'; '.join(c.div_check) or 'сверка не выполнялась'}")

    if not with_reports:
        stale = cache.load(name, None)
        if stale is not None:
            old, saved_at = stale
            log(f"Сборщик: свежие данные получить не удалось, используются реальные данные из кэша от {saved_at}")
            for c in old:
                c.warn(f"Данные устарели: собраны {saved_at}, свежие получить не удалось")
            return [sanitize(c, cfg) for c in old]
        log("Сборщик: ни по одной компании не удалось получить отчётность, кэша нет")
    else:
        raw = copy.deepcopy(companies)            # сохраняем до sanitize, чтобы загрузка давала тот же анализ
        cache.save(name, raw, saved_at=now)
        if save_snapshot:
            cache.save(name, raw, cache.SNAPSHOT_DIR, now)
            log("Сборщик: снимок сохранён в data/snapshot")
    return [sanitize(c, cfg) for c in companies]


def _add_market(c: CompanyData, now: str) -> None:
    """Цена и оборот из MOEX ISS."""
    try:
        market = moex_iss.fetch_market(c.ticker)
        c.price, c.avg_turnover_mln = market["price"], market["avg_turnover_mln"]
        c.sources[f"{ISS}, торги"] = "ok"
        c.meta["avg_turnover_mln"] = {"source": f"{ISS}, режим TQBR", "unit": "млн руб. в день",
                                      "period": "среднее за 30 дней", "fetched_at": now}
        c.meta["price_market"] = {"source": f"{ISS}, режим TQBR", "unit": "руб.", "period": "последняя цена закрытия",
                                  "fetched_at": now}
    except Exception as e:
        c.sources[f"{ISS}, торги"] = f"недоступен: {e}"
        c.warn(f"MOEX ISS недоступен, ликвидность не проверена ({e})")


def _add_dividends(c: CompanyData, row: dict, table_error: str, cfg: dict, now: str) -> None:
    """DSI, ожидаемая доходность, политика и сверка дивидендов с «Доходъ» и MOEX ISS."""
    tol = cfg["crosscheck"]["tolerance"]
    c.sources[f"{DOHOD}, сводная таблица"] = f"недоступен: {table_error}" if table_error else (
        "ok" if row else "тикер в таблице не найден")
    try:
        page = dohod.fetch_stock(c.ticker, cfg["sources"]["pause_sec"])
        c.sources[f"{DOHOD}, страница акции"] = "ok"
    except Exception as e:
        page = {"dsi": None, "policy": "", "dividends": {}}
        c.sources[f"{DOHOD}, страница акции"] = f"недоступен: {e}"
    dsi = row.get("dsi") if row.get("dsi") is not None else page["dsi"]
    if dsi is not None:
        c.dsi, c.dsi_source = dsi, DOHOD
        c.meta["dsi"] = {"source": DOHOD, "unit": "индекс 0–1", "period": "7 лет по методике «Доходъ»",
                         "fetched_at": now}
    c.expected_yield, c.policy_text = row.get("expected_yield"), page["policy"]
    if page["dividends"]:
        c.other_dividends[f"{DOHOD} (по году отсечки)"] = page["dividends"]
    try:
        iss = moex_iss.fetch_dividends(c.ticker)
        c.sources[f"{ISS}, дивиденды"] = "ok"
        if iss:
            c.other_dividends[f"{ISS} (по году отсечки)"] = iss
    except Exception as e:
        iss = {}
        c.sources[f"{ISS}, дивиденды"] = f"недоступен: {e}"
    for other, name, status in ((page["dividends"], "«Доходъ»", c.sources[f"{DOHOD}, страница акции"]),
                                (iss, "MOEX ISS", c.sources[f"{ISS}, дивиденды"])):
        if status != "ok":
            c.div_check.append(f"Сверка с {name} не выполнена: источник недоступен")
            continue
        summary, _ = crosscheck_dividends(c, other, name, tol)
        c.div_check += summary
        for year, value, seen in dividend_mismatches(c, other, tol):
            add_dividend_conflict(c, year, value, name, seen)


PRIMARY_DPS = "Смарт-Лаб (отчётность, по отчётному году)"


def add_dividend_conflict(c: CompanyData, year: int, value: float, source: str, seen: float | None) -> None:
    """Записывает противоречие по дивиденду между источником отчётности и другим источником.

    Источники группируют выплаты по-разному (отчётный год / год отсечки), поэтому расхождение сначала
    считается непроверенным (open): его проверит сборщик по отдельным выплатам, если агент попросит.
    """
    if any(k["metric"] == "dps" and k["year"] == year for k in c.conflicts):
        return
    c.conflicts.append({
        "metric": "dps", "year": year, "values": {PRIMARY_DPS: value, source: seen},
        "basis": {PRIMARY_DPS: "отчётный год", source: "год отсечки (с учётом следующего года)"},
        "status": "open",
        "note": f"Дивиденд за {year}: Смарт-Лаб {value:g} руб., {source} "
                + (f"{seen:g} руб." if seen else "не показывает выплату")
                + ". Периоды группировки разные — нужна сверка по отдельным выплатам."})


def collect(sector: str, source: str, cfg: dict, log=print, refresh: bool = False,
            save_snapshot: bool = False) -> list[CompanyData]:
    """Точка входа сборщика. source: 'sample', 'live' или 'snapshot'."""
    if source == "sample":
        return collect_sample(sector, cfg)
    if source == "snapshot":
        return collect_snapshot(sector, cfg, log)
    if source == "live":
        return collect_live(sector, cfg, log, refresh, save_snapshot)
    raise ValueError(f"Неизвестный режим данных «{source}»: ожидается sample, live или snapshot")
