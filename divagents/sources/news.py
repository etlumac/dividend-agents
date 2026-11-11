"""Новости биржи из MOEX ISS (sitenews): ищем упоминания делистинга и оферт по компании."""
from __future__ import annotations

from html import unescape

from . import http

URL = "https://iss.moex.com/iss/sitenews.json"


def parse_titles(payload: dict) -> list[str]:
    """Заголовки новостей с датой: '2026-11-10 Заголовок'."""
    block = payload.get("sitenews", {"columns": [], "data": []})
    rows = [dict(zip(block["columns"], r)) for r in block["data"]]
    return [f"{(r.get('published_at') or '')[:10]} {unescape(r.get('title') or '')}".strip() for r in rows]


def fetch_titles(pages: int = 6, pause: float = 1.0) -> list[str]:
    """Последние pages*50 заголовков новостей биржи."""
    out: list[str] = []
    for page in range(pages):
        r = http.get(URL, pause=pause, params={"iss.meta": "off", "start": page * 50})
        chunk = parse_titles(r.json())
        if not chunk:
            break
        out += chunk
    return out


def match(titles: list[str], names: list[str], keywords: list[str]) -> list[str]:
    """Новости, где есть название компании или тикер и одно из ключевых слов."""
    names = [n.lower() for n in names if n and len(n) >= 3]
    hits = []
    for t in titles:
        low = t.lower()
        if any(k in low for k in keywords) and any(n in low for n in names):
            hits.append(t)
    return hits