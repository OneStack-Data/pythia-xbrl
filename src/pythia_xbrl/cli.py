"""Command-line entrypoint for pythia-xbrl (`pythia-xbrl view`, `pythia-xbrl export`)."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from pythia_xbrl.ai import run_mcp_server
from pythia_xbrl.api import serve_api
from pythia_xbrl.client import SecEdgarError
from pythia_xbrl.export import (
    export_statement_csv,
    export_statement_html,
    export_statement_markdown,
    export_statement_xlsx,
)
from pythia_xbrl.viewer import StatementService, _normalize_as_of, serve_viewer


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pythia-xbrl",
        description="Point-in-time SEC EDGAR XBRL statement engine & interactive local viewer.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    view_p = sub.add_parser("view", help="Launch the interactive local XBRL statement viewer.")
    view_p.add_argument("ticker", nargs="?", default="AAPL", help="Initial ticker symbol (default: AAPL).")
    view_p.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    view_p.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765).")
    view_p.add_argument("--cache-dir", type=Path, default=None, help="SEC EDGAR disk cache directory.")
    view_p.add_argument("--as-of", default=None, help="Point-in-time cutoff date (YYYY-MM-DD).")
    view_p.add_argument(
        "--theme",
        default="terminal",
        choices=("terminal", "slate", "broadsheet"),
        help="Initial Pythia UI colorway (default: terminal).",
    )
    view_p.add_argument("--no-browser", action="store_true", help="Do not automatically open the browser.")
    view_p.add_argument("--offline", action="store_true", help="Read only from --cache-dir with zero network calls.")

    exp_p = sub.add_parser("export", help="Export a financial statement with provenance (CSV, XLSX, HTML, Markdown).")
    exp_p.add_argument("ticker", help="Ticker symbol (e.g. AAPL, BAC, BRK-B).")
    exp_p.add_argument("--statement", default="income", choices=("income", "balance", "cashflow"))
    exp_p.add_argument("--period", default="annual", choices=("annual", "quarter"))
    exp_p.add_argument("--basis", default="latest", choices=("latest", "as_reported"))
    exp_p.add_argument("--view", default="standardized", choices=("standardized", "as_filed"))
    exp_p.add_argument("--limit", default="8", help="Number of periods or 'all' (default: 8).")
    exp_p.add_argument("--format", dest="fmt", default="csv", choices=("csv", "xlsx", "html", "md"))
    exp_p.add_argument(
        "--theme",
        default="terminal",
        choices=("terminal", "slate", "broadsheet"),
        help="Pythia colorway for --format html (default: terminal).",
    )
    exp_p.add_argument("--output", "-o", type=Path, default=None, help="Output file path (default: auto filename).")
    exp_p.add_argument("--as-of", default=None, help="Point-in-time cutoff date (YYYY-MM-DD).")
    exp_p.add_argument("--cache-dir", type=Path, default=None, help="SEC EDGAR disk cache directory.")
    exp_p.add_argument("--offline", action="store_true", help="Read only from --cache-dir with zero network calls.")

    serve_p = sub.add_parser("serve", help="Run the native versioned REST + OpenAPI 3.1 server (/v1/*).")
    serve_p.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    serve_p.add_argument("--port", type=int, default=8766, help="Bind port (default: 8766).")
    serve_p.add_argument("--cache-dir", type=Path, default=None, help="SEC EDGAR disk cache directory.")
    serve_p.add_argument("--as-of", default=None, help="Default point-in-time cutoff date (YYYY-MM-DD).")
    serve_p.add_argument("--cors-origin", default=None, help="Optional Access-Control-Allow-Origin header (e.g. '*').")
    serve_p.add_argument("--api-key", default=None, help="Optional Bearer / X-API-Key token protecting data endpoints.")
    serve_p.add_argument("--offline", action="store_true", help="Read only from --cache-dir with zero network calls.")

    mcp_p = sub.add_parser("mcp", help="Run the native stdio JSON-RPC 2.0 MCP server for AI agents.")
    mcp_p.add_argument("--cache-dir", type=Path, default=None, help="SEC EDGAR disk cache directory.")
    mcp_p.add_argument("--as-of", default=None, help="Default point-in-time cutoff date (YYYY-MM-DD).")
    mcp_p.add_argument("--offline", action="store_true", help="Read only from --cache-dir with zero network calls.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        as_of_date = _normalize_as_of(getattr(args, "as_of", None))

        if args.command == "view":
            serve_viewer(
                args.ticker,
                host=args.host,
                port=args.port,
                cache_dir=args.cache_dir,
                default_as_of=as_of_date,
                default_theme=args.theme,
                open_browser=not args.no_browser,
                allow_network=not args.offline,
            )
            return 0

        if args.command == "export":
            service = StatementService(cache_dir=args.cache_dir, allow_network=not args.offline)
            payload = service.load_view(
                args.ticker,
                statement=args.statement,
                period=args.period,
                basis=args.basis,
                view=args.view,
                limit=args.limit,
                as_of=as_of_date,
            )
            out_path = args.output or Path(
                f"{payload['symbol']}_{payload['statement']}_{payload['view_mode']}_{payload['period_type']}.{args.fmt}"
            )
            if args.fmt == "html":
                out_path.write_text(
                    export_statement_html(payload, theme=args.theme),
                    encoding="utf-8",
                )
            elif args.fmt in {"csv", "md"}:
                fn = export_statement_csv if args.fmt == "csv" else export_statement_markdown
                out_path.write_text(fn(payload), encoding="utf-8")
            else:
                out_path.write_bytes(export_statement_xlsx(payload))
            print(f"Wrote {out_path}")
            return 0

        if args.command == "serve":
            serve_api(
                host=args.host,
                port=args.port,
                cache_dir=args.cache_dir,
                default_as_of=as_of_date,
                cors_origin=args.cors_origin,
                api_key=args.api_key,
                allow_network=not args.offline,
            )
            return 0

        if args.command == "mcp":
            return run_mcp_server(
                cache_dir=args.cache_dir,
                offline=args.offline,
                default_as_of=as_of_date,
            )
    except (ValueError, SecEdgarError, ImportError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
