"""Тесты этапа P1: обратная связь между агентами, противоречия, журнал, LLM-аналитик (все внешние сервисы — заглушки)."""
import copy
import json

import pytest
import requests

from divagents import explainer, feedback, llm, orchestrator
from divagents.agents import CHECKS, debt, dividend, efficiency, filter as flt, valuation
from divagents.config import load_config
from divagents.graph import journal_lines, run_analysis
from divagents.models import BAD, CLASS_TITLES, INCOME, INSUFFICIENT, MISSING, OK, REJECT, WATCH, CompanyData

CFG = load_config()


def company(ticker="TST", dps=None, conflicts=None, **fin):
    base = dict(net_profit={2023: 10, 2024: 12, 2025: 14}, revenue={2023: 100, 2024: 110, 2025: 120},
                ebitda={2025: 30}, assets={2025: 200}, net_assets={2025: 100}, net_debt={2025: 45},
                dps=dps if dps is not None else {2023: 5, 2024: 6, 2025: 7}, free_float={2025: 30},
                pe={2025: 6}, ev_ebitda={2025: 3})
    base.update(fin)
    c = CompanyData(ticker, f"Компания {ticker}", "Тест", "default", fin=copy.deepcopy(base), avg_turnover_mln=100,
                    dsi=0.8, dsi_source="УК «Доходъ»")
    c.conflicts = copy.deepcopy(conflicts or [])
    return c


def payments(fy: dict) -> list[dict]:
    """Выплаты: по две на отчётный год (промежуточная и финальная)."""
    out = []
    for y, v in fy.items():
        out.append({"record_date": f"{y}-12-15", "period": f"3кв {y}", "fiscal_year": y, "value": v / 2})
        out.append({"record_date": f"{y + 1}-06-15", "period": f"{y} год", "fiscal_year": y, "value": v / 2})
    return out


def run(companies, rounds=2, providers=None, use_llm=False, cfg=None):
    cfg = copy.deepcopy(cfg or CFG)
    cfg["feedback"]["max_rounds"] = rounds
    cfg["medians"]["min_companies"] = 1
    return run_analysis("Тест", "sample", cfg, use_llm=use_llm, providers=providers or feedback.Providers(),
                        companies=companies)


# ---------- запросы и белый список ----------

def test_request_validation():
    ok = feedback.make_request("dividend", "TST", "dps", "missing", "пропуск", [2024])
    assert feedback.validate(ok) is None
    assert "белый список" in feedback.validate({**ok, "metric": "password"})
    assert feedback.validate({**ok, "kind": "delete"})
    assert feedback.validate({**ok, "years": ["2024"]})
    assert feedback.validate({**ok, "ticker": ""})


def test_agent_forms_structured_request():
    v = dividend.run(company(dps={2023: 5, 2025: 7}), {"config": CFG, "medians": {}, "as_of_year": 2026})
    assert v.status == MISSING
    assert v.requests == [feedback.make_request("dividend", "TST", "dps", "missing",
                                                "пропуск года в обязательном периоде", [2024])]


# ---------- уточнение данных ----------

def test_successful_refinement_changes_decision():
    prov = feedback.Providers(dividends=lambda t: payments({2023: 5, 2024: 6, 2025: 7}))
    a = run([company(dps={2023: 5, 2025: 7})], rounds=0, providers=prov)
    b = run([company(dps={2023: 5, 2025: 7})], rounds=2, providers=prov)
    assert a["reports"][0].cls == INSUFFICIENT
    assert b["reports"][0].cls == INCOME
    assert b["round"] == 1 and prov.calls == 1
    assert b["feedback"][0]["status"] == "resolved"
    log = "\n".join(journal_lines(b))
    assert "[Дивидендный агент → Сборщик] TST: Запрошено уточнение" in log
    assert "Получены дополнительные сведения" in log and "Выполнен повторный анализ" in log


def test_confirmed_zero_from_second_source():
    prov = feedback.Providers(dividends=lambda t: payments({2023: 5, 2025: 7}))   # 2024 в покрытом периоде, выплат нет
    r = run([company(dps={2023: 5, 2025: 7})], providers=prov)["reports"][0]
    assert r.cls == REJECT and "не было" in r.verdicts["dividend"].details


