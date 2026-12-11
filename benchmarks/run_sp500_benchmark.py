"""Reproducible SEC EDGAR XBRL & As-Filed benchmark runner using pythia-xbrl."""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from datetime import date
from pathlib import Path

from pythia_xbrl import (
    DEFAULT_CACHE_DIR,
    PERIODIC_REPORT_FORMS,
    build_as_filed_statement_view,
    build_standardized_view,
    find_cached_filing_dir,
    parse_company_facts,
)


def _load_ticker_map(cache_dir: Path) -> tuple[dict[int, str], dict[str, int]]:
    cik_to_ticker: dict[int, str] = {}
    ticker_to_cik: dict[str, int] = {}
    tickers_file = cache_dir / "company_tickers.json"
    if not tickers_file.is_file():
        return cik_to_ticker, ticker_to_cik
    payload = json.loads(tickers_file.read_text(encoding="utf-8", errors="ignore"))
    rows = payload.values() if isinstance(payload, dict) else payload
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("cik_str"), int) and isinstance(row.get("ticker"), str):
            cik = int(row["cik_str"])
            tkr = row["ticker"].upper()
            cik_to_ticker.setdefault(cik, tkr)
            ticker_to_cik.setdefault(tkr, cik)
    return cik_to_ticker, ticker_to_cik


def _load_sic(cache_dir: Path, cik: int) -> str | None:
    sub_path = cache_dir / "submissions" / f"CIK{cik:010d}.json"
    if not sub_path.is_file():
        return None
    try:
        sic = json.loads(sub_path.read_text(encoding="utf-8", errors="ignore")).get("sic")
        return str(sic).strip() if sic is not None else None
    except Exception:
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark pythia-xbrl against cached SEC EDGAR filings.")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--tickers", type=str, default="", help="Optional comma-separated tickers (default: all cached CIKs)")
    parser.add_argument("--as-of", type=str, default="2026-12-31")
    args = parser.parse_args()

    cache_dir: Path = args.cache_dir
    as_of = date.fromisoformat(args.as_of)
    cik_to_ticker, ticker_to_cik = _load_ticker_map(cache_dir)

    if args.tickers.strip():
        requested = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
        cf_files = []
        for t in requested:
            cik = ticker_to_cik.get(t) or ticker_to_cik.get(t.replace(".", "-"))
            if cik is not None:
                p = cache_dir / "companyfacts" / f"CIK{cik:010d}.json"
                if p.is_file():
                    cf_files.append(p)
    else:
        cf_files = sorted((cache_dir / "companyfacts").glob("CIK*.json"))

    if not cf_files:
        print(f"No companyfacts JSON files found under {cache_dir / 'companyfacts'}")
        return 1

    t0 = time.monotonic()
    std_all: dict[str, Counter[str]] = {k: Counter() for k in ("income", "balance", "cashflow")}
    std_core: dict[str, Counter[str]] = {k: Counter() for k in ("income", "balance", "cashflow")}
    tie_stats: dict[str, Counter[str]] = {k: Counter() for k in ("income", "balance", "cashflow")}
    as_filed_avail = Counter()
    as_filed_cal = Counter()

    for idx, cf_path in enumerate(cf_files, start=1):
        cik = int(cf_path.stem.replace("CIK", ""))
        symbol = cik_to_ticker.get(cik, f"CIK{cik}")
        sic = _load_sic(cache_dir, cik)
        cf = parse_company_facts(json.loads(cf_path.read_text(encoding="utf-8", errors="ignore")), forms=PERIODIC_REPORT_FORMS)
        fdir, _ = find_cached_filing_dir(cik, cache_dir=cache_dir)

        for stmt in ("income", "balance", "cashflow"):
            view = build_standardized_view(cf, stmt, symbol=symbol, sic=sic, period_type="annual", limit=8, as_of=as_of)
            req = set(view["required_lines"])
            for r in view["rows"]:
                is_req = r["line"] in req
                for cell in r["cells"].values():
                    src = cell["source"]
                    std_all[stmt][src] += 1
                    if is_req:
                        std_core[stmt][src] += 1
            for k in ("passed", "variance", "insufficient_data"):
                tie_stats[stmt][k] += int(view["tie_out_summary"].get(k, 0))

            if fdir is not None:
                af = build_as_filed_statement_view(
                    symbol=symbol,
                    statement_type=stmt,
                    period_type="annual",
                    limit=8,
                    cik=cik,
                    cache_dir=cache_dir,
                    company_facts=cf,
                )
                if af.get("as_filed_available"):
                    as_filed_avail[stmt] += 1
                for k in ("passed", "variance", "insufficient_data"):
                    as_filed_cal[k] += int(af["tie_out_summary"].get(k, 0))

        if idx % 100 == 0 or idx == len(cf_files):
            print(f"[{idx}/{len(cf_files)}] elapsed={time.monotonic() - t0:.1f}s", flush=True)

    tot_all, tot_core, tot_tie = Counter(), Counter(), Counter()
    print(f"\n=== STANDARDIZED SUMMARY ({len(cf_files)} companies) ===")
    for stmt in ("income", "balance", "cashflow"):
        tot_all.update(std_all[stmt])
        tot_core.update(std_core[stmt])
        tot_tie.update(tie_stats[stmt])
        ax, au = std_all[stmt]["xbrl"], std_all[stmt]["unresolved"]
        cx, cu = std_core[stmt]["xbrl"], std_core[stmt]["unresolved"]
        tp, tv = tie_stats[stmt]["passed"], tie_stats[stmt]["variance"]
        print(
            f"  {stmt:8s}: all={ax}/{ax+au} ({100*ax/max(1,ax+au):.2f}%), "
            f"core={cx}/{cx+cu} ({100*cx/max(1,cx+cu):.2f}%), "
            f"tie_out={tp}/{tp+tv} ({100*tp/max(1,tp+tv):.2f}%, vars={tv})"
        )
    tx, tu = tot_all["xbrl"], tot_all["unresolved"]
    tcx, tcu = tot_core["xbrl"], tot_core["unresolved"]
    ttp, ttv = tot_tie["passed"], tot_tie["variance"]
    print(
        f"  TOTAL   : all={tx}/{tx+tu} ({100*tx/max(1,tx+tu):.2f}%), "
        f"core={tcx}/{tcx+tcu} ({100*tcx/max(1,tcx+tcu):.2f}%), "
        f"tie_out={ttp}/{ttp+ttv} ({100*ttp/max(1,ttp+ttv):.2f}%, vars={ttv})"
    )

    af_denom = as_filed_cal["passed"] + as_filed_cal["variance"]
    print(
        f"\n=== AS-FILED LINKBASE SUMMARY ===\n"
        f"  avail: income={as_filed_avail['income']}/{len(cf_files)}, "
        f"balance={as_filed_avail['balance']}/{len(cf_files)}, "
        f"cashflow={as_filed_avail['cashflow']}/{len(cf_files)}\n"
        f"  cal_tie_outs: {as_filed_cal['passed']}/{af_denom} ({100*as_filed_cal['passed']/max(1,af_denom):.2f}%, vars={as_filed_cal['variance']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
