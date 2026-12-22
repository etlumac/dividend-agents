"""Демо-источник: вымышленные компании из data/sample. Работает без интернета."""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from ..config import ROOT, sector_type
from ..models import UNITS, CompanyData

SAMPLE_DIR = ROOT / "data" / "sample"
AS_OF_YEAR = 2026          # год, на который составлены демо-данные (делает демо воспроизводимым)
SOURCE = "Демо-данные (вымышленные компании)"


def companies_from_frames(info: pd.DataFrame, fin: pd.DataFrame) -> list[CompanyData]:
    """Собирает CompanyData из двух таблиц: companies (по строке на компанию) и financials (длинная)."""
    out = []
    for row in info.to_dict("records"):
        c = CompanyData(
            ticker=row["ticker"], name=row["name"], sector=row["sector"],
            sector_type=sector_type(row["sector"]),
            avg_turnover_mln=_num(row.get("avg_turnover_mln")),
            price=_num(row.get("price")),
            dsi=_num(row.get("dsi")), dsi_source=_text(row.get("dsi_source")),
            expected_yield=_num(row.get("expected_yield")), policy_text=_text(row.get("policy_text")),
            news=[t for t in _text(row.get("news")).split(" | ") if t],
            div_check=[t for t in _text(row.get("div_check")).split(" | ") if t],
            sources={SOURCE: "ok"},
        )
        for r in fin[fin["ticker"] == c.ticker].to_dict("records"):
            v = _num(r["value"])
            if v is None:
                continue
            if str(r["year"]).upper() == "LTM":
                c.ltm[r["metric"]] = v
            else:
                c.fin.setdefault(r["metric"], {})[int(r["year"])] = v
        for m in set(c.fin) | set(c.ltm):
            c.meta[m] = {"source": SOURCE, "unit": UNITS.get(m, ""), "period": "отчётный год / LTM", "fetched_at": ""}
        out.append(c)
    return out


def _text(v) -> str:
    return v if isinstance(v, str) else ""


def _num(v) -> float | None:
    return None if v is None or pd.isna(v) else float(v)


def list_sectors(directory: Path = SAMPLE_DIR) -> list[str]:
    """Отрасли, которые есть в демо-данных."""
    return list(pd.read_csv(directory / "companies.csv")["sector"].drop_duplicates())


def load_sector(sector: str, directory: Path = SAMPLE_DIR) -> list[CompanyData]:
    """Компании отрасли из демо-файлов."""
    info = pd.read_csv(directory / "companies.csv")
    fin = pd.read_csv(directory / "financials.csv", dtype={"year": str})
    return companies_from_frames(info[info["sector"] == sector], fin)
