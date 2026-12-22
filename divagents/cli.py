"""Запуск из консоли: python -m divagents.cli --sector "Нефть и газ" --source sample"""
from __future__ import annotations

import argparse
import sys

from .agents import TITLES
from .config import load_config
from .graph import journal_lines, run_analysis
from .models import CLASS_TITLES


def main() -> None:
    # В консоли Windows (cp1251) и при перенаправлении вывода русские буквы и символы вроде «→» иначе ломаются.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description="Отбор дивидендных акций в отрасли")
    p.add_argument("--sector", default="Нефть и газ")
    p.add_argument("--source", choices=["sample", "live", "snapshot"], default="sample",
                   help="sample — демо, live — реальные данные из интернета, snapshot — сохранённый снимок")
    p.add_argument("--refresh", action="store_true", help="live: не брать кэш, собрать данные заново")
    p.add_argument("--save-snapshot", action="store_true", help="live: сохранить снимок в data/snapshot")
    p.add_argument("--llm", action="store_true", help="пояснения от LLM (нужны настройки llm в config.yaml и LLM_API_KEY)")
    p.add_argument("--rounds", type=int, default=None,
                   help="раундов перепроверки по запросам агентов (0 — без обратной связи; по умолчанию из config.yaml)")
    p.add_argument("-v", "--verbose", action="store_true", help="показать вердикты агентов")
    p.add_argument("--journal", action="store_true", help="показать журнал взаимодействия агентов")
    args = p.parse_args()
    cfg = load_config()
    if args.rounds is not None:
        cfg.setdefault("feedback", {})["max_rounds"] = args.rounds
    state = run_analysis(args.sector, args.source, cfg, use_llm=args.llm, refresh=args.refresh,
                         save_snapshot=args.save_snapshot)
    medians = {k: v for k, v in state["medians"].items() if not k.startswith("_")}
    print(f"Отрасль: {args.sector}. Медианы: {medians}\n")
    if not state["reports"]:
        print("Данные собрать не удалось. Журнал:\n  " + "\n  ".join(state["log"]))
        return
    for i, r in enumerate(state["reports"], 1):
        mark = " *" if r.top_pick else ""
        print(f"{i}. {r.company.name} ({r.company.ticker}) — {CLASS_TITLES[r.cls]}{mark}, балл {r.score}")
        print(f"   {r.reason}")
        if args.verbose:
            for v in r.verdicts.values():
                print(f"   [{v.status:7}] {TITLES[v.agent]}: {v.title}. {v.details}")
            for w in r.company.warnings:
                print(f"   [данные ] {w}")
    if args.journal:
        print("\nЖурнал взаимодействия агентов:")
        for line in journal_lines(state):
            print("  " + line)
    print("\n* лучшие в отрасли. Результат учебный и не является инвестиционной рекомендацией.")


if __name__ == "__main__":
    main()
