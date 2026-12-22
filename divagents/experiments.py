"""Эксперименты для защиты: python -m divagents.experiments [--real] [--repeat 5]

1. Контролируемые сценарии: одна вымышленная компания, где «истинное» состояние известно заранее.
   Версия A — без обратной связи (feedback.max_rounds = 0), версия B — с обратной связью (2 раунда).
   Исходные данные и альтернативные источники (заглушки) одинаковы для обеих версий.
2. (--real) Реальные компании отрасли «Нефть и газ» из сохранённого снимка (data/snapshot): версии A и B,
   уточнения идут к реальным альтернативным источникам (нужен интернет).

Результаты пишутся в EXPERIMENTS.md (раздел «Результаты») и data/experiments/*.json. Все числа — из запуска.
"""
from __future__ import annotations

import argparse
import copy
import json
import statistics
import sys
import time
from datetime import datetime

from . import feedback
from .agents import CHECKS
from .config import ROOT, load_config
from .graph import run_analysis
from .models import CLASS_TITLES, INCOME, INSUFFICIENT, MISSING, REJECT, CompanyData

OUT_DIR = ROOT / "data" / "experiments"


def _company(**over) -> CompanyData:
    fin = dict(net_profit={2023: 10, 2024: 12, 2025: 14}, revenue={2023: 100, 2024: 110, 2025: 120},
               ebitda={2025: 30}, assets={2025: 200}, net_assets={2025: 100}, net_debt={2025: 45},
               dps={2021: 4, 2022: 4.5, 2023: 5, 2024: 6, 2025: 7}, free_float={2025: 30}, pe={2025: 6},
               ev_ebitda={2025: 3}, div_yield={2025: 8})
    fin.update(over.pop("fin", {}))
    c = CompanyData("EXP", "Эксперимент", "Эксперимент", "default", fin=fin, avg_turnover_mln=over.pop("turnover", 100),
                    dsi=0.8, dsi_source="демо")
    c.conflicts = over.pop("conflicts", [])
    return c


def _payments(fy: dict) -> list[dict]:
    out = []
    for y, v in fy.items():
        out.append({"record_date": f"{y}-12-15", "period": f"3кв {y}", "fiscal_year": y, "value": round(v / 2, 4)})
        out.append({"record_date": f"{y + 1}-06-15", "period": f"{y} год", "fiscal_year": y, "value": round(v / 2, 4)})
    return out


TRUE_DPS = {2021: 4, 2022: 4.5, 2023: 5, 2024: 6, 2025: 7}


def _providers(dividends=None, market=None, fail=False) -> feedback.Providers:
    def broken(t):
        raise ConnectionError("альтернативный источник недоступен (имитация)")
    return feedback.Providers(dividends=broken if fail else (lambda t: _payments(dividends or TRUE_DPS)),
                              market=market, dividends_name="Второй источник выплат (заглушка)")


def _conflict(year: int, other: float) -> list[dict]:
    return [{"metric": "dps", "year": year, "values": {"Смарт-Лаб (отчётность, по отчётному году)": TRUE_DPS[year],
                                                      "«Доходъ»": other},
             "basis": {}, "status": "open",
             "note": f"Дивиденд за {year}: отчётность {TRUE_DPS[year]} руб., «Доходъ» {other} руб."}]


# (код, название, как готовятся данные, ожидаемый класс, почему)
SCENARIOS = [
    ("full", "Полные данные",
     lambda: (_company(), _providers(), None), INCOME,
     "все условия выполнены, данные полные"),
    ("missing_metric", "Отсутствует показатель (оборот торгов не получен при сборе)",
     lambda: (_company(turnover=None), _providers(market=lambda t: {"price": 100.0, "avg_turnover_mln": 120.0}), None),
     INCOME, "истинный оборот 120 млн руб. в день — выше порога; без него фильтр пройден лишь частично"),
    ("missing_year", "Пропущен год дивидендов (во втором источнике выплата есть)",
     lambda: (_company(fin={"dps": {2021: 4, 2022: 4.5, 2023: 5, 2025: 7}}), _providers(), None), INCOME,
     "выплата за 2024 год была (6 руб.), пропуск — только в основном источнике"),
    ("missing_year_zero", "Пропущен год дивидендов (на самом деле выплаты не было)",
     lambda: (_company(fin={"dps": {2021: 4, 2022: 4.5, 2023: 5, 2025: 7}}),
              _providers({2021: 4, 2022: 4.5, 2023: 5, 2025: 7}), None), REJECT,
     "за 2024 год дивиденд не платили — нарушение обязательного условия"),
    ("conflict_periods", "Противоречие источников из-за разных периодов",
     lambda: (_company(conflicts=_conflict(2025, 10.5)), _providers(), None), INCOME,
     "«Доходъ» группирует по году отсечки; по отдельным выплатам за 2025 отчётный год сумма совпадает"),
    ("conflict_real", "Противоречие источников, которое не объясняется периодами",
     lambda: (_company(conflicts=_conflict(2025, 10.5)), _providers({**TRUE_DPS, 2025: 10.5}), None),
     INSUFFICIENT, "данные за 2025 год ненадёжны — уверенный вывод невозможен"),
    ("source_down", "Альтернативный источник недоступен",
     lambda: (_company(fin={"dps": {2021: 4, 2022: 4.5, 2023: 5, 2025: 7}}), _providers(fail=True), None),
     INSUFFICIENT, "пропуск за 2024 год уточнить невозможно"),
    ("agent_missing", "Нет результата обязательного агента (агент эффективности упал)",
     lambda: (_company(), _providers(), "efficiency"), INSUFFICIENT,
     "без заключения обязательного агента положительное решение запрещено"),
]


