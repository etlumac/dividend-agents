"""Тесты этапа P0: классификация, пропуски данных, дивидендный агент, финансовые формулы, кэш, источники.

Внешние сервисы заменены заглушками (monkeypatch), кэш пишется во временную папку.
"""
import copy
import json
import math
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import requests

from divagents import collector, metrics, orchestrator
from divagents.agents import debt, dividend, efficiency, filter as flt, valuation
from divagents.config import load_config
from divagents.graph import CHECKS, run_analysis, safe_run
from divagents.models import (BAD, INCOME, INSUFFICIENT, MISSING, NA, OK, REJECT, WARN, WATCH, CompanyData,
                              Verdict)
from divagents.sources import cache, dohod, http, moex_iss, news, smartlab

CFG = load_config()
ROOT = Path(__file__).resolve().parent.parent


def make(**kw):
    """Здоровая компания 2021–2025; отдельные показатели переопределяются в тестах."""
    base = dict(
        net_profit={2023: 10, 2024: 12, 2025: 14}, revenue={2023: 100, 2024: 110, 2025: 120},
        ebitda={2025: 30}, assets={2025: 200}, net_assets={2025: 100}, net_debt={2025: 45},
        dps={2023: 5, 2024: 6, 2025: 7}, free_float={2025: 30}, roe={2025: 14}, roa={2025: 7},
        pe={2025: 6}, ev_ebitda={2025: 3},
    )
    base.update(kw.pop("fin", {}))
    c = CompanyData("TST", "Тест", kw.pop("sector", "Нефть и газ"), kw.pop("sector_type", "default"),
                    fin=copy.deepcopy(base), avg_turnover_mln=kw.pop("turnover", 100), dsi=kw.pop("dsi", 0.8),
                    dsi_source=kw.pop("dsi_source", "УК «Доходъ»"))
    c.ltm = kw.pop("ltm", {})
    return c


CTX = {"config": CFG, "medians": {"pe": 7, "ev_ebitda": 4, "pbv": 1, "ps": 0.3, "roe": 12, "roa": 5},
       "as_of_year": 2026}


def verdicts_for(c, ctx=CTX):
    v = {"filter": flt.run(c, ctx)}
    v.update({n: a.run(c, ctx) for n, a in
              (("debt", debt), ("efficiency", efficiency), ("dividend", dividend), ("valuation", valuation))})
    return v


# ---------- главный агент ----------

def test_missing_mandatory_verdict_is_not_income():
    v = verdicts_for(make())
    assert orchestrator.decide(make(), v).cls == INCOME
    for agent in ("debt", "efficiency", "dividend", "filter"):
        partial = {k: x for k, x in v.items() if k != agent}
        r = orchestrator.decide(make(), partial)
        assert r.cls == INSUFFICIENT, agent
        assert any("нет заключения" in x for x in r.reasons)


def test_agent_error_becomes_insufficient():
    def broken(c, ctx):
        raise ZeroDivisionError("division by zero")
    v = verdicts_for(make())
    v["dividend"] = safe_run("dividend", broken, make(), CTX)
    assert v["dividend"].status == MISSING and "ZeroDivisionError" in v["dividend"].details
    assert orchestrator.decide(make(), v).cls == INSUFFICIENT


def test_na_only_allowed_for_bank_debt():
    v = verdicts_for(make())
    v["efficiency"] = Verdict("efficiency", NA, "Не применяется", "")
    assert orchestrator.decide(make(), v).cls == INSUFFICIENT
    bank = make(sector_type="bank")
    assert orchestrator.decide(bank, verdicts_for(bank)).cls == INCOME


def test_critical_violation_beats_missing_data():
    c = make(fin={"net_debt": {2025: 120}, "dps": {2024: 6, 2025: 7}})   # долг 4x и короткая история
    r = orchestrator.decide(c, verdicts_for(c))
    assert r.cls == REJECT
    assert any("не хватает данных" in x for x in r.reasons)


def test_warn_only_gives_watch_and_reasons_saved():
    r = orchestrator.decide(make(dsi=0.5), verdicts_for(make(dsi=0.5)))
    assert r.cls == WATCH and r.reasons


