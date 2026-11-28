"""주식 분석 메인 실행 파일.

사용법:
  python main.py                         # 관심종목 분석 + 텔레그램 알림 (빠름)
  python main.py --universe --out _site  # 검색용 전체 종목 분석 (오래 걸림)
  python main.py --demo                  # 인터넷 없이 가짜 데이터로 테스트 (--universe와 함께도 가능)

관심종목은 watchlist.json 에서 읽어요 (앱에서 추가·삭제하면 이 파일이 바뀜).
환경변수 (없으면 텔레그램 전송 대신 화면에 출력): TELEGRAM_TOKEN, TELEGRAM_CHAT_ID
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from src import data, indicators, levels, backtest, export, notify, universe  # noqa: E402

KST = ZoneInfo("Asia/Seoul")


def page_url() -> str | None:
    repo = os.environ.get("GITHUB_REPOSITORY")  # GitHub Actions가 자동으로 넣어 줌: "아이디/저장소"
    if not repo:
        return None
    owner, name = repo.split("/")
    return f"https://{owner.lower()}.github.io/{name}/"


def load_watchlist(cfg: dict) -> dict:
    """watchlist.json 이 있으면 그걸, 없으면 config.yaml 의 watchlist 를 씀."""
    p = ROOT / "watchlist.json"
    if p.exists():
        w = json.loads(p.read_text(encoding="utf-8"))
    else:
        w = cfg.get("watchlist", {})
    return {"KR": [str(x) for x in (w.get("KR") or [])], "US": [str(x) for x in (w.get("US") or [])]}


def analyze_one(market: str, code: str, name: str, cfg: dict, out_dir: Path,
                demo: bool = False, seed: int = 0, exch: str = "") -> dict:
    if demo:
        df = data.demo_ohlcv(seed, cfg["lookback_days"], 60000 if market == "KR" else 150)
    else:
        df = data.fetch_ohlcv(code, cfg["lookback_days"])
    if len(df) < 130:
        raise ValueError(f"데이터가 너무 적음 ({len(df)}일)")

    df = indicators.apply_all(df, cfg["indicators"])
    lv = levels.compute_levels(df, cfg["indicators"], cfg.get("levels", {}))
    bt = backtest.run_backtest(df, cfg["indicators"], cfg.get("levels", {}), cfg.get("backtest", {}))

    bt_short = {k: v for k, v in bt.items() if k != "history"}
    bt_short["recent"] = bt["history"][-5:]
    result = {"market": market, "code": code, "name": name, "exch": exch, "levels": lv, "backtest": bt_short}
    chart = export.chart_json(df, cfg["indicators"], bt, meta=result)
    export.write_json(out_dir / "data" / f"{export.safe_name(code)}.json", chart, compact=True)
    return result


# ---------------------------------------------------------------- 관심종목
def run_watchlist(cfg: dict, demo: bool) -> None:
    now = datetime.now(KST)
    run_date = now.strftime("%Y-%m-%d")
    wl = load_watchlist(cfg)

    results, seed = [], 0
    for market in ("KR", "US"):
        for item in wl[market]:
            seed += 1
            try:
                if demo:
                    code, name = str(item), f"{item}(데모)"
                else:
                    code, name = data.resolve_symbol(market, item)
                r = analyze_one(market, code, name, cfg, ROOT / "docs", demo, seed)
                print(f"[완료] {r['name']} ({r['code']})")
            except Exception as e:
                print(f"[실패] {item}: {e}")
                r = {"market": market, "code": str(item), "name": str(item), "error": str(e)}
            results.append(r)

    summary = {
        "run_date": run_date,
        "generated_at": now.isoformat(timespec="seconds"),
        "demo": demo,
        "note": "매수/매도 구간은 규칙 기반 참고 수치이며 투자 권유가 아님",
        "stocks": results,
    }
    export.write_json(ROOT / "docs" / "data" / "summary.json", summary)
    export.write_json(ROOT / "results" / run_date / "summary.json", summary)

    msg = notify.build_message(results, run_date, page_url())
    notify.send_telegram(msg)

    if results and all("error" in r for r in results):
        sys.exit("모든 종목 분석 실패")


# ---------------------------------------------------------------- 전체 종목 (검색용)
def run_universe(cfg: dict, out_dir: Path, demo: bool) -> None:
    t0 = time.time()
    u_cfg = cfg.get("universe", {})
    if demo:
        items = [{"market": "KR", "code": f"{100000 + i:06d}", "name": f"데모종목{i}", "exch": "코스피"}
                 for i in range(u_cfg.get("demo_count", 300))]
        items += [{"market": "US", "code": f"DM{i}", "name": f"Demo Corp {i}", "exch": "S&P500"} for i in range(50)]
    else:
        items = universe.load_universe(cfg)

    # 관심종목은 이미 분석했으니 결과를 재사용
    summary_path = ROOT / "docs" / "data" / "summary.json"
    done = {}
    if summary_path.exists():
        for r in json.loads(summary_path.read_text(encoding="utf-8")).get("stocks", []):
            if "error" not in r:
                done[r["code"]] = r
    names = {i["code"]: i for i in items}
    for code, r in done.items():  # 관심종목 이름/거래소 정보를 목록 기준으로 맞춤
        if code in names:
            r["exch"] = names[code]["exch"]

    # 어제 색인: 오늘 일시적으로 실패한 종목은 어제 결과를 그대로 검색되게 유지
    prev_rows = {}
    prev_path = out_dir / "data" / "index.json"
    if prev_path.exists():
        try:
            prev_rows = {r[0]: r for r in json.loads(prev_path.read_text(encoding="utf-8"))["rows"]}
        except Exception:
            pass

    todo = [i for i in items if i["code"] not in done]
    workers = u_cfg.get("workers", 6)
    rows, fails = [export.index_row(r) for r in done.values()], 0
    kept = 0
    print(f"[전체 종목] {len(todo)}개 분석 시작 (동시 {workers}개)")

    def job(k_item):
        k, it = k_item
        return analyze_one(it["market"], it["code"], it["name"], cfg, out_dir, demo, 1000 + k, it["exch"])

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(job, (k, it)): it for k, it in enumerate(todo)}
        for n, f in enumerate(as_completed(futs), 1):
            try:
                rows.append(export.index_row(f.result()))
            except Exception:
                fails += 1
                old = prev_rows.get(futs[f]["code"])
                if old:
                    rows.append(old)
                    kept += 1
            if n % 200 == 0:
                print(f"  {n}/{len(todo)} 진행, 실패 {fails}, {time.time() - t0:.0f}초")

    index = {"generated_at": datetime.now(KST).isoformat(timespec="seconds"),
             "cols": ["code", "name", "market", "exch", "close", "change_pct", "rsi"],
             "rows": sorted(rows, key=lambda r: (r[2], r[1]))}
    export.write_json(out_dir / "data" / "index.json", index, compact=True)
    print(f"[전체 종목] 완료: 검색 가능 {len(rows)}개 (실패 {fails}개 중 {kept}개는 이전 결과 유지), "
          f"{time.time() - t0:.0f}초")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="가짜 데이터로 테스트")
    ap.add_argument("--universe", action="store_true", help="검색용 전체 종목 분석")
    ap.add_argument("--out", default="_site", help="전체 종목 결과를 저장할 폴더")
    args = ap.parse_args()

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    if args.universe:
        try:
            run_universe(cfg, Path(args.out), args.demo)
        except Exception as e:  # 전체 종목 분석이 실패해도 관심종목 결과·앱은 그대로 유지
            print(f"[오류] 전체 종목 분석 중단: {e}")
    else:
        run_watchlist(cfg, args.demo)


if __name__ == "__main__":
    main()
