"""Граф LangGraph с обратной связью между агентами.

    START → collect → filter → [debt | efficiency | dividend | valuation | forward | text] → review
    review ──(есть новые допустимые запросы и раундов < feedback.max_rounds)──→ refine → recheck → review
    review ──(иначе)──→ decide → explain
    explain ──(LLM запросил допустимые данные и запросов < llm.max_data_requests)──→ refine → … → decide
    explain ──(иначе)──→ END

- review    — координатор: собирает запросы агентов, проверяет их по белому списку, убирает повторы;
- refine    — сборщик выполняет запросы через разрешённые альтернативные источники;
- recheck   — повторно запускаются только агенты, зависящие от изменённых показателей;
- decide    — главный агент: класс, противоречия, рейтинг;
- explain   — LLM-аналитик (или шаблон): объяснение решения.
Повторный одинаковый запрос не выполняется, число раундов ограничено — бесконечный цикл невозможен.
"""
from __future__ import annotations

import copy
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph

from . import collector, explainer, feedback, orchestrator, report
from .agents import CHECKS, ORDER, TITLES, filter as filter_agent
from .config import load_config
from .journal import event, render
from .metrics import sector_medians
from .models import BAD, CLASS_TITLES, MISSING, STATUS_TITLES, CompanyData, Report, Verdict
from .sources import sample


def _merge(a: dict, b: dict) -> dict:
    """Объединяет вердикты агентов: {тикер: {агент: Verdict}}. Новый вердикт заменяет старый."""
    out = {t: dict(v) for t, v in a.items()}
    for t, v in b.items():
        out.setdefault(t, {}).update(v)
    return out


def _add(a: list, b: list) -> list:
    return a + b


class State(TypedDict, total=False):
    sector: str
    source: str                 # sample / live / snapshot
    config: dict
    use_llm: bool
    refresh: bool               # live: не брать кэш, собрать заново
    save_snapshot: bool         # live: сохранить снимок для демонстрации без интернета
    as_of_year: int | None      # год анализа (в демо фиксирован)
    providers: feedback.Providers
    preset: list[CompanyData] | None  # готовые данные вместо сборщика (эксперименты, тесты)
    tickers: list[str] | None   # анализировать только эти компании (медианы — по всей отрасли)
    companies: list[CompanyData]
    medians: dict
    verdicts: Annotated[dict, _merge]
    reports: list[Report]
    round: int                  # раунд перепроверки по запросам агентов
    llm_round: int              # число выполненных запросов LLM-аналитика
    pending: list               # запросы, которые сейчас выполнит сборщик
    attempted: list             # ключи уже выполненных запросов
    rerun: dict                 # {тикер: [агенты]} для повторной проверки
    feedback: Annotated[list, _add]   # результаты уточнений
    events: Annotated[list, _add]     # журнал взаимодействия (journal.event)
    log: Annotated[list, _add]        # краткий журнал строками


def safe_run(name: str, fn, c: CompanyData, ctx: dict) -> Verdict:
    """Запускает агента. Ошибка агента не роняет анализ: она превращается в заключение «недостаточно данных»."""
    try:
        return fn(c, ctx)
    except Exception as e:  # noqa: BLE001 — любая ошибка агента должна попасть в отчёт, а не уронить граф
        return Verdict(name, MISSING, "Ошибка агента",
                       f"Агент «{TITLES.get(name, name)}» завершился с ошибкой: {type(e).__name__}: {e}. "
                       "Заключение не получено.", {"error": f"{type(e).__name__}: {e}"},
                       [f"заключение агента «{TITLES.get(name, name)}»"])


def _ctx(state: State) -> dict:
    return {"config": state["config"], "medians": state["medians"], "use_llm": state.get("use_llm", False),
            "as_of_year": state.get("as_of_year")}


def _check_event(v: Verdict, ticker: str, round_no: int, started: float, action: str = "check") -> dict:
    return event(v.agent, action, f"{v.title}.", ticker, reason=v.details[:300], round_no=round_no,
                 started=started, status=v.status)