def test_cheap_valuation_does_not_compensate_debt():
    c = make(fin={"net_debt": {2025: 120}, "pe": {2025: 2}, "ev_ebitda": {2025: 1}})
    r = orchestrator.decide(c, verdicts_for(c))
    assert r.verdicts["valuation"].status == OK and r.cls == REJECT
    assert any("не компенсирует" in x for x in r.reasons)


def test_rank_order_and_top_pick():
    reps = []
    for cls, ticker in ((INSUFFICIENT, "A"), (INCOME, "B"), (REJECT, "C"), (WATCH, "D")):
        c = make()
        c.ticker = ticker
        r = orchestrator.decide(c, verdicts_for(c))
        r.cls, r.score = cls, orchestrator._score(c, r.verdicts, cls)
        reps.append(r)
    ranked = orchestrator.rank(reps, 3)
    assert [r.cls for r in ranked] == [INCOME, WATCH, INSUFFICIENT, REJECT]
    assert [r.top_pick for r in ranked] == [True, False, False, False]


# ---------- дивидендный агент ----------

def test_dividend_one_year_history_insufficient():
    v = dividend.run(make(fin={"dps": {2025: 7}}, dsi=0.95), CTX)
    assert v.status == MISSING and v.missing


def test_dividend_missing_year_is_not_zero():
    v = dividend.run(make(fin={"dps": {2022: 5, 2023: 5, 2025: 7}}), CTX)
    assert v.status == MISSING and "2024" in v.details
    assert v.values["dps"][2024] is None


def test_dividend_confirmed_zero_is_violation():
    assert dividend.run(make(fin={"dps": {2023: 5, 2024: 0, 2025: 7}}), CTX).status == BAD


def test_high_dsi_does_not_hide_short_history():
    assert dividend.run(make(fin={"dps": {2024: 6, 2025: 7}}, dsi=1.0), CTX).status == MISSING


def test_dividend_stale_history():
    c = make(fin={"dps": {2019: 5, 2020: 6, 2021: 7}})
    assert dividend.run(c, CTX).status == MISSING


def test_high_yield_alone_is_not_positive():
    plain = dividend.run(make(dsi=0.3), CTX)
    rich = dividend.run(make(dsi=0.3, fin={"div_yield": {2025: 30}}), CTX)
    assert plain.status == rich.status == BAD
    assert "сама по себе не плюс" in rich.details


def test_negative_fcf_in_context():
    one = dividend.run(make(fin={"fcf": {2024: 5, 2025: -3}}), CTX)
    assert one.status == OK and "разовые" in one.details               # долг и прибыль в норме
    two = dividend.run(make(fin={"fcf": {2024: -2, 2025: -3}}), CTX)
    assert two.status == WARN and "подряд" in two.details
    falling = make(fin={"fcf": {2024: 5, 2025: -3}, "net_profit": {2023: 10, 2024: 14, 2025: 12}})
    assert dividend.run(falling, CTX).status == WARN


def test_own_dsi_label_and_gaps():
    c = make(dsi=None, dsi_source="")
    collector.sanitize(c, CFG)
    v = dividend.run(c, CTX)
    assert not c.dsi_official and "не официальный" in v.details
    assert metrics.own_dsi([(2023, 5), (2024, None), (2025, 4)])[0] is None


def test_smartlab_dividends_multiple_payments_no_double_count():
    html = """<table><tr><th>Тикер</th><th>дата T-1</th><th>дата отсечки</th><th>Период</th><th>дивиденд</th></tr>
    <tr><td>X</td><td>08.12.2025</td><td>09.12.2025</td><td>3кв 2025</td><td>10 ₽</td></tr>
    <tr><td>X</td><td>08.12.2025</td><td>09.12.2025</td><td>3кв 2025</td><td>10 ₽</td></tr>
    <tr><td>X</td><td>30.04.2025</td><td>04.05.2025</td><td>4кв 2024</td><td>7 ₽</td></tr>
    <tr><td>X</td><td>15.12.2024</td><td>16.12.2024</td><td>3кв 2024</td><td>5 ₽</td></tr>
    <tr><td>X</td><td>15.12.2099</td><td>16.12.2099</td><td>3кв 2099</td><td>99 ₽</td></tr></table>"""
    pays = smartlab.parse_dividends(html)
    assert len(pays) == 3                                      # дубль и будущая выплата отброшены
    assert smartlab.sum_by(pays) == {2024: 12.0, 2025: 10.0}   # по отчётному году
    assert smartlab.sum_by(pays, "record_year") == {2024: 5.0, 2025: 17.0}


