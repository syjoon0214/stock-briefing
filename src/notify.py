"""텔레그램 메시지 작성과 전송."""
from __future__ import annotations

import html
import os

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
            lines.append(f"▸ 매수규칙 과거 성과: {bt['trades']}회, 승률 {bt['win_rate']}%, 평균 {bt['avg_return']:+.2f}%")
        lines.append("")
    if page_url:
        lines.append(f'📊 <a href="{page_url}">차트 보기</a>')
    lines.append("<i>규칙 기반 참고 수치이며 투자 권유가 아닙니다.</i>")
    return "\n".join(lines)


def send_telegram(text: str) -> bool:
    token = os.environ.get("TELEGRAM_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("[알림] TELEGRAM_TOKEN / TELEGRAM_CHAT_ID 가 없어서 전송 생략 (아래는 미리보기)\n")
        print(text)
        return False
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
            ok = False
    if ok:
        print("[알림] 텔레그램 전송 완료")
    return ok
