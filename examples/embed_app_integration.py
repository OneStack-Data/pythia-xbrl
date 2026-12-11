"""Integration patterns for embedding pythia-xbrl into apps, dashboards, and AI agents."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from pythia_xbrl import StatementService, Ticker


def main() -> None:
    parser = argparse.ArgumentParser(description="Export API JSON, Markdown, and embeddable HTML widget.")
    parser.add_argument("ticker", nargs="?", default="BAC", help="Ticker symbol (default: BAC).")
    parser.add_argument("--offline", action="store_true", help="Use local --cache-dir without HTTP.")
    parser.add_argument("--cache-dir", type=Path, default=None, help="SEC EDGAR disk cache directory.")
    parser.add_argument("--out-html", type=Path, default=None, help="Optional path to write HTML widget.")
    args = parser.parse_args()

    svc = StatementService(cache_dir=args.cache_dir, allow_network=not args.offline)
    ticker = Ticker(args.ticker, service=svc)
    stmt = ticker.income_statement(period="annual")

    # 1. Structured JSON payload for FastAPI / Flask backend routes
    api_payload = {
        "symbol": stmt.symbol,
        "template": stmt.statement_template,
        "tie_outs_passed": stmt.tie_outs_passed,
        "latest_revenue": stmt.value("revenue"),
        "latest_provenance": stmt.provenance("revenue"),
        "record_count": len(stmt.to_records()),
    }
    print("=== BACKEND JSON SUMMARY ===")
    print(json.dumps(api_payload, indent=2))

    # 2. Markdown summary + SEC accession footer for LLM / AI agent tools
    print("\n=== AGENT MARKDOWN PREVIEW (first 12 lines) ===")
    md = stmt.to_markdown()
    print("\n".join(md.splitlines()[:12]))

    # 3. Standalone Pythia-themed interactive HTML widget for iframes / Streamlit / Dash
    html = stmt.to_html(standalone=True, show_branding=True)
    if args.out_html is not None:
        args.out_html.write_text(html, encoding="utf-8")
        print(f"\nWrote embeddable HTML widget ({len(html)} bytes) -> {args.out_html}")
    else:
        print(f"\nGenerated embeddable HTML widget ({len(html)} bytes).")


if __name__ == "__main__":
    main()