# ---------- формулы ----------

def test_negative_ebitda_and_division_by_zero():
    for e in (-5, 0):
        c = make(fin={"ebitda": {2025: e}})
        info = metrics.nd_ebitda_info(c)
        assert info["kind"] == "negative_ebitda" and info["value"] is None
        assert debt.run(c, CTX).status == BAD


def test_negative_net_debt_is_ok():
    c = make(fin={"net_debt": {2025: -20}})
    assert metrics.nd_ebitda_info(c)["kind"] == "net_cash"
    assert debt.run(c, CTX).status == OK


def test_negative_source_nd_ebitda_is_ambiguous():
    c = make(fin={"net_debt": {}, "ebitda": {}, "nd_ebitda": {2025: -1.5}})
    assert metrics.nd_ebitda_info(c)["kind"] == "missing"
    assert debt.run(c, CTX).status == WARN                     # L/A есть, ND/EBITDA нет — проверен частично
    c.fin["assets"] = {}
    assert debt.run(c, CTX).status == MISSING


def test_negative_equity():
    c = make(fin={"net_assets": {2025: -10}})
    assert metrics.la_ratio(c) > 1 and debt.run(c, CTX).status == BAD
    assert flt.run(c, CTX).status == BAD
    assert metrics.roe(c)[0] is None


def test_roe_uses_average_equity():
    c = make(fin={"net_assets": {2024: 80, 2025: 120}})
    value, note = metrics.roe(c)
    assert value == pytest.approx(14 / 100 * 100) and "средняя" in note


def test_same_period_for_ratio_parts():
    c = make(fin={"assets": {2024: 300, 2025: 200}, "net_assets": {2024: 100}})
    c.ltm = {"assets": 500}
    info = metrics.la_info(c)                                 # LTM только у активов — берём общий 2024 год
    assert info["period"] == "2024" and info["value"] == pytest.approx(2 / 3)


def test_nan_and_inf_are_missing():
    c = make(fin={"net_profit": {2023: 10, 2024: float("nan"), 2025: 14}, "pe": {2025: float("inf")}})
    collector.sanitize(c, CFG)
    assert 2024 not in c.fin["net_profit"] and c.current("pe") is None
    assert efficiency.run(c, CTX).status == MISSING


def test_negative_profit_and_loss():
    c = make(fin={"net_profit": {2023: 10, 2024: 12, 2025: -3}})
    assert efficiency.run(c, CTX).status == BAD
    assert flt.run(c, CTX).status == BAD
    assert valuation.run(make(fin={"pe": {2025: -4}, "ev_ebitda": {}}), CTX).status == NA


def test_efficiency_gap_and_stale():
    assert efficiency.run(make(fin={"net_profit": {2023: 10, 2025: 14}}), CTX).status == MISSING
    assert efficiency.run(make(fin={"net_profit": {2023: 14, 2025: 10}}), CTX).status == BAD
    assert efficiency.run(make(fin={"net_profit": {2020: 10, 2021: 12, 2022: 14}}), CTX).status == MISSING


def test_sector_median_needs_enough_peers():
    two = [make(fin={"pe": {2025: 5}}), make(fin={"pe": {2025: 7}})]
    m = metrics.sector_medians(two, min_companies=3)
    assert m["pe"] is None and m["_counts"]["pe"] == 2
    assert metrics.sector_medians(two + [make(fin={"pe": {2025: -3}})], min_companies=3)["pe"] is None
    assert metrics.sector_medians(two + [make(fin={"pe": {2025: 9}})], min_companies=3)["pe"] == 7
    v = valuation.run(make(), {**CTX, "medians": m})
    assert "не посчитана" in v.details


def test_units_and_fcf_from_ocf():
    html = """<table><tr><th>X</th><th>2024</th><th>2025</th></tr>
    <tr><td>Выручка, млн руб</td><td>1 500</td><td>2 000</td></tr>
    <tr><td>Опер.денежный поток, млрд руб</td><td>50</td><td>60</td></tr>
    <tr><td>CAPEX, млрд руб</td><td>20</td><td>25</td></tr></table>"""
    fin, _ = smartlab.parse_financials(html)
    assert fin["revenue"] == {2024: 1.5, 2025: 2.0}
    c = CompanyData("X", "X", "S", fin=fin)
    collector.sanitize(c, CFG)
    assert c.fin["fcf"] == {2024: 30, 2025: 35}