def collect_node(state: State) -> dict:
    """Агент-сборщик: данные по компаниям отрасли и медианы отрасли."""
    log: list[str] = []
    t0 = time.perf_counter()
    if state.get("preset") is not None:
        companies = [collector.sanitize(copy.deepcopy(c), state["config"]) for c in state["preset"]]
        log.append(f"Сборщик: использованы подготовленные данные ({len(companies)} компаний)")
    else:
        companies = collector.collect(state["sector"], state["source"], state["config"], log.append,
                                      refresh=state.get("refresh", False),
                                      save_snapshot=state.get("save_snapshot", False))
    min_n = state["config"].get("medians", {}).get("min_companies", 3)
    medians = sector_medians(companies, min_companies=min_n)
    if state.get("tickers"):
        companies = [c for c in companies if c.ticker in state["tickers"]]
        log.append(f"Сборщик: выбрано компаний {len(companies)}; медианы посчитаны по всей отрасли")
    events = [event("collector", "collect", s.removeprefix("Сборщик: "), started=t0) for s in log]
    for c in companies:
        bad = {k: v for k, v in c.sources.items() if v != "ok"}
        events.append(event("collector", "collect", f"Получены данные компании: показателей {len(c.fin)}.", c.ticker,
                            reason="; ".join(f"{k}: {v}" for k, v in bad.items())[:300]))
        for k in c.conflicts:
            events.append(event("collector", "conflict", "Источники расходятся.", c.ticker, reason=k["note"]))
    log.append(f"Сборщик: компаний {len(companies)}")
    few = [m for m, n in medians["_counts"].items() if 0 < n < min_n]
    if few:
        log.append(f"Сборщик: медианы {', '.join(few)} не посчитаны — сопоставимых компаний меньше {min_n}")
    return {"companies": companies, "medians": medians, "log": log, "events": events}


def filter_node(state: State) -> dict:
    """Фильтр «плохих» акций по всем компаниям."""
    ctx, verdicts, events = _ctx(state), {}, []
    for c in state["companies"]:
        t0 = time.perf_counter()
        v = safe_run("filter", filter_agent.run, c, ctx)
        verdicts[c.ticker] = {"filter": v}
        events.append(_check_event(v, c.ticker, 0, t0))
    dropped = sum(1 for v in verdicts.values() if v["filter"].status == BAD)
    return {"verdicts": verdicts, "log": [f"Фильтр: отсеяно {dropped}"], "events": events}


def _passed(state: State) -> list[CompanyData]:
    return [c for c in state["companies"] if state["verdicts"][c.ticker]["filter"].status != BAD]


def _check_node(name: str):
    """Создаёт узел агента проверки. Отсеянные фильтром компании агент не разбирает."""
    def node(state: State) -> dict:
        ctx, out, events = _ctx(state), {}, []
        for c in _passed(state):
            t0 = time.perf_counter()
            v = safe_run(name, CHECKS[name], c, ctx)
            out[c.ticker] = {name: v}
            events.append(_check_event(v, c.ticker, 0, t0))
        errors = sum(1 for v in out.values() if "error" in v[name].values)
        return {"verdicts": out, "events": events,
                "log": [f"Агент {name}: проверено {len(out)}" + (f", ошибок {errors}" if errors else "")]}
    return node


def review_node(state: State) -> dict:
    """Координатор: собирает запросы агентов, отбрасывает недопустимые и уже выполненные."""
    attempted = set(state.get("attempted", []))
    pending, events, seen = [], [], set()
    for c in _passed(state):
        for v in state["verdicts"][c.ticker].values():
            for r in v.requests:
                key = feedback.request_key(r)
                if key in attempted or key in seen:
                    continue
                seen.add(key)
                err = feedback.validate(r)
                if err:
                    events.append(event(r.get("agent", "?"), "reject_request", "Запрос отклонён координатором.",
                                        c.ticker, reason=err, round_no=state.get("round", 0)))
                    continue
                pending.append(r)
    limit = state["config"].get("feedback", {}).get("max_rounds", 2)
    if pending and state.get("round", 0) >= limit:
        events.append(event("review", "limit", f"Лимит раундов перепроверки ({limit}) исчерпан, "
                            f"запросов не выполнено: {len(pending)}.", round_no=state.get("round", 0)))
        pending = []
    for r in pending:
        events.append(event(r["agent"], "request", "Запрошено уточнение.", r["ticker"], request=feedback.describe(r),
                            target="collector", round_no=state.get("round", 0) + 1))
    return {"pending": pending, "events": events}


def route_review(state: State) -> str:
    return "refine" if state.get("pending") else "decide"


