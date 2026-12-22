"""Оформление интерфейса: стили, HTML-блоки и таблицы для Streamlit (app.py).

Цвета статусов: зелёный — проверка пройдена, жёлтый — требуется внимание, красный — выявлена проблема,
серый — недостаточно данных или проверка не применяется.
"""
from __future__ import annotations

from html import escape

import pandas as pd

from .agents import TITLES
from .agents.common import fmt
from .journal import ACTIONS, NAMES
from .metrics import dps_history, la_ratio, nd_ebitda, return_metric
from .models import CLASS_TITLES, INCOME, INSUFFICIENT, REJECT, STATUS_TITLES, WATCH, Report

CSS = """
<style>
:root{--ink:#14231A;--muted:#5C6A62;--line:#DDE3DC;--accent:#1F7A52;--soft:#E4EBE3;--deep:#12261C;
  --ok:#1F7A52;--warn:#C99A06;--bad:#B4442D;--na:#9AA69F;--ok-bg:#E1F0E7;--warn-bg:#FBF1CF;--bad-bg:#F6DED6;
  --na-bg:#ECEEEC;--tile:#F6F5EF}
html,body,.stApp,.stMarkdown,button,input,select{font-family:'Segoe UI','Nunito Sans',Arial,sans-serif}
.block-container{padding-top:3.2rem;max-width:1320px}
.da-head{display:flex;flex-wrap:wrap;align-items:center;gap:12px 24px;margin-bottom:6px}
.da-head h1{font:600 30px/1.15 'Segoe UI',Arial,sans-serif;margin:0;padding:0;color:var(--ink)}
.da-head p{margin:2px 0 0;color:var(--muted);font-size:15px}
.da-tag{margin-left:auto;font-size:13px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;padding:5px 10px;border-radius:6px}
.da-tag.demo{color:#7A5B00;background:var(--warn-bg)} .da-tag.live{color:var(--ok);background:var(--ok-bg)}
.da-tag.snapshot{color:#2D4F7A;background:#DDE8F4}
.st-key-controls{background:var(--deep);border-radius:14px;padding:16px 20px}
.st-key-controls label p,.st-key-controls .stCaption p{color:#BFD8CB!important}
.st-key-controls label p{font-size:13px;letter-spacing:.05em;text-transform:uppercase}
.st-key-controls .stButton button{background:#5FCB9A;color:#0A130E;border:0;font-weight:700}
.st-key-controls summary,.st-key-controls summary p{color:#F4F2EA!important}
.st-key-controls [data-testid="stExpander"] details{border-color:#294034;background:transparent}
.st-key-rank,.st-key-detail{background:#FFFFFF;border:1px solid var(--line);border-radius:14px;padding:20px}
.da-h2{font:600 20px 'Segoe UI',Arial,sans-serif;margin:0 0 4px;color:var(--ink)}
.da-stage{font-size:14px;color:var(--muted);margin:0 0 6px}
.st-key-rank .stButton button{justify-content:flex-start;text-align:left;border:1px solid var(--line);border-radius:10px;
  padding:10px 14px;background:transparent;color:var(--ink)}
.st-key-rank .stButton button *{text-align:left;justify-content:flex-start}
.st-key-rank .stButton button>div,.st-key-rank .stButton button>div>div{width:100%}
.st-key-rank .stButton button p{font-size:16px;line-height:1.45}
.st-key-rank .stButton button:hover{border-color:var(--accent);color:var(--ink)}
.st-key-rank .stButton button[kind="primary"]{background:var(--soft);border-color:var(--accent);color:var(--ink)}
.da-verdict{border-radius:12px;padding:16px 20px;margin-bottom:16px;border-left:6px solid var(--na)}
.da-verdict h3{font:600 23px 'Segoe UI',Arial,sans-serif;margin:0 0 6px;padding:0;color:var(--ink)}
.da-verdict p,.da-verdict li{margin:0;color:var(--ink);font-size:15px}
.da-verdict ul{margin:6px 0 0;padding-left:20px}
.da-verdict.income{background:var(--ok-bg);border-color:var(--ok)} .da-verdict.watch{background:var(--warn-bg);border-color:var(--warn)}
.da-verdict.reject{background:var(--bad-bg);border-color:var(--bad)} .da-verdict.insufficient{background:var(--na-bg);border-color:var(--na)}
.da-table{width:100%;border-collapse:collapse;margin-bottom:16px;font-size:15px}
.da-table th{text-align:left;color:var(--muted);font-weight:600;font-size:13px;border-bottom:1px solid var(--line);padding:6px 8px}
.da-table td{border-bottom:1px solid var(--line);padding:7px 8px;vertical-align:top}
.da-table td.num{font-variant-numeric:tabular-nums;white-space:nowrap}
.da-table small{color:var(--muted)}
.da-dot{display:inline-block;width:11px;height:11px;border-radius:50%;margin-right:6px;vertical-align:middle}
.da-dot.ok{background:var(--ok)} .da-dot.warn{background:var(--warn)} .da-dot.bad{background:var(--bad)}
.da-dot.na,.da-dot.missing{background:var(--na)}
.da-agents{display:flex;flex-direction:column;gap:8px}
.da-ag{display:grid;grid-template-columns:auto 1fr;gap:4px 14px;border:1px solid var(--line);border-radius:10px;padding:12px 14px;align-items:center}
.da-ag.ok{border-left:5px solid var(--ok)} .da-ag.warn{border-left:5px solid var(--warn)} .da-ag.bad{border-left:5px solid var(--bad)}
.da-ag.na,.da-ag.missing{border-left:5px solid var(--na)}
.da-ag i{width:12px;height:12px;border-radius:50%;display:block}
.da-ag i.ok{background:var(--ok)} .da-ag i.warn{background:var(--warn)} .da-ag i.bad{background:var(--bad)}
.da-ag i.na,.da-ag i.missing{background:var(--na)}
.da-ag h4{margin:0;padding:0;font-size:16px;font-weight:700;color:var(--ink)}
.da-ag h4 span{font-weight:400;color:var(--muted);font-size:14px}
.da-ag p{grid-column:2;margin:0;font-size:15px;color:var(--muted)}
.da-cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:16px;margin-top:16px}
.da-cols h5{margin:0 0 4px;padding:0;font-size:13px;letter-spacing:.05em;text-transform:uppercase;color:var(--muted);font-weight:700}
.da-cols ul{margin:0;padding-left:20px;font-size:15px;color:var(--ink)}
.da-hist{display:flex;gap:6px;align-items:flex-end;height:64px;margin-top:6px}
.da-hist div{flex:1;background:var(--accent);border-radius:3px 3px 0 0;min-height:3px}
.da-hist div.zero{background:var(--bad)}
.da-hist div.gap{background:repeating-linear-gradient(45deg,#C9D0CB 0 4px,#fff 4px 8px)}
.da-yrs{display:flex;gap:6px;font-size:12px;color:var(--muted)} .da-yrs span{flex:1;text-align:center}
.da-legend{font-size:13px;color:var(--muted);margin:4px 0 10px}
.da-foot{color:var(--muted);font-size:14px;margin-top:8px}
</style>
"""

