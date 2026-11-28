"""주식 분석 메인 실행 파일.

사용법:
  python main.py          # 실제 데이터로 분석
  python main.py --demo   # 인터넷 없이 가짜 데이터로 테스트

환경변수 (없으면 텔레그램 전송 대신 화면에 출력):
  TELEGRAM_TOKEN, TELEGRAM_CHAT_ID
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from src import data, indicators, levels, backtest, export, notify  # noqa: E402

KST = ZoneInfo("Asia/Seoul")


def page_url() -> str | None:
    repo = os.environ.get("GITHUB_REPOSITORY")  # GitHub Actions가 자동으로 넣어 줌: "아이디/저장소"
    if not repo:
        return None
    owner, name = repo.split("/")
    return f"https://{owner.lower()}.github.io/{name}/"


def analyze_one(market: str, item, cfg: dict, demo: bool, seed: int) -> dict:
    if demo:
        code, name = str(item), f"{item}(데모)"
        df = data.demo_ohlcv(seed, cfg["lookback_days"], 60000 if market == "KR" else 150)
    else:
        code, name = data.resolve_symbol(market, item)
        df = data.fetch_ohlcv(code, cfg["lookback_days"])
    if len(df) < 130:
        raise ValueError(f"데이터가 너무 적음 ({len(df)}일)")

    df = indicators.apply_all(df, cfg["indicators"])
    lv = levels.compute_levels(df, cfg["indicators"], cfg.get("levels", {}))
    bt = backtest.run_backtest(df, cfg["indicators"], cfg.get("levels", {}), cfg.get("backtest", {}))
    chart = export.chart_json(df, cfg["indicators"], bt)
    chart["meta"] = {"market": market, "code": code, "name": name, "levels": lv}
    export.write_json(ROOT / "docs" / "data" / f"{code}.json", chart)

    bt_short = {k: v for k, v in bt.items() if k != "history"}
    bt_short["recent"] = bt["history"][-5:]
    return {"market": market, "code": code, "name": name, "levels": lv, "backtest": bt_short}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="가짜 데이터로 테스트")
    args = ap.parse_args()

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    now = datetime.now(KST)
    run_date = now.strftime("%Y-%m-%d")

    results, seed = [], 0
    for market in ("KR", "US"):
        for item in cfg["watchlist"].get(market, []) or []:
            seed += 1
            try:
                r = analyze_one(market, item, cfg, args.demo, seed)
                print(f"[완료] {r['name']} ({r['code']})")
            except Exception as e:
                print(f"[실패] {item}: {e}")
                r = {"market": market, "code": str(item), "name": str(item), "error": str(e)}
            results.append(r)

    summary = {
        "run_date": run_date,
        "generated_at": now.isoformat(timespec="seconds"),
        "demo": args.demo,
        "note": "매수/매도 구간은 규칙 기반 참고 수치이며 투자 권유가 아님",
        "stocks": results,
    }
    export.write_json(ROOT / "docs" / "data" / "summary.json", summary)
    export.write_json(ROOT / "results" / run_date / "summary.json", summary)

    msg = notify.build_message(results, run_date, page_url())
    notify.send_telegram(msg)

    if all("error" in r for r in results):
        sys.exit("모든 종목 분석 실패")


if __name__ == "__main__":
    main()