def refine_node(state: State) -> dict:
    """Сборщик выполняет запросы через разрешённые альтернативные источники."""
    pending = state["pending"]
    from_llm = all(r["agent"] == "explainer" for r in pending)
    round_no = state.get("round", 0) + (0 if from_llm else 1)
    by_ticker: dict[str, list] = {}
    for r in pending:
        by_ticker.setdefault(r["ticker"], []).append(r)
    companies = {c.ticker: c for c in state["companies"]}
    events, results, rerun = [], [], {}
    for ticker, reqs in by_ticker.items():
        c = companies[ticker]
        t0 = time.perf_counter()
        res = feedback.fulfil(c, reqs, state["providers"], state["config"])
        collector.sanitize(c, state["config"])                       # пересчёт производных (DSI, FCF)
        for x in res:
            ok = x["status"] == "resolved"
            events.append(event("collector", "refine",
                                "Получены дополнительные сведения." if ok else "Уточнить не удалось.", ticker,
                                reason=x["note"], request=feedback.describe(x["request"]), round_no=round_no,
                                started=t0))
        results += [{**x, "round": round_no} for x in res]
        agents = feedback.agents_to_rerun(res)
        if agents:
            rerun[ticker] = sorted(agents, key=ORDER.index)
    min_n = state["config"].get("medians", {}).get("min_companies", 3)
    return {"attempted": list(state.get("attempted", [])) + [feedback.request_key(r) for r in pending],
            "pending": [], "rerun": rerun, "feedback": results, "events": events,
            "round": round_no, "llm_round": state.get("llm_round", 0) + (1 if from_llm else 0),
            "medians": sector_medians(state["companies"], min_companies=min_n),
            "log": [f"Сборщик: раунд уточнения {round_no}, запросов {len(pending)}, "
                    f"успешно {sum(x['status'] == 'resolved' for x in results)}"]}


def recheck_node(state: State) -> dict:
    """Повторно запускаются только агенты, которые зависят от новых данных."""
    ctx, out, events = _ctx(state), {}, []
    companies = {c.ticker: c for c in state["companies"]}
    runners = {"filter": filter_agent.run, **CHECKS}
    for ticker, agents in state.get("rerun", {}).items():
        for name in agents:
            if name != "filter" and state["verdicts"][ticker]["filter"].status == BAD:
                continue
            before = state["verdicts"][ticker].get(name)
            t0 = time.perf_counter()
            v = safe_run(name, runners[name], companies[ticker], ctx)
            out.setdefault(ticker, {})[name] = v
            was = STATUS_TITLES.get(before.status, before.status) if before else "нет заключения"
            events.append(event(name, "recheck", f"Выполнен повторный анализ: {was} → "
                                f"{STATUS_TITLES.get(v.status, v.status)} ({v.title}).", ticker,
                                reason=v.details[:300], round_no=state.get("round", 0), started=t0,
                                status=v.status))
    return {"verdicts": out, "events": events, "rerun": {}}


def decide_node(state: State) -> dict:
    """Главный агент: класс каждой акции, противоречия, рейтинг."""
    cfg = state["config"]
    ordered = {c.ticker: {a: state["verdicts"][c.ticker][a] for a in ORDER if a in state["verdicts"][c.ticker]}
               for c in state["companies"]}
    events = []
    reports = []
    for c in state["companies"]:
        t0 = time.perf_counter()
        r = orchestrator.decide(c, ordered[c.ticker], cfg)
        reports.append(r)
        for k in r.conflicts:
            events.append(event("main", "conflict", f"{k['title']} — {k['status']}.", c.ticker,
                                reason=k["resolution"], round_no=state.get("round", 0)))
        events.append(event("main", "decide", f"Сформировано итоговое заключение: «{CLASS_TITLES[r.cls]}».",
                            c.ticker, reason=r.reason, round_no=state.get("round", 0), started=t0))
    reports = orchestrator.rank(reports, cfg["selection"]["top_per_sector"])
    for r in reports:
        r.summary = report.summarize(r)
    return {"reports": reports, "log": ["Главный агент: рейтинг готов"], "events": events}


def explain_node(state: State) -> dict:
    """LLM-аналитик (или шаблон) объясняет каждое решение. Может один раз запросить данные."""
    cfg, events, pending = state["config"], [], []
    attempted = set(state.get("attempted", []))
    limit = cfg.get("llm", {}).get("max_data_requests", 1)
    use_llm = state.get("use_llm", False)

    def one(r):
        t0 = time.perf_counter()
        return explainer.explain(r, state["medians"], cfg, use_llm), t0

    workers = max(1, int(cfg.get("llm", {}).get("parallel", 4))) if use_llm else 1
    with ThreadPoolExecutor(max_workers=workers) as pool:          # порядок результатов = порядок отчётов
        results = list(pool.map(one, state["reports"]))
    for r, (res, t0) in zip(state["reports"], results):
        r.explanation = res
        how = "LLM" if res["method"] == "llm" else "шаблон"
        events.append(event("explainer", "explain", f"Объяснение сформировано ({how}"
                            + (", из кэша" if res.get("cached") else "") + ").", r.company.ticker,
                            reason=res["reason"], started=t0))
        dr = res.get("data_request")
        if dr:
            req = dr["request"]
            if dr["error"]:
                events.append(event("explainer", "reject_request", "Запрос LLM отклонён программной проверкой.",
                                    r.company.ticker, reason=dr["error"], request=str(req)))
            elif feedback.request_key(req) in attempted:
                continue
            elif state.get("llm_round", 0) >= limit:
                events.append(event("explainer", "limit", f"Лимит запросов LLM ({limit}) исчерпан.", r.company.ticker,
                                    request=feedback.describe(req)))
            else:
                pending.append(req)
                events.append(event("explainer", "request", "Запрошено уточнение.", r.company.ticker,
                                    request=feedback.describe(req), target="collector"))
    return {"pending": pending, "events": events, "reports": state["reports"]}


