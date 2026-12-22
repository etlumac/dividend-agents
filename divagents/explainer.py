"""LLM-аналитик: итоговое объяснение решения простыми словами.

Работает ПОСЛЕ всех финансовых проверок и классификации. На вход получает JSON с фактами
(показатели, медианы, заключения агентов, противоречия, предупреждения, класс, балл, пороги)
и возвращает структурированный ответ (схема Explanation).

Ответ LLM принимается, только если прошёл проверки (validate):
- структура соответствует схеме (Pydantic);
- в тексте нет чисел, которых нет во входных данных (LLM не придумывает показатели);
- объяснение называет тот же класс, что присвоила программа, и не называет другой;
- при «отклонить» перечислены риски (критические замечания не игнорируются);
- нет обещаний доходности, гарантий выплат и советов купить или продать;
Иначе используется детерминированное шаблонное объяснение по фактическим результатам агентов.
Способ получения объяснения всегда указывается (method: llm / template) вместе с причиной.

LLM может попросить дополнительные данные (data_request), но только из белого списка feedback.ALLOWED.
Запрос проверяется программно, число таких запросов ограничено (llm.max_data_requests).
Ответы LLM кэшируются на диске (data/llm_cache) по хешу входных данных, правил, промпта и модели.
"""
from __future__ import annotations

import hashlib
import json
import re

from pydantic import BaseModel, Field, ValidationError, field_validator

from . import llm
from .agents import TITLES
from .config import ROOT
from .feedback import ALLOWED, make_request, validate as validate_request
from .metrics import la_ratio, nd_ebitda
from .models import BAD, CLASS_TITLES, INSUFFICIENT, MISSING, REJECT, WARN, Report

PROMPT_VERSION = "2026-12-1"
CACHE_DIR = ROOT / "data" / "llm_cache"

SYSTEM = """Ты — аналитик, который объясняет начинающему инвестору итог проверки акции.
Тебе передают JSON с фактами. Пиши по-русски, просто и коротко (всего не больше 200 слов).
Правила:
- используй только факты и числа из JSON; не придумывай показатели, источники и новости;
- не меняй числа; можно не приводить число вовсе;
- итоговый класс уже определён программой (поле class_title) — объясни его, не меняй и не оспаривай;
- не игнорируй нарушения и риски из заключений агентов;
- не обещай доходность и рост цены, не гарантируй дивиденды, не советуй покупать или продавать;
- объясняй термины простыми словами (например, «долг к прибыли до вычетов»).
Ответь строго JSON-объектом с полями:
summary (строка), strengths (список строк), risks (список строк), conflicts (список строк),
decision_explanation (строка), reconsideration_conditions (список строк), missing_data (список строк),
limitations (список строк), data_request (null или объект {metric, years, reason}).
data_request заполняй, только если без конкретного показателя вывод нельзя объяснить;
metric — одно из: """ + ", ".join(ALLOWED) + "."

FORBIDDEN = [r"гарант", r"обязательно (заплат|выплат)", r"\bкупите\b", r"\bкупить\b", r"\bпродайте\b",
             r"\bпродать\b", r"рекомендуем", r"советуем", r"вырастет", r"принес[её]т доход", r"доходность составит"]
# Отрицание перед формулировкой делает её допустимой и даже желательной:
# «а не на гарантиях», «выплаты не гарантированы», «это не рекомендация купить или продать».
NEGATION = re.compile(r"(?:^|[^а-яё])(?:не|ни|нет|без|никаких|никак)(?:[^а-яё]|$)")
NEGATION_WINDOW = 60          # сколько символов перед формулировкой смотрим
NEGATION_WORDS = 5            # отрицание должно стоять не дальше стольких слов


def forbidden_phrases(text: str) -> list[str]:
    """Запрещённые утверждения в тексте (обещания, гарантии, советы). Отрицания не считаются."""
    low = text.lower()
    found = []
    for pattern in FORBIDDEN:
        for m in re.finditer(pattern, low):
            before = low[max(0, m.start() - NEGATION_WINDOW):m.start()]
            before = re.split(r"[.!?;,:—–]", before)[-1]       # отрицание — в той же части предложения
            before = " ".join(before.split()[-NEGATION_WORDS:])  # и не дальше нескольких слов
            if not NEGATION.search(before):
                start = max(0, m.start() - 30)
                found.append(text[start:m.end() + 30].strip())
    return found


LIST_FIELDS = ("strengths", "risks", "conflicts", "reconsideration_conditions", "missing_data", "limitations")