def test_failed_refinement_reports_insufficient():
    def broken(t):
        raise requests.ConnectionError("нет сети")
    prov = feedback.Providers(dividends=broken)
    st = run([company(dps={2023: 5, 2025: 7})], providers=prov)
    r = st["reports"][0]
    assert r.cls == INSUFFICIENT
    assert st["feedback"][0]["status"] == "unresolved" and "недоступен" in st["feedback"][0]["note"]
    assert "Уточнить не удалось" in "\n".join(journal_lines(st))


def test_no_alternative_source_is_honest():
    c = company(free_float={})
    st = run([c], providers=feedback.Providers())
    res = [x for x in st["feedback"] if x["request"]["metric"] == "free_float"]
    assert res and res[0]["status"] == "unresolved" and "нет сопоставимого" in res[0]["note"]
    assert st["reports"][0].cls == WATCH                          # free-float неизвестен — замечание


def test_repeated_requests_and_round_limit(monkeypatch):
    counter = {"n": 0}
    original = CHECKS["dividend"]

    def greedy(c, ctx):                     # каждый раз просит новый год — без лимита граф бы не остановился
        v = original(c, ctx)
        counter["n"] += 1
        v.requests = [feedback.make_request("dividend", c.ticker, "dps", "missing", "ещё год", [2000 + counter["n"]])]
        return v
    monkeypatch.setitem(CHECKS, "dividend", greedy)
    prov = feedback.Providers(dividends=lambda t: payments({y: 5 for y in range(2000, 2026)}))
    st = run([company()], rounds=2, providers=prov)
    assert st["round"] == 2 and prov.calls == 2
    assert any("Лимит раундов" in line for line in journal_lines(st))


def test_same_request_not_repeated():
    prov = feedback.Providers(dividends=lambda t: [])               # источник ничего не находит
    st = run([company(dps={2023: 5, 2025: 7})], rounds=5, providers=prov)
    assert prov.calls == 1 and st["round"] == 1


# ---------- противоречия ----------

CONFLICT = [{"metric": "dps", "year": 2025, "values": {"Смарт-Лаб (отчётность, по отчётному году)": 7, "«Доходъ»": 11},
             "basis": {}, "status": "open", "note": "Дивиденд за 2025: Смарт-Лаб 7 руб., «Доходъ» 11 руб."}]


def test_source_conflict_resolved_by_comparable_periods():
    prov = feedback.Providers(dividends=lambda t: payments({2023: 5, 2024: 6, 2025: 7}))
    a = run([company(conflicts=CONFLICT)], rounds=0, providers=prov)["reports"][0]
    assert a.cls == INSUFFICIENT and any(k["status"] == "не проверено" for k in a.conflicts)
    b = run([company(conflicts=CONFLICT)], providers=prov)["reports"][0]
    assert b.cls == INCOME
    k = next(k for k in b.conflicts if k["kind"] == "data")
    assert k["status"] == "разрешено" and "совпала" in k["resolution"]


def test_source_conflict_unresolved():
    prov = feedback.Providers(dividends=lambda t: payments({2023: 5, 2024: 6, 2025: 10}))
    r = run([company(conflicts=CONFLICT)], providers=prov)["reports"][0]
    assert r.cls == INSUFFICIENT
    assert any(k["kind"] == "data" and k["status"] == "не разрешено" for k in r.conflicts)


def _verdicts(c, ctx):
    v = {"filter": flt.run(c, ctx)}
    v.update({n: a.run(c, ctx) for n, a in (("debt", debt), ("efficiency", efficiency), ("dividend", dividend),
                                            ("valuation", valuation))})
    return v


