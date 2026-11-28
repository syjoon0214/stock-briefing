"""매수·매도 구간 기준 백테스트.

화면에 나오는 '매수 검토 구간 / 매도 검토 구간 / 손절 기준'을 그대로 과거에 적용해서
"이 구간대로 했다면 어땠을까"를 계산해요.

방식
  - 과거 기간의 매일, 그날까지의 데이터만으로 구간을 다시 계산 (미래 데이터 사용 안 함)
  - 다음 날 장중 저가가 매수 구간 상단 이하로 내려오면 매수
      체결가 = 매수 구간 상단 (시가가 이미 그보다 낮으면 시가)
  - 매수할 때의 매도 구간 하단을 목표가, 손절 기준을 손절가로 고정하고, 다음 중 먼저 오는 것으로 매도
      · 장중 저가 <= 손절가 → 손절 (시가가 이미 손절가 아래면 시가)
      · 장중 고가 >= 목표가 → 익절 (시가가 이미 목표가 위면 시가)
      · max_hold_days 경과 → 그날 종가
    같은 날 손절과 익절이 모두 가능하면 보수적으로 손절로 처리
  - 한 번에 한 번만 보유. 수수료·세금·슬리피지는 반영하지 않음
  - 비교용으로 같은 기간 '그냥 보유' 수익률도 계산
"""
from __future__ import annotations

import pandas as pd

from .levels import compute_levels


def _zones_at(df: pd.DataFrame, i: int, ind_cfg: dict, lv_cfg: dict):
    """i번째 날 장 마감 시점에 알 수 있는 정보만으로 계산한 구간."""
    lv = compute_levels(df.iloc[: i + 1], ind_cfg, lv_cfg)
    if not lv["buy_zone"] or not lv["sell_zone"] or lv["stop"] is None:
        return None
    return lv


def run_backtest(df: pd.DataFrame, ind_cfg: dict, lv_cfg: dict, bt_cfg: dict) -> dict:
    max_hold = bt_cfg.get("max_hold_days", 20)
    start = df.index[-1] - pd.DateOffset(years=bt_cfg.get("years", 2))
    first = max(int(df.index.searchsorted(start)), lv_cfg.get("swing_window", 20) + 2)
    n = len(df)
    o, h, l, c = (df[k].to_numpy(dtype=float) for k in ("Open", "High", "Low", "Close"))

    trades = []
    open_trade = None
    i = first
    while i < n - 1:
        z = _zones_at(df, i, ind_cfg, lv_cfg)
        if z is None:
            i += 1
            continue
        buy_hi, target, stop = z["buy_zone"]["high"], z["sell_zone"]["low"], z["stop"]

        # --- 다음 날(i+1) 매수 구간 진입 여부 ---
        e = i + 1
        if l[e] > buy_hi:
            i += 1
            continue
        entry = min(o[e], buy_hi)

        # --- 보유: 진입 당일부터 손절 확인, 익절은 다음 날부터 ---
        j, exit_px, reason = e, None, None
        while j < n:
            if o[j] <= stop and j > e:
                exit_px, reason = o[j], "손절"
            elif l[j] <= stop:
                exit_px, reason = min(stop, entry) if j == e else stop, "손절"
            elif j > e and o[j] >= target:
                exit_px, reason = o[j], "익절"
            elif j > e and h[j] >= target:
                exit_px, reason = target, "익절"
            elif j - e >= max_hold:
                exit_px, reason = c[j], "기간 만료"
            if reason:
                break
            j += 1

        if reason is None:  # 아직 보유 중 -> 집계 제외, 정보로만 남김
            open_trade = {"entry_date": df.index[e].strftime("%Y-%m-%d"), "entry": round(entry, 2),
                          "target": target, "stop": stop,
                          "return_now_pct": round((c[-1] / entry - 1) * 100, 2)}
            break
        trades.append({
            "entry_date": df.index[e].strftime("%Y-%m-%d"),
            "exit_date": df.index[j].strftime("%Y-%m-%d"),
            "entry": round(entry, 2), "exit": round(float(exit_px), 2),
            "return_pct": round((exit_px / entry - 1) * 100, 2),
            "days": j - e, "reason": reason,
        })
        i = j  # 매도한 날 종가 기준으로 다음 구간 계산

    hold = round((c[-1] / c[first] - 1) * 100, 2) if first < n else None
    base = {"method": "구간 전략", "years": bt_cfg.get("years", 2), "buy_hold_pct": hold,
            "open_trade": open_trade}
    if not trades:
        return {**base, "trades": 0, "win_rate": None, "avg_return": None, "history": []}

    rets = [t["return_pct"] for t in trades]
    total = 1.0
    for r in rets:
        total *= 1 + r / 100
    reasons = {k: sum(t["reason"] == k for t in trades) for k in ("익절", "손절", "기간 만료")}
    return {
        **base,
        "trades": len(trades),
        "win_rate": round(sum(r > 0 for r in rets) / len(rets) * 100, 1),
        "avg_return": round(sum(rets) / len(rets), 2),
        "total_return": round((total - 1) * 100, 2),
        "worst": min(rets),
        "best": max(rets),
        "avg_days": round(sum(t["days"] for t in trades) / len(trades), 1),
        "reasons": reasons,
        "history": trades,
    }
