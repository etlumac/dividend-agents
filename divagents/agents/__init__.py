"""Агенты проверок. Каждый получает компанию и контекст, возвращает Verdict."""
from . import debt, dividend, efficiency, filter, forward, text, valuation  # noqa: F401

# Четыре основных агента и два справочных (форвардный и текстовый на класс акции не влияют).
CHECKS = {"debt": debt.run, "efficiency": efficiency.run, "dividend": dividend.run,
          "valuation": valuation.run, "forward": forward.run, "text": text.run}
ORDER = ["filter", "debt", "efficiency", "dividend", "valuation", "forward", "text"]
TITLES = {"filter": "Фильтр", "debt": "Долговой", "efficiency": "Эффективности", "dividend": "Дивидендный",
          "valuation": "Стоимостной", "forward": "Форвардный", "text": "Политика и новости"}
