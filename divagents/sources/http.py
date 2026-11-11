"""Общий HTTP-клиент: один заголовок User-Agent и пауза между запросами."""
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


def get(url: str, pause: float = 1.5, timeout: int = 20, **kw) -> requests.Response:
    """GET с паузой, чтобы не нагружать сайты. Бросает исключение при ошибке HTTP."""
    global _last
    wait = pause - (time.time() - _last)
    if wait > 0:
        time.sleep(wait)
    r = requests.get(url, headers=HEADERS, timeout=timeout, **kw)
    _last = time.time()
    r.raise_for_status()
    return r