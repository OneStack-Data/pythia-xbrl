"""Quickstart example for pythia-xbrl developer SDK.

Run against live SEC EDGAR (requires SEC_USER_AGENT) or against a local disk cache:
    python examples/quickstart.py --offline --cache-dir ~/.cache/pythia_xbrl/sec_edgar
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from pythia_xbrl import StatementService, Ticker


def main() -> None:
    parser = argparse.ArgumentParser(description="pythia-xbrl quickstart walkthrough")
    parser.add_argument("--offline", action="store_true", help="Read only from --cache-dir.")
    parser.add_argument("--cache-dir", type=Path, default=None, help="SEC EDGAR cache directory.")
    args = parser.parse_args()

    if not args.offline and not (os.getenv("SEC_USER_AGENT") or os.getenv("PYTHIA_SEC_USER_AGENT")):
        raise SystemExit(
            "Set SEC_USER_AGENT (e.g. 'MyResearchApp research@example.com') or pass --offline --cache-dir."
        )

    service = StatementService(cache_dir=args.cache_dir, allow_network=not args.offline)
    for symbol in ("AAPL", "BAC", "MSFT", "BRK-B"):
        t = Ticker(symbol, service=service)
        inc = t.income_statement(period="annual")
        rev = inc.value("revenue")
        prov = inc.provenance("revenue") or {}
        print(
            f"[{symbol}] Standardized Income ({inc.statement_template}): "
            f"rev={rev:,.0f} {inc.currency} | tag={prov.get('concept')} | "
            f"tie_outs={inc.tie_out_summary}"
        )

        as_filed = t.balance_sheet(view="as_filed", period="annual")
        print(
            f"[{symbol}] As-Filed Balance: rows={len(as_filed.rows)} | "
            f"cal_tie_outs={as_filed.tie_out_summary}"
        )


if __name__ == "__main__":
    main()
