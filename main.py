"""주식 분석 메인 실행 파일.

사용법:
  python main.py                         # 관심종목 분석 + 텔레그램 알림 (빠름)
  python main.py --universe --out _site  # 검색용 전체 종목 분석 (오래 걸림)
  python main.py --demo                  # 인터넷 없이 가짜 데이터로 테스트 (--universe와 함께도 가능)
  python main.py --fund 005930,AAPL      # 재무 건전성·실적 발표 분석 (앱의 📊 버튼 → fundamentals 워크플로)

관심종목은 watchlist.json 에서 읽어요 (앱에서 추가·삭제하면 이 파일이 바뀜).
환경변수 (없으면 텔레그램 전송 대신 화면에 출력): TELEGRAM_TOKEN, TELEGRAM_CHAT_ID
선택 환경변수: EW_API_KEY (Earnings Whispers 위스퍼 넘버, 미국 종목)

재무·실적 분석은 매일 돌지 않고 버튼을 누를 때만 실행돼요 (결과: docs/data/fin/종목코드.json).
매일 하는 일은 '국내 관심종목의 발표 전 컨센서스 기록'뿐이에요 (분석·알림 없음).
국내 컨센서스는 발표 뒤 사라져서, 미리 기록해 둬야 나중에 서프라이즈/쇼크를 판정할 수 있기 때문이에요.
"""
from __future__ import annotations

import argparse
import json
import os
import re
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

from src import data, indicators, levels, backtest, export, notify, universe, fundamentals  # noqa: E402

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


# ---------------------------------------------------------------- 재무·실적 (버튼으로 실행)
FIN_DIR = ROOT / "docs" / "data" / "fin"


def fin_path(code: str) -> Path:
    return FIN_DIR / f"{export.safe_name(code)}.json"


def load_fin(code: str) -> dict | None:
    return fundamentals.load_prev(code, [FIN_DIR], page_url())


def run_fund(codes: list[str], cfg: dict, demo: bool) -> None:
    """종목별 재무 건전성 + 실적 판정. 결과를 저장하고 텔레그램으로 한 통 보냄."""
    whispers = fundamentals.load_whispers(ROOT)
    results = []
    for k, code in enumerate(codes):
        market = "KR" if re.fullmatch(r"\d{4}[0-9A-Z]{2}", code) else "US"
        name = code
        try:
            if market == "KR" and not demo:
                name = data.resolve_symbol("KR", code)[1]
        except Exception:
            pass
        prev = load_fin(code)
        name = name if name != code else (prev or {}).get("name") or code
        try:
            days = max(cfg["lookback_days"], 1900)   # 가격 수준(과거 연말 PER·PBR) 비교용으로 5년 넘게
            df = (data.demo_ohlcv(k + 1, days, 60000 if market == "KR" else 150) if demo
                  else data.fetch_ohlcv(code, days))
        except Exception as e:                # 주가가 없어도 재무 분석은 진행 (주가 반응만 빠짐)
            print(f"[경고] {code} 주가 수집 실패: {e}")
            df = None
        try:
            fin = (fundamentals.demo(market, code, name, df, cfg, k + 1) if demo else
                   fundamentals.analyze(market, code, name, df, cfg, prev, whispers, use_ew=True))
            if prev and prev.get("snap_at"):
                fin["snap_at"] = prev["snap_at"]
            export.write_json(fin_path(code), fin, compact=True)
            r = {"market": market, "code": code, "name": name, "fund": fundamentals.brief(fin)}
            print(f"[완료] {name} ({code}) {fin['review']['summary']}")
        except Exception as e:
            msg = str(e)[:200] or type(e).__name__
            print(f"[실패] {name} ({code}) 재무·실적 분석: {msg}")
            if not (prev and not prev.get("error")):   # 이전 기록이 있으면 지우지 않음
                export.write_json(fin_path(code), {"v": 1, "code": code, "name": name, "market": market,
                                                   "updated": datetime.now(KST).strftime("%Y-%m-%d"),
                                                   "analyzed_at": datetime.now(KST).isoformat(timespec="minutes"),
                                                   "error": msg}, compact=True)
            r = {"market": market, "code": code, "name": name, "error": msg}
        results.append(r)
    notify.send_telegram(notify.build_fund_message(results, page_url()))


