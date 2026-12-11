"""Reproducible pythia-xbrl vs. yfinance cross-source tie-out benchmark."""

from __future__ import annotations

import argparse
import json
import math
import time
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pythia_xbrl import DEFAULT_CACHE_DIR, Ticker

DEFAULT_TICKERS: tuple[str, ...] = (
    "AAPL",
    "MSFT",
    "GOOGL",
    "AMZN",
    "NVDA",
    "BAC",
    "JPM",
    "FITB",
    "STT",
    "PGR",
    "CB",
    "BRK-B",
    "CAT",
    "GD",
    "DAL",
    "DOV",
    "WMT",
    "MCD",
    "KO",
    "TAP",
    "JNJ",
    "ABT",
    "XOM",
    "ADM",
    "APD",
)

YF_LINE_MAP: dict[str, tuple[str, tuple[str, ...]]] = {
    "revenue": ("income", ("Total Revenue", "Operating Revenue")),
    "cost_of_revenue": ("income", ("Cost Of Revenue", "Reconciled Cost Of Revenue")),
    "gross_profit": ("income", ("Gross Profit",)),
    "operating_income": ("income", ("Operating Income", "Total Operating Income As Reported")),
    "pretax_income": ("income", ("Pretax Income",)),
    "income_tax_expense": ("income", ("Tax Provision",)),
    "net_income": ("income", ("Net Income", "Net Income Continuous Operations", "Net Income Common Stockholders")),
    "total_assets": ("balance", ("Total Assets",)),
    "total_liabilities": ("balance", ("Total Liabilities Net Minority Interest",)),
    "stockholders_equity": ("balance", ("Stockholders Equity", "Total Equity Gross Minority Interest")),
    "cash_and_equivalents": ("balance", ("Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments")),
    "long_term_debt": ("balance", ("Long Term Debt", "Long Term Debt And Capital Lease Obligation")),
    "shares_outstanding": ("balance", ("Ordinary Shares Number", "Share Issued")),
    "operating_cash_flow": ("cashflow", ("Operating Cash Flow", "Cash Flow From Continuing Operating Activities")),
    "capital_expenditure": ("cashflow", ("Capital Expenditure",)),
    "free_cash_flow": ("cashflow", ("Free Cash Flow",)),
    "investing_cash_flow": ("cashflow", ("Investing Cash Flow", "Cash Flow From Continuing Investing Activities")),
    "financing_cash_flow": ("cashflow", ("Financing Cash Flow", "Cash Flow From Continuing Financing Activities")),
}

ABS_MAGNITUDE_LINES = frozenset({"capital_expenditure", "income_tax_expense"})


def _to_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        out = float(val)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _within_tol(a: float, b: float, *, rel_tol: float, abs_tol: float = 1_000_000.0) -> bool:
    scale = max(abs(a), abs(b))
    return abs(a - b) <= max(abs_tol, rel_tol * scale)


def _column_date(col: Any) -> date | None:
    if isinstance(col, datetime):
        return col.date()
    if isinstance(col, date):
        return col
    if hasattr(col, "to_pydatetime"):
        return col.to_pydatetime().date()
    try:
        return date.fromisoformat(str(col)[:10])
    except ValueError:
        return None


def _extract_yf_series(df: Any, candidates: tuple[str, ...]) -> dict[date, float]:
    out: dict[date, float] = {}
    if df is None or getattr(df, "empty", True):
        return out
    row_name = next((name for name in candidates if name in df.index), None)
    if row_name is None:
        return out
    row = df.loc[row_name]
    for col, raw_val in row.items():
        d = _column_date(col)
        val = _to_float(raw_val)
        if d is not None and val is not None:
            out[d] = val
    return out


def _nearest_period(target: date, candidates: list[date], *, max_days: int = 15) -> date | None:
    best: date | None = None
    best_dist = max_days + 1
    for cand in candidates:
        dist = abs((cand - target).days)
        if dist <= max_days and dist < best_dist:
            best = cand
            best_dist = dist
    return best


