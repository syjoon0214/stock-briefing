"""간단한 백테스트: 매수 규칙을 과거 데이터에 적용했을 때 성과.

매수: RSI <= oversold 이거나 종가 <= 볼린저 하단인 날 종가에 매수
매도: 아래 중 먼저 오는 날 종가에 매도
  - 종가 >= 볼린저 중심선 (목표 도달)
  - 종가 <= 매수가 - ATR x stop_atr (손절)
  - max_hold_days 경과
한 번에 한 포지션만 보유. 수수료/세금/슬리피지는 반영하지 않음.
"""
from __future__ import annotations

import pandas as pd


def run_backtest(df: pd.DataFrame, ind_cfg: dict, bt_cfg: dict) -> dict:
    oversold = ind_cfg.get("rsi", {}).get("oversold", 30)
    max_hold = bt_cfg.get("max_hold_days", 20)
    stop_k = bt_cfg.get("stop_atr", 2.0)
    start = df.index[-1] - pd.DateOffset(years=bt_cfg.get("years", 2))
    d = df[df.index >= start].dropna(subset=["RSI", "BB_LOW", "BB_MID", "ATR"])

    trades = []  # (진입일, 청산일, 수익률%, 사유)
    i, n = 0, len(d)
    while i < n - 1:
        row = d.iloc[i]
        if row["RSI"] <= oversold or row["Close"] <= row["BB_LOW"]:
            entry = row["Close"]
            stop = entry - stop_k * row["ATR"]
            j, reason = i + 1, "기간 만료"
            while j < n:
                c = d.iloc[j]["Close"]
                if c >= d.iloc[j]["BB_MID"]:
                    reason = "목표 도달"
                    break
                if c <= stop:
                    reason = "손절"
                    break
                if j - i >= max_hold:
                    break
                j += 1
            if j >= n:  # 아직 보유 중인 거래는 집계에서 제외
                break
            exit_ = d.iloc[j]["Close"]
            trades.append({
                "entry_date": d.index[i].strftime("%Y-%m-%d"),
                "exit_date": d.index[j].strftime("%Y-%m-%d"),
                "return_pct": round((exit_ / entry - 1) * 100, 2),
                "reason": reason,
            })
            i = j + 1
        else:
            i += 1

    if not trades:
        return {"trades": 0, "win_rate": None, "avg_return": None, "history": []}
    rets = [t["return_pct"] for t in trades]
    return {
        "trades": len(trades),
        "win_rate": round(sum(r > 0 for r in rets) / len(rets) * 100, 1),
        "avg_return": round(sum(rets) / len(rets), 2),
        "worst": min(rets),
        "best": max(rets),
        "history": trades,
    }