MODE_TAGS = {"sample": ("demo", "Демо · вымышленные данные"), "live": ("live", "Реальные данные"),
             "snapshot": ("snapshot", "Снимок реальных данных")}
CLASS_COLORS = {INCOME: "green", WATCH: "orange", REJECT: "red", INSUFFICIENT: "gray"}

# Короткие объяснения показателей для пользователя без подготовки.
GLOSSARY = {
    "ND/EBITDA": "Чистый долг, делённый на прибыль до процентов, налогов и амортизации. Показывает, за сколько лет "
                 "компания может погасить долг из операционной прибыли. Меньше — лучше; ниже нуля — денег больше долга.",
    "L/A": "Доля обязательств в активах. Чем выше, тем больше компания живёт в долг.",
    "DSI": "Индекс стабильности дивидендов от 0 до 1 (методика УК «Доходъ»): регулярность и рост выплат за 7 лет.",
    "Дивидендная доходность": "Дивиденды за год, делённые на цену акции. Высокое значение бывает из-за падения цены "
                              "или разовой выплаты, поэтому само по себе не плюс.",
    "Payout": "Доля прибыли, направленная на дивиденды. Больше 100% — компания платит больше, чем заработала.",
    "P/E": "Цена компании, делённая на годовую прибыль: за сколько лет прибыль «окупит» покупку. Меньше — дешевле.",
    "EV/EBITDA": "Стоимость компании с учётом долга, делённая на EBITDA. Учитывает долг, в отличие от P/E.",
    "P/B": "Цена, делённая на собственный капитал. Используется для банков.",
    "P/S": "Цена, делённая на выручку. Используется для торговли, где прибыль небольшая.",
    "ROE / ROA": "Прибыль на собственный капитал / на активы: насколько эффективно компания зарабатывает.",
    "FCF": "Свободный денежный поток: деньги от основной деятельности минус инвестиции. Из него платят дивиденды.",
}