def _run_scenario(code: str, rounds: int) -> dict:
    sc = next(s for s in SCENARIOS if s[0] == code)
    c, prov, broken = sc[2]()
    cfg = load_config()
    cfg["feedback"]["max_rounds"] = rounds
    cfg["medians"]["min_companies"] = 1
    saved = CHECKS.get(broken) if broken else None
    if broken:
        def crash(company, ctx):
            raise RuntimeError("имитация сбоя агента")
        CHECKS[broken] = crash
    try:
        t0 = time.perf_counter()
        st = run_analysis("Эксперимент", "sample", cfg, providers=prov, companies=[c])
        elapsed = (time.perf_counter() - t0) * 1000
    finally:
        if broken:
            CHECKS[broken] = saved
    r = st["reports"][0]
    first_pass = [e for e in st["events"] if e["action"] == "check" and e["status"] == MISSING]
    return {"class": r.cls, "correct": r.cls == sc[3], "false_positive": r.cls == INCOME and sc[3] != INCOME,
            "gaps_detected": len(first_pass),
            "conflicts_resolved": sum(1 for k in r.conflicts if k["kind"] == "data" and k["status"] == "разрешено"),
            "rechecks_ok": sum(1 for x in st["feedback"] if x["status"] == "resolved"),
            "requests": prov.calls, "rounds": st["round"], "ms": elapsed, "reason": r.reason}


def controlled(repeat: int = 5) -> list[dict]:
    rows = []
    for code, title, _, expected, why in SCENARIOS:
        row = {"code": code, "title": title, "expected": expected, "why": why}
        for ver, rounds in (("A", 0), ("B", 2)):
            runs = [_run_scenario(code, rounds) for _ in range(repeat)]
            res = runs[0]
            assert all(x["class"] == res["class"] for x in runs), "результат должен быть детерминированным"
            res["ms"] = round(statistics.median(x["ms"] for x in runs), 1)
            row[ver] = res
        rows.append(row)
    return rows


def real(repeat: int = 1) -> dict:
    """Реальные компании из снимка: версии A и B. Нужен сохранённый снимок и интернет для уточнений."""
    out = {}
    for ver, rounds in (("A", 0), ("B", 2)):
        cfg = load_config()
        cfg["feedback"]["max_rounds"] = rounds
        prov = feedback.live_providers(cfg)
        t0 = time.perf_counter()
        st = run_analysis("Нефть и газ", "snapshot", cfg, providers=prov)
        out[ver] = {"ms": round((time.perf_counter() - t0) * 1000, 1), "requests": prov.calls, "state": st}
    return out


def _cls(x: str) -> str:
    return CLASS_TITLES[x]


