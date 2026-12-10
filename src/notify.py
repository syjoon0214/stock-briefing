"""텔레그램 메시지 작성과 전송."""
from __future__ import annotations

import html
import os
import re

import requests


def _fmt(x, market):
    if x is None:
        return "-"
    return f"{x:,.0f}" if market == "KR" else f"{x:,.2f}"


def build_message(results: list[dict], run_date: str, page_url: str | None) -> str:
    lines = [f"<b>📈 주식 분석 ({run_date})</b>", ""]
    for r in results:
        name = html.escape(r["name"])
        if "error" in r:
            lines += [f"<b>{name}</b> ⚠️ 분석 실패: {html.escape(r['error'])}", ""]
            continue
        m, lv, bt = r["market"], r["levels"], r["backtest"]
        chg = lv["change_pct"]
        arrow = "🔺" if chg and chg > 0 else ("🔻" if chg and chg < 0 else "▪️")
        lines.append(f"<b>{name}</b> ({r['code']}) {lv['date']}")
        lines.append(f"종가 {_fmt(lv['close'], m)} {arrow}{chg:+.2f}% | RSI {lv['rsi']} | {lv['trend'] or ''}")
        if lv["signals"]:
            lines.append("신호: " + ", ".join(lv["signals"]))
        if lv["buy_zone"]:
            b = lv["buy_zone"]
            lines.append(f"▸ 매수 검토: {_fmt(b['low'], m)} ~ {_fmt(b['high'], m)} ({' + '.join(b['basis'])})")
        if lv["sell_zone"]:
            s = lv["sell_zone"]
            lines.append(f"▸ 매도 검토: {_fmt(s['low'], m)} ~ {_fmt(s['high'], m)} ({' + '.join(s['basis'])})")
        if lv["stop"]:
            lines.append(f"▸ 손절 기준: {_fmt(lv['stop'], m)}")
        if bt["trades"]:
            rs = bt.get("reasons", {})
            lines.append(
                f"▸ 구간 전략 과거 {bt.get('years', 2)}년: {bt['trades']}회, 승률 {bt['win_rate']}%, "
                f"평균 {bt['avg_return']:+.2f}%, 누적 {bt['total_return']:+.1f}% "
                f"(익절 {rs.get('익절', 0)}·손절 {rs.get('손절', 0)}·만료 {rs.get('기간 만료', 0)})")
            if bt.get("buy_hold_pct") is not None:
                lines.append(f"   └ 같은 기간 그냥 보유: {bt['buy_hold_pct']:+.1f}%"
                             + (" · 거래 5회 미만이라 참고만" if bt["trades"] < 5 else ""))
        else:
            lines.append(f"▸ 구간 전략 과거 {bt.get('years', 2)}년: 매수 구간 진입 없음")
        lines.append("")
    if page_url:
        lines.append(f'📊 <a href="{page_url}">차트 보기</a>')
    lines.append("<i>규칙 기반 참고 수치이며 투자 권유가 아닙니다.</i>")
    return "\n".join(lines)


LEVEL_ICON = {"surprise": "🎉", "shock": "💥", "inline": "➖"}


def build_fund_message(results: list[dict], page_url: str | None) -> str:
    """📊 재무·실적 분석 버튼을 눌렀을 때 보내는 메시지 (src/fundamentals.brief 결과 사용)."""
    lines = ["<b>📊 재무·실적 분석</b>", ""]
    for r in results:
        name = html.escape(r["name"])
        if "error" in r:
            lines += [f"<b>{name}</b> ({r['code']}) ⚠️ 분석 실패: {html.escape(r['error'])}", ""]
            continue
        f = r["fund"]
        lines.append(f"<b>{name}</b> ({r['code']})")
        if f.get("grade"):
            g = f"재무 건전성: {f['grade']}" + (f" ({f['score']}점)" if f.get("score") is not None else "")
            if f.get("flags"):
                g += " · ⚠️ " + ", ".join(f["flags"])
            elif f.get("weak"):
                g += " · 약점: " + ", ".join(f["weak"])
            lines.append(html.escape(g))
        e = f.get("earn")
        if e:
            lines.append(html.escape(f"최근 실적({e['period']}, {e.get('date') or '-'}): "
                                     f"{LEVEL_ICON.get(e.get('level'), '')} {e['verdict']}"))
            lines.append("└ " + html.escape(e["text"]))
            for n in e.get("notes", [])[:1]:
                lines.append("└ " + html.escape(n))
        else:
            lines.append("최근 실적: 비교할 발표 전 컨센서스 기록이 아직 없어요")
        n = f.get("next")
        if n:
            lines.append(html.escape(f"다음 실적({n['period']}" + (f", {n['date']} 예정" if n.get("date") else "")
                                     + f"): {n['text']}"))
        lines.append("")
    if page_url:
        lines.append(f'📊 <a href="{page_url}">앱에서 자세히 보기</a>')
    lines.append("<i>규칙 기반 참고 수치이며 투자 권유가 아닙니다. 기대치(추정)는 실제 위스퍼 넘버가 아니에요.</i>")
    return "\n".join(lines)