def _to_text(v):
    """Элемент списка или текстовое поле -> строка; объект {"text": ...} -> его текст."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        for k in ("text", "description", "value", "item", "title"):
            if isinstance(v.get(k), str):
                return v[k]
        return "; ".join(f"{k}: {x}" for k, x in v.items())
    if isinstance(v, list):
        return " ".join(_to_text(x) for x in v)
    return str(v)


class DataRequest(BaseModel):
    metric: str
    years: list[int] = Field(default_factory=list)
    reason: str = ""

    @field_validator("years", mode="before")
    @classmethod
    def _years(cls, v):
        """Годы могут прийти строками («2024») или одним числом — приводим к списку."""
        if v is None or v == "":
            return []
        if not isinstance(v, list):
            v = [v]
        return [int(x) if isinstance(x, str) and x.strip().isdigit() else x for x in v]

    @field_validator("reason", mode="before")
    @classmethod
    def _reason(cls, v):
        return _to_text(v)


class Explanation(BaseModel):
    """Схема ответа LLM. Приводятся только безопасные различия формата (строка вместо списка,
    пустой запрос данных); содержание проверяется отдельно в validate()."""

    summary: str
    strengths: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)
    decision_explanation: str
    reconsideration_conditions: list[str] = Field(default_factory=list)
    missing_data: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    data_request: DataRequest | None = None

    @field_validator("summary", "decision_explanation", mode="before")
    @classmethod
    def _text(cls, v):
        return _to_text(v)

    @field_validator(*LIST_FIELDS, mode="before")
    @classmethod
    def _list(cls, v):
        if v is None or v == "":
            return []
        if isinstance(v, (str, dict)):
            v = [v]
        if not isinstance(v, list):
            return v                    # число и т. п. — пусть Pydantic выдаст понятную ошибку схемы
        return [t for t in (_to_text(x).strip() for x in v) if t]

    @field_validator("data_request", mode="before")
    @classmethod
    def _request(cls, v):
        """null, "", "null", {} или объект без metric — запроса нет."""
        if v in (None, "", "null", "none", "None") or (isinstance(v, dict) and not v.get("metric")):
            return None
        return v


def build_input(r: Report, medians: dict, cfg: dict) -> dict:
    """Входные данные для LLM: только факты, посчитанные программой."""
    c = r.company
    metrics = {
        "net_profit_last": c.last("net_profit"), "revenue_last": c.last("revenue"), "nd_ebitda": nd_ebitda(c),
        "la_percent": None if la_ratio(c) is None else round(la_ratio(c) * 100, 1), "dsi": c.dsi,
        "div_yield_percent": c.current("div_yield"), "pe": c.current("pe"), "ev_ebitda": c.current("ev_ebitda"),
        "pbv": c.current("pbv"), "fcf_last": c.last("fcf"), "payout_percent_last": c.last("payout"),
        "dividends_per_share": {str(y): v for y, v in sorted(c.fin.get("dps", {}).items())},
        "net_profit": {str(y): v for y, v in sorted(c.fin.get("net_profit", {}).items())},
    }
    return {
        "company": c.name, "ticker": c.ticker, "sector": c.sector, "sector_type": c.sector_type,
        "class": r.cls, "class_title": CLASS_TITLES[r.cls], "score": r.score, "top_pick": r.top_pick,
        "metrics": metrics, "units": "деньги — млрд руб., дивиденд — руб. на акцию, доли и доходности — %",
        "sector_medians": {k: v for k, v in medians.items() if not k.startswith("_")},
        "agents": [{"agent": TITLES[v.agent], "status": v.status, "title": v.title, "details": v.details}
                   for v in r.verdicts.values()],
        "decision_reasons": r.reasons, "missing_data": r.missing,
        "conflicts": [{"title": k["title"], "status": k["status"], "resolution": k["resolution"]} for k in r.conflicts],
        "data_warnings": c.warnings,
        "thresholds": {"nd_ebitda_max": cfg["debt"]["nd_ebitda_max"], "la_max": cfg["debt"]["la_max"],
                       "dsi_high": cfg["dividend"]["dsi_high"], "dsi_mid": cfg["dividend"]["dsi_mid"],
                       "required_dividend_years": cfg["dividend"]["required_years"],
                       "profit_years": cfg["efficiency"]["years"]},
    }


# ---------- проверки ответа ----------

_NUM = re.compile(r"(?<![\w])-?\d+(?:[  ]\d{3})*(?:[.,]\d+)?")


def _numbers_in_text(text: str) -> list[float]:
    out = []
    for m in _NUM.findall(text):
        t = m.replace(" ", "").replace(" ", "").replace(",", ".")
        try:
            out.append(float(t))
        except ValueError:
            pass
    return out


def _allowed_numbers(data) -> set[float]:
    """Все числа из входных данных (и в значениях, и внутри текстов заключений), плюс производные формы."""
    found: set[float] = set()

    def walk(x):
        if isinstance(x, bool) or x is None:
            return
        if isinstance(x, (int, float)):
            found.add(float(x))
        elif isinstance(x, str):
            found.update(_numbers_in_text(x))
        elif isinstance(x, dict):
            for k, v in x.items():
                walk(k)
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(data)
    extra = {round(v * 100, 1) for v in found if 0 < abs(v) <= 1.5}     # доли в процентах (0,54 -> 54%)
    return found | extra | {float(i) for i in range(0, 11)}            # мелкие счётные числа («два года»)


def _number_ok(n: float, allowed: set[float]) -> bool:
    return any(abs(n - a) <= max(0.051, abs(a) * 0.01) for a in allowed)


def validate(exp: Explanation, r: Report, data: dict) -> list[str]:
    """Проблемы ответа LLM. Пустой список — ответ принят."""
    problems = []
    texts = [exp.summary, exp.decision_explanation, *exp.strengths, *exp.risks, *exp.conflicts,
             *exp.reconsideration_conditions, *exp.missing_data, *exp.limitations]
    allowed = _allowed_numbers(data)
    invented = sorted({n for t in texts for n in _numbers_in_text(t) if not _number_ok(n, allowed)})
    if invented:
        problems.append("числа, которых нет во входных данных: " + ", ".join(f"{n:g}" for n in invented[:5]))
    main = (exp.summary + " " + exp.decision_explanation).lower()
    if CLASS_TITLES[r.cls].lower() not in main:
        problems.append(f"объяснение не называет итоговый класс «{CLASS_TITLES[r.cls]}»")
    others = [t for k, t in CLASS_TITLES.items() if k not in (r.cls, INSUFFICIENT) and t.lower() in main]
    if others:
        problems.append("объяснение называет другой класс: " + ", ".join(others))
    critical = [v for v in r.verdicts.values() if v.status in (BAD, MISSING)]
    if (r.cls == REJECT or critical) and not exp.risks:
        problems.append("при нарушениях или нехватке данных список рисков пуст")
    bad = [f for t in texts for f in forbidden_phrases(t)]
    if bad:
        problems.append("запрещённая формулировка (обещание, гарантия или совет): «…" + "…»; «…".join(bad[:3]) + "…»")
    return problems


# ---------- шаблонное объяснение ----------

def template(r: Report, data: dict) -> Explanation:
    """Детерминированное объяснение по фактическим результатам агентов (без LLM)."""
    title = CLASS_TITLES[r.cls]
    strengths = [f"{TITLES[v.agent]}: {v.title.lower()}." for v in r.verdicts.values() if v.status == "ok"]
    risks = [f"{TITLES[v.agent]}: {v.title.lower()}." for v in r.verdicts.values() if v.status in (BAD, WARN, MISSING)]
    simple = {
        "debt": "Долг проверяется отношением чистого долга к прибыли до вычетов (ND/EBITDA) и долей обязательств "
                "в активах (L/A): чем меньше, тем легче компании платить дивиденды.",
        "dividend": "DSI — индекс стабильности дивидендов от 0 до 1: чем ближе к 1, тем регулярнее компания "
                    "платила и повышала дивиденды.",
        "efficiency": "Дивиденды платятся из прибыли, поэтому её падение — главный риск для будущих выплат.",
    }
    problem_agents = [a for a in ("debt", "efficiency", "dividend")
                      if a in r.verdicts and r.verdicts[a].status in (BAD, WARN, MISSING)]
    terms = " ".join(simple[a] for a in (problem_agents or ["dividend"])[:2])
    expl = f"Итоговый класс — «{title}». {r.reason} {terms}"
    recon = []
    if r.cls == REJECT:
        recon.append("Оценка изменится, если исчезнут нарушения обязательных условий: "
                     + ", ".join(TITLES[v.agent].lower() for v in r.verdicts.values() if v.status == BAD) + ".")
    if r.cls == INSUFFICIENT or r.missing:
        recon.append("Оценка может измениться, когда появятся недостающие данные.")
    if r.cls == "watch":
        recon.append("Класс повысится, если замечания агентов будут сняты.")
    if r.cls == "income":
        recon.append("Класс понизится, если в новой отчётности появится нарушение по долгу, прибыли или дивидендам.")
    return Explanation(
        summary=f"{r.company.name} ({r.company.ticker}): «{title}».",
        strengths=strengths, risks=risks,
        conflicts=[f"{k['title']} — {k['status']}." if k["kind"] == "data" else
                   f"{k['title']} — {k['status']}. {k['resolution'].split('. ')[0].rstrip('.')}." for k in r.conflicts],
        decision_explanation=expl,
        reconsideration_conditions=recon, missing_data=list(r.missing),
        limitations=["Анализ основан на прошлой отчётности и не прогнозирует цену акции.",
                     "Результат учебный и не является инвестиционной рекомендацией."])


# ---------- основной вызов ----------

def cache_key(data: dict, cfg: dict) -> str:
    """Хеш входных данных, правил (config), версии промпта и модели."""
    s = llm.settings(cfg)
    blob = json.dumps({"data": data, "rules": {k: cfg[k] for k in ("debt", "efficiency", "dividend", "filter")},
                       "prompt": PROMPT_VERSION, "system": SYSTEM, "model": s["model"], "url": s["base_url"]},
                      ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]


def _parse(text: str) -> Explanation:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    if not text.startswith("{") and "{" in text and "}" in text:      # текст вокруг JSON-объекта
        text = text[text.index("{"):text.rindex("}") + 1]
    data = json.loads(text)
    if isinstance(data, dict) and "summary" not in data and len(data) == 1:   # {"explanation": {...}}
        inner = next(iter(data.values()))
        if isinstance(inner, dict) and "summary" in inner:
            data = inner
    return Explanation.model_validate(data)


def describe_error(e: Exception) -> str:
    """Понятное описание ошибки формата: какие поля не прошли схему и что пришло."""
    if isinstance(e, ValidationError):
        parts = []
        for err in e.errors()[:4]:
            where = ".".join(str(x) for x in err["loc"]) or "ответ"
            got = repr(err.get("input"))
            got = got[:60] + "…" if len(got) > 60 else got
            parts.append(f"поле {where}: {err['msg']} (получено {got})")
        more = f"; и ещё ошибок: {len(e.errors()) - 4}" if len(e.errors()) > 4 else ""
        return "; ".join(parts) + more
    if isinstance(e, json.JSONDecodeError):
        return f"ответ не является JSON ({e.msg}, позиция {e.pos})"
    return f"{type(e).__name__}: {e}"


def _save_debug(directory, ticker: str, model: str, raw: str, error: str) -> None:
    """Сохраняет сырой ответ модели и ошибку в <кэш LLM>/last_error.json для отладки."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "last_error.json").write_text(json.dumps(
            {"ticker": ticker, "model": model, "error": error, "raw_response": raw}, ensure_ascii=False, indent=1),
            encoding="utf-8")
    except OSError:
        pass


