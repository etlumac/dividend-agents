"""Журнал взаимодействия агентов.

Каждая запись создаётся в момент реального действия программы (узлом графа), а не заготовленным текстом:
агент, компания, тип действия, результат, причина, запрос, номер раунда, длительность и время.
"""
from __future__ import annotations

import time
from datetime import datetime

NAMES = {
    "collector": "Сборщик", "filter": "Фильтр", "debt": "Долговой агент", "efficiency": "Агент эффективности",
    "dividend": "Дивидендный агент", "valuation": "Стоимостной агент", "forward": "Форвардный агент",
    "text": "Текстовый агент", "main": "Главный агент", "review": "Координатор", "explainer": "LLM-аналитик",
}
ACTIONS = {
    "collect": "сбор данных", "check": "проверка", "request": "запрос уточнения", "reject_request": "запрос отклонён",
    "refine": "уточнение данных", "recheck": "повторная проверка", "limit": "лимит раундов", "decide": "решение",
    "conflict": "противоречие", "explain": "объяснение",
}


def event(agent: str, action: str, result: str, ticker: str = "", reason: str = "", request: str = "",
          target: str = "", round_no: int = 0, started: float | None = None, status: str = "") -> dict:
    """Одна запись журнала. started — значение time.perf_counter() в начале действия (для длительности)."""
    return {"time": datetime.now().isoformat(timespec="milliseconds"), "round": round_no, "agent": agent,
            "target": target, "ticker": ticker, "action": action, "result": result, "reason": reason,
            "request": request, "status": status,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1) if started is not None else None}


def render(e: dict) -> str:
    """Строка журнала: «[Дивидендный агент → Сборщик] LKOH: запрошено уточнение …»."""
    who = NAMES.get(e["agent"], e["agent"])
    if e.get("target"):
        who += " → " + NAMES.get(e["target"], e["target"])
    text = f"[{who}]"
    if e.get("ticker"):
        text += f" {e['ticker']}:"
    text += f" {e['result']}"
    if e.get("request"):
        text += f" Запрос: {e['request']}."
    if e.get("reason"):
        text += f" Причина: {e['reason']}"
    if e.get("round"):
        text += f" (раунд {e['round']})"
    return text


def render_all(events: list[dict], ticker: str | None = None) -> list[str]:
    """Журнал целиком или по одной компании (с общими событиями без тикера)."""
    return [render(e) for e in events if ticker is None or e.get("ticker") in ("", ticker)]