def _clean_token(raw: str) -> str:
    """흔한 입력 실수(공백·줄바꿈·보이지 않는 문자, 앞에 붙은 bot, 주소 전체, 꺾쇠)를 정리."""
    t = re.sub(r"[\s​‌‍﻿ ]", "", raw)
    t = t.strip("<>\"'")
    m = re.search(r"(\d{5,}:[A-Za-z0-9_-]{20,})", t)
    return m.group(1) if m else t


def _diagnose(token: str, chat_id: str) -> None:
    """토큰/채팅 ID 형식 진단 (값 자체는 출력하지 않음)."""
    print("[진단] 토큰 길이:", len(token), "| ':' 포함:", ":" in token,
          "| 형식 정상:", bool(re.fullmatch(r"\d{5,}:[A-Za-z0-9_-]{20,}", token)))
    print("[진단] 채팅 ID 형식 정상(숫자):", bool(re.fullmatch(r"-?\d{5,}", chat_id)),
          "| 채팅 ID 길이:", len(chat_id))
    if re.fullmatch(r"-?\d{5,}", token) and ":" in chat_id:
        print("[진단] ⚠️ 토큰과 채팅 ID가 서로 바뀌어 등록된 것 같아요.")
    if ":" in token and chat_id == token.split(":")[0]:
        print("[진단] ⚠️ 채팅 ID에 봇 자신의 ID(토큰 앞 숫자)가 들어갔어요.")
    try:
        r = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=20)
        if r.ok:
            print("[진단] 토큰 확인 OK → 봇 아이디:", r.json()["result"].get("username"))
        else:
            print("[진단] 토큰 확인 실패:", r.status_code, r.text)
    except Exception as e:
        print("[진단] 토큰 확인 중 오류:", e)


def send_telegram(text: str) -> bool:
    raw_token = os.environ.get("TELEGRAM_TOKEN") or ""
    raw_chat = os.environ.get("TELEGRAM_CHAT_ID") or ""
    token = _clean_token(raw_token)
    chat_id = re.sub(r"[^\d-]", "", raw_chat)
    if not token or not chat_id:
        print("[알림] TELEGRAM_TOKEN / TELEGRAM_CHAT_ID 가 없어서 전송 생략 (아래는 미리보기)\n")
        print(text)
        return False
    if token != raw_token or chat_id != raw_chat:
        print("[진단] Secret 값에 공백·줄바꿈 등 불필요한 문자가 있어서 자동으로 정리했어요.")
    # 텔레그램 한 메시지는 최대 4096자 -> 종목 블록 단위로 나눠 보냄
    chunks, cur = [], ""
    for block in text.split("\n\n"):
        if len(cur) + len(block) + 2 > 3800 and cur:
            chunks.append(cur)
            cur = ""
        cur = f"{cur}\n\n{block}" if cur else block
    chunks.append(cur)

    ok = True
    for part in chunks:
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data={"chat_id": chat_id, "text": part, "parse_mode": "HTML",
                  "disable_web_page_preview": "true"},
            timeout=20,
        )
        if not resp.ok:
            print(f"[오류] 텔레그램 전송 실패: {resp.status_code} {resp.text}")
            _diagnose(token, chat_id)
            ok = False
            break
    if ok:
        print("[알림] 텔레그램 전송 완료")
    return ok