def header(source: str) -> str:
    """Шапка страницы с пометкой режима данных."""
    cls, text = MODE_TAGS.get(source, MODE_TAGS["sample"])
    return ('<div class="da-head"><div><h1>Отбор дивидендных акций</h1>'
            '<p>Многоагентная система: сборщик, фильтр, аналитические агенты, главный агент и LLM-аналитик</p></div>'
            f'<span class="da-tag {cls}">{text}</span></div>')


def _dash(v, digits: int = 1, suffix: str = "") -> str:
    return "—" if v is None else fmt(v, digits) + suffix


def row_label(i: int, r: Report) -> str:
    """Подпись строки рейтинга (кнопка): место, название, класс и ключевые цифры."""
    c = r.company
    star = " ★" if r.top_pick else ""
    nd = "н/п" if c.sector_type == "bank" else _dash(nd_ebitda(c))
    return (f"**{i}. {c.name}**{star} :{CLASS_COLORS[r.cls]}-background[{CLASS_TITLES[r.cls]}]  \n"
            f"DSI {_dash(c.dsi, 2)} · P/E {_dash(c.current('pe'))} · ND/EBITDA {nd}")


def _status_of(value, good, bad=None) -> str:
    if value is None:
        return "missing"
    if good(value):
        return "ok"
    return "bad" if bad is not None and bad(value) else "warn"


def comparison_rows(r: Report, medians: dict, cfg: dict) -> list[tuple]:
    """Показатели компании против отрасли и порогов: (название, значение, отрасль/порог, статус, пояснение)."""
    c = r.company
    second = {"bank": ("pbv", "P/B", 2), "sales": ("ps", "P/S", 2)}.get(c.sector_type, ("ev_ebitda", "EV/EBITDA", 1))
    la = la_ratio(c)
    la_max = cfg["debt"].get("la_max_by_sector", {}).get(c.sector, cfg["debt"]["la_max"])
    nd = nd_ebitda(c)
    pe, pe_med = c.current("pe"), medians.get("pe")
    sec, sec_med = c.current(second[0]), medians.get(second[0])
    rm_name, rm = return_metric(c, cfg["efficiency"]["la_switch"])
    rm_med = medians.get(rm_name.lower())
    dy = c.current("div_yield")
    payout = c.last("payout")
    rows = []
    if c.sector_type != "bank":
        rows.append(("ND/EBITDA", _dash(nd), f"порог {fmt(cfg['debt']['nd_ebitda_max'])}",
                     _status_of(nd, lambda v: v <= cfg["debt"]["nd_ebitda_max"], lambda v: True), GLOSSARY["ND/EBITDA"]))
        rows.append(("L/A", _dash(None if la is None else la * 100, 0, "%"), f"порог {fmt(la_max * 100, 0)}%",
                     _status_of(la, lambda v: v <= la_max, lambda v: True), GLOSSARY["L/A"]))
    rows += [
        ("DSI", _dash(c.dsi, 2), f"высокий от {fmt(cfg['dividend']['dsi_high'], 2)}",
         _status_of(c.dsi, lambda v: v >= cfg["dividend"]["dsi_high"], lambda v: v < cfg["dividend"]["dsi_mid"]),
         GLOSSARY["DSI"] + ("" if c.dsi_official else " Здесь — собственный расчёт, не официальный индекс.")),
        ("Дивидендная доходность", _dash(dy, 1, "%"), "справочно", "na" if dy is not None else "missing",
         GLOSSARY["Дивидендная доходность"]),
        ("Payout (доля прибыли на дивиденды)", _dash(payout, 0, "%"), f"не выше {cfg['dividend']['payout_max']}%",
         _status_of(payout, lambda v: 0 <= v <= cfg["dividend"]["payout_max"]), GLOSSARY["Payout"]),
        ("P/E", _dash(pe), f"отрасль {_dash(pe_med)}",
         "na" if pe is None or pe_med is None or pe <= 0 else ("ok" if pe <= pe_med else "warn"), GLOSSARY["P/E"]),
        (second[1], _dash(sec, second[2]), f"отрасль {_dash(sec_med, second[2])}",
         "na" if sec is None or sec_med is None or sec <= 0 else ("ok" if sec <= sec_med else "warn"),
         GLOSSARY.get(second[1], "")),
        (rm_name, _dash(rm, 1, "%"), f"отрасль {_dash(rm_med, 1, '%')}",
         "na" if rm is None or rm_med is None else ("ok" if rm >= rm_med else "warn"), GLOSSARY["ROE / ROA"]),
        ("FCF, млрд руб.", _dash(c.last("fcf")), f"за {c.last_year('fcf') or '—'} год",
         _status_of(c.last("fcf"), lambda v: v >= 0), GLOSSARY["FCF"]),
    ]
    return rows