# ---------- кэш ----------

def test_cache_roundtrip_keeps_everything(tmp_path):
    c = make(fin={"dps": {2023: 5, 2024: 0, 2025: 7}})
    c.warnings = ["Дивиденд за 2025: Смарт-Лаб 7 руб., «Доходъ» 9 руб."]
    c.sources = {"Смарт-Лаб": "ok", "MOEX ISS": "недоступен: таймаут"}
    c.meta = {"dps": {"source": "Смарт-Лаб", "unit": "руб. на акцию", "period": "отчётный год"}}
    c.other_dividends = {"«Доходъ»": {2024: 6.0}}
    c.fin["ebitda"][2024] = float("nan")
    cache.save("t", [c], tmp_path)
    (loaded,), saved_at = cache.load("t", 1, tmp_path)
    assert loaded.warnings == c.warnings and loaded.sources == c.sources and loaded.meta == c.meta
    assert loaded.other_dividends == {"«Доходъ»": {2024: 6.0}}
    assert loaded.fin["dps"][2024] == 0 and 2022 not in loaded.fin["dps"]       # ноль ≠ пропуск
    assert 2024 not in loaded.fin["ebitda"]
    # Одинаковый результат анализа до и после кэша.
    a = orchestrator.decide(collector.sanitize(copy.deepcopy(c), CFG), verdicts_for(collector.sanitize(copy.deepcopy(c), CFG)))
    b = orchestrator.decide(collector.sanitize(loaded, CFG), verdicts_for(loaded))
    assert (a.cls, a.reason, a.score, a.risks) == (b.cls, b.reason, b.score, b.risks)


def test_cache_freshness(tmp_path):
    cache.save("t", [make()], tmp_path, saved_at=(datetime.now() - timedelta(days=10)).isoformat())
    assert cache.load("t", 7, tmp_path) is None
    assert cache.load("t", None, tmp_path) is not None
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    assert cache.load("bad", None, tmp_path) is None


# ---------- источники (заглушки) ----------

@pytest.fixture
def fake_sources(monkeypatch, tmp_path):
    """Подменяет все сетевые источники. Возвращает словарь, в котором тест может «сломать» источник."""
    state = {"smartlab_fails": set(), "calls": 0}
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(cache, "SNAPSHOT_DIR", tmp_path / "snapshot")
    monkeypatch.setattr(collector, "load_sectors", lambda: {"Тест": {"type": "default", "tickers": ["AAA", "BBB"]}})

    def fin(ticker, pause=0):
        state["calls"] += 1
        if ticker in state["smartlab_fails"]:
            raise http.SourceError("Смарт-Лаб: сервер ответил 503")
        c = make()
        return f"Компания {ticker}", c.fin, {}
    monkeypatch.setattr(smartlab, "fetch_financials", fin)
    monkeypatch.setattr(moex_iss, "fetch_market", lambda t: {"price": 100.0, "avg_turnover_mln": 50.0})
    monkeypatch.setattr(moex_iss, "fetch_dividends", lambda t: moex_iss.parse_dividends({"description": {}}))
    monkeypatch.setattr(dohod, "fetch_table", lambda pause=0: {"AAA": {"dsi": 0.9, "expected_yield": 8.0}})
    monkeypatch.setattr(dohod, "fetch_stock", lambda t, pause=0: {"dsi": None, "policy": "", "dividends": {2024: 5.0}})
    monkeypatch.setattr(news, "fetch_titles", lambda pages: [])
    return state


def test_source_unavailable_keeps_company_and_reports(fake_sources):
    fake_sources["smartlab_fails"].add("BBB")
    cfg = copy.deepcopy(CFG)
    cfg["sources"]["pause_sec"] = 0
    companies = collector.collect("Тест", "live", cfg, log=lambda s: None, refresh=True)
    by = {c.ticker: c for c in companies}
    assert set(by) == {"AAA", "BBB"}
    assert "недоступен" in by["BBB"].sources["Смарт-Лаб, отчётность МСФО"]
    assert any("Отчётность не получена" in w for w in by["BBB"].warnings)
    assert "недоступен" in by["AAA"].sources["MOEX ISS, дивиденды"]
    assert any("MOEX ISS не выполнена: источник недоступен" in s for s in by["AAA"].div_check)
    assert by["AAA"].meta["dps"]["source"].startswith("Смарт-Лаб") and by["AAA"].fetched_at


