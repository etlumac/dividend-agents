"""Интерфейс Streamlit: streamlit run app.py"""
from __future__ import annotations

import copy
import json
import logging

import streamlit as st

from divagents import llm, ui
from divagents.config import load_config, load_sectors
from divagents.graph import NODE_TITLES, journal_lines, stream_analysis
from divagents.models import CLASS_TITLES, INCOME, INSUFFICIENT, REJECT, WATCH
from divagents.sources import cache, sample

st.set_page_config(page_title="Отбор дивидендных акций", layout="wide")


class _IgnoreConnectionReset(logging.Filter):
    """Windows: при закрытии или перезагрузке вкладки asyncio печатает ConnectionResetError [WinError 10054].
    Это штатный разрыв соединения браузера со Streamlit, на работу не влияет — не засоряем журнал."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not (record.exc_info and isinstance(record.exc_info[1], ConnectionResetError))


_asyncio_log = logging.getLogger("asyncio")
if not any(isinstance(f, _IgnoreConnectionReset) for f in _asyncio_log.filters):
    _asyncio_log.addFilter(_IgnoreConnectionReset())
st.markdown(ui.CSS, unsafe_allow_html=True)

cfg = copy.deepcopy(load_config())
SOURCES = {"sample": "Демонстрационные данные (вымышленные компании)",
           "live": "Реальные данные из внешних источников",
           "snapshot": "Сохранённые реальные данные (без интернета)"}


def sector_tickers(source: str, sector: str) -> list[str]:
    """Компании отрасли для выбора."""
    if source == "sample":
        return [c.ticker for c in sample.load_sector(sector)]
    if source == "snapshot":
        hit = cache.load(cache.key(sector), None, cache.SNAPSHOT_DIR)
        return [c.ticker for c in hit[0]] if hit else []
    return list((load_sectors().get(sector) or {}).get("tickers", []))


head = st.empty()
with st.container(key="controls"):
    c1, c2, c3, c4 = st.columns([3, 2, 4, 2], vertical_alignment="bottom")
    source = c1.selectbox("Режим данных", list(SOURCES), format_func=SOURCES.get, key="source")
    sectors = sample.list_sectors() if source == "sample" else list(load_sectors())
    if source == "snapshot":
        sectors = [s for s in sectors if (cache.SNAPSHOT_DIR / f"{cache.key(s)}.json").exists()] or sectors
    sector = c2.selectbox("Отрасль", sectors, key="sector")
    options = sector_tickers(source, sector)
    chosen = c3.multiselect("Компании (пусто — все)", options, key=f"tickers_{source}_{sector}")
    run = c4.button("Запустить анализ", key="run", width="stretch")
    with st.expander("Пороги и настройки"):
        e1, e2, e3, e4 = st.columns(4)
        nd_max = e1.selectbox("ND/EBITDA не выше", [2.0, 2.5, 3.0], index=1, key="nd",
                              format_func=lambda v: f"{v:.1f}".replace(".", ","))
        la_max = e2.slider("L/A не выше, %", 50, 100, int(cfg["debt"]["la_max"] * 100), 5, key="la")
        dsi_high = e3.slider("DSI высокий от", 0.4, 0.9, float(cfg["dividend"]["dsi_high"]), 0.05, key="dsi")
        top_n = e4.slider("Лучших в отрасли", 1, 3, int(cfg["selection"]["top_per_sector"]), key="top")
        f1, f2 = st.columns(2)
        rounds = f1.slider("Раундов перепроверки (0 — без обратной связи)", 0, 3,
                           int(cfg["feedback"]["max_rounds"]), key="rounds")
        refresh = f2.checkbox("Обновить реальные данные (не брать кэш)", key="refresh", disabled=source != "live")
use_llm = llm.available(cfg)      # объяснения от LLM — автоматически, если LLM настроен; иначе шаблон
head.markdown(ui.header(source), unsafe_allow_html=True)

cfg["debt"]["nd_ebitda_max"] = nd_max
if la_max != int(cfg["debt"]["la_max"] * 100):      # ручной порог отменяет отраслевые исключения
    cfg["debt"]["la_max"], cfg["debt"]["la_max_by_sector"] = la_max / 100, {}
cfg["dividend"]["dsi_high"] = dsi_high
cfg["selection"]["top_per_sector"] = top_n
cfg["feedback"]["max_rounds"] = rounds

params = (source, sector, tuple(chosen), nd_max, la_max, dsi_high, top_n, rounds, use_llm)
if run or st.session_state.get("params") != params:
    try:
        with st.status("Агенты работают…", expanded=False) as status:
            if use_llm:
                st.write("LLM настроен: объяснения сформирует модель (повторные запуски берут их из кэша)")
            final = None
            for kind, node, update in stream_analysis(sector, source, cfg, use_llm, refresh and run, chosen or None):
                if kind == "done":
                    final = update
                    continue
                extra = ""
                if node == "review" and update.get("pending"):
                    extra = f": запросов на уточнение {len(update['pending'])}"
                elif node == "refine":
                    ok = sum(1 for x in update.get("feedback", []) if x["status"] == "resolved")
                    extra = f": уточнено {ok} из {len(update.get('feedback', []))}"
                st.write(NODE_TITLES.get(node, node) + extra)
            status.update(label="Анализ завершён", state="complete")
        st.session_state["state"], st.session_state["params"] = final, params
        st.session_state["cfg"] = cfg
        st.session_state.pop("sel", None)
    except FileNotFoundError as e:
        st.error(str(e))
        st.stop()
    except Exception as e:  # noqa: BLE001 — показать пользователю понятную ошибку вместо трассировки
        st.error(f"Анализ не выполнен: {type(e).__name__}: {e}")
        st.stop()

state = st.session_state["state"]
cfg = st.session_state.get("cfg", cfg)
reports = state["reports"]
if not reports:
    st.warning("По отрасли не удалось собрать данные. Проверьте интернет и журнал сбора.")
    st.code("\n".join(state["log"]))
    st.stop()

# Сводка.
counts = {k: sum(r.cls == k for r in reports) for k in (INCOME, WATCH, REJECT, INSUFFICIENT)}
m = st.columns(6)
m[0].metric("Проверено компаний", len(reports))
for col, k in zip(m[1:5], (INCOME, WATCH, REJECT, INSUFFICIENT)):
    col.metric(CLASS_TITLES[k], counts[k])
resolved = sum(1 for x in state.get("feedback", []) if x["status"] == "resolved")
m[5].metric("Уточнений данных", f"{resolved} из {len(state.get('feedback', []))}", help=f"Раундов: {state.get('round', 0)}")

# Предупреждения и ошибки источников.
problems = sorted({f"{r.company.ticker}: {k} — {v}" for r in reports for k, v in r.company.sources.items() if v != "ok"})
dates = sorted({r.company.fetched_at[:16].replace("T", " ") for r in reports if r.company.fetched_at})
if source == "sample":
    st.info("Демонстрационный режим: компании и цифры вымышленные.")
elif dates:
    st.caption(f"Данные собраны: {', '.join(dates)}.")
if problems:
    with st.expander(f"Предупреждения об источниках данных ({len(problems)})", expanded=False):
        st.markdown("\n".join(f"- {p}" for p in problems))

tickers = [r.company.ticker for r in reports]
if st.session_state.get("sel") not in tickers:
    st.session_state["sel"] = tickers[0]

tab_card, tab_table, tab_log, tab_src, tab_help = st.tabs(
    ["Рейтинг и карточка компании", "Таблица результатов", "Журнал агентов", "Источники и данные",
     "Как читать показатели"])

with tab_card:
    left, right = st.columns([4, 8], gap="medium")
    with left, st.container(key="rank"):
        st.markdown(f'<div class="da-h2">Рейтинг в отрасли</div><p class="da-stage">★ — лучшие «акции дохода» '
                    f'(до {top_n}). Цвет — итоговый класс; серый — недостаточно данных.</p>', unsafe_allow_html=True)
        for i, r in enumerate(reports, 1):
            t = r.company.ticker
            if st.button(ui.row_label(i, r), key=f"row_{t}", width="stretch",
                         type="primary" if t == st.session_state["sel"] else "secondary"):
                st.session_state["sel"] = t
                st.rerun()
    with right, st.container(key="detail"):
        picked = reports[tickers.index(st.session_state["sel"])]
        st.markdown(ui.detail(picked, state["medians"], cfg), unsafe_allow_html=True)
        with st.expander("Объяснение решения с помощью ИИ", expanded=True):
            res = picked.explanation      # сформировано во время анализа: модель или шаблон, если не удалось
            how = "LLM" + (" (из кэша)" if res.get("cached") else "") if res["method"] == "llm" else "шаблон без LLM"
            st.caption(f"Способ: {how}. {res['reason']}. Класс и рейтинг считает программа, объяснение их не меняет.")
            e = res["explanation"]
            st.markdown(f"**Кратко.** {e['summary']}")
            for field, title in (("strengths", "Сильные стороны"), ("risks", "Основные риски")):
                if e[field]:
                    st.markdown(f"**{title}**\n" + "\n".join(f"- {x}" for x in e[field]))
            st.markdown(f"**Почему система приняла такое решение.** {e['decision_explanation']}")
            for field, title in (("conflicts", "Противоречия"), ("reconsideration_conditions", "Когда оценка может измениться"),
                                 ("missing_data", "Каких данных не хватает"), ("limitations", "Ограничения анализа")):
                if e[field]:
                    st.markdown(f"**{title}**\n" + "\n".join(f"- {x}" for x in e[field]))
            if res.get("data_request"):
                dr = res["data_request"]
                st.caption("LLM запросил данные: " + json.dumps(dr["request"], ensure_ascii=False)
                           + (f" — отклонено: {dr['error']}" if dr["error"] else " — выполнено при анализе."))

with tab_table:
    df = ui.results_table(reports, state["medians"])
    st.dataframe(df, hide_index=True, width="stretch")
    st.download_button("Скачать результаты (CSV)", df.to_csv(index=False, sep=";").encode("utf-8-sig"),
                       file_name=f"results_{cache.key(sector)}.csv", mime="text/csv")
    st.caption("Разделитель — точка с запятой, кодировка UTF-8 с BOM: файл открывается в Excel.")

with tab_log:
    who = st.selectbox("Компания", ["Все"] + tickers, key="log_ticker")
    jt = ui.journal_table(state["events"], None if who == "Все" else who)
    st.dataframe(jt, hide_index=True, width="stretch", height=420)
    st.download_button("Скачать журнал (CSV)", jt.to_csv(index=False, sep=";").encode("utf-8-sig"),
                       file_name="journal.csv", mime="text/csv")
    with st.expander("Журнал текстом"):
        st.code("\n".join(journal_lines(state, None if who == "Все" else who)), language=None)

with tab_src:
    picked = reports[tickers.index(st.session_state["sel"])]
    st.markdown(f"**{picked.company.name} ({picked.company.ticker})** — компанию можно выбрать в рейтинге.")
    st.caption(f"Данные собраны: {picked.company.fetched_at or 'демо-файл'}.")
    s1, s2 = st.columns([2, 3])
    with s1:
        st.markdown("**Источники**")
        st.dataframe(ui.sources_table(picked), hide_index=True, width="stretch")
        if picked.company.warnings:
            st.markdown("**Предупреждения о качестве данных**\n" + "\n".join(f"- {w}" for w in picked.company.warnings))
    with s2:
        st.markdown("**Происхождение показателей**")
        st.dataframe(ui.provenance_table(picked), hide_index=True, width="stretch")
    st.markdown("**Медианы отрасли** (по скольким компаниям посчитаны)")
    counts_m = state["medians"].get("_counts", {})
    st.dataframe([{"Показатель": k, "Медиана": v, "Компаний": counts_m.get(k)}
                  for k, v in state["medians"].items() if not k.startswith("_")], hide_index=True)

with tab_help:
    st.markdown("\n".join(f"- **{k}** — {v}" for k, v in ui.GLOSSARY.items()))
    st.markdown("Классы: **Акция дохода** — все обязательные условия выполнены; **Наблюдать** — нарушений нет, "
                "но есть замечания; **Отклонить** — подтверждённое нарушение; **Недостаточно данных** — "
                "обоснованно решить нельзя. Подробнее — FINANCIAL_RULES.md.")

st.markdown('<p class="da-foot">Учебный проект. Результат не является индивидуальной инвестиционной рекомендацией.</p>',
            unsafe_allow_html=True)
