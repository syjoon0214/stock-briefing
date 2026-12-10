"""재무 건전성 점검 + 실적 발표(어닝 서프라이즈/쇼크) 판정.

데이터 출처 (모두 무료)
  국내: 네이버 금융 종목 메인의 '기업실적분석' 표 (FnGuide 제공)
        - 연간 4개, 분기 6개 열. (E)가 붙은 열 = 증권사 컨센서스(추정치)
        - 잠정실적 공시일: 네이버 금융 종목 공시 목록
  미국: 야후 파이낸스 (yfinance) 재무제표, EPS·매출 추정치, 과거 실적 vs 추정치

실적 판정 방법
  - 국내는 '영업이익', 미국은 'EPS'를 기준으로 비교 (각 시장에서 실적을 평가하는 일반적인 기준)
  - 국내 컨센서스는 과거 값이 남지 않아서, 매일 발표 전 컨센서스를 기록해 두었다가
    실적이 나오면 '발표 직전 컨센서스'와 비교해요. (기록을 시작한 뒤 다음 발표부터 비교 가능)
  - 기대치(위스퍼 넘버) 우선순위
      1) whispers.json 에 직접 적은 값 (앱의 '기대치 입력' 버튼)
      2) EW_API_KEY 가 있으면 Earnings Whispers 의 위스퍼 넘버 (미국 종목)
      3) 둘 다 없으면 '추정 기대치' = 컨센서스 × (1 + 이 회사의 최근 4번 평균 서프라이즈)
         → 진짜 위스퍼 넘버가 아니라 '이 회사는 늘 이 정도 웃돌았다'를 반영한 추정치

모든 점수·판정은 규칙으로 계산한 참고값이며 투자 권유가 아닙니다.
"""
from __future__ import annotations

import json
import math
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

KST = ZoneInfo("Asia/Seoul")
_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"}

AMOUNT_ROWS = {"매출액", "영업이익", "당기순이익", "영업현금흐름", "잉여현금흐름"}
PER_SHARE_ROWS = {"EPS", "BPS", "주당배당금"}
TIMES_ROWS = {"PER", "PBR", "이자보상배율"}


def today_kst() -> date:
    return datetime.now(KST).date()


# ================================================================ 공통 도구
def _f(x):
    """숫자로 바꾸기 (NaN·빈칸·문자는 None)."""
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) or math.isinf(v) else v


def _r(x, nd=2):
    v = _f(x)
    return None if v is None else round(v, nd)


def pct(a, b):
    """a가 b보다 몇 % 큰지 (b가 음수여도 방향이 맞게 절댓값으로 나눔)."""
    a, b = _f(a), _f(b)
    if a is None or b is None or abs(b) < 1e-12:
        return None
    return (a - b) / abs(b) * 100


def plabel(ts) -> str:
    """날짜 → 'YYYY.MM' (결산 기간 표기)."""
    ts = pd.Timestamp(ts)
    return f"{ts.year}.{ts.month:02d}"


def shift_period(p: str, months: int) -> str:
    y, m = int(p[:4]), int(p[5:7])
    k = y * 12 + (m - 1) + months
    return f"{k // 12}.{k % 12 + 1:02d}"


def fmt_value(key: str, v, market: str) -> str:
    """화면·텔레그램 표시용. 국내 금액 단위=억원, 미국 금액 단위=백만달러."""
    v = _f(v)
    if v is None:
        return "-"
    if key in AMOUNT_ROWS:
        if market == "KR":
            return f"{v / 10000:,.1f}조" if abs(v) >= 10000 else f"{v:,.0f}억"
        return f"${v / 1000:,.2f}B" if abs(v) >= 1000 else f"${v:,.0f}M"
    if key in PER_SHARE_ROWS:
        return f"{v:,.0f}원" if market == "KR" else f"${v:,.2f}"
    if key in TIMES_ROWS:
        return f"{v:,.1f}배"
    return f"{v:,.1f}%"


def parse_whisper_value(v):
    """whispers.json 값: 숫자 또는 '15조', '9,800억', '15.2조 3000억' 같은 글자 (국내는 억원으로 바꿈)."""
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").replace(" ", "")
    m = re.fullmatch(r"(?:(-?[\d.]+)조)?(?:(-?[\d.]+)억?)?(?:원)?", s)
    if not m or (m.group(1) is None and m.group(2) is None):
        return None
    return float(m.group(1) or 0) * 10000 + float(m.group(2) or 0)


def load_whispers(root: Path) -> dict:
    p = root / "whispers.json"
    if not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"[경고] whispers.json 형식 오류: {e}")
        return {}
    out = {}
    for code, per in raw.items():
        if code.startswith("_") or not isinstance(per, dict):
            continue
        for period, val in per.items():
            v = parse_whisper_value(val)
            if v is not None and re.fullmatch(r"\d{4}\.\d{2}", period):
                out.setdefault(str(code), {})[period] = v
    return out


def _get(url, **kw):
    kw.setdefault("timeout", 20)
    headers = {**_UA, **kw.pop("headers", {})}
    r = requests.get(url, headers=headers, **kw)
    r.raise_for_status()
    return r


def _decode(content: bytes) -> str:
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return content.decode("cp949", errors="replace")   # 네이버 금융은 EUC-KR


# ================================================================ 국내: 재무 요약 표 (네이버 금융 → FnGuide → 네이버 모바일)
def _num(text: str):
    s = re.sub(r"[,\s\xa0]", "", text or "")
    if not re.fullmatch(r"-?\d+(\.\d+)?", s):
        return None
    return float(s)


KR_ROWS = ["영업이익률", "순이익률", "당기순이익", "영업이익", "매출액", "ROE", "ROA", "부채비율", "당좌비율", "유보율",
           "EPS", "BPS", "PER", "PBR", "주당배당금", "DPS", "시가배당률", "배당수익률", "배당성향"]
KR_ALIAS = {"DPS": "주당배당금", "배당수익률": "시가배당률"}


def _canon(text: str) -> str:
    """행 이름 통일: 'ROE(지배주주)'→'ROE', 'EPS(원)'→'EPS', '영업이익(발표기준)'→'영업이익' (증가율 같은 다른 행은 그대로)."""
    t = re.sub(r"\s+", "", text or "")
    for k in sorted(KR_ROWS, key=len, reverse=True):
        if t.startswith(k) and (len(t) == len(k) or t[len(k)] == "("):
            return KR_ALIAS.get(k, k)
    return t.split("(")[0][:20]


def _period(text: str):
    m = re.search(r"(\d{4})\s*[./]?\s*(\d{2})", text or "")
    if not m or not (1 <= int(m.group(2)) <= 12):
        return None
    return f"{m.group(1)}.{m.group(2)}", bool(re.search(r"\(\s*E\s*\)|E\)$", re.sub(r"\s+", "", text)))


def _segments(periods: list, rows: dict) -> dict:
    """기간 목록을 연간·분기 묶음으로 나눔 (기간이 거꾸로 가면 새 묶음, 간격 12개월=연간, 3개월=분기)."""
    segs, cur = [], []
    for i, (p, e) in enumerate(periods):
        if cur and p <= periods[cur[-1]][0]:
            segs.append(cur)
            cur = []
        cur.append(i)
    if cur:
        segs.append(cur)
    out = {}
    for idx in segs:
        ps = [periods[i][0] for i in idx]
        gaps = [(int(b[:4]) * 12 + int(b[5:])) - (int(a[:4]) * 12 + int(a[5:])) for a, b in zip(ps, ps[1:])]
        kind = "annual" if gaps and float(np.median(gaps)) >= 9 else "quarter" if gaps else None
        tbl = {"periods": ps, "est": [periods[i][1] for i in idx],
               "rows": {k: [v[i] if i < len(v) else None for i in idx] for k, v in rows.items()}}
        has = any(x is not None for k in ("매출액", "영업이익") for x in tbl["rows"].get(k, []))
        if kind and has and kind not in out:
            out[kind] = tbl
    return out