def test_analytic_conflicts_explained():
    ctx = {"config": CFG, "medians": {"pe": 7, "ev_ebitda": 4}, "as_of_year": 2026}
    c = company(net_debt={2025: 120}, pe={2025: 2})
    r = orchestrator.decide(c, _verdicts(c, ctx), CFG)
    rule = next(k for k in r.conflicts if k["rule"] == "valuation_vs_debt")
    assert r.cls == REJECT and "не компенсирует долговой риск" in rule["resolution"]
    assert r.verdicts["valuation"].status == OK and r.verdicts["debt"].status == BAD   # оба заключения сохранены
    c = company(net_profit={2023: 14, 2024: 12, 2025: 10}, fcf={2025: -5}, div_yield={2025: 18})
    r = orchestrator.decide(c, _verdicts(c, ctx), CFG)
    rules = {k["rule"] for k in r.conflicts}
    assert {"yield_vs_sustainability", "dividend_vs_profit"} <= rules
    assert any("устойчив" in x or "будущие выплаты" in x.lower() for x in r.reasons)


# ---------- журнал и граф ----------

def test_journal_has_real_events_with_rounds_and_time():
    st = run_analysis("Нефть и газ", "sample")
    ev = st["events"]
    for action in ("collect", "check", "request", "refine", "recheck", "decide", "explain"):
        assert any(e["action"] == action for e in ev), action
    rech = next(e for e in ev if e["action"] == "recheck")
    assert rech["round"] == 1 and rech["ticker"] == "ZETA" and rech["duration_ms"] is not None
    assert all({"agent", "ticker", "action", "result", "reason", "request", "round", "time"} <= e.keys() for e in ev)


def test_full_demo_scenario_versions_a_and_b():
    cfg = copy.deepcopy(CFG)
    cfg["feedback"]["max_rounds"] = 0
    a = {r.company.ticker: r.cls for r in run_analysis("Нефть и газ", "sample", cfg)["reports"]}
    b = {r.company.ticker: r.cls for r in run_analysis("Нефть и газ", "sample")["reports"]}
    assert a["ZETA"] == INSUFFICIENT and b["ZETA"] == INCOME
    assert {k: v for k, v in a.items() if k != "ZETA"} == {k: v for k, v in b.items() if k != "ZETA"}


