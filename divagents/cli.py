"""Запуск из консоли: python -m divagents.cli --sector "Нефть и газ" --source sample"""
from __future__ import annotations

import argparse

from .agents import TITLES
from .graph import run_analysis
from .models import CLASS_TITLES


def main() -> None:
    p = argparse.ArgumentParser(description="Отбор дивидендных акций в отрасли")
    p.add_argument("--sector", default="Нефть и газ")
    p.add_argument("--source", choices=["sample", "live"], default="sample")
    p.add_argument("--llm", action="store_true", help="пояснения от LLM (нужны LLM_API_KEY и LLM_BASE_URL)")
    p.add_argument("-v", "--verbose", action="store_true", help="показать вердикты агентов")
    args = p.parse_args()
    state = run_analysis(args.sector, args.source, use_llm=args.llm)
    print(f"Отрасль: {args.sector}. Медианы: {state['medians']}\n")
    if not state["reports"]:
        print("Данные собрать не удалось. Журнал:\n  " + "\n  ".join(state["log"]))
        return
    for i, r in enumerate(state["reports"], 1):
        mark = " *" if r.top_pick else ""
        print(f"{i}. {r.company.name} ({r.company.ticker}) — {CLASS_TITLES[r.cls]}{mark}, балл {r.score}")
        print(f"   {r.reason}")
        if args.verbose:
            for v in r.verdicts.values():
                print(f"   [{v.status:4}] {TITLES[v.agent]}: {v.title}. {v.details}")
    print("\n* лучшие в отрасли. Результат учебный и не является инвестиционной рекомендацией.")


if __name__ == "__main__":
    main()
