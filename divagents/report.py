"""Текстовое пояснение к отчёту: шаблон или LLM."""
from __future__ import annotations

from . import llm
from .agents import TITLES
from .models import CLASS_TITLES, Report


def template_summary(r: Report) -> str:
    """Пояснение по шаблону, без LLM."""
    text = r.reason
    if r.top_pick:
        text += " Входит в число лучших в отрасли."
    return text


def llm_summary(r: Report) -> str | None:
    """Пояснение от LLM простым языком. Новых цифр LLM не добавляет."""
    facts = "\n".join(f"- {TITLES[v.agent]}: {v.title}. {v.details}" for v in r.verdicts.values())
    return llm.ask(
        "Ты помогаешь начинающему инвестору. По фактам ниже напиши 2-3 предложения простым языком, "
        "почему акция получила такой вывод. Не добавляй новых цифр и не давай совет покупать.\n"
        f"Компания: {r.company.name}. Вывод: {CLASS_TITLES[r.cls]}. {r.reason}\nФакты:\n{facts}"
    )


def summarize(r: Report, use_llm: bool = False) -> str:
    """Итоговый текст: LLM, если включён и доступен, иначе шаблон."""
    return (llm_summary(r) if use_llm else None) or template_summary(r)
