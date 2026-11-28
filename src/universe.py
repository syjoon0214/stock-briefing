"""검색용 전체 종목 목록: 국내 상장 전체(코스피·코스닥) + 미국 S&P500·나스닥100."""
from __future__ import annotations

from datetime import datetime, timedelta
from io import StringIO

import pandas as pd
import requests

_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"}


def _krx_listing() -> pd.DataFrame:
    """국내 종목 목록. 1차: FinanceDataReader, 실패하면 공개 캐시 파일(최근 2주)에서 직접."""
    try:
        import FinanceDataReader as fdr
        df = fdr.StockListing("KRX")
        if len(df) > 1000:
            return df
    except Exception as e:
        print(f"[경고] KRX 목록 1차 조회 실패: {e}")
    base = "https://raw.githubusercontent.com/FinanceData/fdr_krx_data_cache/refs/heads/master/data/listing/krx/"
    for back in range(0, 15):
        day = (datetime.now() - timedelta(days=back)).strftime("%Y-%m-%d")
        try:
            r = requests.get(base + day + ".csv", headers=_UA, timeout=20)
            if r.ok and len(r.text) > 10000:
                return pd.read_csv(StringIO(r.text), index_col=0, dtype={"Code": str, "MarketId": str})
        except Exception:
            pass
    raise RuntimeError("KRX 종목 목록을 가져오지 못함")


def kr_universe(include_konex: bool = False) -> list[dict]:
    df = _krx_listing()
    if "MarketId" in df.columns and not include_konex:
        df = df[df["MarketId"].isin(["STK", "KSQ"])]
    elif "Market" in df.columns and not include_konex:
        df = df[df["Market"].isin(["KOSPI", "KOSDAQ", "KOSDAQ GLOBAL"])]
    mk = {"STK": "코스피", "KSQ": "코스닥", "KNX": "코넥스"}
    out = []
    for _, r in df.iterrows():
        code = str(r["Code"]).zfill(6)
        ex = mk.get(str(r.get("MarketId", "")), str(r.get("Market", "")))
        out.append({"market": "KR", "code": code, "name": str(r["Name"]), "exch": ex})
    return out


def _wiki_table(url: str, ticker_cols=("Symbol", "Ticker", "Ticker symbol")) -> pd.DataFrame:
    r = requests.get(url, headers=_UA, timeout=30)
    r.raise_for_status()
    for t in pd.read_html(StringIO(r.text)):
        cols = [str(c) for c in t.columns]
        tc = next((c for c in ticker_cols if c in cols), None)
        if tc and len(t) >= 90:
            name_col = next((c for c in ("Security", "Company", "Name") if c in cols), None)
            return pd.DataFrame({"ticker": t[tc].astype(str), "name": t[name_col].astype(str) if name_col else t[tc]})
    raise RuntimeError(f"표를 찾지 못함: {url}")


def us_universe() -> list[dict]:
    """S&P500 + 나스닥100. 'BRK.B' 같은 티커는 야후 형식 'BRK-B'로 바꿈."""
    rows = {}
    for label, url in (("S&P500", "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"),
                       ("나스닥100", "https://en.wikipedia.org/wiki/Nasdaq-100")):
        try:
            t = _wiki_table(url)
            for tk, nm in zip(t["ticker"], t["name"]):
                tk = tk.strip().upper().replace(".", "-")
                if tk and tk not in rows:
                    rows[tk] = {"market": "US", "code": tk, "name": nm.strip(), "exch": label}
        except Exception as e:
            print(f"[경고] {label} 목록 조회 실패: {e}")
    return list(rows.values())


def load_universe(cfg: dict) -> list[dict]:
    u_cfg = cfg.get("universe", {})
    items = []
    if u_cfg.get("kr", True):
        try:
            items += kr_universe(u_cfg.get("include_konex", False))
        except Exception as e:
            print(f"[경고] 국내 종목 목록 실패: {e}")
    if u_cfg.get("us", True):
        items += us_universe()
    items = list({i["code"]: i for i in items}.values())  # 중복 제거
    print(f"[전체 종목] 국내 {sum(i['market'] == 'KR' for i in items)}개, "
          f"미국 {sum(i['market'] == 'US' for i in items)}개")
    return items
