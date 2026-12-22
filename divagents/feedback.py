"""Обратная связь между агентами: структурированные запросы на уточнение и их выполнение сборщиком.

Как это работает:
1. Аналитический агент, обнаружив пропуск обязательного показателя или противоречие источников,
   кладёт в своё заключение запрос: {agent, ticker, metric, kind, years, reason}.
2. Узел review графа собирает запросы, проверяет их по белому списку (validate) и отбрасывает уже
   выполненные. Если запросы есть и лимит раундов (feedback.max_rounds) не исчерпан — граф идёт к сборщику.
3. Сборщик (fulfil) обращается к доступному альтернативному источнику и обновляет данные компании.
4. Повторно запускаются только агенты, которые зависят от изменённых показателей (DEPENDENTS).
5. Если уточнить не удалось, агент сообщает о нехватке данных, а главный агент — «Недостаточно данных».

Обращаться можно только к источникам из Providers: произвольные адреса и действия запрещены.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import pandas as pd

from .config import ROOT
from .models import UNITS, CompanyData, finite

# Белый список: какие показатели можно запрашивать и что это такое.
ALLOWED = {
    "dps": "дивиденд на акцию по отчётным годам",
    "dsi": "индекс стабильности дивидендов",
    "avg_turnover_mln": "средний дневной оборот торгов",
    "price": "цена акции",
    "free_float": "доля акций в свободном обращении",
    "net_profit": "чистая прибыль",
    "net_debt": "чистый долг",
    "ebitda": "EBITDA",
    "assets": "активы",
    "net_assets": "собственный капитал",
}
KINDS = {"missing": "нет данных", "conflict": "противоречие источников"}

# Какие агенты нужно перезапустить, если изменился показатель.
DEPENDENTS = {
    "dps": ("dividend", "forward"),
    "dsi": ("dividend",),
    "avg_turnover_mln": ("filter",),
    "price": ("filter",),
    "free_float": ("filter",),
    "net_profit": ("filter", "efficiency", "dividend", "forward"),
    "net_debt": ("debt", "dividend"),
    "ebitda": ("filter", "debt", "dividend"),
    "assets": ("debt", "efficiency"),
    "net_assets": ("filter", "debt", "efficiency"),
}

# Почему для этих показателей нет альтернативного источника (честный ответ сборщика).
NO_ALTERNATIVE = {
    "free_float": "кроме Смарт-Лаба, свободно доступного источника free-float нет",
    "net_profit": "другой доступный источник — отчётность РСБУ, она несопоставима с МСФО",
    "net_debt": "другой доступный источник — отчётность РСБУ, она несопоставима с МСФО",
    "ebitda": "EBITDA есть только в данных Смарт-Лаба по МСФО",
    "assets": "другой доступный источник — отчётность РСБУ, она несопоставима с МСФО",
    "net_assets": "другой доступный источник — отчётность РСБУ, она несопоставима с МСФО",
}


def make_request(agent: str, ticker: str, metric: str, kind: str, reason: str, years=()) -> dict:
    """Структурированный запрос агента к сборщику."""
    return {"agent": agent, "ticker": ticker, "metric": metric, "kind": kind,
            "years": sorted({int(y) for y in years}), "reason": reason}


def request_key(r: dict) -> str:
    """Ключ запроса: одинаковые запросы второй раз не выполняются."""
    return f"{r['ticker']}|{r['metric']}|{r['kind']}|{','.join(map(str, r.get('years', [])))}"


def validate(r: dict) -> str | None:
    """Проверяет запрос по белому списку. Возвращает текст ошибки или None, если запрос допустим."""
    if not isinstance(r, dict):
        return "запрос должен быть словарём"
    if not r.get("ticker"):
        return "не указан тикер"
    if r.get("metric") not in ALLOWED:
        return f"показатель «{r.get('metric')}» не входит в белый список"
    if r.get("kind") not in KINDS:
        return f"тип запроса «{r.get('kind')}» не поддерживается"
    years = r.get("years", [])
    if not isinstance(years, list) or any(not isinstance(y, int) or not 1990 <= y <= 2100 for y in years):
        return "годы должны быть списком целых чисел 1990–2100"
    if len(years) > 10:
        return "слишком много лет в одном запросе"
    return None


def describe(r: dict) -> str:
    """Запрос по-русски для журнала."""
    years = f" за {', '.join(map(str, r['years']))}" if r.get("years") else ""
    return f"{ALLOWED.get(r['metric'], r['metric'])}{years} ({KINDS.get(r['kind'], r['kind'])}): {r['reason']}"


@dataclass
class Providers:
    """Разрешённые альтернативные источники. Каждый — функция от тикера; None — источника нет."""

    dividends: Callable[[str], list[dict]] | None = None   # список выплат {record_date, period, fiscal_year, value}
    market: Callable[[str], dict] | None = None            # {'price', 'avg_turnover_mln'}
    dsi: Callable[[str], float | None] | None = None       # DSI «Доходъ»
    dividends_name: str = "Смарт-Лаб, страница дивидендов"
    calls: int = 0                                         # сколько обращений к источникам сделано


def live_providers(cfg: dict) -> Providers:
    """Реальные альтернативные источники."""
    from .sources import dohod, moex_iss, smartlab
    pause = cfg["sources"]["pause_sec"]
    table: dict = {}

    def dsi(ticker: str) -> float | None:
        if not table:
            table.update(dohod.fetch_table(pause))
        return table.get(ticker, {}).get("dsi")
    return Providers(dividends=lambda t: smartlab.fetch_dividends(t, pause), market=moex_iss.fetch_market, dsi=dsi)


def sample_providers() -> Providers:
    """Демо-режим: второй вымышленный источник выплат из data/sample/alt_dividends.csv."""
    path = ROOT / "data" / "sample" / "alt_dividends.csv"
    df = pd.read_csv(path) if path.exists() else pd.DataFrame(columns=["ticker", "record_date", "period", "value"])

    def dividends(ticker: str) -> list[dict]:
        from .sources.smartlab import _fiscal_year
        rows = df[df["ticker"] == ticker].to_dict("records")
        return [{"record_date": r["record_date"], "period": r["period"], "fiscal_year": _fiscal_year(r["period"]),
                 "value": float(r["value"])} for r in rows]
    return Providers(dividends=dividends, dividends_name="Демо-источник выплат (вымышленный)")


def providers_for(source: str, cfg: dict) -> Providers:
    if source == "sample":
        return sample_providers()
    return live_providers(cfg)        # live и snapshot: уточняем по реальным источникам, если есть интернет


def _call(providers: Providers, fn, ticker: str):
    providers.calls += 1
    return fn(ticker)


def _fulfil_dps(c: CompanyData, reqs: list[dict], providers: Providers, cfg: dict) -> list[dict]:
    """Дивиденды: альтернативный источник — список отдельных выплат с периодом, за который начислены."""
    from .sources.smartlab import sum_by
    out = []
    if providers.dividends is None:
        return [{"request": r, "status": "unresolved", "changed": [],
                 "note": "альтернативного источника выплат нет"} for r in reqs]
    try:
        payments = _call(providers, providers.dividends, c.ticker)
    except Exception as e:  # noqa: BLE001
        return [{"request": r, "status": "unresolved", "changed": [],
                 "note": f"{providers.dividends_name} недоступен: {e}"} for r in reqs]
    if not payments:
        return [{"request": r, "status": "unresolved", "changed": [],
                 "note": f"{providers.dividends_name}: выплат не найдено"} for r in reqs]
    fy, cal = sum_by(payments, "fiscal_year"), sum_by(payments, "record_year")
    covered = range(min(fy), max(fy) + 1)
    name = providers.dividends_name
    c.other_dividends[f"{name} (по отчётному году)"] = fy
    c.other_dividends[f"{name} (по году отсечки)"] = cal
    tol = cfg["crosscheck"]["tolerance"]
    for r in reqs:
        notes, changed, ok = [], [], True
        for y in r["years"]:
            alt = fy.get(y, 0.0 if y in covered else None)
            n_pay = sum(1 for p in payments if p["fiscal_year"] == y)
            if r["kind"] == "missing":
                if alt is None:
                    ok = False
                    notes.append(f"{y}: во втором источнике тоже нет данных")
                    continue
                c.fin.setdefault("dps", {})[y] = alt
                c.meta.setdefault("dps_refined", {"source": name, "unit": UNITS["dps"], "period": "отчётный год",
                                                  "years": []})["years"].append(y)
                changed.append("dps")
                notes.append(f"{y}: {alt:g} руб. по {n_pay} выплатам" if alt else
                             f"{y}: выплат не было (подтверждено вторым источником)")
            else:                                         # conflict: сверяем на одинаковой основе — отчётный год
                conflict = next((k for k in c.conflicts if k["metric"] == "dps" and k["year"] == y), None)
                prim = finite(c.fin.get("dps", {}).get(y))
                if alt is None or prim is None:
                    ok = False
                    status, note = "unresolved", f"{y}: сверить по отдельным выплатам не удалось — нет данных"
                elif abs(prim - alt) <= tol * max(prim, alt, 1e-9):
                    other_note = ""
                    if conflict:
                        src = next((s for s in conflict["values"] if not s.startswith("Смарт-Лаб (отчётность")), "")
                        # Ряд другого источника по календарным годам (сохранён сборщиком).
                        series = next((v for k, v in c.other_dividends.items()
                                       if src.strip("«»") in k and not k.startswith(name)), {})
                        match = [cy for cy in (y, y + 1) if cy in cal and cy in series
                                 and abs(cal[cy] - series[cy]) <= tol * max(series[cy], 1e-9)]
                        if match:
                            cy = match[0]
                            other_note = (f"; выплаты с отсечкой в {cy} году в сумме {cal[cy]:g} руб. совпадают "
                                          f"с {src} ({series[cy]:g} руб.) — он группирует выплаты по календарному "
                                          "году. Расхождение объясняется разными периодами")
                        else:
                            other_note = (f"; {src} группирует выплаты по календарному году, прямого совпадения "
                                          "по календарю нет. Значение за отчётный год подтверждено списком выплат; "
                                          f"причина расхождения с {src}, вероятно, в группировке по годам (не доказано)")
                    status = "resolved"
                    note = (f"{y}: по {n_pay} отдельным выплатам за отчётный {y} год сумма {alt:g} руб. совпала "
                            f"с отчётностью ({prim:g} руб.){other_note}")
                else:
                    ok = False
                    status = "unresolved"
                    note = (f"{y}: после сверки по выплатам значения расходятся: отчётность {prim:g} руб., "
                            f"сумма выплат {alt:g} руб.")
                if conflict:
                    conflict["status"], conflict["resolution"] = status, note
                    conflict["values"][f"{name} (по отчётному году)"] = alt
                changed.append("dps")
                notes.append(note)
        out.append({"request": r, "status": "resolved" if ok else "unresolved", "changed": sorted(set(changed)),
                    "note": "; ".join(notes), "source": name})
    return out


def _fulfil_one(c: CompanyData, r: dict, providers: Providers) -> dict:
    """Остальные показатели: DSI и данные торгов; для отчётности альтернативы нет."""
    m = r["metric"]
    if m == "dsi":
        if providers.dsi is None:
            return {"request": r, "status": "unresolved", "changed": [], "note": "источника DSI нет"}
        try:
            v = finite(_call(providers, providers.dsi, c.ticker))
        except Exception as e:  # noqa: BLE001
            return {"request": r, "status": "unresolved", "changed": [], "note": f"«Доходъ» недоступен: {e}"}
        if v is None:
            return {"request": r, "status": "unresolved", "changed": [], "note": "«Доходъ»: DSI для тикера нет"}
        c.dsi, c.dsi_source = v, "УК «Доходъ»"
        return {"request": r, "status": "resolved", "changed": ["dsi"], "note": f"DSI {v:g} из «Доходъ»",
                "source": "УК «Доходъ»"}
    if m in ("avg_turnover_mln", "price"):
        if providers.market is None:
            return {"request": r, "status": "unresolved", "changed": [], "note": "источника торговых данных нет"}
        try:
            data = _call(providers, providers.market, c.ticker)
        except Exception as e:  # noqa: BLE001
            return {"request": r, "status": "unresolved", "changed": [], "note": f"MOEX ISS недоступен: {e}"}
        c.price = data.get("price") if data.get("price") is not None else c.price
        c.avg_turnover_mln = data.get("avg_turnover_mln") if data.get("avg_turnover_mln") is not None \
            else c.avg_turnover_mln
        got = getattr(c, m)
        return {"request": r, "status": "resolved" if got is not None else "unresolved",
                "changed": ["avg_turnover_mln", "price"], "note": f"MOEX ISS: {m} = {got}", "source": "MOEX ISS"}
    return {"request": r, "status": "unresolved", "changed": [],
            "note": "нет сопоставимого альтернативного источника: " + NO_ALTERNATIVE.get(m, "источник не предусмотрен")}


def fulfil(c: CompanyData, requests: list[dict], providers: Providers, cfg: dict) -> list[dict]:
    """Сборщик выполняет запросы по одной компании. Возвращает результаты {request, status, changed, note}."""
    results = _fulfil_dps(c, [r for r in requests if r["metric"] == "dps"], providers, cfg) \
        if any(r["metric"] == "dps" for r in requests) else []
    results += [_fulfil_one(c, r, providers) for r in requests if r["metric"] != "dps"]
    if any("dps" in x["changed"] for x in results) and not c.dsi_official:
        c.dsi, c.dsi_source = None, ""           # собственный индекс пересчитается по уточнённой истории
    return results


def agents_to_rerun(results: list[dict]) -> set[str]:
    """Какие агенты зависят от изменённых показателей."""
    return {a for x in results for m in x["changed"] for a in DEPENDENTS.get(m, ())}