def _extract_pythia_map(result: Any) -> tuple[dict[str, dict[date, float]], list[date]]:
    dates: list[date] = []
    for per in result.periods:
        pe = str(per.get("period_end") or "")
        if pe:
            dates.append(date.fromisoformat(pe[:10]))
    values: dict[str, dict[date, float]] = {}
    for row in result.rows:
        line = str(row.get("line") or "")
        cells = row.get("cells") or {}
        line_map: dict[date, float] = {}
        for pe_str, cell in cells.items():
            val = _to_float((cell or {}).get("value"))
            if val is not None:
                line_map[date.fromisoformat(str(pe_str)[:10])] = val
        values[line] = line_map
    return values, dates


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare pythia-xbrl statements against yfinance.")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR, help="Local SEC EDGAR cache directory")
    parser.add_argument("--live", action="store_true", help="Allow live SEC EDGAR HTTP fetches when cache misses")
    parser.add_argument("--tickers", type=str, default=",".join(DEFAULT_TICKERS), help="Comma-separated ticker symbols")
    parser.add_argument("--as-of", type=str, default="2026-12-31", help="Point-in-time filing cutoff (YYYY-MM-DD)")
    parser.add_argument("--min-year", type=int, default=2021, help="Earliest fiscal year end to compare")
    parser.add_argument("--tol", type=float, default=0.005, help="Relative tolerance (default: 0.005 = 0.5%%)")
    parser.add_argument("--strict-tol", type=float, default=0.001, help="Strict relative tolerance (default: 0.001 = 0.1%%)")
    parser.add_argument("--json-out", type=Path, default=None, help="Optional path to write machine-readable JSON summary")
    args = parser.parse_args()

    try:
        import yfinance as yf
    except ImportError as exc:
        raise SystemExit("yfinance is required for this script: pip install yfinance") from exc

    tickers = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
    as_of = date.fromisoformat(args.as_of)

    line_stats: dict[str, Counter[str]] = {line: Counter() for line in YF_LINE_MAP}
    overall = Counter()
    consistency = {"pythia_gp": Counter(), "pythia_fcf": Counter(), "yf_gp": Counter(), "yf_fcf": Counter()}
    py_depths: list[int] = []
    yf_depths: list[int] = []
    mismatches: list[dict[str, Any]] = []

    t0 = time.monotonic()
    for sym in tickers:
        tkr = Ticker(sym, cache_dir=args.cache_dir, offline=not args.live)
        py_stmts = {
            "income": _extract_pythia_map(tkr.income_statement(period="annual", limit="all", as_of=as_of)),
            "balance": _extract_pythia_map(tkr.balance_sheet(period="annual", limit="all", as_of=as_of)),
            "cashflow": _extract_pythia_map(tkr.cash_flow(period="annual", limit="all", as_of=as_of)),
        }
        py_depths.append(len(py_stmts["income"][1]))

        yf_tkr = yf.Ticker(sym)
        yf_frames = {
            "income": yf_tkr.income_stmt,
            "balance": yf_tkr.balance_sheet,
            "cashflow": yf_tkr.cashflow,
        }
        yf_inc_dates = [d for col in (yf_frames["income"].columns if yf_frames["income"] is not None else []) if (d := _column_date(col)) is not None]
        yf_depths.append(len(yf_inc_dates))

        for line, (stmt_name, yf_candidates) in YF_LINE_MAP.items():
            py_map, _ = py_stmts[stmt_name]
            py_vals = py_map.get(line, {})
            py_dates = [d for d in py_vals if d.year >= args.min_year]
            yf_series = _extract_yf_series(yf_frames[stmt_name], yf_candidates)

            for yf_date, yf_val in yf_series.items():
                if yf_date.year < args.min_year:
                    continue
                matched_py_date = _nearest_period(yf_date, py_dates)
                if matched_py_date is None:
                    continue
                py_val = py_vals[matched_py_date]
                cmp_py = abs(py_val) if line in ABS_MAGNITUDE_LINES else py_val
                cmp_yf = abs(yf_val) if line in ABS_MAGNITUDE_LINES else yf_val
                overall["total"] += 1
                line_stats[line]["total"] += 1
                if _within_tol(cmp_py, cmp_yf, rel_tol=args.tol):
                    overall["match"] += 1
                    line_stats[line]["match"] += 1
                else:
                    mismatches.append(
                        {
                            "ticker": sym,
                            "line": line,
                            "period_end": matched_py_date.isoformat(),
                            "pythia_usd_m": round(py_val / 1e6, 2),
                            "yfinance_usd_m": round(yf_val / 1e6, 2),
                        }
                    )
                if _within_tol(cmp_py, cmp_yf, rel_tol=args.strict_tol):
                    overall["strict_match"] += 1

        # Self-consistency checks (>= min_year)
        py_inc, _ = py_stmts["income"]
        py_cf, _ = py_stmts["cashflow"]
        for d in sorted(py_inc.get("revenue", {})):
            if d.year < args.min_year:
                continue
            rev = py_inc.get("revenue", {}).get(d)
            cogs = py_inc.get("cost_of_revenue", {}).get(d)
            gp = py_inc.get("gross_profit", {}).get(d)
            if rev is not None and cogs is not None and gp is not None:
                key = "pass" if _within_tol(gp, rev - abs(cogs), rel_tol=args.tol) else "fail"
                consistency["pythia_gp"][key] += 1
        for d in sorted(py_cf.get("operating_cash_flow", {})):
            if d.year < args.min_year:
                continue
            ocf = py_cf.get("operating_cash_flow", {}).get(d)
            capex = py_cf.get("capital_expenditure", {}).get(d)
            fcf = py_cf.get("free_cash_flow", {}).get(d)
            if ocf is not None and capex is not None and fcf is not None:
                key = "pass" if _within_tol(fcf, ocf - abs(capex), rel_tol=args.tol) else "fail"
                consistency["pythia_fcf"][key] += 1

        yf_rev = _extract_yf_series(yf_frames["income"], YF_LINE_MAP["revenue"][1])
        yf_cogs = _extract_yf_series(yf_frames["income"], YF_LINE_MAP["cost_of_revenue"][1])
        yf_gp = _extract_yf_series(yf_frames["income"], YF_LINE_MAP["gross_profit"][1])
        for d in yf_rev:
            if d.year >= args.min_year and d in yf_cogs and d in yf_gp:
                key = "pass" if _within_tol(yf_gp[d], yf_rev[d] - abs(yf_cogs[d]), rel_tol=args.tol) else "fail"
                consistency["yf_gp"][key] += 1

        yf_ocf = _extract_yf_series(yf_frames["cashflow"], YF_LINE_MAP["operating_cash_flow"][1])
        yf_capex = _extract_yf_series(yf_frames["cashflow"], YF_LINE_MAP["capital_expenditure"][1])
        yf_fcf = _extract_yf_series(yf_frames["cashflow"], YF_LINE_MAP["free_cash_flow"][1])
        for d in yf_ocf:
            if d.year >= args.min_year and d in yf_capex and d in yf_fcf:
                key = "pass" if _within_tol(yf_fcf[d], yf_ocf[d] - abs(yf_capex[d]), rel_tol=args.tol) else "fail"
                consistency["yf_fcf"][key] += 1

    elapsed = time.monotonic() - t0
    tot = max(1, overall["total"])
    avg_py = sum(py_depths) / max(1, len(py_depths))
    avg_yf = sum(yf_depths) / max(1, len(yf_depths))
    print(f"Elapsed: {elapsed:.1f}s across {len(tickers)} tickers")
    print(f"AVG ANNUAL DEPTH: pythia-xbrl={avg_py:.1f}y, yfinance={avg_yf:.1f}y")
    print(
        f"PAIRWISE pythia-xbrl vs yfinance ({args.tol * 100:.1f}%): "
        f"{overall['match']}/{overall['total']} ({100 * overall['match'] / tot:.2f}%) | "
        f"strict ({args.strict_tol * 100:.1f}%): {overall['strict_match']}/{overall['total']} "
        f"({100 * overall['strict_match'] / tot:.2f}%)"
    )
    print("\n=== PER-LINE MATCH RATES ===")
    for line in YF_LINE_MAP:
        cnt = line_stats[line]
        n = cnt["total"]
        m = cnt["match"]
        pct = f"{100 * m / n:.1f}%" if n else "N/A"
        print(f"  {line:22s}: {pct:>6s} ({m}/{n})")

    print("\n=== ACCOUNTING SELF-CONSISTENCY ===")
    for label, key in (("pythia-xbrl GP", "pythia_gp"), ("pythia-xbrl FCF", "pythia_fcf"), ("yfinance GP", "yf_gp"), ("yfinance FCF", "yf_fcf")):
        c = consistency[key]
        d_tot = c["pass"] + c["fail"]
        pct = f"{100 * c['pass'] / d_tot:.1f}%" if d_tot else "N/A"
        print(f"  {label:16s}: {c['pass']}/{d_tot} ({pct})")

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(
                {
                    "tickers": tickers,
                    "overall": dict(overall),
                    "per_line": {k: dict(v) for k, v in line_stats.items()},
                    "consistency": {k: dict(v) for k, v in consistency.items()},
                    "avg_annual_depth": {"pythia_xbrl": avg_py, "yfinance": avg_yf},
                    "mismatches": mismatches,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
