"""주가 데이터 수집 (국내/해외 모두 FinanceDataReader 사용)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

_krx_listing: pd.DataFrame | None = None


def _load_krx_listing() -> pd.DataFrame:
    """KRX 전체 종목 목록 (종목명 -> 코드 변환용). 한 번만 불러와서 재사용."""
    global _krx_listing
    if _krx_listing is None:
        import FinanceDataReader as fdr
        _krx_listing = fdr.StockListing("KRX")[["Code", "Name"]]
    return _krx_listing


def resolve_symbol(market: str, item: str) -> tuple[str, str]:
    """config의 종목 표기를 (코드, 표시이름)으로 바꾼다.

    KR: '005930' -> ('005930', 삼성전자) / '삼성전자' -> ('005930', '삼성전자')
    US: 'AAPL'   -> ('AAPL', 'AAPL')
    """
    item = str(item).strip()
    if market == "US":
        return item.upper(), item.upper()

    listing = None
    try:
        listing = _load_krx_listing()
    except Exception as e:  # 목록 조회가 깨져도 코드로 적은 종목은 계속 진행
        print(f"[경고] KRX 종목 목록 조회 실패: {e}")

    if re.fullmatch(r"\d{6}", item):
        name = item
        if listing is not None:
            hit = listing[listing["Code"] == item]
            if not hit.empty:
                name = hit.iloc[0]["Name"]
        return item, name

    if listing is None:
        raise ValueError(f"'{item}': 종목 목록을 못 불러와서 이름 검색 불가. 6자리 코드로 적어 주세요.")
    hit = listing[listing["Name"] == item]
    if hit.empty:
        cand = listing[listing["Name"].str.contains(item, regex=False)]["Name"].head(5).tolist()
        raise ValueError(f"'{item}' 종목을 찾지 못함. 비슷한 이름: {cand}")
    return hit.iloc[0]["Code"], item


def fetch_ohlcv(code: str, days: int) -> pd.DataFrame:
    """일봉 OHLCV를 가져온다. 컬럼: Open High Low Close Volume, 인덱스: 날짜."""
    import FinanceDataReader as fdr

    start = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    df = fdr.DataReader(code, start)
    if df is None or df.empty:
        raise ValueError(f"{code}: 데이터가 비어 있음")
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])
    df.index = pd.to_datetime(df.index)
    return df.sort_index()


def demo_ohlcv(seed: int, days: int, start_price: float) -> pd.DataFrame:
    """인터넷 없이 테스트할 때 쓰는 가짜 데이터 (랜덤워크)."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end=datetime.now().date(), periods=int(days * 252 / 365))
    ret = rng.normal(0.0004, 0.018, len(idx))
    close = start_price * np.exp(np.cumsum(ret))
    open_ = close * (1 + rng.normal(0, 0.006, len(idx)))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.008, len(idx))))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.008, len(idx))))
    vol = rng.integers(1_000_000, 5_000_000, len(idx))
    return pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": vol}, index=idx
    )
