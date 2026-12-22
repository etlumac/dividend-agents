"""Общий HTTP-клиент: User-Agent, пауза между запросами, таймаут и ограниченные повторы.

Повторяем только временные сбои: обрыв соединения, таймаут, ответы 429 и 5xx.
Ошибки 4xx (страницы нет, доступ запрещён) не повторяем: обходить ограничения сайтов нельзя.
"""
from __future__ import annotations

import time

import requests

try:
    # Берём сертификаты из хранилища операционной системы. Нужно в корпоративных сетях,
    # где трафик проверяется своим корневым сертификатом, которого нет в наборе certifi.
    import truststore

    truststore.inject_into_ssl()
except Exception:  # пакет не установлен или платформа не поддерживается
    pass

_last = 0.0
HEADERS = {"User-Agent": "Mozilla/5.0 (educational project; dividend-agents)"}
REQUESTS_MADE = 0          # счётчик запросов (для экспериментов и журнала)
SETTINGS = {"timeout": 20.0, "retries": 2}   # задаётся из config.yaml (sources.timeout_sec, sources.retries)


class SourceError(RuntimeError):
    """Источник недоступен или вернул не то, что ожидалось. Текст понятен пользователю."""


def configure(cfg: dict) -> None:
    """Берёт таймаут и число повторов из секции sources конфигурации."""
    SETTINGS["timeout"] = float(cfg.get("timeout_sec", SETTINGS["timeout"]))
    SETTINGS["retries"] = int(cfg.get("retries", SETTINGS["retries"]))


def get(url: str, pause: float = 1.5, timeout: float | None = None, retries: int | None = None,
        **kw) -> requests.Response:
    """GET с паузой между запросами и повторами при временных сбоях. Бросает SourceError."""
    global _last, REQUESTS_MADE
    timeout = SETTINGS["timeout"] if timeout is None else timeout
    retries = SETTINGS["retries"] if retries is None else retries
    last_error = ""
    for attempt in range(retries + 1):
        wait = pause - (time.time() - _last)
        if wait > 0:
            time.sleep(wait)
        try:
            REQUESTS_MADE += 1
            r = requests.get(url, headers=HEADERS, timeout=timeout, **kw)
        except (requests.ConnectionError, requests.Timeout) as e:
            last_error = f"нет соединения или истёк таймаут {timeout} с ({type(e).__name__})"
        else:
            _last = time.time()
            if r.status_code == 429 or r.status_code >= 500:
                last_error = f"сервер ответил {r.status_code}"
            elif r.status_code >= 400:
                raise SourceError(f"{url}: сервер ответил {r.status_code}")
            else:
                return r
        _last = time.time()
        if attempt < retries:
            time.sleep(min(2 ** attempt, 5))
    raise SourceError(f"{url}: {last_error}; попыток {retries + 1}")