def route_explain(state: State) -> str:
    return "refine" if state.get("pending") else END


def build_graph(checks: dict | None = None):
    """Собирает и компилирует граф. checks — какие агенты проверок включить (по умолчанию все)."""
    g = StateGraph(State)
    for name, fn in (("collect", collect_node), ("filter", filter_node), ("review", review_node),
                     ("refine", refine_node), ("recheck", recheck_node), ("decide", decide_node),
                     ("explain", explain_node)):
        g.add_node(name, fn)
    g.add_edge(START, "collect")
    g.add_edge("collect", "filter")
    names = list(checks if checks is not None else CHECKS)
    for name in names:
        g.add_node(name, _check_node(name))
        g.add_edge("filter", name)
    g.add_edge(names or ["filter"], "review")
    g.add_conditional_edges("review", route_review, {"refine": "refine", "decide": "decide"})
    g.add_edge("refine", "recheck")
    g.add_edge("recheck", "review")
    g.add_edge("decide", "explain")
    g.add_conditional_edges("explain", route_explain, {"refine": "refine", END: END})
    return g.compile()


def _initial(sector, source, config, use_llm, refresh, save_snapshot, providers, companies, tickers) -> dict:
    cfg = config or load_config()
    state = {"sector": sector, "source": source, "config": cfg, "use_llm": use_llm, "refresh": refresh,
             "save_snapshot": save_snapshot, "as_of_year": sample.AS_OF_YEAR if source == "sample" else None,
             "providers": providers or feedback.providers_for(source, cfg), "verdicts": {}, "log": [],
             "events": [], "feedback": [], "round": 0, "llm_round": 0, "attempted": [], "pending": [],
             "tickers": list(tickers) if tickers else None}
    if companies is not None:
        state["preset"] = companies
    return state


def run_analysis(sector: str, source: str = "sample", config: dict | None = None, use_llm: bool = False,
                 refresh: bool = False, save_snapshot: bool = False, checks: dict | None = None,
                 providers: feedback.Providers | None = None, companies: list[CompanyData] | None = None,
                 tickers: list[str] | None = None) -> State:
    """Запускает анализ отрасли и возвращает итоговое состояние (reports, medians, events, log, feedback).

    providers — альтернативные источники для уточнений (по умолчанию — по режиму данных);
    companies — готовые данные вместо сборщика (для экспериментов и тестов);
    tickers   — анализировать только эти компании отрасли.
    """
    state = _initial(sector, source, config, use_llm, refresh, save_snapshot, providers, companies, tickers)
    return build_graph(checks).invoke(state, {"recursion_limit": 100})


NODE_TITLES = {"collect": "Сборщик собрал данные", "filter": "Фильтр проверил компании",
               "debt": "Долговой агент завершил проверку", "efficiency": "Агент эффективности завершил проверку",
               "dividend": "Дивидендный агент завершил проверку", "valuation": "Стоимостной агент завершил проверку",
               "forward": "Форвардный агент завершил проверку", "text": "Текстовый агент завершил проверку",
               "review": "Координатор собрал запросы агентов", "refine": "Сборщик выполнил уточнения",
               "recheck": "Агенты перепроверили компании", "decide": "Главный агент принял решения",
               "explain": "Объяснения сформированы"}


def stream_analysis(sector: str, source: str = "sample", config: dict | None = None, use_llm: bool = False,
                    refresh: bool = False, tickers: list[str] | None = None):
    """То же, что run_analysis, но по шагам: выдаёт ('step', узел, обновление) и в конце ('done', None, состояние)."""
    state = _initial(sector, source, config, use_llm, refresh, False, None, None, tickers)
    final = None
    for mode, chunk in build_graph().stream(state, {"recursion_limit": 100}, stream_mode=["updates", "values"]):
        if mode == "updates":
            for node, update in chunk.items():
                yield "step", node, update or {}
        else:
            final = chunk
    yield "done", None, final


def journal_lines(state: State, ticker: str | None = None) -> list[str]:
    """Журнал взаимодействия строками."""
    return [render(e) for e in state.get("events", []) if ticker is None or e.get("ticker") in ("", ticker)]