def parse_period_tables(html: str) -> dict:
    """HTML 안의 '기간별 재무 요약 표'(네이버 기업실적분석, FnGuide Financial Highlight 등)를 찾아
    {"annual": 표, "quarter": 표} 로. 표 = {"periods": [...], "est": [...], "rows": {"매출액": [...], ...}}"""
    import lxml.html

    doc = lxml.html.fromstring(html)
    found = {}
    for t in doc.xpath("//table"):
        heads = t.xpath(".//thead//th") or t.xpath(".//tr[1]/th | .//tr[2]/th")
        # 머리글 칸 글자 (설명 풍선말 dl 안의 글자는 빼고 — '(E) : 추정치' 같은 설명이 섞이지 않게)
        periods = [x for x in (_period("".join(th.xpath(".//text()[not(ancestor::dl)]"))) for th in heads) if x]
        if len(periods) < 2:
            continue
        rows = {}
        for tr in t.xpath(".//tbody/tr") or t.xpath(".//tr[td]"):
            th = tr.xpath("./th")
            if not th:
                continue
            first = th[0].xpath(".//text()[normalize-space()]")   # 설명 풍선말 등은 빼고 첫 글자만
            label = _canon(first[0] if first else th[0].text_content())
            if label and label not in rows:
                rows[label] = [_num(td.text_content()) for td in tr.xpath("./td")]
        for kind, tbl in _segments(periods, rows).items():
            found.setdefault(kind, tbl)
        if "annual" in found and "quarter" in found:
            break
    return found


def parse_naver_main(html: str) -> dict:
    found = parse_period_tables(html)
    if "quarter" not in found and "annual" not in found:
        raise ValueError("기업실적분석 표 없음")
    sector = None
    m = re.search(r"type=upjong&(?:amp;)?no=\d+[^>]*>\s*([^<]+?)\s*</a>", html)
    if m:
        sector = m.group(1)
    empty = {"periods": [], "est": [], "rows": {}}
    return {"annual": found.get("annual", empty), "quarter": found.get("quarter", empty), "sector": sector}


def parse_naver_mobile(j) -> dict:
    """네이버 모바일 증권 재무 JSON (trTitleList + rowList) → 표."""
    def find(o):
        if isinstance(o, dict):
            if "trTitleList" in o and "rowList" in o:
                return o
            for v in o.values():
                r = find(v)
                if r:
                    return r
        elif isinstance(o, list):
            for v in o:
                r = find(v)
                if r:
                    return r
        return None
    fi = find(j)
    if not fi:
        raise ValueError("JSON 에 trTitleList/rowList 없음")
    keys, periods = [], []
    for t in fi["trTitleList"]:
        pe = _period(str(t.get("title") or t.get("key") or ""))
        if not pe:
            continue
        est = pe[1] or str(t.get("isConsensus", "N")).upper() in ("Y", "TRUE")
        keys.append(t.get("key"))
        periods.append((pe[0], est))
    rows = {}
    for r in fi["rowList"]:
        label = _canon(str(r.get("title") or ""))
        cols = r.get("columns") or {}
        if label and label not in rows:
            rows[label] = [_num(str((cols.get(k) or {}).get("value", ""))) if isinstance(cols.get(k), dict)
                           else _num(str(cols.get(k) or "")) for k in keys]
    return {"periods": [p for p, _ in periods], "est": [e for _, e in periods], "rows": rows}


def _diag(r, text: str) -> str:
    title = re.search(r"<title[^>]*>(.*?)</title>", text or "", re.S | re.I)
    t = re.sub(r"\s+", " ", title.group(1)).strip()[:40] if title else "-"
    return (f"HTTP {r.status_code}, {r.url.split('?')[0]}, {len(r.content) // 1024}KB, 제목 '{t}', "
            f"'매출액' {'있음' if '매출액' in (text or '') else '없음'}")


def _kr_naver(code: str) -> dict:
    r = requests.get("https://finance.naver.com/item/main.naver", params={"code": code},
                     headers={**_UA, "Accept-Language": "ko-KR,ko;q=0.9"}, timeout=20)
    html = _decode(r.content)
    try:
        return parse_naver_main(html)
    except Exception as e:
        raise ValueError(f"{e} [{_diag(r, html)}]")


def _kr_fnguide(code: str) -> dict:
    r = requests.get("https://comp.fnguide.com/SVO2/ASP/SVD_Main.asp",
                     params={"pGB": 1, "gicode": f"A{code}", "cID": "", "MenuYn": "Y", "ReportGB": "",
                             "NewMenuID": 101, "stkGb": 701},
                     headers={**_UA, "Accept-Language": "ko-KR,ko;q=0.9"}, timeout=20)
    html = _decode(r.content)
    found = parse_period_tables(html) if r.ok else {}
    if not found:
        raise ValueError(f"Financial Highlight 표 없음 [{_diag(r, html)}]")
    empty = {"periods": [], "est": [], "rows": {}}
    return {"annual": found.get("annual", empty), "quarter": found.get("quarter", empty), "sector": None}


def _kr_naver_mobile(code: str) -> dict:
    out = {"sector": None}
    for kind, path in (("annual", "annual"), ("quarter", "quarter")):
        r = requests.get(f"https://m.stock.naver.com/api/stock/{code}/finance/{path}", headers=_UA, timeout=20)
        try:
            out[kind] = parse_naver_mobile(r.json())
        except Exception as e:
            raise ValueError(f"{kind}: {str(e)[:60]} [{_diag(r, _decode(r.content))}]")
    return out


class KRDataError(ValueError):
    pass


def fetch_kr(code: str) -> dict:
    """국내 재무 요약 + 컨센서스: 출처를 차례로 시도하고, 모두 실패하면 각 출처의 응답 상태를 오류에 담음."""
    tried = []
    for name, fn in (("네이버 금융", _kr_naver), ("FnGuide", _kr_fnguide), ("네이버 모바일", _kr_naver_mobile)):
        try:
            raw = fn(code)
            ok = any(x is not None for part in ("annual", "quarter")
                     for k in ("매출액", "영업이익") for x in raw[part]["rows"].get(k, []))
            if ok:
                raw["source"], raw["tried"] = name, tried
                return raw
            tried.append(f"{name}: 표는 있지만 숫자가 비어 있음")
        except Exception as e:
            tried.append(f"{name}: {str(e)[:220]}")
    raise KRDataError("국내 재무 표를 못 가져옴 — " + " / ".join(tried))


def fetch_naver(code: str) -> dict:          # 예전 이름 (호환용)
    return fetch_kr(code)