def test_works_without_llm(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setattr(llm, "_dotenv", lambda: {})
    st = run_analysis("Нефть и газ", "sample", use_llm=True)
    assert all(r.explanation["method"] == "template" for r in st["reports"])
    assert all("ключа" in r.explanation["reason"] for r in st["reports"])


# ---------- LLM-аналитик (заглушка API) ----------

@pytest.fixture
def llm_cfg(monkeypatch, tmp_path):
    cfg = copy.deepcopy(CFG)
    cfg["llm"].update({"base_url": "http://llm.test/v1", "model": "test-model"})
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(llm, "_dotenv", lambda: {})
    monkeypatch.setattr(explainer, "CACHE_DIR", tmp_path / "llm_cache")
    return cfg


class FakeResponse:
    def __init__(self, content, status=200):
        self.status_code = status
        self._content = content

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


def fake_llm(monkeypatch, answer_fn):
    calls = []

    def post(url, json=None, timeout=None, headers=None, **kw):
        calls.append(json)
        data = __import__("json").loads(json["messages"][1]["content"])
        return answer_fn(data)
    monkeypatch.setattr(llm.requests, "post", post)
    return calls


def good_answer(data, **override):
    body = {"summary": f"Итог: «{data['class_title']}». Решение основано на проверках агентов.",
            "strengths": ["Долг в норме."], "risks": ["Риски указаны агентами."], "conflicts": [],
            "decision_explanation": f"Программа присвоила класс «{data['class_title']}» по обязательным условиям.",
            "reconsideration_conditions": ["Новая отчётность."], "missing_data": [], "limitations": ["Учебный анализ."],
            "data_request": None}
    body.update(override)
    return FakeResponse(json.dumps(body, ensure_ascii=False))


def report_for(ticker="ALFA"):
    st = run_analysis("Нефть и газ", "sample")
    return next(r for r in st["reports"] if r.company.ticker == ticker), st["medians"]


def test_llm_valid_answer_and_cache(monkeypatch, llm_cfg):
    calls = fake_llm(monkeypatch, good_answer)
    r, med = report_for()
    res = explainer.explain(r, med, llm_cfg, use_llm=True)
    assert res["method"] == "llm" and not res["cached"] and len(calls) == 1
    assert explainer.Explanation.model_validate(res["explanation"])
    again = explainer.explain(r, med, llm_cfg, use_llm=True)
    assert again["cached"] and len(calls) == 1                         # повторного платного запроса нет
    llm_cfg["llm"]["model"] = "other-model"
    explainer.explain(r, med, llm_cfg, use_llm=True)
    assert len(calls) == 2                                              # другая модель — другой ключ кэша


def test_llm_input_is_structured_json(monkeypatch, llm_cfg):
    calls = fake_llm(monkeypatch, good_answer)
    r, med = report_for("GAMA")
    explainer.explain(r, med, llm_cfg, use_llm=True)
    data = json.loads(calls[0]["messages"][1]["content"])
    assert {"company", "ticker", "sector", "metrics", "sector_medians", "agents", "decision_reasons", "conflicts",
            "data_warnings", "class_title", "score", "thresholds"} <= data.keys()
    assert any(k["title"] for k in data["conflicts"])                   # противоречия переданы
    assert calls[0]["response_format"] == {"type": "json_object"}
    assert "max_tokens" not in calls[0]                                    # длина ответа не ограничивается


def test_llm_invented_numbers_rejected(monkeypatch, llm_cfg):
    fake_llm(monkeypatch, lambda d: good_answer(d, summary=f"«{d['class_title']}»: прибыль 987,6 млрд руб."))
    r, med = report_for()
    res = explainer.explain(r, med, llm_cfg, use_llm=True)
    assert res["method"] == "template" and "987,6" in res["reason"].replace(".", ",")


def test_llm_must_match_class(monkeypatch, llm_cfg):
    fake_llm(monkeypatch, lambda d: good_answer(d, summary="Итог: «Отклонить».",
                                                decision_explanation="Акция отклонена."))
    r, med = report_for("ALFA")                                         # на самом деле «Акция дохода»
    res = explainer.explain(r, med, llm_cfg, use_llm=True)
    assert res["method"] == "template" and "класс" in res["reason"]
    assert CLASS_TITLES[INCOME] in res["explanation"]["summary"]


def test_llm_cannot_ignore_critical_risks_or_promise(monkeypatch, llm_cfg):
    fake_llm(monkeypatch, lambda d: good_answer(d, risks=[]))
    r, med = report_for("GAMA")
    assert "рисков пуст" in explainer.explain(r, med, llm_cfg, use_llm=True)["reason"]
    fake_llm(monkeypatch, lambda d: good_answer(d, strengths=["Дивиденды гарантированы, стоит купить."]))
    r, med = report_for("BETA")
    assert "запрещённая" in explainer.explain(r, med, llm_cfg, use_llm=True)["reason"]


def test_llm_bad_json_unavailable_and_no_key(monkeypatch, llm_cfg):
    r, med = report_for()
    fake_llm(monkeypatch, lambda d: FakeResponse("это не JSON"))
    assert "формату" in explainer.explain(r, med, llm_cfg, use_llm=True)["reason"]
    fake_llm(monkeypatch, lambda d: FakeResponse(json.dumps({"summary": "нет обязательных полей"})))
    assert "формату" in explainer.explain(r, med, llm_cfg, use_llm=True)["reason"]

    def down(*a, **k):
        raise requests.ConnectionError("down")
    monkeypatch.setattr(llm.requests, "post", down)
    res = explainer.explain(r, med, llm_cfg, use_llm=True)
    assert res["method"] == "template" and "недоступен" in res["reason"]

    def slow(*a, **k):
        raise requests.Timeout("slow")
    monkeypatch.setattr(llm.requests, "post", slow)
    assert "не ответила" in explainer.explain(r, med, llm_cfg, use_llm=True)["reason"]
    monkeypatch.setattr(llm.requests, "post", lambda *a, **k: FakeResponse("", status=500))
    assert "500" in explainer.explain(r, med, llm_cfg, use_llm=True)["reason"]
    monkeypatch.delenv("LLM_API_KEY")
    res = explainer.explain(r, med, llm_cfg, use_llm=True)
    assert res["method"] == "template" and "нет ключа" in res["reason"]


def test_template_explanation_fallback_content():
    r, med = report_for("GAMA")
    exp = explainer.explain(r, med, CFG, use_llm=False)
    e = explainer.Explanation.model_validate(exp["explanation"])
    assert CLASS_TITLES[REJECT] in e.summary and e.risks and e.conflicts and e.limitations
    st = run_analysis("Нефть и газ", "sample")
    for r in st["reports"]:                                  # шаблон сам проходит проверки, которыми проверяется LLM
        e = explainer.Explanation.model_validate(r.explanation["explanation"])
        assert explainer.validate(e, r, explainer.build_input(r, st["medians"], CFG)) == [], r.company.ticker


def test_template_for_insufficient_data_lists_missing():
    cfg = copy.deepcopy(CFG)
    cfg["feedback"]["max_rounds"] = 0
    st = run_analysis("Нефть и газ", "sample", cfg)
    r = next(r for r in st["reports"] if r.company.ticker == "ZETA")
    e = r.explanation["explanation"]
    assert r.cls == INSUFFICIENT and e["missing_data"] and CLASS_TITLES[INSUFFICIENT] in e["summary"]


def test_llm_data_request_validated_and_limited(monkeypatch, llm_cfg):
    asked = {"n": 0}

    def answer(d):
        asked["n"] += 1
        if d["ticker"] == "ZETA":
            return good_answer(d, data_request={"metric": "dsi", "years": [], "reason": "уточнить индекс"})
        if d["ticker"] == "BETA":
            return good_answer(d, data_request={"metric": "bank_password", "years": [], "reason": "?"})
        return good_answer(d)
    fake_llm(monkeypatch, answer)
    prov = feedback.Providers(dividends=feedback.sample_providers().dividends, dsi=lambda t: 0.7)
    cfg = copy.deepcopy(llm_cfg)
    st = run_analysis("Нефть и газ", "sample", cfg, use_llm=True, providers=prov)
    lines = "\n".join(journal_lines(st))
    assert "Запрос LLM отклонён программной проверкой" in lines             # неизвестный показатель
    assert st["llm_round"] == 1                                             # выполнен ровно один запрос LLM
    zeta = next(r for r in st["reports"] if r.company.ticker == "ZETA")
    assert zeta.company.dsi == 0.7 and zeta.verdicts["dividend"].status == OK  # данные пересчитаны после запроса


def test_zero_net_debt_from_source_is_missing():
    """Смарт-Лаб пишет 0.00 вместо пропуска (реальный случай ROSN за 2025 год): это не «долга нет»."""
    from divagents import collector, metrics
    c = company(net_debt={2024: 3635, 2025: 0.0}, ebitda={2024: 3029, 2025: 2173})
    c.ltm = {"net_debt": 0.0, "ebitda": 2796}
    collector.sanitize(c, CFG)
    info = metrics.nd_ebitda_info(c)
    assert info["kind"] == "ratio" and info["period"] == "2024" and info["value"] == pytest.approx(3635 / 3029)


def test_llm_format_variants_are_accepted(monkeypatch, llm_cfg):
    """Частые отклонения формата у реальных моделей: строка вместо списка, пустой data_request, обёртка, текст вокруг."""
    r, med = report_for("BETA")

    def variant(d):
        body = {"summary": f"Итог: «{d['class_title']}».", "strengths": "Долг в норме.",
                "risks": [{"text": "Оценка выше отрасли."}], "conflicts": None,
                "decision_explanation": [f"Класс «{d['class_title']}»", "по обязательным условиям."],
                "reconsideration_conditions": "Новая отчётность.", "missing_data": [], "limitations": "",
                "data_request": {}}
        return FakeResponse("Вот ответ:\n```json\n" + json.dumps({"explanation": body}, ensure_ascii=False) + "\n```")
    fake_llm(monkeypatch, variant)
    res = explainer.explain(r, med, llm_cfg, use_llm=True)
    assert res["method"] == "llm", res["reason"]
    e = res["explanation"]
    assert e["strengths"] == ["Долг в норме."] and e["risks"] == ["Оценка выше отрасли."] and e["conflicts"] == []
    assert res["data_request"] is None


def test_llm_format_error_names_field_and_saves_raw(monkeypatch, llm_cfg):
    fake_llm(monkeypatch, lambda d: FakeResponse(json.dumps({"summary": "без объяснения решения", "risks": 5})))
    r, med = report_for("BETA")
    res = explainer.explain(r, med, llm_cfg, use_llm=True)
    assert res["method"] == "template"
    assert "decision_explanation" in res["reason"] and "last_error.json" in res["reason"]
    saved = json.loads((explainer.CACHE_DIR / "last_error.json").read_text(encoding="utf-8"))
    assert saved["ticker"] == "BETA" and json.loads(saved["raw_response"])["summary"] == "без объяснения решения"


def test_forbidden_phrases_respect_negation():
    """Реальный случай: модель написала «а не на гарантиях» — это допустимое отрицание, а не обещание."""
    allowed = ["Прогнозы прибыли основаны на расчётах, а не на гарантиях.", "Дивиденды не гарантированы.",
               "Это не является рекомендацией купить или продать акцию.", "Никаких гарантий выплат нет."]
    banned = ["Дивиденды гарантированы.", "Компания гарантирует выплату.", "Стоит купить акцию.", "Цена вырастет.",
              "Не всё плохо: дивиденды гарантированы.", "Долг не высокий, поэтому выплата гарантирована."]
    assert [t for t in allowed if explainer.forbidden_phrases(t)] == []
    assert [t for t in banned if not explainer.forbidden_phrases(t)] == []


def test_llm_proxy_setting(monkeypatch, llm_cfg):
    """Реальный случай: внутренний сервер LLM недоступен через корпоративный прокси из HTTP_PROXY."""
    seen = {}

    def post(url, json=None, timeout=None, headers=None, **kw):
        seen["proxies"] = kw.get("proxies", "не передан")
        return FakeResponse("{}")
    monkeypatch.setattr(llm.requests, "post", post)
    monkeypatch.setenv("HTTP_PROXY", "http://corp-proxy:8080")
    msgs = [{"role": "user", "content": "x"}]
    llm_cfg["llm"]["proxy"] = "none"
    llm.chat(msgs, llm_cfg)
    assert seen["proxies"] == {"http": None, "https": None}               # прокси окружения отключён
    assert llm.route(llm.settings(llm_cfg)) == "напрямую"
    llm_cfg["llm"]["proxy"] = "system"
    llm.chat(msgs, llm_cfg)
    assert seen["proxies"] == "не передан"                                 # как раньше: решает окружение
    assert "corp-proxy" in llm.route(llm.settings(llm_cfg))
    llm_cfg["llm"]["proxy"] = "http://other:3128"
    llm.chat(msgs, llm_cfg)
    assert seen["proxies"] == {"http": "http://other:3128", "https": "http://other:3128"}


def test_llm_empty_answer_explains_reason(monkeypatch, llm_cfg):
    """Реальный случай: «думающая» модель израсходовала лимит токенов на рассуждения и вернула пустой content."""
    class Resp:
        status_code = 200
        text = '{"choices":[{"finish_reason":"length","message":{"content":"","reasoning_content":"думаю..."}}]}'

        def json(self):
            return __import__("json").loads(self.text)
    sent = {}

    def post(url, json=None, **kw):
        sent.update(json)
        return Resp()
    monkeypatch.setattr(llm.requests, "post", post)
    llm_cfg["llm"].update({"extra_body": {"chat_template_kwargs": {"enable_thinking": False}}, "json_mode": False})
    with pytest.raises(llm.LLMError) as e:
        llm.chat([{"role": "user", "content": "x"}], llm_cfg, json_mode=True)
    assert e.value.kind == "bad_response" and "finish_reason=length" in str(e.value)
    assert "рассуждения" in str(e.value) and "extra_body" in str(e.value) and "reasoning_content" in e.value.raw
    assert sent["chat_template_kwargs"] == {"enable_thinking": False}     # extra_body передан серверу
    assert "response_format" not in sent                                   # json_mode: false
