"""차트 웹페이지(앱)와 기록(results/)에 쓸 JSON 저장.

종목 파일은 수천 개가 되므로 용량을 줄인 형식으로 저장해요.
  t: 날짜 목록, o/h/l/c/v: 시가/고가/저가/종가/거래량 (t와 같은 순서)
  lines: 지표선 (t와 같은 순서, 값이 없으면 null)
  trades: 구간 전략 과거 거래 [매수일, 매도일, 수익률%]
  meta: 종목 정보, 매수·매도 구간, 과거 성과 요약
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pandas as pd

CHART_DAYS = 250  # 앱 차트에 보여줄 최근 거래일 수 (약 1년)


def _num(v, nd):
    if v is None:
        return None
    v = float(v)
    if math.isnan(v):
        return None
    v = round(v, nd)
    return int(v) if nd == 0 or v.is_integer() else v


def safe_name(code: str) -> str:
    """파일 이름에 쓸 수 있게 정리 (BRK-B 같은 티커 포함)."""
    return re.sub(r"[^0-9A-Za-z._-]", "_", str(code))


def chart_json(df: pd.DataFrame, ind_cfg: dict, backtest: dict, meta: dict) -> dict:
    d = df.tail(CHART_DAYS)
    nd = 0 if meta.get("market") == "KR" else 2
    out = {
        "v": 2,
        "meta": meta,
        "t": [t.strftime("%Y-%m-%d") for t in d.index],
        "o": [_num(x, nd) for x in d["Open"]],
        "h": [_num(x, nd) for x in d["High"]],
        "l": [_num(x, nd) for x in d["Low"]],
        "c": [_num(x, nd) for x in d["Close"]],
        "vol": [_num(x, 0) for x in d["Volume"]],
        "lines": {},
    }
    line_cols = [f"MA{w}" for w in ind_cfg.get("ma", [])] + ["BB_UP", "BB_MID", "BB_LOW"]
    for col in line_cols:
        if col in d:
            out["lines"][col] = [_num(x, nd) for x in d[col]]
    if "RSI" in d:
        out["lines"]["RSI"] = [_num(x, 1) for x in d["RSI"]]
    first = out["t"][0] if out["t"] else ""
    out["trades"] = [[t["entry_date"], t["exit_date"], t["return_pct"]]
                     for t in backtest.get("history", []) if t["entry_date"] >= first]
    return out


def index_row(r: dict) -> list:
    """검색 색인 한 줄: [코드, 이름, 시장, 거래소, 종가, 등락률, RSI]"""
    lv = r["levels"]
    return [r["code"], r["name"], r["market"], r.get("exch", ""), lv["close"], lv["change_pct"], lv["rsi"]]


def write_json(path: Path, obj, compact: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if compact:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    else:
        text = json.dumps(obj, ensure_ascii=False, indent=1)
    path.write_text(text, encoding="utf-8")
