"""Тесты правил, расчётов, разбора источников и всего графа на демо-данных."""
from divagents import collector, metrics, orchestrator
from divagents.agents import debt, dividend, efficiency, filter as flt, valuation
from divagents.config import load_config
from divagents.graph import run_analysis
from divagents.models import BAD, INCOME, MISSING, NA, OK, REJECT, WARN, WATCH, CompanyData
from divagents.sources import dohod, moex_iss, news, smartlab

CFG = load_config()


def make(**kw):
    """Здоровая компания; отдельные показатели переопределяются в тестах."""
    base = dict(
        net_profit={2023: 10, 2024: 12, 2025: 14}, revenue={2023: 100, 2024: 110, 2025: 120},
        ebitda={2025: 30}, assets={2025: 200}, net_assets={2025: 100}, net_debt={2025: 45},
        dps={2023: 5, 2024: 6, 2025: 7}, free_float={2025: 30}, roe={2025: 14}, roa={2025: 7},
        pe={2025: 6}, ev_ebitda={2025: 3},
    )
    base.update(kw.pop("fin", {}))
    c = CompanyData("TST", "Тест", kw.pop("sector", "Нефть и газ"), kw.pop("sector_type", "default"), fin=base,
                    avg_turnover_mln=kw.pop("turnover", 100), dsi=kw.pop("dsi", 0.8))
    return c


CTX = {"config": CFG, "medians": {"pe": 7, "ev_ebitda": 4, "pbv": 1, "ps": 0.3, "roe": 12, "roa": 5}, "as_of_year": 2026}


def test_metrics():
    c = make()
    assert metrics.la_ratio(c) == 0.5
    assert metrics.nd_ebitda(c) == 1.5
    assert metrics.return_metric(c)[0] == "ROE"
    assert metrics.return_metric(make(fin={"net_assets": {2025: 60}}))[0] == "ROA"
    assert metrics.own_dsi([(y, 5.0 + i) for i, y in enumerate(range(2018, 2026))])[0] == 1.0
    assert metrics.own_dsi([(2023, 5), (2024, 0), (2025, 4)])[0] == 0.58   # (2/3 + 1/2) / 2


def test_filter():
    assert flt.run(make(), CTX).status == OK
    assert flt.run(make(fin={"free_float": {2025: 5}}), CTX).status == BAD
    assert flt.run(make(fin={"net_profit": {2025: -1}}), CTX).status == BAD
    assert flt.run(make(turnover=2), CTX).status == BAD
    assert flt.run(make(turnover=None), CTX).status == WARN


def test_debt():
    assert debt.run(make(), CTX).status == OK
    assert debt.run(make(fin={"net_debt": {2025: 90}}), CTX).status == BAD          # ND/EBITDA 3.0
    assert debt.run(make(fin={"net_assets": {2025: 50}}), CTX).status == BAD        # L/A 75%
    assert debt.run(make(fin={"net_debt": {2025: -5}}), CTX).status == OK           # денег больше долга
    assert debt.run(make(sector_type="bank"), CTX).status == NA
    retail = make(sector="Розничная торговля", fin={"net_assets": {2025: 50}})       # исключение 80%
    assert debt.run(retail, CTX).status == OK


def test_efficiency_and_dividend():
    assert efficiency.run(make(), CTX).status == OK
    assert efficiency.run(make(fin={"net_profit": {2023: 10, 2024: 9, 2025: 8}}), CTX).status == BAD
    assert efficiency.run(make(fin={"net_profit": {2023: 10, 2024: 8, 2025: 11}}), CTX).status == WARN
    assert dividend.run(make(), CTX).status == OK
    assert dividend.run(make(dsi=0.5), CTX).status == WARN
    assert dividend.run(make(dsi=0.3), CTX).status == BAD
    # Пропуск 2024 — это нехватка данных, а не отказ от выплаты (изменено в финальной версии, см. CHANGELOG).
    assert dividend.run(make(fin={"dps": {2023: 5, 2025: 7}}), CTX).status == MISSING
    assert dividend.run(make(fin={"dps": {2023: 5, 2024: 0, 2025: 7}}), CTX).status == BAD   # подтверждённый 0


def test_valuation_and_decision():
    assert valuation.run(make(), CTX).status == OK
    assert valuation.run(make(fin={"pe": {2025: 9}}), CTX).status == WARN

    def report(c):
        v = {"filter": flt.run(c, CTX)}
        v.update({n: a.run(c, CTX) for n, a in
                  (("debt", debt), ("efficiency", efficiency), ("dividend", dividend), ("valuation", valuation))})
        return orchestrator.decide(c, v)

    assert report(make()).cls == INCOME
    assert report(make(dsi=0.5)).cls == WATCH
    assert report(make(fin={"net_debt": {2025: 90}})).cls == REJECT
    assert report(make(fin={"pe": {2025: 30}, "ev_ebitda": {2025: 9}})).cls == INCOME   # дорогая, но не отсеивается


