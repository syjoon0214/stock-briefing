"""오픈DART (금융감독원 전자공시) — 환경변수 DART_API_KEY 가 있을 때만 사용.

쓰는 곳
  - 사업보고서 재무제표: 영업현금흐름, 설비투자(유형자산 취득), 이자비용 → 국내 종목의 현금흐름·이자보상배율 점검
  - 공시 목록: 잠정실적 공시일 → 실적 발표일과 발표 전후 주가 반응
키가 없거나 막히면(잘못된 키, 하루 한도 초과 등) 이번 실행 동안은 조용히 건너뛰어요.
"""
from __future__ import annotations

import io
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, timedelta

import requests

BASE = "https://opendart.fss.or.kr/api"
_corp: dict[str, str] = {}            # 종목코드 → DART 고유번호(corp_code)
_state = {"off": None}                # 이번 실행에서 사용 중단한 이유
STOP_CODES = {"010": "등록되지 않은 키", "011": "사용할 수 없는 키", "012": "접근할 수 없는 IP",
              "020": "요청 한도 초과", "901": "키 기간 만료"}


class DartError(RuntimeError):
    pass


def _key() -> str:
    return os.environ.get("DART_API_KEY", "").strip()


def enabled() -> bool:
    return bool(_key()) and not _state["off"]


def _get(path: str, **params) -> requests.Response:
    r = requests.get(f"{BASE}/{path}", params={"crtfc_key": _key(), **params}, timeout=30)
    r.raise_for_status()
    return r


def _check(status: str | None, message: str | None):
    if status in STOP_CODES:
        _state["off"] = f"{status} {STOP_CODES[status]} ({message})"
        raise DartError(f"오픈DART 사용 중단: {_state['off']}")


def _json(path: str, **params) -> dict:
    j = _get(path, **params).json()
    _check(j.get("status"), j.get("message"))
    return j


def corp_code(stock_code: str) -> str | None:
    """상장사 종목코드 → DART 고유번호. 전체 목록(zip)은 실행당 한 번만 받아요."""
    if not _corp:
        r = _get("corpCode.xml")
        try:
            zf = zipfile.ZipFile(io.BytesIO(r.content))
        except zipfile.BadZipFile:        # 오류면 zip 대신 XML 메시지가 옴
            try:
                root = ET.fromstring(r.content)
                _check(root.findtext("status"), root.findtext("message"))
            except ET.ParseError:
                pass
            raise DartError(f"고유번호 목록을 못 받음: {r.content[:120]!r}")
        root = ET.fromstring(zf.read(zf.namelist()[0]))
        for it in root.iter("list"):
            sc = (it.findtext("stock_code") or "").strip()
            if sc:
                _corp[sc] = (it.findtext("corp_code") or "").strip()
    return _corp.get(stock_code)


def _amt(text) -> float | None:
    s = re.sub(r"[,\s]", "", str(text or ""))
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1]
    return float(s) if re.fullmatch(r"-?\d+(\.\d+)?", s) else None


def _nm(row) -> str:
    return re.sub(r"\s+", "", row.get("account_nm") or "")


def _pick(rows, ids=(), names=(), sj=None):
    """계정 찾기: IFRS 계정ID 우선, 없으면 계정 이름(띄어쓰기 무시)으로."""
    for r in rows:
        if sj and r.get("sj_div") not in sj:
            continue
        if any(r.get("account_id", "") == i or r.get("account_id", "").endswith(i) for i in ids):
            return r
    for r in rows:
        if sj and r.get("sj_div") not in sj:
            continue
        if any(n in _nm(r) for n in names):
            return r
    return None


def annual_figures(stock_code: str, today: date | None = None) -> dict:
    """최근 사업보고서(연결 우선, 없으면 별도)에서 3개 사업연도 값 (단위: 억원).
    반환: {"year": 사업연도, "fs": "연결"/"별도", "rows": {사업연도: {"영업현금흐름", "설비투자", "잉여현금흐름", "이자비용"}},
           "interest_basis": "손익계산서 이자비용" 또는 "현금흐름표 이자 지급액"}"""
    cc = corp_code(stock_code)
    if not cc:
        raise DartError("DART 고유번호 없음 (상장 종목이 아니거나 새로 상장)")
    today = today or date.today()
    found = None
    for year in (today.year - 1, today.year - 2):       # 사업보고서는 보통 3월 말에 나와서 작년 것이 없을 수 있음
        for fs in ("CFS", "OFS"):
            j = _json("fnlttSinglAcntAll.json", corp_code=cc, bsns_year=str(year), reprt_code="11011", fs_div=fs)
            if j.get("status") == "000" and j.get("list"):
                found = (year, fs, j["list"])
                break
        if found:
            break
    if not found:
        raise DartError("최근 사업보고서 재무제표 없음")
    year, fs, rows = found
    ocf = _pick(rows, ids=("CashFlowsFromUsedInOperatingActivities",),
                names=("영업활동현금흐름", "영업활동으로인한현금흐름", "영업활동순현금흐름"), sj=("CF",))
    capex = _pick(rows, ids=("PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
                             "PurchaseOfPropertyPlantAndEquipment"), names=("유형자산의취득", "유형자산취득"), sj=("CF",))
    intr = _pick(rows, ids=("InterestExpense",), names=("이자비용",), sj=("IS", "CIS"))
    basis = "손익계산서 이자비용"
    if intr is None:
        intr = _pick(rows, ids=("InterestPaidClassifiedAsOperatingActivities", "InterestPaidClassifiedAsFinancingActivities",
                                "InterestPaid"), names=("이자의지급", "이자지급", "이자지급액"), sj=("CF",))
        basis = "현금흐름표 이자 지급액"
    out = {}
    for k, y in (("thstrm_amount", year), ("frmtrm_amount", year - 1), ("bfefrmtrm_amount", year - 2)):
        def v(r):
            x = _amt(r.get(k)) if r else None
            return None if x is None else x / 1e8         # 원 → 억원
        o, c, i = v(ocf), v(capex), v(intr)
        if o is None and i is None:
            continue
        out[y] = {"영업현금흐름": o, "설비투자": None if c is None else abs(c),
                  "잉여현금흐름": None if o is None or c is None else o - abs(c),
                  "이자비용": None if i is None else abs(i)}
    if not out:
        raise DartError("현금흐름표에서 필요한 계정을 못 찾음")
    return {"year": year, "fs": "연결" if fs == "CFS" else "별도", "rows": out,
            "interest_basis": basis if intr is not None else None}


def prelim_dates(stock_code: str, days: int = 200, today: date | None = None) -> list[date]:
    """거래소 공시 중 '잠정실적' 공시일 (최신순)."""
    cc = corp_code(stock_code)
    if not cc:
        return []
    today = today or date.today()
    j = _json("list.json", corp_code=cc, bgn_de=(today - timedelta(days=days)).strftime("%Y%m%d"),
              end_de=today.strftime("%Y%m%d"), pblntf_ty="I", page_count=100)
    out = []
    for it in j.get("list") or []:
        nm = re.sub(r"\s+", "", it.get("report_nm") or "")
        d = it.get("rcept_dt") or ""
        if "잠정" in nm and "실적" in nm and re.fullmatch(r"\d{8}", d):
            out.append(date(int(d[:4]), int(d[4:6]), int(d[6:])))
    return sorted(set(out), reverse=True)
