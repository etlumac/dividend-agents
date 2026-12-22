"""Необязательный LLM-клиент (OpenAI-совместимый API: POST <base_url>/chat/completions).

Настройка:
- адрес и модель — config.yaml, секция llm (base_url, model, timeout_sec);
  переменные окружения LLM_BASE_URL и LLM_MODEL, если заданы, имеют приоритет;
- ключ — только переменная окружения LLM_API_KEY или файл .env в корне проекта (он в .gitignore);
- llm.proxy: system — через системный прокси (как браузер), none — напрямую (для внутренних серверов),
  или адрес прокси.

LLM используется только для текста: пересказ политики, отбор новостей, итоговое объяснение.
Цифры, проверки и класс акции считает программа. Без ключа всё работает, тексты строятся по шаблону.
"""
from __future__ import annotations

import os

import requests

from .config import ROOT, load_config


class LLMError(RuntimeError):
    """Ошибка LLM. kind: no_key, not_configured, unavailable, timeout, bad_response."""

    def __init__(self, kind: str, message: str, raw: str = ""):
        super().__init__(message)
        self.kind = kind
        self.raw = raw            # начало сырого HTTP-ответа (для отладки)


def _dotenv() -> dict[str, str]:
    """Читает .env (строки KEY=VALUE). Переменные окружения важнее файла."""
    path = ROOT / ".env"
    out: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def settings(cfg: dict | None = None) -> dict:
    """Итоговые настройки: base_url, model, timeout, api_key."""
    cfg = cfg if cfg is not None else load_config()
    section = cfg.get("llm") or {}
    env = {**_dotenv(), **os.environ}
    return {"base_url": (env.get("LLM_BASE_URL") or section.get("base_url") or "").rstrip("/"),
            "model": env.get("LLM_MODEL") or section.get("model") or "",
            "timeout": float(section.get("timeout_sec", 120)),
            "proxy": str(section.get("proxy", "system") or "system"),
            "json_mode": bool(section.get("json_mode", True)),
            "extra_body": dict(section.get("extra_body") or {}),
            "api_key": env.get("LLM_API_KEY", "")}


def route(s: dict) -> str:
    """Как пойдёт запрос к LLM: напрямую или через какой прокси (для отладки и подсказок)."""
    if s["proxy"] == "none":
        return "напрямую"
    if s["proxy"] != "system":
        return f"через прокси {s['proxy']}"
    proxies = requests.utils.get_environ_proxies(s["base_url"] or "http://localhost")
    scheme = (s["base_url"] or "http").split(":", 1)[0]
    return f"через системный прокси {proxies[scheme]}" if proxies.get(scheme) else "напрямую"


def available(cfg: dict | None = None) -> bool:
    """Настроен ли LLM: есть адрес, модель и ключ."""
    s = settings(cfg)
    return bool(s["base_url"] and s["model"] and s["api_key"])


def chat(messages: list[dict], cfg: dict | None = None, json_mode: bool = False, temperature: float = 0.2) -> str:
    """Отправляет сообщения и возвращает текст ответа. При любой проблеме бросает LLMError."""
    s = settings(cfg)
    if not s["api_key"]:
        raise LLMError("no_key", "не задан ключ LLM_API_KEY (переменная окружения или файл .env)")
    if not s["base_url"] or not s["model"]:
        raise LLMError("not_configured", "в config.yaml не заданы llm.base_url и llm.model")
    body = {"model": s["model"], "temperature": temperature, "messages": messages}
    extra = {}
    if s["proxy"] == "none":                       # напрямую, мимо HTTP_PROXY/HTTPS_PROXY и прокси Windows
        extra["proxies"] = {"http": None, "https": None}
    elif s["proxy"] != "system":                   # явно заданный прокси
        extra["proxies"] = {"http": s["proxy"], "https": s["proxy"]}
    if json_mode and s["json_mode"]:
        body["response_format"] = {"type": "json_object"}
    body.update(s["extra_body"])                   # параметры конкретного сервера (llm.extra_body)
    try:
        resp = requests.post(s["base_url"] + "/chat/completions", json=body, timeout=s["timeout"],
                             headers={"Authorization": f"Bearer {s['api_key']}"}, **extra)
    except requests.Timeout as e:
        raise LLMError("timeout", f"модель не ответила за {s['timeout']:g} с (увеличьте llm.timeout_sec "
                                  "в config.yaml или уменьшите llm.parallel)") from e
    except requests.RequestException as e:
        raise LLMError("unavailable", f"сервис LLM недоступен ({type(e).__name__})") from e
    if resp.status_code >= 400:
        hint = (" — возможно, запрос ушёл через системный прокси; для внутреннего сервера задайте llm.proxy: none"
                if resp.status_code in (502, 503, 504) and s["proxy"] == "system" and route(s) != "напрямую" else "")
        raise LLMError("unavailable", f"сервис LLM ответил {resp.status_code}{hint}")
    raw = str(getattr(resp, "text", "") or "")[:3000]
    try:
        choice = resp.json()["choices"][0]
        message = choice.get("message") or {}
        text = message.get("content")
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
        raise LLMError("bad_response", "ответ сервиса LLM не в формате chat/completions", raw) from e
    if not isinstance(text, str) or not text.strip():
        finish = choice.get("finish_reason")
        reasoning = message.get("reasoning_content") or message.get("reasoning")
        why = f"модель вернула пустой ответ (finish_reason={finish}"
        if reasoning:
            why += f", есть только рассуждения модели — {len(str(reasoning))} символов"
        why += ")"
        if finish == "length":
            why += (". Сервер оборвал ответ по своему лимиту длины"
                    + (": рассуждения модели не поместились — их можно отключить через llm.extra_body"
                       if reasoning else ""))
        raise LLMError("bad_response", why, raw)
    return text.strip()


def ask(prompt: str, timeout: int | None = None, cfg: dict | None = None) -> str | None:
    """Простой запрос для текстового агента. None, если LLM не настроен или запрос не удался."""
    try:
        return chat([{"role": "user", "content": prompt}], cfg)
    except LLMError:
        return None