def _li(items, empty: str) -> str:
    return "".join(f"<li>{escape(str(x))}</li>" for x in items) or f"<li>{escape(empty)}</li>"


def detail(r: Report, medians: dict, cfg: dict) -> str:
    """Карточка компании: итог, причины, показатели против отрасли, агенты, дивиденды, плюсы, риски, противоречия."""
    c = r.company
    rows = "".join(
        f'<tr><td><span class="da-dot {st}"></span>{escape(name)}<br><small>{escape(hint)}</small></td>'
        f'<td class="num"><b>{escape(val)}</b></td><td class="num">{escape(ref)}</td></tr>'
        for name, val, ref, st, hint in comparison_rows(r, medians, cfg))
    hist = dps_history(c, cfg["dividend"]["years"])
    top = max([v for _, v in hist if v is not None] + [1e-9])
    bars = "".join(
        '<div class="gap" style="height:100%" title="нет данных"></div>' if v is None else
        f'<div class="{"zero" if v <= 0 else ""}" style="height:{max(v / top * 100, 5):.0f}%" title="{v:g} руб."></div>'
        for _, v in hist)
    yrs = "".join(f"<span>{y}</span>" for y, _ in hist)
    agents = "".join(
        f'<div class="da-ag {v.status}"><i class="{v.status}"></i><h4>{escape(TITLES[v.agent])} · {escape(v.title)} '
        f'<span>({escape(STATUS_TITLES.get(v.status, v.status))})</span></h4><p>{escape(v.details)}</p></div>'
        for v in r.verdicts.values())
    conflicts = [f"{k['title']} — {k['status']}. {k['resolution']}" for k in r.conflicts]
    star = " Входит в число лучших в отрасли." if r.top_pick else ""
    return (
        f'<div class="da-h2">{escape(c.name)} ({escape(c.ticker)})</div>'
        f'<div class="da-verdict {r.cls}"><h3>Итог главного агента: {CLASS_TITLES[r.cls].lower()}</h3>'
        f"<p>{escape(r.reason)}{star}</p><ul>{_li(r.reasons[1:] if len(r.reasons) > 1 else [], '')}</ul></div>"
        '<div class="da-h2">Показатели и сравнение с отраслью</div>'
        '<p class="da-legend"><span class="da-dot ok"></span>в норме <span class="da-dot warn"></span>требует внимания '
        '<span class="da-dot bad"></span>проблема <span class="da-dot missing"></span>нет данных / справочно</p>'
        f'<table class="da-table"><tr><th>Показатель</th><th>Компания</th><th>Отрасль / порог</th></tr>{rows}</table>'
        f'<div class="da-h2">Заключения агентов</div><div class="da-agents">{agents}</div><div class="da-cols">'
        + (f'<div><h5>Дивиденд на акцию, руб.</h5><div class="da-hist">{bars}</div><div class="da-yrs">{yrs}</div>'
           '<p class="da-legend">красный — подтверждённый ноль, штриховка — нет данных</p></div>' if hist else "")
        + f'<div><h5>Положительные факторы</h5><ul>{_li(r.pluses, "нет")}</ul></div>'
        f'<div><h5>Риски и замечания</h5><ul>{_li(r.risks, "явных нет")}</ul></div>'
        + (f'<div><h5>Не хватает данных</h5><ul>{_li(r.missing, "")}</ul></div>' if r.missing else "")
        + (f'<div><h5>Противоречия и их разрешение</h5><ul>{_li(conflicts, "")}</ul></div>' if conflicts else "")
        + "</div>"
    )


