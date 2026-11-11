"""Интерфейс Streamlit: streamlit run app.py"""
from __future__ import annotations

import copy

import streamlit as st

from divagents import llm, ui
from divagents.config import load_config, load_sectors
from divagents.graph import run_analysis
from divagents.models import INCOME
from divagents.sources import sample

st.set_page_config(page_title="Отбор дивидендных акций", layout="wide")
st.markdown(ui.CSS, unsafe_allow_html=True)

cfg = copy.deepcopy(load_config())
SOURCES = {"sample": "Демо (вымышленные компании)", "live": "Реальные (ISS, Смарт-Лаб, Доходъ)"}

head = st.empty()
with st.container(key="controls"):
    c1, c2, c3, c4 = st.columns([3, 3, 3, 2], vertical_alignment="bottom")
    source = c1.selectbox("Данные", list(SOURCES), format_func=SOURCES.get, key="source")
    sectors = sample.list_sectors() if source == "sample" else list(load_sectors())
    sector = c2.selectbox("Отрасль", sectors, key="sector")
    nd_max = c3.selectbox("Порог ND/EBITDA", [2.0, 2.5, 3.0], index=1, key="nd",
                          format_func=lambda v: f"не выше {v:.1f}".replace(".", ","))
    run = c4.button("Запустить анализ", key="run", width="stretch")
    with st.expander("Другие пороги и настройки"):
        e1, e2, e3, e4 = st.columns(4)
        la_max = e1.slider("L/A не выше, %", 50, 100, int(cfg["debt"]["la_max"] * 100), 5, key="la")
        dsi_high = e2.slider("DSI высокий от", 0.4, 0.9, float(cfg["dividend"]["dsi_high"]), 0.05, key="dsi")
        top_n = e3.slider("Лучших в отрасли", 1, 3, int(cfg["selection"]["top_per_sector"]), key="top")
        use_llm = e4.checkbox("Тексты от LLM", key="llm", disabled=not llm.available(),
                              help="Нужны переменные окружения LLM_API_KEY и LLM_BASE_URL")
head.markdown(ui.header(source), unsafe_allow_html=True)

cfg["debt"]["nd_ebitda_max"] = nd_max
if la_max != int(cfg["debt"]["la_max"] * 100):      # ручной порог отменяет отраслевые исключения
    cfg["debt"]["la_max"], cfg["debt"]["la_max_by_sector"] = la_max / 100, {}
cfg["dividend"]["dsi_high"] = dsi_high
cfg["selection"]["top_per_sector"] = top_n

params = (source, sector, nd_max, la_max, dsi_high, top_n, use_llm)
if run or st.session_state.get("params") != params:
    try:
        with st.spinner("Агенты работают. В режиме реальных данных первый запуск занимает до пары минут."):
            st.session_state["state"] = run_analysis(sector, source, cfg, use_llm)
            st.session_state["params"] = params
            st.session_state.pop("sel", None)
    except Exception as e:
        st.error(f"Анализ не выполнен: {e}")
        st.stop()

state = st.session_state["state"]
reports = state["reports"]
if not reports:
    st.warning("По отрасли не удалось собрать данные. Проверьте интернет и журнал сбора.")
    st.code("\n".join(state["log"]))
    st.stop()

tickers = [r.company.ticker for r in reports]
if st.session_state.get("sel") not in tickers:
    st.session_state["sel"] = tickers[0]

left, right = st.columns([5, 7], gap="medium")
with left, st.container(key="rank"):
    income = sum(r.cls == INCOME for r in reports)
    st.markdown(f'<div class="da-h2">Рейтинг в отрасли</div><p class="da-stage">Проверено компаний: {len(reports)}. '
                f'Акций дохода: {income}. Звёздочкой отмечены лучшие в отрасли (до {top_n}).</p>',
                unsafe_allow_html=True)
    for i, r in enumerate(reports, 1):
        t = r.company.ticker
        if st.button(ui.row_label(i, r), key=f"row_{t}", width="stretch",
                     type="primary" if t == st.session_state["sel"] else "secondary"):
            st.session_state["sel"] = t
            st.rerun()
with right, st.container(key="detail"):
    picked = reports[tickers.index(st.session_state["sel"])]
    st.markdown(ui.detail(picked, state["medians"], cfg["dividend"]["years"]), unsafe_allow_html=True)

with st.expander("Медианы отрасли и журнал работы агентов"):
    st.write({k: v for k, v in state["medians"].items() if v is not None})
    st.code("\n".join(state["log"]))
st.markdown('<p class="da-foot">Учебный прототип. Результат не является индивидуальной инвестиционной рекомендацией.</p>',
            unsafe_allow_html=True)