def write_report(rows: list[dict], real_res: dict | None) -> str:
    lines = [f"Запуск: {datetime.now().isoformat(timespec='seconds')}, Python {sys.version.split()[0]}. "
             f"Время — медиана по повторам, мс, на этом компьютере.", ""]
    lines += ["### Контролируемые сценарии", "",
              "| Сценарий | Ожидается | A: класс | B: класс | A верно | B верно | Запросов B | Уточнено B | Время A, мс | Время B, мс |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        a, b = r["A"], r["B"]
        lines.append(f"| {r['title']} | {_cls(r['expected'])} | {_cls(a['class'])} | {_cls(b['class'])} | "
                     f"{'да' if a['correct'] else 'нет'} | {'да' if b['correct'] else 'нет'} | {b['requests']} | "
                     f"{b['rechecks_ok']} | {a['ms']} | {b['ms']} |")
    tot = {v: {k: sum(r[v][k] for r in rows) for k in ("correct", "false_positive", "gaps_detected",
                                                       "conflicts_resolved", "rechecks_ok", "requests")}
           for v in ("A", "B")}
    for v in ("A", "B"):
        tot[v]["ms"] = round(sum(r[v]["ms"] for r in rows), 1)
    lines += ["", "### Сводные показатели", "", "| Показатель | Версия A | Версия B |", "|---|---|---|"]
    for k, title in (("correct", f"Корректно обработано сценариев (из {len(rows)})"),
                     ("false_positive", "Ошибочных положительных решений"),
                     ("gaps_detected", "Обнаружено пропусков (заключений «нет данных» в первом проходе)"),
                     ("conflicts_resolved", "Разрешено противоречий в данных"),
                     ("rechecks_ok", "Успешных уточнений"),
                     ("requests", "Обращений к альтернативным источникам"),
                     ("ms", "Суммарное время, мс")):
        lines.append(f"| {title} | {tot['A'][k]} | {tot['B'][k]} |")
    if real_res:
        a, b = real_res["A"]["state"], real_res["B"]["state"]
        ra = {r.company.ticker: r for r in a["reports"]}
        lines += ["", "### Реальные компании («Нефть и газ», снимок данных)", "",
                  f"Версия A: {real_res['A']['ms']} мс, обращений к источникам {real_res['A']['requests']}. "
                  f"Версия B: {real_res['B']['ms']} мс, обращений к источникам {real_res['B']['requests']}, "
                  f"раундов {b['round']}, успешных уточнений "
                  f"{sum(1 for x in b['feedback'] if x['status'] == 'resolved')} из {len(b['feedback'])}.", "",
                  "| Компания | Данные собраны | A: класс | B: класс | Противоречия (B) | Недоступно / не уточнено (B) |",
                  "|---|---|---|---|---|---|"]
        for r in b["reports"]:
            c = r.company
            conf = "; ".join(f"{k['title']} — {k['status']}" for k in r.conflicts if k["kind"] == "data") or "нет"
            failed = [x["request"]["metric"] for x in b["feedback"]
                      if x["request"]["ticker"] == c.ticker and x["status"] != "resolved"]
            bad_src = [k for k, v in c.sources.items() if v != "ok"]
            miss = "; ".join(sorted(set(failed))) + ("; " if failed and bad_src else "") + "; ".join(bad_src)
            lines.append(f"| {c.name} ({c.ticker}) | {c.fetched_at[:10]} | {_cls(ra[c.ticker].cls)} | {_cls(r.cls)} | "
                         f"{conf} | {miss or 'нет'} |")
        lines += ["", "Ключевые показатели и объяснение решения (версия B):", "",
                  "| Компания | Прибыль, млрд руб. (последний год) | ND/EBITDA | DSI | Дивиденд за последний год, руб. | Класс | Причина |",
                  "|---|---|---|---|---|---|---|"]
        from .metrics import nd_ebitda
        for r in b["reports"]:
            c = r.company
            nd = nd_ebitda(c)
            dps = c.series("dps")
            lines.append(f"| {c.ticker} | {c.last('net_profit')} ({c.last_year('net_profit')}) | "
                         f"{'—' if nd is None else round(nd, 2)} | {c.dsi} | "
                         f"{dps[-1][1] if dps else '—'} ({dps[-1][0] if dps else ''}) | {_cls(r.cls)} | {r.reason} |")
    return "\n".join(lines)


def main() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description="Эксперименты: версия A (без обратной связи) против B")
    p.add_argument("--real", action="store_true", help="добавить эксперимент на реальных компаниях (снимок + интернет)")
    p.add_argument("--repeat", type=int, default=5, help="повторов каждого контролируемого сценария")
    args = p.parse_args()
    rows = controlled(args.repeat)
    real_res = real() if args.real else None
    text = write_report(rows, real_res)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "controlled.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    if real_res:
        dump = {v: {"ms": x["ms"], "requests": x["requests"],
                    "reports": [{"ticker": r.company.ticker, "class": r.cls, "reason": r.reason, "reasons": r.reasons,
                                 "conflicts": r.conflicts, "sources": r.company.sources,
                                 "fetched_at": r.company.fetched_at} for r in x["state"]["reports"]],
                    "feedback": x["state"]["feedback"]} for v, x in real_res.items()}
        (OUT_DIR / "real.json").write_text(json.dumps(dump, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    path = ROOT / "EXPERIMENTS.md"
    marker = "<!-- RESULTS -->"
    doc = path.read_text(encoding="utf-8") if path.exists() else marker
    head = doc.split(marker)[0] if marker in doc else doc + "\n"
    path.write_text(head + marker + "\n\n## Результаты\n\n" + text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