def record_consensus(cfg: dict, wl: dict) -> None:
    """국내 관심종목: 발표 전 컨센서스만 기록 (분석·알림 없음)."""
    if not (cfg.get("fundamentals") or {}).get("snapshot", True):
        return
    whispers = fundamentals.load_whispers(ROOT)
    for item in wl["KR"]:
        code, name = str(item), str(item)
        try:
            code, name = data.resolve_symbol("KR", item)
            fin = fundamentals.snapshot(code, name, load_fin(code), whispers.get(code))
            export.write_json(fin_path(code), fin, compact=True)
            n = (fin.get("earn") or {}).get("next") or {}
            print(f"[컨센서스 기록] {name} {n.get('period', '-')} 분기 ({fin.get('snap_source')})")
        except Exception as e:
            msg = str(e)[:600]
            print(f"[컨센서스 기록 실패] {name}: {msg}")
            try:   # 실패 이유를 파일에 남겨 앱·저장소에서 확인할 수 있게 (기존 기록은 그대로)
                fin = load_fin(code) or {"v": 1, "code": code, "name": name, "market": "KR", "snapshot_only": True}
                fin["snap_error"], fin["snap_err_at"] = msg, datetime.now(KST).strftime("%Y-%m-%d")
                export.write_json(fin_path(code), fin, compact=True)
            except Exception:
                pass


def attach_fund(results: list[dict]) -> None:
    """summary.json(Claude 브리핑용)에 마지막으로 분석해 둔 재무·실적 요약을 붙임 (새로 분석하지는 않음)."""
    for r in results:
        if "error" in r:
            continue
        p = fin_path(r["code"])
        if p.exists():
            try:
                fin = json.loads(p.read_text(encoding="utf-8"))
                if fin.get("review"):
                    r["fund"] = {**fundamentals.brief(fin), "analyzed_at": fin.get("analyzed_at")}
            except Exception:
                pass


def cleanup_removed(codes: set[str]) -> None:
    """관심종목에서 뺀 종목의 차트 파일을 docs 에서 삭제.
    (남아 있으면 게시할 때 전체 종목 분석의 최신 결과를 옛 결과로 덮어씀. 재무 결과 data/fin 은 그대로 둠)"""
    keep = {f"{export.safe_name(c)}.json" for c in codes} | {"summary.json", "index.json"}
    for p in (ROOT / "docs" / "data").glob("*.json"):
        if p.name not in keep:
            p.unlink()
            print(f"[정리] 관심종목에서 빠진 파일 삭제: {p.relative_to(ROOT)}")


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

    attach_fund(results)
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

    if not demo:
        record_consensus(cfg, wl)
        if results:
            cleanup_removed({r["code"] for r in results} | {str(x) for x in wl["KR"] + wl["US"]})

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
    ap.add_argument("--fund", default="", help="재무·실적 분석할 종목코드 (쉼표로 여러 개: 005930,AAPL)")
    args = ap.parse_args()

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    if args.fund.strip():
        codes = [c.strip().upper() for c in re.split(r"[,\s]+", args.fund) if c.strip()]
        bad = [c for c in codes if not re.fullmatch(r"[0-9A-Z][0-9A-Z.\-]{0,9}", c)]
        if bad or not codes:
            sys.exit(f"종목코드 형식 오류: {bad or args.fund}")
        run_fund(list(dict.fromkeys(codes))[:10], cfg, args.demo)
    elif args.universe:
        try:
            run_universe(cfg, Path(args.out), args.demo)
        except Exception as e:  # 전체 종목 분석이 실패해도 관심종목 결과·앱은 그대로 유지
            print(f"[오류] 전체 종목 분석 중단: {e}")
    else:
        run_watchlist(cfg, args.demo)


if __name__ == "__main__":
    main()