def test_refresh_ignores_cache_and_all_fail_uses_stale(fake_sources):
    cfg = copy.deepcopy(CFG)
    cfg["sources"]["pause_sec"] = 0
    collector.collect("Тест", "live", cfg, log=lambda s: None, refresh=True)
    calls = fake_sources["calls"]
    collector.collect("Тест", "live", cfg, log=lambda s: None)                  # свежий кэш — без запросов
    assert fake_sources["calls"] == calls
    collector.collect("Тест", "live", cfg, log=lambda s: None, refresh=True)    # принудительное обновление
    assert fake_sources["calls"] == calls + 2
    fake_sources["smartlab_fails"].update({"AAA", "BBB"})
    logs = []
    companies = collector.collect("Тест", "live", cfg, log=logs.append, refresh=True)
    assert len(companies) == 2 and any("из кэша от" in s for s in logs)
    assert all(any("Данные устарели" in w for w in c.warnings) for c in companies)


def test_snapshot_mode(fake_sources):
    cfg = copy.deepcopy(CFG)
    cfg["sources"]["pause_sec"] = 0
    with pytest.raises(FileNotFoundError, match="Снимок"):
        collector.collect("Тест", "snapshot", cfg)
    collector.collect("Тест", "live", cfg, log=lambda s: None, refresh=True, save_snapshot=True)
    assert len(collector.collect("Тест", "snapshot", cfg, log=lambda s: None)) == 2


def test_iss_dividends_wrong_payload_is_error():
    with pytest.raises(http.SourceError):
        moex_iss.parse_dividends({"description": {"columns": [], "data": []}})
    payload = {"dividends": {"columns": ["registryclosedate", "value"],
                             "data": [["2025-07-10", 10.0], ["2025-07-10", 10.0], ["2024-07-10", 0]]}}
    assert moex_iss.parse_dividends(payload) == {2025: 10.0, 2024: 0.0}   # дубль не удваивает сумму


def test_http_retries_and_no_retry_on_404(monkeypatch):
    calls = []

    class Resp:
        def __init__(self, code):
            self.status_code = code

    def fake_get(url, **kw):
        calls.append(url)
        if len(calls) < 3:
            raise requests.ConnectionError("нет сети")
        return Resp(200)
    monkeypatch.setattr(http.requests, "get", fake_get)
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    assert http.get("u", pause=0, retries=2).status_code == 200 and len(calls) == 3
    calls.clear()
    with pytest.raises(http.SourceError, match="попыток 2"):
        http.get("u", pause=0, retries=1)
    monkeypatch.setattr(http.requests, "get", lambda url, **kw: calls.append(url) or Resp(404))
    calls.clear()
    with pytest.raises(http.SourceError, match="404"):
        http.get("u", pause=0, retries=3)
    assert len(calls) == 1


# ---------- полный запуск ----------

def test_full_graph_on_sample_is_reproducible():
    a = run_analysis("Нефть и газ", "sample")
    b = run_analysis("Нефть и газ", "sample")
    assert [(r.company.ticker, r.cls, r.score) for r in a["reports"]] == \
           [(r.company.ticker, r.cls, r.score) for r in b["reports"]]
    assert all(r.reasons for r in a["reports"])


def test_graph_survives_crashing_agent(monkeypatch):
    def boom(c, ctx):
        raise RuntimeError("сбой")
    monkeypatch.setitem(CHECKS, "efficiency", boom)
    state = run_analysis("Нефть и газ", "sample")
    by = {r.company.ticker: r for r in state["reports"]}
    assert by["ALFA"].cls == INSUFFICIENT and by["ALFA"].verdicts["efficiency"].values["error"]
    assert by["GAMA"].cls == REJECT                               # подтверждённые нарушения остаются


def test_cli_works_in_cp1251_console():
    env = {**os.environ, "PYTHONIOENCODING": "cp1251", "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-m", "divagents.cli", "--sector", "Нефть и газ", "-v"], cwd=ROOT,
                       env=env, capture_output=True, timeout=120)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[-500:]
    assert "Альфа" in r.stdout.decode("utf-8")