def test_sanitize():
    c = make(fin={"div_yield": {2025: 186.8}, "payout": {2025: -1499}, "ebitda": {2025: 0}})
    c.dsi = None
    collector.sanitize(c, CFG)
    assert c.last("div_yield") is None and c.last("payout") is None and c.last("ebitda") is None
    assert c.dsi is not None and "собственный расчёт" in c.dsi_source
    assert len(c.warnings) >= 2


SMARTLAB_HTML = """<html><body><h1>SFI | ЭсЭфАй (SFIN): годовая финансовая отчетность МСФО</h1><table>
<tr><th>SFI smart-lab.ru</th><th></th><th>2023</th><th>2024</th><th>2025</th><th></th><th>LTM ?</th></tr>
<tr><td>Выручка, млрд руб</td><td>?</td><td></td><td>34.9</td><td>43.3</td><td>5.82</td><td></td><td>1.77</td></tr>
<tr><td>Чистая прибыль, млрд руб</td><td>?</td><td></td><td>19.5</td><td>20.9</td><td>4.63</td><td></td><td>-3.46</td></tr>
<tr><td>Дивиденд, руб/акцию</td><td>?</td><td></td><td>60.02</td><td>311.1</td><td>1074</td><td></td><td>1074</td></tr>
<tr><td>Див доход, ао, %</td><td></td><td></td><td>11.2%</td><td>22.6%</td><td>116.4%</td><td></td><td>186.8%</td></tr>
<tr><td>Дивиденды/прибыль, %</td><td></td><td></td><td>34%</td><td>71%</td><td>1 121%</td><td></td><td>-1 499%</td></tr>
<tr><td>Активы, млрд руб</td><td></td><td></td><td>312.0</td><td>353.9</td><td>67.6</td><td></td><td>53.6</td></tr>
<tr><td>Чистые активы, млрд руб</td><td>?</td><td></td><td>81.3</td><td>93.8</td><td>64.7</td><td></td><td>53.4</td></tr>
<tr><td>Чистый долг, млрд руб</td><td></td><td></td><td>199.5</td><td>209.4</td><td>-13.0</td><td></td><td>-2.06</td></tr>
<tr><td>Цена акции ао, руб</td><td></td><td></td><td>535.6</td><td>1 377</td><td>922.6</td><td></td><td>575.0</td></tr>
<tr><td>Free Float, %</td><td></td><td></td><td>24.5%</td><td>27.8%</td><td>22.0%</td><td></td><td>8.00%</td></tr>
<tr><td>Рентаб EBITDA, %</td><td>?</td><td></td><td>0.0%</td><td>0.0%</td><td>0.0%</td><td></td><td>0</td></tr>
<tr><td>ROE, %</td><td>?</td><td></td><td>23.9%</td><td>22.2%</td><td>7.2%</td><td></td><td>-6.5%</td></tr>
<tr><td>P/E</td><td>?</td><td></td><td>3.07</td><td>3.32</td><td>10.0</td><td></td><td>-8.08</td></tr>
<tr><td>P/BV</td><td>?</td><td></td><td>0.74</td><td>0.74</td><td>0.72</td><td></td><td>0.52</td></tr>
</table></body></html>"""


def test_smartlab_parser():
    fin, ltm = smartlab.parse_financials(SMARTLAB_HTML)
    assert fin["revenue"] == {2023: 34.9, 2024: 43.3, 2025: 5.82}
    assert fin["net_profit"][2025] == 4.63 and ltm["net_profit"] == -3.46
    assert fin["payout"][2025] == 1121 and ltm["payout"] == -1499
    assert fin["price"][2024] == 1377 and ltm["free_float"] == 8.0
    assert fin["net_assets"][2023] == 81.3 and fin["assets"][2023] == 312.0
    assert "ebitda" not in fin                      # «Рентаб EBITDA» не путается с EBITDA
    assert smartlab.parse_name(SMARTLAB_HTML) == "SFI | ЭсЭфАй"
    assert smartlab.to_number("−1 499%") == -1499


