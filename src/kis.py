"""한국투자증권 KIS Developers 오픈API — 환경변수 KIS_APP_KEY, KIS_APP_SECRET(실전투자 키)이 있을 때만 사용.

지금은 '조회'만 해요 (주문 기능은 쓰지 않음).
  - 종목투자의견(국내주식-188): 증권사 목표주가 → 현재가가 목표주가 평균보다 얼마나 아래·위인지
토큰은 실행당 한 번만 받아요 (한국투자증권은 토큰 발급을 1분에 1회로 제한하고, 발급할 때마다 알림을 보내요).
키가 없거나 막히면 이번 실행 동안은 조용히 건너뛰어요.
"""
from __future__ import annotations

import os
import statistics
from datetime import date, timedelta

import requests

BASE = "https://openapi.koreainvestment.com:9443"          # 실전투자 서버
_state = {"token": None, "off": None}


class KisError(RuntimeError):
    pass


def _keys():
    return os.environ.get("KIS_APP_KEY", "").strip(), os.environ.get("KIS_APP_SECRET", "").strip()


def enabled() -> bool:
    k, s = _keys()
    return bool(k and s) and not _state["off"]


def _token() -> str:
    if _state["token"]:
        return _state["token"]
    k, s = _keys()
    r = requests.post(f"{BASE}/oauth2/tokenP", json={"grant_type": "client_credentials", "appkey": k, "appsecret": s},
                      headers={"content-type": "application/json; charset=utf-8"}, timeout=20)
    try:
        j = r.json()
    except ValueError:
        j = {}
    if not j.get("access_token"):
        _state["off"] = f"토큰 발급 실패 (HTTP {r.status_code}: {j.get('error_description') or j.get('msg1') or '-'})"
        raise KisError(_state["off"])
    _state["token"] = j["access_token"]
    return _state["token"]


def _get(path: str, tr_id: str, params: dict) -> dict:
    k, s = _keys()
    headers = {"content-type": "application/json; charset=utf-8", "authorization": f"Bearer {_token()}",
               "appkey": k, "appsecret": s, "tr_id": tr_id, "custtype": "P"}
    r = requests.get(f"{BASE}{path}", headers=headers, params=params, timeout=20)
    try:
        j = r.json()
    except ValueError:
        raise KisError(f"{tr_id}: 응답이 JSON 아님 (HTTP {r.status_code})")
    if str(j.get("rt_cd")) != "0":
        raise KisError(f"{tr_id}: {j.get('msg1') or j.get('msg_cd') or r.status_code}")
    return j


def _num(x):
    try:
        v = float(str(x).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def target_prices(code: str, days: int = 120, today: date | None = None) -> dict | None:
    """최근 days일 증권사 목표주가: 건수, 평균, 중앙값, 가장 최근 의견."""
    today = today or date.today()
    j = _get("/uapi/domestic-stock/v1/quotations/invest-opinion", "FHKST663300C0", {
        "FID_COND_MRKT_DIV_CODE": "J", "FID_COND_SCR_DIV_CODE": "16633", "FID_INPUT_ISCD": code,
        "FID_INPUT_DATE_1": (today - timedelta(days=days)).strftime("%Y%m%d"),
        "FID_INPUT_DATE_2": today.strftime("%Y%m%d")})
    rows = j.get("output") or []
    if isinstance(rows, dict):
        rows = [rows]
    items = []
    for r in rows:
        t = _num(r.get("hts_goal_prc"))
        d = str(r.get("stck_bsop_date") or "")
        if t and len(d) == 8:
            items.append({"date": f"{d[:4]}-{d[4:6]}-{d[6:]}", "target": t, "opinion": (r.get("invt_opnn") or "").strip()})
    if not items:
        return None
    items.sort(key=lambda x: x["date"], reverse=True)
    ts = [x["target"] for x in items]
    return {"n": len(items), "avg": round(statistics.mean(ts)), "median": round(statistics.median(ts)),
            "high": round(max(ts)), "low": round(min(ts)), "days": days, "latest": items[0]}
