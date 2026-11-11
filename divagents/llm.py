"""Необязательный LLM (OpenAI-совместимый API). Используется только для текстовых шагов.

Включается переменными окружения LLM_API_KEY и LLM_BASE_URL, модель задаётся LLM_MODEL.
Цифры и класс акции LLM не меняет.
"""
from __future__ import annotations

import os

import requests


def available() -> bool:
    """Настроен ли LLM."""
    return bool(os.getenv("LLM_API_KEY") and os.getenv("LLM_BASE_URL"))


def ask(prompt: str, timeout: int = 30) -> str | None:
    """Отправляет запрос. Возвращает None, если LLM не настроен или запрос не удался."""
    if not available():
        return None
    try:
        resp = requests.post(
            os.environ["LLM_BASE_URL"].rstrip("/") + "/chat/completions",
            headers={"Authorization": f"Bearer {os.environ['LLM_API_KEY']}"},
            json={"model": os.getenv("LLM_MODEL", "gpt-4o-mini"), "temperature": 0.2,
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=timeout,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception:
        return None
