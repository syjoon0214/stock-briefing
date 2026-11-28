"""차트 웹페이지(docs/)와 기록(results/)에 쓸 JSON 저장."""
from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

CHART_DAYS = 250  # 웹 차트에 보여줄 최근 거래일 수 (약 1년)


def _clean(v):
    if v is None:
        return None
    v = float(v)
    return None if math.isnan(v) else round(v, 4)


def chart_json(df: pd.DataFrame, ind_cfg: dict, backtest: dict) -> dict:
    d = df.tail(CHART_DAYS)
    times = [t.strftime("%Y-%m-%d") for t in d.index]
    out = {
        "candles": [
            {"time": t, "open": _clean(o), "high": _clean(h), "low": _clean(l), "close": _clean(c)}
            for t, o, h, l, c in zip(times, d["Open"], d["High"], d["Low"], d["Close"])
        ],
        "volume": [{"time": t, "value": _clean(v)} for t, v in zip(times, d["Volume"])],
        "lines": {},
    }
    line_cols = [f"MA{w}" for w in ind_cfg.get("ma", [])] + ["BB_UP", "BB_MID", "BB_LOW", "RSI"]
    for col in line_cols:
        if col in d:
            out["lines"][col] = [
                {"time": t, "value": _clean(v)} for t, v in zip(times, d[col]) if pd.notna(v)
            ]
    # 과거 백테스트 매수/매도 지점 (차트 범위 안에 있는 것만)
    first = times[0] if times else ""
    out["trades"] = [t for t in backtest.get("history", []) if t["entry_date"] >= first]
    return out


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
