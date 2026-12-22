"""Текстовый агент: дивидендная политика и новости о делистинге и офертах.

Без LLM показывает найденную цитату о политике и заголовки новостей по ключевым словам.
С LLM (ctx['use_llm'] и llm.text_agent: true в config.yaml) пересказывает политику и отсеивает новости.
На класс акции агент не влияет: найденные новости попадают в риски.
"""
from __future__ import annotations

from .. import llm
from ..models import NA, OK, WARN, CompanyData, Verdict


def _policy(c: CompanyData, use_llm: bool) -> str:
    if not c.policy_text:
        return ""
    if use_llm:
        short = llm.ask("Одним предложением перескажи дивидендную политику компании: какую долю и от чего "
                        f"она платит. Не добавляй фактов, которых нет в тексте.\nТекст: {c.policy_text}")
        if short:
            return short
    return c.policy_text


def _news(c: CompanyData, use_llm: bool) -> list[str]:
    if not c.news or not use_llm:
        return c.news
    answer = llm.ask(
        f"Ниже заголовки новостей биржи. Перечисли только те, что говорят о делистинге акций компании "
        f"«{c.name}» или об оферте на выкуп её акций. Заголовки про облигации не подходят. "
        "Ответь списком заголовков без изменений, по одному в строке. Если таких нет, ответь словом НЕТ.\n"
        + "\n".join(c.news))
    if answer is None:
        return c.news
    kept = [t for t in c.news if t in answer]
    return [] if answer.strip().upper().startswith("НЕТ") else (kept or c.news)


def run(c: CompanyData, ctx: dict) -> Verdict:
    """Сводка по политике и новостям."""
    use_llm = ctx.get("use_llm", False) and ctx["config"].get("llm", {}).get("text_agent", False)
    policy, news = _policy(c, use_llm), _news(c, use_llm)
    values = {"policy": policy, "news": news}
    if news:
        text = "Найдены новости: " + "; ".join(news[:3]) + "."
        if policy:
            text += " Политика: " + policy
        return Verdict("text", WARN, "Есть новости о делистинге или оферте", text, values)
    if policy:
        return Verdict("text", OK, "Политика найдена, тревожных новостей нет", "Политика: " + policy, values)
    return Verdict("text", NA, "Нет данных", "Текст дивидендной политики и новости не найдены.", values)