def naver_prelim_dates(code: str) -> list[date]:
    """잠정실적 공시일 목록 (최신순). 실패하면 빈 목록."""
    import lxml.html
    try:
        r = _get("https://finance.naver.com/item/news_notice.naver", params={"code": code, "page": 1},
                 headers={"Referer": f"https://finance.naver.com/item/news.naver?code={code}"})
        doc = lxml.html.fromstring(_decode(r.content))
    except Exception:
        return []
    out = []
    for tr in doc.xpath("//tr"):
        txt = re.sub(r"\s+", " ", tr.text_content())
        if "잠정" in txt and "실적" in txt:
            m = re.search(r"(\d{4})\.(\d{2})\.(\d{2})", txt)
            if m:
                out.append(date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
    return sorted(set(out), reverse=True)


KR_FIN_WORDS = ("은행", "증권", "보험", "금융", "카드", "캐피탈", "창업투자", "생명", "화재", "손해")


def kr_observations(raw: dict) -> dict:
    q = raw["quarter"]
    keys = ["매출액", "영업이익", "당기순이익", "EPS"]
    pending, actuals = None, []
    for i, (p, est) in enumerate(zip(q["periods"], q["est"])):
        vals = {k: q["rows"].get(k, [None] * len(q["periods"]))[i] for k in keys}
        if est:
            if pending is None and any(v is not None for v in vals.values()):
                pending = {"period": p, "vals": vals, "date": None}      # 추정치가 여러 분기면 가장 가까운 것
        elif any(v is not None for v in vals.values()):
            actuals.append({"period": p, "vals": vals})
    return {"metric": "영업이익", "pending": pending, "actuals": actuals}


# ================================================================ 미국: yfinance
def _row(df: pd.DataFrame, *names) -> pd.Series:
    """재무제표 DataFrame에서 첫 번째로 있는 항목을 오래된→최신 순 Series로."""
    if df is None or getattr(df, "empty", True):
        return pd.Series(dtype=float)
    for n in names:
        if n in df.index:
            s = pd.to_numeric(df.loc[n], errors="coerce")
            if isinstance(s, pd.DataFrame):
                s = s.iloc[0]
            s.index = pd.to_datetime(s.index)
            return s.sort_index()
    return pd.Series(dtype=float)


def _safe(fn, default=None):
    try:
        v = fn()
        return default if v is None else v
    except Exception:
        return default


def fetch_us(code: str) -> dict:
    import yfinance as yf

    t = yf.Ticker(code)
    inc_a = _safe(lambda: t.get_income_stmt(freq="yearly"), pd.DataFrame())
    bal_a = _safe(lambda: t.get_balance_sheet(freq="yearly"), pd.DataFrame())
    cf_a = _safe(lambda: t.get_cash_flow(freq="yearly"), pd.DataFrame())
    inc_q = _safe(lambda: t.get_income_stmt(freq="quarterly"), pd.DataFrame())
    if getattr(inc_a, "empty", True) and getattr(inc_q, "empty", True):
        raise ValueError("야후 파이낸스 재무제표 없음")
    return {
        "inc_a": inc_a, "bal_a": bal_a, "cf_a": cf_a, "inc_q": inc_q,
        "hist": _safe(lambda: t.earnings_history, pd.DataFrame()),
        "dates": _safe(lambda: t.get_earnings_dates(limit=12), pd.DataFrame()),
        "eps_est": _safe(lambda: t.earnings_estimate, pd.DataFrame()),
        "rev_est": _safe(lambda: t.revenue_estimate, pd.DataFrame()),
        "eps_trend": _safe(lambda: t.eps_trend, pd.DataFrame()),
        "calendar": _safe(lambda: t.calendar, {}),
    }


def _cell(df, row, col):
    try:
        return _f(df.loc[row, col])
    except Exception:
        return None


def us_tables(raw: dict, scale: float = 1e6) -> dict:
    """금액 단위: 미국 = 백만달러(1e6), 국내 야후 대체 = 억원(1e8)."""
    M = scale
    inc, bal, cf, incq = raw["inc_a"], raw["bal_a"], raw["cf_a"], raw["inc_q"]

    rev = _row(inc, "TotalRevenue", "OperatingRevenue")
    op = _row(inc, "OperatingIncome", "TotalOperatingIncomeAsReported")
    ni = _row(inc, "NetIncomeCommonStockholders", "NetIncome")
    eps = _row(inc, "DilutedEPS", "BasicEPS")
    intexp = _row(inc, "InterestExpense", "InterestExpenseNonOperating")
    eq = _row(bal, "StockholdersEquity", "CommonStockEquity")
    liab = _row(bal, "TotalLiabilitiesNetMinorityInterest")
    ca = _row(bal, "CurrentAssets")
    cl = _row(bal, "CurrentLiabilities")
    inv = _row(bal, "Inventory")
    ocf = _row(cf, "OperatingCashFlow")
    fcf = _row(cf, "FreeCashFlow")

    years = sorted(set(rev.dropna().index) | set(ni.dropna().index))[-4:]
    annual = {"periods": [plabel(y) for y in years], "est": [False] * len(years), "rows": {}}

    def g(s, y, scale=1.0):
        v = _f(s.get(y)) if len(s) else None
        return None if v is None else v / scale

    R = annual["rows"]
    for y in years:
        r_, o_, n_ = g(rev, y, M), g(op, y, M), g(ni, y, M)
        e_, l_ = g(eq, y), g(liab, y)
        ca_, cl_, inv_ = g(ca, y), g(cl, y), g(inv, y) or 0.0
        ie = g(intexp, y)
        vals = {
            "매출액": r_, "영업이익": o_, "당기순이익": n_,
            "영업이익률": None if not r_ or o_ is None else o_ / r_ * 100,
            "순이익률": None if not r_ or n_ is None else n_ / r_ * 100,
            "ROE": None if not e_ or e_ <= 0 or n_ is None else n_ * M / e_ * 100,
            "부채비율": None if not e_ or e_ <= 0 or l_ is None else l_ / e_ * 100,
            "당좌비율": None if not cl_ or ca_ is None else (ca_ - inv_) / cl_ * 100,
            "이자보상배율": None if o_ is None or not ie or abs(ie) < 1 else o_ * M / abs(ie),
            "영업현금흐름": g(ocf, y, M), "잉여현금흐름": g(fcf, y, M), "EPS": g(eps, y),
        }
        for k, v in vals.items():
            R.setdefault(k, []).append(_r(v, 2))
    extra = {"equity": g(eq, years[-1]) if years else None,
             "interest": g(intexp, years[-1]) if years else None,
             "has_current": len(ca.dropna()) > 0}

    # 다음 회계연도 추정 (E)
    ee, re_ = raw["eps_est"], raw["rev_est"]
    if years and isinstance(ee, pd.DataFrame) and "0y" in getattr(ee, "index", []):
        annual["periods"].append(shift_period(annual["periods"][-1], 12))
        annual["est"].append(True)
        for k in R:
            R[k].append(None)
        R["EPS"][-1] = _r(_cell(ee, "0y", "avg"), 2)
        rv = _cell(re_, "0y", "avg") if isinstance(re_, pd.DataFrame) else None
        R["매출액"][-1] = _r(rv / M if rv else None, 2)

    # 분기 표 (최근 5개 + 다음 분기 추정)
    qrev, qop = _row(incq, "TotalRevenue", "OperatingRevenue"), _row(incq, "OperatingIncome")
    qni, qeps = _row(incq, "NetIncomeCommonStockholders", "NetIncome"), _row(incq, "DilutedEPS", "BasicEPS")
    qs = sorted(set(qrev.dropna().index) | set(qeps.dropna().index))[-5:]
    quarter = {"periods": [plabel(x) for x in qs], "est": [False] * len(qs), "rows": {}}
    for x in qs:
        r_, o_ = g(qrev, x, M), g(qop, x, M)
        for k, v in {"매출액": r_, "영업이익": o_, "당기순이익": g(qni, x, M),
                     "영업이익률": None if not r_ or o_ is None else o_ / r_ * 100, "EPS": g(qeps, x)}.items():
            quarter["rows"].setdefault(k, []).append(_r(v, 2))
    return {"annual": annual, "quarter": quarter, "extra": extra, "q_ends": list(qs)}


def us_observations(raw: dict, tables: dict) -> dict:
    """미국: 과거 발표(실제 EPS·추정 EPS·발표일)와 다음 발표 추정치."""
    M = 1e6
    q_ends = [pd.Timestamp(x).tz_localize(None) for x in tables["q_ends"]]
    hist = raw["hist"]
    if isinstance(hist, pd.DataFrame) and not hist.empty:
        q_ends += [pd.Timestamp(x).tz_localize(None) for x in hist.index]
    q_ends = sorted(set(q_ends))

    def period_for(report_day: pd.Timestamp) -> str:
        cands = [q for q in q_ends if timedelta(days=5) < report_day - q < timedelta(days=130)]
        if cands:
            return plabel(max(cands))
        # 알려진 분기 말이 없으면 이 회사의 결산 월 패턴(예: 3·6·9·12월, 1·4·7·10월)으로 추정
        res = q_ends[-1].month % 3 if q_ends else 0
        d = report_day - timedelta(days=15)
        y, m = d.year, d.month
        while m % 3 != res:
            m -= 1
            if m == 0:
                y, m = y - 1, 12
        return f"{y}.{m:02d}"

    qrow = tables["quarter"]
    q_rev = dict(zip(qrow["periods"], qrow["rows"].get("매출액", [])))
    q_op = dict(zip(qrow["periods"], qrow["rows"].get("영업이익", [])))

    actuals = []
    dts = raw["dates"]
    if isinstance(dts, pd.DataFrame) and not dts.empty and "Reported EPS" in dts.columns:
        for ts, row in dts.sort_index().iterrows():
            rep, est = _f(row.get("Reported EPS")), _f(row.get("EPS Estimate"))
            if rep is None:
                continue
            ts = pd.Timestamp(ts)
            local = ts.tz_convert("America/New_York") if ts.tzinfo else ts
            when = None if local.hour == 0 else "BMO" if local.hour < 12 else "AMC" if local.hour >= 16 else None
            day = pd.Timestamp(local.date())
            per = period_for(day)
            actuals.append({"period": per, "date": day.date().isoformat(), "when": when, "date_src": "발표",
                            "vals": {"EPS": rep, "매출액": q_rev.get(per), "영업이익": q_op.get(per)},
                            "cons": {"EPS": est}})
    elif isinstance(hist, pd.DataFrame) and not hist.empty:          # 발표일 없이 최근 4분기만
        for q, row in hist.sort_index().iterrows():
            rep, est = _f(row.get("epsActual")), _f(row.get("epsEstimate"))
            if rep is None:
                continue
            per = plabel(q)
            actuals.append({"period": per, "date": None, "vals": {"EPS": rep, "매출액": q_rev.get(per),
                                                                  "영업이익": q_op.get(per)},
                            "cons": {"EPS": est}})
    # 같은 분기가 두 번 잡히면 최신 것만
    uniq = {}
    for a in actuals:
        uniq[a["period"]] = a
    actuals = sorted(uniq.values(), key=lambda a: a["period"])

    pending = None
    ee, re_, et = raw["eps_est"], raw["rev_est"], raw["eps_trend"]
    eps0 = _cell(ee, "0q", "avg") if isinstance(ee, pd.DataFrame) else None
    if eps0 is not None:
        last = actuals[-1]["period"] if actuals else (qrow["periods"][-1] if qrow["periods"] else None)
        if last:
            rev0 = _cell(re_, "0q", "avg") if isinstance(re_, pd.DataFrame) else None
            cal = raw.get("calendar") or {}
            nd = None
            try:
                ds = [d for d in cal.get("Earnings Date", []) if d >= today_kst() - timedelta(days=1)]
                nd = min(ds).isoformat() if ds else None
            except Exception:
                pass
            trend = None
            if isinstance(et, pd.DataFrame) and "0q" in et.index:
                cur = _cell(et, "0q", "current")
                trend = {k: _r(pct(cur, _cell(et, "0q", c)), 1)
                         for k, c in (("7일", "7daysAgo"), ("30일", "30daysAgo"), ("90일", "90daysAgo"))}
            pending = {"period": shift_period(last, 3), "date": nd, "trend": trend,
                       "n": _cell(ee, "0q", "numberOfAnalysts"),
                       "vals": {"EPS": eps0, "매출액": None if rev0 is None else rev0 / M}}
    return {"metric": "EPS", "pending": pending, "actuals": actuals}


# ================================================================ Earnings Whispers (선택, 미국)
_EW = {"off": False, "why": None}


def _ew(path: str):
    key = os.environ.get("EW_API_KEY", "").strip()
    if not key or _EW["off"]:
        return None
    try:
        r = requests.get("https://www.earningswhispers.com/api/v1" + path,
                         headers={**_UA, "X-EW-Key": key}, timeout=15)
    except Exception:
        return None
    if r.status_code in (401, 402, 403, 429):
        _EW["off"], _EW["why"] = True, f"HTTP {r.status_code}"
        print(f"[위스퍼] Earnings Whispers API 사용 중단: {r.status_code} (키·요금제·하루 한도 확인)")
        return None
    if not r.ok:
        return None
    try:
        j = r.json()
    except ValueError:
        return None
    return j.get("data", j) if isinstance(j, dict) else j


def ew_whispers(ticker: str) -> dict:
    out = {"history": [], "next": None}
    h = _ew(f"/history/{ticker}")
    for it in (h if isinstance(h, list) else []):
        try:
            out["history"].append({"date": str(it.get("date"))[:10], "whisper": _f(it.get("whisper")),
                                   "trading_date": str(it.get("tradingDate") or "")[:10] or None,
                                   "when": it.get("releaseTime")})
        except AttributeError:
            pass
    c = _ew(f"/company/{ticker}")
    if isinstance(c, list):
        c = c[0] if c else None
    if isinstance(c, dict) and _f(c.get("whisper")) is not None:
        out["next"] = {"whisper": _f(c.get("whisper")), "date": str(c.get("epsDate") or "")[:10] or None}
    return out


# ================================================================ 실적 발표 추적·판정
def whisper_label(w: dict | None) -> str:
    src = (w or {}).get("src")
    return "기대치(추정)" if src == "추정" else "위스퍼" if src == "Earnings Whispers" else "입력한 기대치"


def reaction(df: pd.DataFrame | None, day: str | None, when: str | None = None):
    """발표 전 종가 → 발표 반영 거래일 종가 변화(%)."""
    if df is None or not day or df.empty:
        return None
    d = pd.Timestamp(day)
    idx = df.index
    if when == "AMC":
        before, after = idx[idx <= d], idx[idx > d]
        n_after = 1
    elif when == "BMO":
        before, after = idx[idx < d], idx[idx >= d]
        n_after = 1
    else:                                   # 시각을 모르면 발표일과 다음 날까지 포함
        before, after = idx[idx < d], idx[idx >= d]
        n_after = 2
    if len(before) == 0 or len(after) < n_after:
        return None
    b, a = before[-1], after[n_after - 1]
    c0, c1 = _f(df.loc[b, "Close"]), _f(df.loc[a, "Close"])
    if not c0 or c1 is None:
        return None
    return {"pct": round((c1 / c0 - 1) * 100, 2), "from": b.strftime("%Y-%m-%d"), "to": a.strftime("%Y-%m-%d")}


def _verdict(actual, expected, th: float):
    s = pct(actual, expected)
    if s is None:
        return None
    if expected <= 0 < actual:
        return "surprise", "어닝 서프라이즈 (흑자 전환)"
    if actual < 0 <= expected:
        return "shock", "어닝 쇼크 (적자)"
    if s >= th:
        return "surprise", "어닝 서프라이즈"
    if s <= -th:
        return "shock", "어닝 쇼크"
    return "inline", "기대치 부합" + (" (소폭 상회)" if s > 0 else " (소폭 하회)" if s < 0 else "")


def judge(actual, cons, whisper: dict | None, th: float) -> dict:
    """대표 판정: 진짜 위스퍼(직접 입력·Earnings Whispers)가 있으면 그 기준, 추정 기대치뿐이면 컨센서스 기준.
    (추정 기대치는 우리가 만든 값이라 대표 판정에는 쓰지 않고 참고 판정으로 함께 보여줌)"""
    wv = (whisper or {}).get("v")
    real = bool(whisper) and whisper.get("src") != "추정"
    s_c, s_w = pct(actual, cons), pct(actual, wv)
    vc, vw = _verdict(actual, cons, th), _verdict(actual, wv, th)
    head = vw if (vw and real) else vc
    out = {"s_cons": _r(s_c, 1), "s_whisper": _r(s_w, 1),
           "ref": whisper_label(whisper) if (vw and real) else "컨센서스",
           "v_cons": vc[1] if vc else None, "v_whisper": vw[1] if vw else None}
    if head is None:
        out.update(level="na", verdict="판정 불가", notes=[])
        return out
    out.update(level=head[0], verdict=head[1])
    notes = []
    if vw and vc:
        if s_c >= 0 > s_w:
            notes.append(f"컨센서스는 넘었지만 {whisper_label(whisper)}에는 못 미침 — 실적이 좋아도 주가가 약할 수 있는 유형")
        elif s_c < 0 <= s_w:
            notes.append(f"컨센서스에는 못 미쳤지만 {whisper_label(whisper)}는 넘음")
        elif vw[0] != vc[0]:
            other = (f"컨센서스 기준으로는 '{vc[1]}'" if real else f"{whisper_label(whisper)} 기준으로는 '{vw[1]}'")
            notes.append(other)
    out["notes"] = notes
    return out


def _avg_surprise(reports: list[dict], cap: float = 10.0):
    """최근 4번 서프라이즈(%)의 중앙값 — 한 번의 큰 쇼크·서프라이즈에 휘둘리지 않게 중앙값 사용."""
    xs = [r["s_cons"] for r in reports if r.get("s_cons") is not None][-4:]
    if len(xs) < 3:
        return None, 0
    return max(-cap, min(cap, float(np.median(xs)))), len(xs)


def _estimate_whisper(cons, prior: list[dict]):
    avg, n = _avg_surprise(prior)
    if cons is None or avg is None:
        return None
    return {"v": cons + abs(cons) * avg / 100, "src": "추정",
            "basis": f"컨센서스 × (1 + 최근 {n}번 서프라이즈 중앙값 {avg:+.1f}%)"}


def record_consensus(track: dict, obs: dict, today: date, manual: dict, ew: dict | None = None) -> dict:
    """발표 전 컨센서스 기록 (국내 관심종목은 매일 daily-analysis 에서 이것만 실행).
    track[분기] = {"first": 처음 기록, "last": 마지막 기록, "whisper": 기대치, "seen": 실적이 처음 보인 날}"""
    track = {k: dict(v) for k, v in (track or {}).items()}
    t_iso = today.isoformat()
    p = obs.get("pending")
    if p:
        snap = {"d": t_iso, **{k: _r(v, 4) for k, v in p["vals"].items()}}
        t = track.setdefault(p["period"], {})
        t.setdefault("first", snap)
        t["last"] = snap
        if p["period"] in manual:
            t["whisper"] = {"v": manual[p["period"]], "src": "수동"}
        elif ew and ew.get("next") and ew["next"].get("whisper") is not None:
            t["whisper"] = {"v": ew["next"]["whisper"], "src": "Earnings Whispers"}
        elif (t.get("whisper") or {}).get("src") == "수동":
            t.pop("whisper")               # whispers.json 에서 지운 값은 반영 안 함
    for a in obs.get("actuals", []):       # 기록해 둔 분기의 실적이 처음 보인 날 (발표일 추정용)
        t = track.get(a["period"])
        if t is not None and "seen" not in t and a["vals"].get(obs["metric"]) is not None:
            t["seen"] = t_iso
    keep = sorted(track)[-6:]               # 분석을 오래 안 눌러도 파일이 커지지 않게
    return {k: track[k] for k in keep}


def next_info(p: dict | None, track: dict, metric: str, history_newest_first: list[dict], ew: dict | None = None):
    if not p:
        return None
    t = track.get(p["period"], {})
    first, last = t.get("first") or {}, t.get("last") or {}
    w = t.get("whisper") or _estimate_whisper(p["vals"].get(metric), history_newest_first[::-1])
    return {"period": p["period"], "date": p.get("date") or ((ew or {}).get("next") or {}).get("date"),
            "cons": {k: _r(v, 4) for k, v in p["vals"].items()},
            "since": first.get("d"),
            "chg_pct": _r(pct(last.get(metric), first.get(metric)), 1) if first.get("d") != last.get("d") else None,
            "trend": p.get("trend"), "n": p.get("n"),
            "whisper": {k: (_r(v, 4) if k == "v" else v) for k, v in w.items()} if w else None}


def track_earnings(prev: dict, obs: dict, market: str, code: str, df, today: date, th: float,
                   manual: dict, ew: dict | None, date_lookup=None) -> dict:
    metric = obs["metric"]
    hist = {h["period"]: h for h in (prev.get("history") or [])}

    # 1) 발표 전 컨센서스 기록
    p = obs.get("pending")
    track = record_consensus(prev.get("track") or {}, obs, today, manual, ew)

    # 2) 새로 나온 실적 찾기
    new, cache = [], {}
    for a in obs.get("actuals", []):
        per = a["period"]
        if per in hist:                      # 이미 판정한 분기: 비어 있던 값만 채움
            h = hist[per]
            for k, v in a["vals"].items():
                if h["actual"].get(k) is None and v is not None:
                    h["actual"][k] = _r(v, 4)
            continue
        tr = track.get(per) or {}
        cons = {k: v for k, v in (tr.get("last") or {}).items() if k != "d"}
        for k, v in (a.get("cons") or {}).items():
            if v is not None:
                cons[k] = v
        if cons.get(metric) is None or a["vals"].get(metric) is None:
            continue                         # 발표 전 컨센서스가 없으면 비교 불가
        rep = {"period": per, "metric": metric,
               "actual": {k: _r(v, 4) for k, v in a["vals"].items()},
               "cons": {k: _r(v, 4) for k, v in cons.items()},
               "cons_date": (tr.get("last") or {}).get("d"),
               "date": a.get("date"), "when": a.get("when"), "date_src": a.get("date_src")}
        if per in manual:                    # whispers.json 에 적어 둔 값이 가장 우선
            rep["whisper"] = {"v": manual[per], "src": "수동"}
        elif tr.get("whisper"):
            rep["whisper"] = tr["whisper"]
        if rep["date"] is None and market == "KR":
            seen = date.fromisoformat(tr["seen"]) if tr.get("seen") else today
            if "prelim" not in cache:
                cache["prelim"] = date_lookup(code) if date_lookup else []
            ds = [d for d in cache["prelim"] if seen - timedelta(days=25) <= d <= seen]
            rep["date"], rep["date_src"] = (ds[0].isoformat(), "공시") if ds else (seen.isoformat(), "감지")
        if ew:                               # Earnings Whispers 과거 위스퍼 (발표일 ±3일)
            for e in ew.get("history", []):
                try:
                    gap = abs((pd.Timestamp(e["date"]) - pd.Timestamp(rep["date"])).days)
                except Exception:
                    continue
                if gap <= 3 and e.get("whisper") is not None and (rep.get("whisper") or {}).get("src") != "수동":
                    rep["whisper"] = {"v": e["whisper"], "src": "Earnings Whispers"}
                    if e.get("when") in ("BMO", "AMC"):
                        rep["when"] = e["when"]
        hist[per] = rep
        new.append(per)

    # 3) 판정 (오래된 것부터: 추정 기대치는 그 이전 기록으로만 계산)
    ordered = sorted(hist.values(), key=lambda r: r["period"])
    for i, rep in enumerate(ordered):
        if rep["period"] in new or "verdict" not in rep:
            if not rep.get("whisper"):
                w = _estimate_whisper(rep["cons"].get(metric), ordered[:i])
                if w:
                    rep["whisper"] = {k: (_r(v, 4) if k == "v" else v) for k, v in w.items()}
            rep.update(judge(rep["actual"].get(metric), rep["cons"].get(metric), rep.get("whisper"), th))
        subs = []                            # 보조 지표 (나중에 채워진 값도 반영되게 매번 계산)
        for k in ("매출액", "영업이익", "EPS", "당기순이익"):
            s = pct(rep["actual"].get(k), rep["cons"].get(k)) if k != metric else None
            if s is not None:
                subs.append({"k": k, "s": _r(s, 1)})
        rep["subs"] = subs
        if rep.get("reaction") is None and rep.get("date"):
            if rep["period"] in new or pd.Timestamp(rep["date"]).date() >= today - timedelta(days=30):
                rep["reaction"] = reaction(df, rep["date"], rep.get("when"))

    ordered = sorted(hist.values(), key=lambda r: r["period"], reverse=True)[:12]
    latest = ordered[0]["period"] if ordered else ""
    track = {k: v for k, v in track.items() if k > latest or (p and k == p["period"])}
    nxt = next_info(p, track, metric, ordered, ew) or (None if p else prev.get("next"))
    return {"metric": metric, "threshold": th, "history": ordered, "next": nxt, "track": track,
            "new": [r["period"] for r in ordered if r["period"] in new]}


# ================================================================ 재무 건전성
def _actual_cols(tbl):
    return [i for i, e in enumerate(tbl["est"]) if not e]


def _latest(tbl, key):
    vals = tbl["rows"].get(key) or []
    for i in reversed(_actual_cols(tbl)):
        if i < len(vals) and vals[i] is not None:
            return vals[i], tbl["periods"][i]
    return None, None


def _ttm(qtbl, key):
    vals = qtbl["rows"].get(key) or []
    cols = _actual_cols(qtbl)[-4:]
    if len(cols) < 4 or any(i >= len(vals) or vals[i] is None for i in cols):
        return None, None
    return sum(vals[i] for i in cols), f"최근 4분기({qtbl['periods'][cols[-1]]}까지)"


def _yoy(tbl, key, months):
    """최신 실적 기간 vs 그 months 전 기간: (최신값, 이전값, 라벨)."""
    vals = tbl["rows"].get(key) or []
    cols = _actual_cols(tbl)
    pos = {tbl["periods"][i]: i for i in cols}
    for i in reversed(cols):
        if i < len(vals) and vals[i] is not None:
            j = pos.get(shift_period(tbl["periods"][i], -months))
            if j is not None and j < len(vals) and vals[j] is not None:
                return vals[i], vals[j], f"{tbl['periods'][i]} vs {tbl['periods'][j]}"
            return None, None, None
    return None, None, None


def _check(cat, key, v, period, status, basis, shown=None):
    return {"cat": cat, "k": key, "v": _r(v, 2), "shown": shown, "period": period, "st": status, "basis": basis}


def health(annual: dict, quarter: dict, market: str, financial: bool, extra: dict | None = None) -> dict:
    extra = extra or {}
    checks, flags, notes = [], [], []

    def latest_q_or_a(key):
        v, p = _latest(quarter, key)
        return (v, p) if v is not None else _latest(annual, key)

    # ---- 안정성
    if not financial:
        v, p = latest_q_or_a("부채비율")
        if v is not None:
            if v < 0:
                flags.append("자본잠식 (자본이 마이너스)")
                checks.append(_check("안정성", "부채비율", v, p, "bad", "자본잠식"))
            elif market == "US":           # 미국은 자사주 매입으로 자본이 작아 부채비율이 높게 나오는 경우가 많음
                checks.append(_check("안정성", "부채비율", v, p, "good" if v <= 150 else "ok" if v <= 300 else "bad",
                                     "150% 이하 양호 · 300% 초과 주의 (미국은 자사주 매입 영향으로 기준 완화)"))
            else:
                checks.append(_check("안정성", "부채비율", v, p, "good" if v <= 100 else "ok" if v <= 200 else "bad",
                                     "100% 이하 양호 · 200% 초과 주의"))
                if v > 400:
                    flags.append(f"부채비율 {v:,.0f}% (매우 높음)")
        elif market == "US" and extra.get("equity") is not None and extra["equity"] < 0:
            notes.append("자본이 마이너스예요. 대규모 자사주 매입 때문인 경우(예: 우량 소비재 기업)도 있어 부채비율 점검에서 제외했어요.")
        v, p = latest_q_or_a("당좌비율")
        if v is not None:
            checks.append(_check("안정성", "당좌비율", v, p, "good" if v >= 100 else "ok" if v >= 50 else "bad",
                                 "100% 이상 양호 · 50% 미만 주의 (1년 안에 갚을 빚 대비 현금성 자산)"))
        v, p = _latest(annual, "이자보상배율")
        if v is not None:
            checks.append(_check("안정성", "이자보상배율", v, p, "good" if v >= 5 else "ok" if v >= 1.5 else "bad",
                                 "5배 이상 양호 · 1.5배 미만 주의 (영업이익 ÷ 이자비용)"))
            if v < 1:
                flags.append(f"이자보상배율 {v:.1f}배 — 영업이익으로 이자를 다 못 냄")
    else:
        notes.append("금융업(은행·증권·보험 등)은 부채 구조가 달라 부채비율·당좌비율·이자보상배율 점검을 뺐어요.")

    # ---- 수익성
    if not financial:
        r, rp = _ttm(quarter, "매출액")
        o, _ = _ttm(quarter, "영업이익")
        if r and o is not None:
            v, p = o / r * 100, rp
        else:
            v, p = _latest(annual, "영업이익률")
        if v is not None:
            checks.append(_check("수익성", "영업이익률", v, p, "good" if v >= 10 else "ok" if v > 0 else "bad",
                                 "10% 이상 양호 · 0% 이하(영업적자) 주의"))
    v, p = _latest(annual, "ROE")
    if v is not None:
        checks.append(_check("수익성", "ROE", v, p, "good" if v >= 10 else "ok" if v > 0 else "bad",
                             "10% 이상 양호 · 0% 이하 주의 (자기자본 대비 순이익)"))
    v, p = _ttm(quarter, "당기순이익")
    if v is None:
        v, p = _latest(annual, "당기순이익")
    if v is not None:
        checks.append(_check("수익성", "순이익", v, p, "good" if v > 0 else "bad", "흑자 양호 · 적자 주의",
                             shown=fmt_value("당기순이익", v, market)))

    # ---- 성장성 (최근 분기 전년 동기 대비, 없으면 연간)
    for key, good_th, bad_th in (("매출액", 5, -5), ("영업이익", 5, -10)):
        cur, old, lab = _yoy(quarter, key, 12)
        if cur is None:
            cur, old, lab = _yoy(annual, key, 12)
        if cur is None:
            continue
        name = "매출 성장률" if key == "매출액" else "영업이익 성장률"
        if key == "영업이익" and old is not None and old <= 0 < cur:
            checks.append(_check("성장성", name, None, lab, "good", "흑자 전환", shown="흑자 전환"))
            continue
        if key == "영업이익" and cur <= 0:
            checks.append(_check("성장성", name, None, lab, "bad", "영업적자",
                                 shown="적자 지속" if old is not None and old <= 0 else "적자 전환"))
            continue
        g = pct(cur, old)
        if g is None:
            continue
        checks.append(_check("성장성", name, g, lab, "good" if g >= good_th else "ok" if g >= bad_th else "bad",
                             f"전년 같은 기간 대비 +{good_th}% 이상 양호 · {bad_th}% 미만 주의"))

    # ---- 현금흐름 (미국: 재무제표 제공)
    ocf, p = _latest(annual, "영업현금흐름")
    if ocf is not None and not financial:
        checks.append(_check("현금흐름", "영업현금흐름", ocf, p, "good" if ocf > 0 else "bad",
                             "플러스 양호 · 마이너스 주의 (본업으로 현금을 버는지)",
                             shown=fmt_value("영업현금흐름", ocf, market)))
        fcf, p2 = _latest(annual, "잉여현금흐름")
        if fcf is not None:
            checks.append(_check("현금흐름", "잉여현금흐름", fcf, p2, "good" if fcf > 0 else "ok",
                                 "플러스 양호 (영업현금흐름 − 설비투자)", shown=fmt_value("잉여현금흐름", fcf, market)))
        ni, _ = _latest(annual, "당기순이익")
        if ni and ni > 0:
            q = ocf / ni
            checks.append(_check("현금흐름", "이익의 질", q * 100, p, "good" if q >= 1 else "ok" if q >= 0.7 else "bad",
                                 "영업현금흐름 ÷ 순이익 100% 이상 양호 (이익이 실제 현금으로 들어오는지)"))
        if ocf < 0 and ni is not None and ni < 0:
            flags.append("순손실 + 영업현금흐름 마이너스")

    # ---- 연속 영업적자
    ops = [annual["rows"].get("영업이익", [None] * len(annual["periods"]))[i] for i in _actual_cols(annual)]
    streak = 0
    for v in reversed([x for x in ops if x is not None]):
        if v < 0:
            streak += 1
        else:
            break
    if streak >= 2:
        flags.append(f"{streak}년 연속 영업적자")

    if not checks:
        return {"score": None, "grade": "정보 부족", "cats": [], "checks": [], "flags": flags, "notes": notes}
    pts = {"good": 2, "ok": 1, "bad": 0}
    score = round(sum(pts[c["st"]] for c in checks) / (2 * len(checks)) * 100)
    grade = "우수" if score >= 80 else "양호" if score >= 65 else "보통" if score >= 45 else "주의" if score >= 30 else "위험"
    if flags and grade in ("우수", "양호", "보통"):
        grade = "주의"
        notes.append("위험 신호가 있어 등급을 '주의'로 낮췄어요.")
    cats = []
    for cat in ("안정성", "수익성", "성장성", "현금흐름"):
        cs = [c for c in checks if c["cat"] == cat]
        if cs:
            cats.append({"name": cat, "score": round(sum(pts[c["st"]] for c in cs) / (2 * len(cs)) * 100)})
    if len(checks) < 4:
        notes.append("점검 항목이 적어 등급의 신뢰도가 낮아요.")
    return {"score": score, "grade": grade, "cats": cats, "checks": checks, "flags": flags, "notes": notes}


# ================================================================ 실행
def snapshot(code: str, name: str, prev: dict | None, manual: dict | None = None) -> dict:
    """국내 관심종목: 발표 전 컨센서스만 기록 (분석·알림 없음, 네이버 요청 1번).
    실적 발표 후 '재무·실적 분석' 버튼을 누르면 이 기록과 비교해서 서프라이즈/쇼크를 판정해요."""
    today = today_kst()
    raw = fetch_kr(code)
    obs = kr_observations(raw)
    fin = dict(prev) if prev and not prev.get("error") else \
        {"v": 1, "code": code, "name": name, "market": "KR", "snapshot_only": True}
    earn = dict(fin.get("earn") or {"metric": "영업이익", "history": []})
    earn["track"] = record_consensus(earn.get("track") or {}, obs, today, manual or {})
    earn["next"] = next_info(obs.get("pending"), earn["track"], earn.get("metric", "영업이익"),
                             earn.get("history") or [])
    fin["earn"] = earn
    fin["snap_at"] = today.isoformat()
    fin["snap_source"] = raw["source"]
    fin.pop("snap_error", None)
    return fin


def analyze(market: str, code: str, name: str, df, cfg: dict, prev: dict | None,
            whispers: dict | None = None, use_ew: bool = False) -> dict:
    fcfg = cfg.get("fundamentals", {}) or {}
    th = float((fcfg.get("surprise_pct") or {}).get(market, 10 if market == "KR" else 5))
    prev_earn = (prev or {}).get("earn") or {}
    manual = (whispers or {}).get(code, {})
    today = today_kst()

    tried = []
    if market == "KR":
        units = {"amt": "억원", "eps": "원"}
        ew, by_name = None, any(w in name for w in ("금융지주", "은행", "증권", "생명", "화재", "손해보험"))
        try:
            raw = fetch_kr(code)
            annual, quarter, tried = raw["annual"], raw["quarter"], raw.get("tried", [])
            financial = bool(raw.get("sector") and any(w in raw["sector"] for w in KR_FIN_WORDS)) or by_name
            obs = kr_observations(raw)
            extra, sector = {}, raw.get("sector")
            source = {"네이버 금융": "네이버 금융 (FnGuide 컨센서스)", "FnGuide": "FnGuide"}.get(raw["source"], raw["source"])
        except KRDataError as e:
            # 국내 출처가 모두 막히면 야후 파이낸스로 재무 건전성만 (컨센서스가 없어 실적 판정은 이번엔 건너뜀)
            yraw = None
            for suf in (".KS", ".KQ"):
                try:
                    yraw = fetch_us(code + suf)
                    break
                except Exception:
                    pass
            if yraw is None:
                raise ValueError(f"{e} / 야후 파이낸스: 재무제표 없음")
            tb = us_tables(yraw, scale=1e8)
            annual, quarter, extra = tb["annual"], tb["quarter"], tb["extra"]
            financial = by_name or not extra.get("has_current")
            obs = {"metric": "영업이익", "pending": None, "actuals": []}
            sector, tried = None, [str(e)]
            source = "Yahoo Finance (국내 컨센서스 출처 접속 실패 → 실적 판정은 건너뜀)"
    else:
        raw = fetch_us(code)
        tb = us_tables(raw)
        annual, quarter, extra = tb["annual"], tb["quarter"], tb["extra"]
        financial = not extra.get("has_current")
        obs = us_observations(raw, tb)
        ew = ew_whispers(code) if use_ew and os.environ.get("EW_API_KEY") else None
        source, sector = "Yahoo Finance" + (" + Earnings Whispers" if ew and (ew["history"] or ew["next"]) else ""), None
        units = {"amt": "백만달러", "eps": "달러"}
        if obs.get("pending") and quarter["periods"]:
            # 분기 표에 다음 분기 추정(E) 열 추가
            quarter["periods"].append(obs["pending"]["period"])
            quarter["est"].append(True)
            for k in quarter["rows"]:
                quarter["rows"][k].append(None)
            quarter["rows"].setdefault("매출액", [None] * len(quarter["periods"]))[-1] = _r(obs["pending"]["vals"]["매출액"], 2)
            quarter["rows"].setdefault("EPS", [None] * len(quarter["periods"]))[-1] = _r(obs["pending"]["vals"]["EPS"], 2)

    earn = track_earnings(prev_earn, obs, market, code, df, today, th, manual, ew,
                          date_lookup=naver_prelim_dates if market == "KR" else None)
    return {"v": 1, "code": code, "name": name, "market": market, "updated": today.isoformat(),
            "analyzed_at": datetime.now(KST).isoformat(timespec="minutes"),
            "source": source, "source_errors": tried, "sector": sector, "financial": financial, "units": units,
            "annual": annual, "quarter": quarter,
            "health": health(annual, quarter, market, financial, extra), "earn": earn}


def earn_text(rep: dict, market: str) -> str:
    m = rep["metric"]
    s = f"{m} {fmt_value(m, rep['actual'].get(m), market)}"
    bits = []
    if rep.get("s_cons") is not None:
        bits.append(f"컨센서스 {fmt_value(m, rep['cons'].get(m), market)} 대비 {rep['s_cons']:+.1f}%")
    w = rep.get("whisper")
    if w and rep.get("s_whisper") is not None:
        bits.append(f"{whisper_label(w)} {fmt_value(m, w['v'], market)} 대비 {rep['s_whisper']:+.1f}%")
    if bits:
        s += " (" + ", ".join(bits) + ")"
    if rep.get("reaction"):
        s += f", 주가 반응 {rep['reaction']['pct']:+.1f}%"
    return s


def brief(fin: dict, today: date | None = None) -> dict:
    """summary.json·텔레그램·Claude 브리핑용 요약."""
    today = today or today_kst()
    if fin.get("error"):
        return {"error": fin["error"]}
    if not fin.get("health"):
        return {"snapshot_only": True}
    m, h, e = fin["market"], fin.get("health") or {}, fin.get("earn") or {}
    out = {"grade": h.get("grade"), "score": h.get("score"), "flags": h.get("flags", []),
           "weak": [f"{c['k']} {c['shown'] or fmt_value(c['k'], c['v'], m)}" for c in h.get("checks", [])
                    if c["st"] == "bad"][:3]}
    hist = e.get("history") or []
    if hist:
        r = hist[0]
        fresh = bool(r.get("date")) and (today - pd.Timestamp(r["date"]).date()).days <= 3
        out["earn"] = {"period": r["period"], "date": r.get("date"), "verdict": r.get("verdict"),
                       "level": r.get("level"), "metric": r["metric"], "s_cons": r.get("s_cons"),
                       "s_whisper": r.get("s_whisper"), "whisper_src": (r.get("whisper") or {}).get("src"),
                       "reaction_pct": (r.get("reaction") or {}).get("pct"), "new": fresh,
                       "text": earn_text(r, m), "notes": r.get("notes", [])}
    n = e.get("next")
    if n:
        mt = e["metric"]
        txt = f"컨센서스 {mt} {fmt_value(mt, n['cons'].get(mt), m)}"
        if n.get("chg_pct") is not None:
            txt += f" ({n['since']} 기록 시작 후 {n['chg_pct']:+.1f}%)"
        elif n.get("trend") and n["trend"].get("30일") is not None:
            txt += f" (30일 전 대비 {n['trend']['30일']:+.1f}%)"
        if n.get("whisper"):
            txt += f", {whisper_label(n['whisper'])} {fmt_value(mt, n['whisper']['v'], m)}"
        out["next"] = {"period": n["period"], "date": n.get("date"), "text": txt}
    return out


# ================================================================ 이전 결과 불러오기
def load_prev(code: str, paths: list[Path], url: str | None = None) -> dict | None:
    from .export import safe_name
    fn = f"{safe_name(code)}.json"
    for d in paths:
        p = d / fn
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
    if url:
        try:
            r = requests.get(url.rstrip("/") + "/data/fin/" + fn, timeout=10)
            if r.ok:
                return r.json()
        except Exception:
            pass
    return None


# ================================================================ 데모 (인터넷 없이 화면 확인용)
def demo(market: str, code: str, name: str, df, cfg: dict, seed: int) -> dict:
    rng = np.random.default_rng(seed + 77)
    today = today_kst()
    q_end = pd.Timestamp(today) - pd.offsets.QuarterEnd(1)
    if (pd.Timestamp(today) - q_end).days < 45:
        q_end = q_end - pd.offsets.QuarterEnd(1)
    qs = [plabel(q_end - pd.offsets.QuarterEnd(k)) for k in range(4, -1, -1)]
    nxt = shift_period(qs[-1], 3)
    base = 50000 if market == "KR" else 9000
    rev = [base * (1 + 0.03 * i + rng.normal(0, 0.03)) for i in range(5)]
    opm = [0.08 + rng.normal(0, 0.02) for _ in range(5)]
    op = [r * m for r, m in zip(rev, opm)]
    ni = [o * 0.75 for o in op]
    eps = [n * (0.002 if market == "US" else 1.2) for n in ni]
    quarter = {"periods": qs + [nxt], "est": [False] * 5 + [True],
               "rows": {"매출액": [round(x, 1) for x in rev] + [round(rev[-1] * 1.03, 1)],
                        "영업이익": [round(x, 1) for x in op] + [round(op[-1] * 1.05, 1)],
                        "당기순이익": [round(x, 1) for x in ni] + [round(ni[-1] * 1.05, 1)],
                        "영업이익률": [round(m * 100, 2) for m in opm] + [round(opm[-1] * 100, 2)],
                        "부채비율": [round(60 + 5 * rng.normal(), 1) for _ in range(5)] + [None],
                        "당좌비율": [round(140 + 10 * rng.normal(), 1) for _ in range(5)] + [None],
                        "EPS": [round(x, 2) for x in eps] + [round(eps[-1] * 1.05, 2)]}}
    y0 = int(qs[-1][:4]) - (1 if qs[-1].endswith("12") else 0)
    ys = [f"{y0 - k}.12" for k in range(2, -1, -1)] + [f"{y0 + 1}.12"]
    arev = [sum(rev[1:]) * f for f in (0.85, 0.92, 1.0, 1.08)]
    aop = [r * m for r, m in zip(arev, (0.06, 0.07, 0.09, 0.1))]
    annual = {"periods": ys, "est": [False, False, False, True],
              "rows": {"매출액": [round(x, 1) for x in arev], "영업이익": [round(x, 1) for x in aop],
                       "당기순이익": [round(x * 0.75, 1) for x in aop],
                       "영업이익률": [6.0, 7.0, 9.0, 10.0], "순이익률": [4.5, 5.3, 6.8, 7.5],
                       "ROE": [8.1, 9.4, 11.2, 12.0], "부채비율": [72.0, 66.0, 61.0, None],
                       "당좌비율": [128.0, 135.0, 141.0, None], "EPS": [round(x * 0.75 * (0.002 if market == "US" else 1.2), 2) for x in aop]}}
    if market == "US":
        annual["rows"].update({"이자보상배율": [18.0, 21.5, 25.3, None], "영업현금흐름": [round(x * 1.2, 1) for x in aop],
                               "잉여현금흐름": [round(x * 0.7, 1) for x in aop]})
        metric = "EPS"
    else:
        metric = "영업이익"
    th = float(((cfg.get("fundamentals") or {}).get("surprise_pct") or {}).get(market, 10 if market == "KR" else 5))
    # 과거 4분기 컨센서스를 꾸며서 '기록이 쌓인 상태'를 흉내냄
    prev = {"track": {}, "history": []}
    for i, p in enumerate(qs[1:], start=1):
        surprise = [0.04, -0.06, 0.03, 0.15 if seed % 2 else -0.12][i - 1]
        actual = quarter["rows"][metric][i]
        prev["track"][p] = {"first": {"d": "2000-01-01", metric: actual / (1 + surprise) * 0.98},
                            "last": {"d": "2000-01-02", metric: actual / (1 + surprise),
                                     "매출액": quarter["rows"]["매출액"][i] / (1 + surprise / 3)}}
    obs = {"metric": metric, "actuals": [], "pending": {"period": nxt, "date": (today + timedelta(days=40)).isoformat(),
                                                         "vals": {k: quarter["rows"][k][-1] for k in ("매출액", "영업이익", "당기순이익", "EPS")},
                                                         "trend": {"7일": 0.4, "30일": 2.1, "90일": 5.3} if market == "US" else None}}
    for i, p in enumerate(qs[1:], start=1):
        day = (pd.Timestamp(p[:4] + "-" + p[5:]) + pd.offsets.MonthEnd(0) + timedelta(days=30)).date()
        while day.weekday() >= 5:
            day += timedelta(days=1)
        obs["actuals"].append({"period": p, "date": day.isoformat(), "date_src": "데모",
                               "vals": {k: quarter["rows"][k][i] for k in ("매출액", "영업이익", "당기순이익", "EPS")}})
    earn = track_earnings(prev, obs, market, code, df, today, th, {}, None)
    fin = {"v": 1, "code": code, "name": name, "market": market, "updated": today.isoformat(),
           "analyzed_at": datetime.now(KST).isoformat(timespec="minutes"), "source": "데모 데이터", "sector": None, "financial": False,
           "units": {"amt": "억원", "eps": "원"} if market == "KR" else {"amt": "백만달러", "eps": "달러"},
           "annual": annual, "quarter": quarter, "earn": earn}
    fin["health"] = health(annual, quarter, market, False, {})
    return fin