def explain(r: Report, medians: dict, cfg: dict, use_llm: bool = False, cache_dir=None) -> dict:
    """Объяснение для отчёта. Возвращает {explanation, method, reason, cached, data_request, model}."""
    data = build_input(r, medians, cfg)
    fallback = template(r, data).model_dump(exclude={"data_request"})
    if not use_llm:
        return {"explanation": fallback, "method": "template", "reason": "LLM не включён", "cached": False,
                "data_request": None, "model": ""}
    if not llm.available(cfg):
        s = llm.settings(cfg)
        why = "нет ключа LLM_API_KEY" if not s["api_key"] else "в config.yaml не заданы llm.base_url и llm.model"
        return {"explanation": fallback, "method": "template", "reason": why, "cached": False,
                "data_request": None, "model": ""}
    directory = cache_dir or CACHE_DIR
    key = cache_key(data, cfg)
    path = directory / f"{key}.json"
    model = llm.settings(cfg)["model"]
    if path.exists():
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            return {**saved, "cached": True}
        except ValueError:
            pass
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": json.dumps(data, ensure_ascii=False, default=str)}]
    try:
        raw = llm.chat(messages, cfg, json_mode=True)
    except llm.LLMError as e:
        return {"explanation": fallback, "method": "template", "reason": f"LLM недоступен: {e}", "cached": False,
                "data_request": None, "model": model}
    try:
        exp = _parse(raw)
    except Exception as e:  # noqa: BLE001 — любой неожиданный формат ответа ведёт к шаблону, а не к падению
        err = describe_error(e)
        _save_debug(directory, r.company.ticker, model, raw, err)
        return {"explanation": fallback, "method": "template",
                "reason": f"ответ LLM не соответствует формату: {err}. Сырой ответ — в data/llm_cache/last_error.json",
                "cached": False, "data_request": None, "model": model}
    problems = validate(exp, r, data)
    if problems:
        _save_debug(directory, r.company.ticker, model, raw, "; ".join(problems))
        return {"explanation": fallback, "method": "template",
                "reason": "ответ LLM отклонён проверкой: " + "; ".join(problems), "cached": False,
                "data_request": None, "model": model}
    request = None
    if exp.data_request is not None:
        req = make_request("explainer", r.company.ticker, exp.data_request.metric, "missing",
                           exp.data_request.reason or "запрос LLM-аналитика",
                           [y for y in exp.data_request.years if isinstance(y, int)])
        err = validate_request(req)
        request = {"request": req, "error": err}
    result = {"explanation": exp.model_dump(exclude={"data_request"}), "method": "llm",
              "reason": f"сформировано моделью {model} и прошло проверки", "data_request": request, "model": model}
    directory.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return {**result, "cached": False}


