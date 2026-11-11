"""Граф LangGraph: сборщик -> фильтр -> агенты проверок параллельно -> главный агент."""
from __future__ import annotations

from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph

from . import collector, orchestrator, report
from .agents import CHECKS, ORDER, filter as filter_agent
from .config import load_config
from .metrics import sector_medians
from .models import BAD, CompanyData, Report


def _merge(a: dict, b: dict) -> dict:
    """Объединяет вердикты параллельных агентов: {тикер: {агент: Verdict}}."""
    out = {t: dict(v) for t, v in a.items()}
    for t, v in b.items():
        out.setdefault(t, {}).update(v)
    return out


class State(TypedDict, total=False):
    sector: str
    source: str                 # sample / live
    config: dict
    use_llm: bool
    companies: list[CompanyData]
    medians: dict
    verdicts: Annotated[dict, _merge]
    reports: list[Report]
    log: Annotated[list, lambda a, b: a + b]


def collect_node(state: State) -> dict:
    """Агент-сборщик: данные по компаниям отрасли и медианы отрасли."""
    log: list[str] = []
    companies = collector.collect(state["sector"], state["source"], state["config"], log.append)
    log.append(f"Сборщик: компаний {len(companies)}")
    return {"companies": companies, "medians": sector_medians(companies), "log": log}


def filter_node(state: State) -> dict:
    """Фильтр «плохих» акций по всем компаниям."""
    ctx = {"config": state["config"], "medians": state["medians"]}
    verdicts = {c.ticker: {"filter": filter_agent.run(c, ctx)} for c in state["companies"]}
    dropped = sum(1 for v in verdicts.values() if v["filter"].status == BAD)
    return {"verdicts": verdicts, "log": [f"Фильтр: отсеяно {dropped}"]}


def _check_node(name: str):
    """Создаёт узел агента проверки. Отсеянные фильтром компании агент не разбирает."""
    def node(state: State) -> dict:
        ctx = {"config": state["config"], "medians": state["medians"], "use_llm": state.get("use_llm", False)}
        passed = [c for c in state["companies"] if state["verdicts"][c.ticker]["filter"].status != BAD]
        return {"verdicts": {c.ticker: {name: CHECKS[name](c, ctx)} for c in passed},
                "log": [f"Агент {name}: проверено {len(passed)}"]}
    return node


def decide_node(state: State) -> dict:
    """Главный агент: класс каждой акции, рейтинг и пояснения."""
    ordered = {c.ticker: {a: state["verdicts"][c.ticker][a] for a in ORDER if a in state["verdicts"][c.ticker]}
               for c in state["companies"]}
    reports = [orchestrator.decide(c, ordered[c.ticker]) for c in state["companies"]]
    reports = orchestrator.rank(reports, state["config"]["selection"]["top_per_sector"])
    for r in reports:
        r.summary = report.summarize(r, state.get("use_llm", False))
    return {"reports": reports, "log": ["Главный агент: рейтинг готов"]}


def build_graph():
    """Собирает и компилирует граф."""
    g = StateGraph(State)
    g.add_node("collect", collect_node)
    g.add_node("filter", filter_node)
    g.add_node("decide", decide_node)
    g.add_edge(START, "collect")
    g.add_edge("collect", "filter")
    for name in CHECKS:
        g.add_node(name, _check_node(name))
        g.add_edge("filter", name)
    g.add_edge(list(CHECKS), "decide")
    g.add_edge("decide", END)
    return g.compile()


def run_analysis(sector: str, source: str = "sample", config: dict | None = None, use_llm: bool = False) -> State:
    """Запускает анализ отрасли и возвращает итоговое состояние (reports, medians, log)."""
    return build_graph().invoke({"sector": sector, "source": source, "config": config or load_config(),
                                 "use_llm": use_llm, "verdicts": {}, "log": []})
