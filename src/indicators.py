"""기술적 지표 모음.

새 지표를 추가하는 법:
  1) 아래처럼 @register("이름") 을 붙인 함수를 하나 만든다.
  2) 함수는 (df, cfg)를 받아 df에 새 컬럼을 추가한다.
  3) config.yaml 의 indicators: 아래에 "이름: 설정값" 한 줄을 추가한다.
"""
from __future__ import annotations

import pandas as pd

INDICATORS: dict = {}


def register(name: str):
    def deco(fn):
        INDICATORS[name] = fn
        return fn
    return deco


@register("ma")
def moving_average(df: pd.DataFrame, windows) -> None:
    """단순 이동평균. 컬럼: MA20, MA60 ..."""
    for w in windows:
        df[f"MA{w}"] = df["Close"].rolling(w).mean()


@register("rsi")
def rsi(df: pd.DataFrame, cfg) -> None:
    """RSI (Wilder 방식). 컬럼: RSI"""
    period = cfg["period"]
    delta = df["Close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = gain / loss
    df["RSI"] = 100 - 100 / (1 + rs)


@register("bollinger")
def bollinger(df: pd.DataFrame, cfg) -> None:
    """볼린저밴드. 컬럼: BB_MID(중심선), BB_UP(상단), BB_LOW(하단), BB_PCTB(밴드 내 위치 0~1)"""
    w, k = cfg["window"], cfg["std"]
    mid = df["Close"].rolling(w).mean()
    sd = df["Close"].rolling(w).std(ddof=0)
    df["BB_MID"] = mid
    df["BB_UP"] = mid + k * sd
    df["BB_LOW"] = mid - k * sd
    df["BB_PCTB"] = (df["Close"] - df["BB_LOW"]) / (df["BB_UP"] - df["BB_LOW"])


@register("atr")
def atr(df: pd.DataFrame, cfg) -> None:
    """ATR(평균 변동폭). 컬럼: ATR"""
    period = cfg["period"]
    prev = df["Close"].shift(1)
    tr = pd.concat(
        [df["High"] - df["Low"], (df["High"] - prev).abs(), (df["Low"] - prev).abs()], axis=1
    ).max(axis=1)
    df["ATR"] = tr.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def apply_all(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """config에 적힌 지표를 전부 계산해서 df에 추가."""
    df = df.copy()
    for name, params in cfg.items():
        if name not in INDICATORS:
            print(f"[경고] '{name}' 지표 함수가 없어서 건너뜀 (indicators.py에 추가 필요)")
            continue
        INDICATORS[name](df, params)
    return df
