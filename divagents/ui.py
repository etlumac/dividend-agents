"""Оформление интерфейса: стили и HTML-блоки для Streamlit (app.py)."""
from __future__ import annotations

from html import escape

from .agents import TITLES
from .agents.common import fmt
from .metrics import dps_history, la_ratio, nd_ebitda
from .models import CLASS_TITLES, INCOME, WATCH, Report

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Nunito+Sans:wght@400;600;700&family=Rubik:wght@500;600&display=swap');
:root{--ink:#14231A;--muted:#5C6A62;--line:#DDE3DC;--accent:#1F7A52;--soft:#E4EBE3;--deep:#12261C;
  --ok:#1F7A52;--warn:#A8741A;--bad:#B4552D;--na:#9AA69F;--ok-bg:#E1F0E7;--warn-bg:#F6EBD2;--bad-bg:#F6E0D6;--tile:#F6F5EF}
html,body,.stApp,.stMarkdown,button,input,select{font-family:'Nunito Sans',Arial,sans-serif}
.block-container{padding-top:3.6rem;max-width:1280px}
.da-head{display:flex;flex-wrap:wrap;align-items:center;gap:12px 24px;margin-bottom:6px}
.da-head h1{font:600 30px/1.15 'Rubik',Arial,sans-serif;margin:0;padding:0;color:var(--ink)}
.da-head p{margin:2px 0 0;color:var(--muted);font-size:15px}
.da-tag{margin-left:auto;font-size:13px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;padding:5px 10px;border-radius:6px}
.da-tag.demo{color:var(--bad);background:var(--bad-bg)} .da-tag.live{color:var(--ok);background:var(--ok-bg)}
.st-key-controls{background:var(--deep);border-radius:14px;padding:16px 20px}
.st-key-controls label p,.st-key-controls .stCaption p{color:#BFD8CB!important}
.st-key-controls label p{font-size:13px;letter-spacing:.05em;text-transform:uppercase}
.st-key-controls .stButton button{background:#5FCB9A;color:#0A130E;border:0;font-weight:700}
.st-key-controls summary,.st-key-controls summary p{color:#F4F2EA!important}
.st-key-controls [data-testid="stExpander"] details{border-color:#294034;background:transparent}
.st-key-rank,.st-key-detail{background:#FFFFFF;border:1px solid var(--line);border-radius:14px;padding:20px}
.da-h2{font:600 20px 'Rubik',Arial,sans-serif;margin:0 0 4px;color:var(--ink)}
.da-stage{font-size:14px;color:var(--muted);margin:0 0 6px}
.st-key-rank .stButton button{justify-content:flex-start;text-align:left;border:1px solid var(--line);border-radius:10px;
  padding:10px 14px;background:transparent;color:var(--ink)}
.st-key-rank .stButton button *{text-align:left;justify-content:flex-start}
.st-key-rank .stButton button>div,.st-key-rank .stButton button>div>div{width:100%}
.st-key-rank .stButton button p{font-size:16px;line-height:1.45}
.st-key-rank .stButton button:hover{border-color:var(--accent);color:var(--ink)}
.st-key-rank .stButton button[kind="primary"]{background:var(--soft);border-color:var(--accent);color:var(--ink)}
.da-verdict{border-radius:12px;padding:16px 20px;margin-bottom:16px}
.da-verdict h3{font:600 23px 'Rubik',Arial,sans-serif;margin:0 0 4px;padding:0;color:var(--ink)}
.da-verdict p{margin:0;color:var(--muted);font-size:15px}
.da-verdict.income{background:var(--ok-bg)} .da-verdict.watch{background:var(--warn-bg)} .da-verdict.reject{background:var(--bad-bg)}
.da-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin-bottom:16px}
.da-kpi{background:var(--tile);border-radius:10px;padding:10px 14px}
.da-kpi span{display:block;font-size:13px;color:var(--muted)}
.da-kpi b{font:600 25px 'Rubik',Arial,sans-serif;font-variant-numeric:tabular-nums;color:var(--ink)}
.da-agents{display:flex;flex-direction:column;gap:8px}
.da-ag{display:grid;grid-template-columns:auto 1fr;gap:4px 14px;border:1px solid var(--line);border-radius:10px;padding:12px 14px;align-items:center}
.da-ag i{width:12px;height:12px;border-radius:50%;display:block}
.da-ag i.ok{background:var(--ok)} .da-ag i.warn{background:var(--warn)} .da-ag i.bad{background:var(--bad)} .da-ag i.na{background:var(--na)}
.da-ag h4{margin:0;padding:0;font-size:16px;font-weight:700;color:var(--ink)}
.da-ag p{grid-column:2;margin:0;font-size:15px;color:var(--muted)}
.da-cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:16px;margin-top:16px}
.da-cols h5{margin:0 0 4px;padding:0;font-size:13px;letter-spacing:.05em;text-transform:uppercase;color:var(--muted);font-weight:700}
.da-cols ul{margin:0;padding-left:20px;font-size:15px;color:var(--ink)}
.da-hist{display:flex;gap:6px;align-items:flex-end;height:64px;margin-top:6px}
.da-hist div{flex:1;background:var(--accent);border-radius:3px 3px 0 0;min-height:3px}
.da-hist div.zero{background:var(--bad)}
.da-yrs{display:flex;gap:6px;font-size:12px;color:var(--muted)} .da-yrs span{flex:1;text-align:center}
.da-foot{color:var(--muted);font-size:14px;margin-top:8px}
</style>
"""


def header(source: str) -> str:
    """Шапка страницы с пометкой режима данных."""
    tag = ('<span class="da-tag demo">Демо · вымышленные данные</span>' if source == "sample"
           else '<span class="da-tag live">Реальные данные</span>')
    return ('<div class="da-head"><div><h1>Отбор дивидендных акций</h1>'
            '<p>Многоагентная система по алгоритму мультипликаторного анализа</p></div>' + tag + "</div>")


def row_label(i: int, r: Report) -> str:
    """Подпись строки рейтинга (кнопка): место, название, класс и ключевые цифры."""
    c = r.company
    color = {INCOME: "green", WATCH: "orange"}.get(r.cls, "red")
    star = " ★" if r.top_pick else ""
    nd = "—" if c.sector_type == "bank" else _dash(nd_ebitda(c))
    return (f"**{i}. {c.name}**{star} :{color}-background[{CLASS_TITLES[r.cls]}]  \n"
            f"DSI {_dash(c.dsi, 2)} · P/E {_dash(c.current('pe'))} · ND/EBITDA {nd}")


def _dash(v, digits: int = 1) -> str:
    return "—" if v is None else fmt(v, digits)


def detail(r: Report, medians: dict, years: int = 5) -> str:
    """Правая панель: итог, показатели, вердикты агентов, дивиденды, плюсы и риски."""
    c = r.company
    la = la_ratio(c)
    second = {"bank": ("pbv", "P/B", 2), "sales": ("ps", "P/S", 2)}.get(c.sector_type, ("ev_ebitda", "EV/EBITDA", 1))
    kpis = [
        ("ND/EBITDA", "—" if c.sector_type == "bank" else _dash(nd_ebitda(c))),
        ("L/A", "—" if la is None else f"{la * 100:.0f}%"),
        ("DSI", _dash(c.dsi, 2)),
        ("Див. доходность", "—" if c.current("div_yield") is None else fmt(c.current("div_yield")) + "%"),
        ("P/E, компания / отрасль", f"{_dash(c.current('pe'))} / {_dash(medians.get('pe'))}"),
        (f"{second[1]}, компания / отрасль",
         f"{_dash(c.current(second[0]), second[2])} / {_dash(medians.get(second[0]), second[2])}"),
    ]
    hist = dps_history(c, years)
    top = max([v for _, v in hist] + [1e-9])
    bars = "".join(f'<div class="{"zero" if v <= 0 else ""}" style="height:{max(v / top * 100, 5):.0f}%" '
                   f'title="{v:g} руб."></div>' for _, v in hist)
    yrs = "".join(f"<span>{y}</span>" for y, _ in hist)
    agents = "".join(
        f'<div class="da-ag"><i class="{v.status}"></i><h4>{escape(TITLES[v.agent])} · {escape(v.title)}</h4>'
        f"<p>{escape(v.details)}</p></div>" for v in r.verdicts.values())
    lst = lambda items, empty: "".join(f"<li>{escape(x)}</li>" for x in items) or f"<li>{empty}</li>"  # noqa: E731
    return (
        f'<div class="da-h2">{escape(c.name)} ({escape(c.ticker)}), разбор по агентам</div>'
        f'<div class="da-verdict {r.cls}"><h3>Итог главного агента: {CLASS_TITLES[r.cls].lower()}</h3>'
        f"<p>{escape(r.summary)}</p></div>"
        '<div class="da-kpis">' + "".join(f'<div class="da-kpi"><span>{k}</span><b>{v}</b></div>' for k, v in kpis)
        + f'</div><div class="da-agents">{agents}</div><div class="da-cols">'
        + (f'<div><h5>Дивиденд на акцию, руб.</h5><div class="da-hist">{bars}</div><div class="da-yrs">{yrs}</div></div>'
           if hist else "")
        + f'<div><h5>Плюсы</h5><ul>{lst(r.pluses, "нет")}</ul></div>'
        f'<div><h5>Риски и замечания</h5><ul>{lst(r.risks, "явных нет")}</ul></div></div>'
    )
