"""Тесты интерфейса Streamlit (встроенный AppTest, без браузера). LLM — заглушка."""
import json
from pathlib import Path

from streamlit.testing.v1 import AppTest

from divagents import explainer, llm

APP = str(Path(__file__).resolve().parent.parent / "app.py")


class FakeResponse:
    status_code = 200

    def __init__(self, content):
        self._content = content

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


def _setup_llm(monkeypatch, tmp_path, answer):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "http://llm.test/v1")
    monkeypatch.setenv("LLM_MODEL", "mock")
    monkeypatch.setattr(explainer, "CACHE_DIR", tmp_path / "llm_cache")
    calls = []

    def post(url, json=None, timeout=None, headers=None, **kw):
        data = __import__("json").loads(json["messages"][1]["content"])   # только запросы LLM-аналитика
        calls.append(data["ticker"])
        return answer(data)
    monkeypatch.setattr(llm.requests, "post", post)
    return calls


def _good(d):
    return FakeResponse(json.dumps({
        "summary": f"Итог: «{d['class_title']}».", "strengths": ["Долг в норме."], "risks": ["Есть замечания агентов."],
        "conflicts": [], "decision_explanation": f"Класс «{d['class_title']}» по обязательным условиям.",
        "reconsideration_conditions": [], "missing_data": [], "limitations": ["Учебный анализ."],
        "data_request": None}, ensure_ascii=False))


def _ai_expanders(at):
    return [e for e in at.expander if e.label == "Объяснение решения с помощью ИИ"]


def test_llm_explanations_generated_automatically(monkeypatch, tmp_path):
    calls = _setup_llm(monkeypatch, tmp_path, _good)
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    assert not at.exception
    assert not [b for b in at.button if b.key and b.key.startswith("gen_")]          # кнопки генерации нет
    assert sorted(calls) == sorted(["ALFA", "BETA", "ZETA", "DELT", "GAMA", "EPSI"])  # все — при анализе
    assert len(_ai_expanders(at)) == 1                                                # блок не дублируется
    assert any("Способ: LLM" in c.value for c in at.caption)
    at.button(key="row_GAMA").click().run()                                           # другая компания
    assert len(calls) == 6 and len(_ai_expanders(at)) == 1 and not at.exception
    at.button(key="run").click().run()                                                # повторный запуск — кэш
    assert len(calls) == 6 and any("из кэша" in c.value for c in at.caption)


def test_llm_failure_falls_back_to_template(monkeypatch, tmp_path):
    _setup_llm(monkeypatch, tmp_path, lambda d: FakeResponse("не JSON"))
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    assert not at.exception and len(_ai_expanders(at)) == 1
    assert any("шаблон без LLM" in c.value and "формату" in c.value for c in at.caption)


def test_without_llm_template_and_no_requests(monkeypatch, tmp_path):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setattr(llm, "_dotenv", lambda: {})
    monkeypatch.setattr(llm.requests, "post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("запрос к LLM")))
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    assert not at.exception and any("шаблон без LLM" in c.value for c in at.caption)