def results_table(reports: list[Report], medians: dict) -> pd.DataFrame:
    """Общая таблица результатов (она же выгружается в CSV)."""
    rows = []
    for i, r in enumerate(reports, 1):
        c = r.company
        la = la_ratio(c)
        rows.append({
            "Место": i, "Тикер": c.ticker, "Компания": c.name, "Класс": CLASS_TITLES[r.cls],
            "Лучшая в отрасли": "да" if r.top_pick else "", "Балл": r.score,
            **{TITLES[a]: STATUS_TITLES.get(r.verdicts[a].status, "") if a in r.verdicts else "не запускался"
               for a in ("filter", "debt", "efficiency", "dividend", "valuation")},
            "ND/EBITDA": None if nd_ebitda(c) is None else round(nd_ebitda(c), 2),
            "L/A, %": None if la is None else round(la * 100, 1), "DSI": c.dsi,
            "Источник DSI": c.dsi_source, "Див. доходность, %": c.current("div_yield"),
            "P/E": c.current("pe"), "P/E отрасли": medians.get("pe"),
            "Причина": r.reason, "Не хватает данных": "; ".join(r.missing),
            "Противоречия": "; ".join(f"{k['title']} — {k['status']}" for k in r.conflicts),
            "Данные собраны": c.fetched_at or "демо",
        })
    return pd.DataFrame(rows)


def journal_table(events: list[dict], ticker: str | None = None) -> pd.DataFrame:
    """Журнал взаимодействия агентов таблицей."""
    rows = [{"Время": e["time"][11:23], "Раунд": e["round"],
             "Агент": NAMES.get(e["agent"], e["agent"]) + (f" → {NAMES.get(e['target'], e['target'])}" if e.get("target") else ""),
             "Компания": e["ticker"], "Действие": ACTIONS.get(e["action"], e["action"]),
             "Результат": e["result"], "Статус": STATUS_TITLES.get(e.get("status", ""), ""),
             "Запрос": e["request"], "Причина": e["reason"], "мс": e["duration_ms"]}
            for e in events if ticker is None or e["ticker"] in ("", ticker)]
    return pd.DataFrame(rows)


def sources_table(r: Report) -> pd.DataFrame:
    """Источники данных компании и их состояние."""
    c = r.company
    return pd.DataFrame([{"Источник": k, "Состояние": "работает" if v == "ok" else v} for k, v in c.sources.items()])


def provenance_table(r: Report) -> pd.DataFrame:
    """Происхождение показателей: источник, единица, период, дата."""
    c = r.company
    return pd.DataFrame([{"Показатель": m, "Источник": d.get("source", ""), "Единица": d.get("unit", ""),
                          "Период": d.get("period", "") + (f" (уточнены годы {d['years']})" if d.get("years") else ""),
                          "Получено": d.get("fetched_at", "") or "—"} for m, d in sorted(c.meta.items())])