def test_moex_and_dohod_parsers():
    payload = {"history": {"columns": ["TRADEDATE", "CLOSE", "VALUE"],
                           "data": [["2026-11-09", 300.0, 2e9], ["2026-11-10", 310.0, 4e9]]}}
    assert moex_iss.parse_history(payload) == {"price": 310.0, "avg_turnover_mln": 3000.0}
    div = {"dividends": {"columns": ["secid", "registryclosedate", "value"],
                         "data": [["X", "2025-07-10", 10.0], ["X", "2025-12-20", 5.5], ["X", "2024-07-10", 8.0]]}}
    assert moex_iss.parse_dividends(div) == {2025: 15.5, 2024: 8.0}
    html = ('<table><tr><th>Акция</th><th>Период</th><th>Доходность выплаты</th><th>DSI</th></tr>'
            '<tr><td><a href="https://www.dohod.ru/ik/analytics/dividend/lkoh">Лукойл</a></td>'
            '<td>всего 12м</td><td>12.4%</td><td>0.93</td></tr>'
            '<tr><td><a href="https://www.dohod.ru/ik/analytics/dividend/lkoh">Лукойл</a></td>'
            '<td>годовые 2026</td><td>7%</td><td>0.93</td></tr></table>')
    assert dohod.parse_table(html)["LKOH"]["expected_yield"] == 12.4
    assert dohod.parse_table(html)["LKOH"]["dsi"] == 0.93


def test_graph_on_sample():
    state = run_analysis("Нефть и газ", "sample")
    by = {r.company.ticker: r for r in state["reports"]}
    assert [r.company.ticker for r in state["reports"]][:2] == ["ALFA", "BETA"]
    assert by["ALFA"].cls == INCOME and by["ALFA"].top_pick
    assert by["EPSI"].cls == REJECT and list(by["EPSI"].verdicts) == ["filter"]   # после отсева агенты не запускаются
    assert list(by["ALFA"].verdicts) == ["filter", "debt", "efficiency", "dividend", "valuation", "forward", "text"]
    assert by["ALFA"].verdicts["forward"].values["forward_pe"] < 6.1
    assert by["GAMA"].verdicts["text"].status == WARN and "делистинг" in by["GAMA"].verdicts["text"].details
    banks = run_analysis("Банки", "sample")["reports"]
    assert banks[0].verdicts["debt"].status == NA and banks[0].cls == INCOME


def test_stock_page_news_and_crosscheck():
    page = dohod.parse_stock_page(
        "<html><body><div>ВИ.ру</div><div>0.29 <a>индекс DSI</a></div>"
        "<table><tr><th>Год</th><th>Дивиденд (руб.)</th><th>Изм. к пред. году</th></tr>"
        "<tr><td>2024</td><td>6</td><td>+20%</td></tr><tr><td>2025</td><td>9</td><td>+50%</td></tr></table>"
        "<p>Комментарий. Планируемая дивидендная политика компании предполагает выплату дивидендов "
        "в размере не менее 50% от чистой прибыли. Прочий текст.</p></body></html>")
    assert page["dsi"] == 0.29 and page["dividends"] == {2024: 6.0, 2025: 9.0}
    assert page["policy"].startswith("Планируемая дивидендная политика")

    payload = {"sitenews": {"columns": ["id", "tag", "title", "published_at", "modified_at"], "data": [
        [1, "x", 'О делистинге акций ПАО "Тест"', "2026-11-01 10:00:00", None],
        [2, "x", 'О выплате купона ПАО "Тест"', "2026-11-02 10:00:00", None],
        [3, "x", "О делистинге акций другой компании", "2026-11-03 10:00:00", None]]}}
    titles = news.parse_titles(payload)
    assert news.match(titles, ["Тест", "TST"], CFG["news"]["keywords"]) == ['2026-11-01 О делистинге акций ПАО "Тест"']

    c = make()                                             # дивиденды 5, 6, 7 за 2023-2025
    summary, diff = metrics.crosscheck_dividends(c, {2024: 5.0, 2025: 6.1, 2026: 9.0}, "MOEX ISS")
    assert "совпало лет 2" in summary[0] and len(diff) == 1 and "2025" in diff[0]
    assert metrics.crosscheck_dividends(c, {}, "MOEX ISS")[1] == []


def test_forward_and_text_agents():
    from divagents.agents import forward, text
    v = forward.run(make(), CTX)                           # прибыль 10 -> 14, рост 18% в год
    assert v.status == OK and v.values["forward_pe"] == 5.1
    assert forward.run(make(fin={"net_profit": {2023: 14, 2024: 12, 2025: 10}}), CTX).status == WARN
    assert text.run(make(), CTX).status == NA
    c = make(); c.news = ["2026-11-01 О делистинге"]
    assert text.run(c, CTX).status == WARN
