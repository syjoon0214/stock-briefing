"""매수/매도 검토 구간과 현재 상태(신호) 계산.

이 구간은 정해진 규칙으로 계산한 '참고 수치'예요. 매매 추천이 아니에요.
"""
from __future__ import annotations

import math

import pandas as pd


def _r(x, nd=2):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), nd)


def compute_levels(df: pd.DataFrame, ind_cfg: dict, lv_cfg: dict) -> dict:
    last = df.iloc[-1]
    prev = df.iloc[-2]
    close = float(last["Close"])
    atr = float(last.get("ATR", float("nan")))
    sw = lv_cfg.get("swing_window", 20)

    # ---- 지지/저항 후보 모으기: (가격, 근거) ----
    cands = []
    if "BB_LOW" in df:
        cands += [(last["BB_LOW"], "볼린저 하단"), (last["BB_UP"], "볼린저 상단"),
                  (last["BB_MID"], "볼린저 중심선")]
    for w in ind_cfg.get("ma", []):
        cands.append((last[f"MA{w}"], f"{w}일선"))
    recent = df.iloc[-sw - 1:-1]  # 오늘 제외한 최근 sw일
    cands.append((recent["Low"].min(), f"최근 {sw}일 저점"))
    cands.append((recent["High"].max(), f"최근 {sw}일 고점"))
    cands = [(float(p), why) for p, why in cands if pd.notna(p)]

    # 가까운 순으로 정렬. 볼린저 상단은 지지로, 하단은 저항으로 쓰지 않음
    supports = sorted([c for c in cands if c[0] < close and c[1] != "볼린저 상단"],
                      key=lambda c: -c[0])
    resists = sorted([c for c in cands if c[0] > close and c[1] != "볼린저 하단"],
                     key=lambda c: c[0])
    # 위/아래에 기준선이 하나도 없으면 (신고가·신저가) ATR 2배 거리로 대신함
    if not math.isnan(atr):
        if not resists:
            resists = [(close + 2 * atr, "현재가+ATR 2배 (위쪽 저항선 없음)")]
        if not supports:
            supports = [(close - 2 * atr, "현재가-ATR 2배 (아래쪽 지지선 없음)")]

    def zone(items, width_fallback):
        if not items:
            return None
        top2 = items[:2]
        prices = [p for p, _ in top2]
        lo, hi = min(prices), max(prices)
        if len(top2) == 1 or hi - lo < 1e-9:
            half = (width_fallback if not math.isnan(width_fallback) else lo * 0.01) * 0.5
            lo, hi = lo - half, lo + half
        return {"low": _r(lo), "high": _r(hi), "basis": [w for _, w in top2]}

    buy = zone(supports, atr)
    sell = zone(resists, atr)
    stop = None
    if buy and not math.isnan(atr):
        stop = _r(buy["low"] - lv_cfg.get("stop_atr", 1.0) * atr)

    # ---- 현재 상태 / 신호 ----
    signals = []
    rsi_cfg = ind_cfg.get("rsi", {})
    rsi_v = last.get("RSI")
    if pd.notna(rsi_v):
        if rsi_v <= rsi_cfg.get("oversold", 30):
            signals.append("RSI 과매도")
        elif rsi_v >= rsi_cfg.get("overbought", 70):
            signals.append("RSI 과매수")
        if prev["RSI"] <= rsi_cfg.get("oversold", 30) < rsi_v:
            signals.append("RSI 과매도 탈출 (반등 신호)")
    if "BB_LOW" in df:
        if close <= last["BB_LOW"]:
            signals.append("볼린저 하단 이탈")
        elif close >= last["BB_UP"]:
            signals.append("볼린저 상단 돌파")
    mas = ind_cfg.get("ma", [])
    if len(mas) >= 2:
        s, l = f"MA{mas[0]}", f"MA{mas[1]}"
        if prev[s] <= prev[l] and last[s] > last[l]:
            signals.append(f"골든크로스 ({mas[0]}/{mas[1]})")
        elif prev[s] >= prev[l] and last[s] < last[l]:
            signals.append(f"데드크로스 ({mas[0]}/{mas[1]})")
        trend = "상승 추세" if last[s] > last[l] else "하락 추세"
    else:
        trend = None

    return {
        "date": df.index[-1].strftime("%Y-%m-%d"),
        "close": _r(close),
        "change_pct": _r((close / float(prev["Close"]) - 1) * 100),
        "rsi": _r(rsi_v, 1),
        "bb_pctb": _r(last.get("BB_PCTB"), 2),
        "atr": _r(atr),
        "trend": trend,
        "signals": signals,
        "buy_zone": buy,
        "sell_zone": sell,
        "stop": stop,
    }