def _print(title: str, res: dict) -> None:
    e = res["explanation"]
    print(f"\n=== {title}: способ — {'LLM' if res['method'] == 'llm' else 'шаблон'} ({res['reason']}) ===")
    print("Кратко:", e["summary"])
    for key, name in (("strengths", "Сильные стороны"), ("risks", "Риски"), ("conflicts", "Противоречия"),
                      ("reconsideration_conditions", "Когда оценка изменится"), ("missing_data", "Не хватает данных"),
                      ("limitations", "Ограничения")):
        if e[key]:
            print(f"{name}:\n  - " + "\n  - ".join(e[key]))
    print("Почему такое решение:", e["decision_explanation"])


def main() -> None:
    """Сравнение объяснений без LLM и с LLM: python -m divagents.explainer --ticker ALFA [--sector ...] [--source ...]"""
    import argparse
    import sys

    from .config import load_config
    from .graph import run_analysis
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description="Объяснение решения: шаблон против LLM")
    p.add_argument("--sector", default="Нефть и газ")
    p.add_argument("--source", choices=["sample", "live", "snapshot"], default="sample")
    p.add_argument("--ticker", default="GAMA")
    p.add_argument("--debug", action="store_true",
                   help="отладка: запрос в обход кэша, показать сырой ответ модели, разбор по схеме и проверки")
    args = p.parse_args()
    cfg = load_config()
    st = run_analysis(args.sector, args.source, cfg)
    r = next((x for x in st["reports"] if x.company.ticker == args.ticker), None)
    if r is None:
        print(f"Тикер {args.ticker} не найден. Есть: {', '.join(x.company.ticker for x in st['reports'])}")
        return
    if args.debug:
        s = llm.settings(cfg)
        print(f"Адрес: {s['base_url'] or '(не задан)'}; модель: {s['model'] or '(не задана)'}; "
              f"ключ: {'задан' if s['api_key'] else 'НЕ задан'}")
        data = build_input(r, st["medians"], cfg)
        messages = [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": json.dumps(data, ensure_ascii=False, default=str)}]
        import time as _time
        size = sum(len(m["content"]) for m in messages)
        print(f"Размер запроса: {size} символов; таймаут {s['timeout']:g} с; маршрут: {llm.route(s)}")
        t0 = _time.perf_counter()
        try:
            raw = llm.chat(messages, cfg, json_mode=True)
        except llm.LLMError as e:
            print(f"Ошибка запроса ({e.kind}) через {_time.perf_counter() - t0:.1f} с: {e}")
            if e.raw:
                print("\n=== Начало сырого HTTP-ответа сервера ===\n" + e.raw[:1500])
            return
        print(f"Ответ получен за {_time.perf_counter() - t0:.1f} с, длина {len(raw)} символов")
        print("\n=== Сырой ответ модели ===\n" + raw)
        try:
            exp = _parse(raw)
        except (ValueError, ValidationError) as e:
            print("\n=== Схема НЕ пройдена ===\n" + describe_error(e))
            return
        print("\n=== Схема пройдена. Проверки содержания ===")
        print("\n".join(validate(exp, r, data)) or "все проверки пройдены")
        return
    print(f"{r.company.name} ({r.company.ticker}): класс «{CLASS_TITLES[r.cls]}», балл {r.score}. "
          "Класс и балл считает программа; объяснение их не меняет.")
    _print("Без LLM", explain(r, st["medians"], cfg, use_llm=False))
    with_llm = explain(r, st["medians"], cfg, use_llm=True)
    _print("С LLM", with_llm)
    if with_llm["method"] != "llm":
        print("\nLLM не использован, показано резервное объяснение. Настройте llm.base_url и llm.model в config.yaml "
              "и ключ LLM_API_KEY в файле .env.")


if __name__ == "__main__":
    main()
