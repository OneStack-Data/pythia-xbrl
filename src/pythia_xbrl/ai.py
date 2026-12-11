"""AI Agent Toolkit and native stdio MCP server for ``pythia-xbrl``.

Provides a zero-dependency tool execution layer (``PythiaToolkit``), strict
JSON Schema definitions for MCP, OpenAI, and Anthropic function calling, and
a spec-compliant stdio JSON-RPC 2.0 Model Context Protocol (MCP) server
(``pythia-xbrl mcp``).
"""

from __future__ import annotations

import importlib.metadata
import json
import sys
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import IO, Any

from pythia_xbrl.as_filed import find_cached_filing_dir
from pythia_xbrl.client import SecEdgarError
from pythia_xbrl.export import _iter_export_records, export_statement_markdown
from pythia_xbrl.standardized import STATEMENT_LAYOUTS, build_standardized_view
from pythia_xbrl.viewer import (
    StatementService,
    _normalize_as_of,
    _normalize_basis,
    _normalize_limit,
    _normalize_period,
    _normalize_statement,
    _normalize_ticker,
)

_FALLBACK_VERSION = "0.1.0"


def _package_version() -> str:
    try:
        return importlib.metadata.version("pythia-xbrl")
    except importlib.metadata.PackageNotFoundError:
        return _FALLBACK_VERSION


def _infer_statement_candidates(metric: str, explicit_statement: str | None) -> list[str]:
    if explicit_statement is not None and str(explicit_statement).strip():
        return [_normalize_statement(explicit_statement)]

    target = str(metric or "").strip().lower()
    layout_groups: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("income", ("income", "bank_income", "insurance_income", "single_step_income")),
        ("balance", ("balance", "unclassified_balance")),
        ("cashflow", ("cashflow",)),
    )
    matched: list[str] = []
    for stmt_key, layout_names in layout_groups:
        for lname in layout_names:
            specs = STATEMENT_LAYOUTS.get(lname, ())
            if any(spec.line.lower() == target or spec.label.lower() == target for spec in specs):
                matched.append(stmt_key)
                break
    for fallback_stmt in ("income", "balance", "cashflow"):
        if fallback_stmt not in matched:
            matched.append(fallback_stmt)
    return matched


def _find_matching_row(rows: Sequence[Mapping[str, Any]], metric: str) -> Mapping[str, Any] | None:
    raw = str(metric or "").strip()
    if not raw:
        return None
    low = raw.lower()
    for row in rows:
        if str(row.get("line") or "") == raw:
            return row
    for row in rows:
        line = str(row.get("line") or "").lower()
        label = str(row.get("label") or "").lower()
        if line == low or label == low:
            return row
    for row in rows:
        line = str(row.get("line") or "")
        if ":" in line and line.split(":", 1)[1].lower() == low:
            return row
    return None


def _summarize_periods(periods: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    if not periods:
        return {"count": 0, "earliest": None, "latest": None}
    dates = [str(p.get("period_end") or "") for p in periods if p.get("period_end")]
    return {
        "count": len(dates),
        "earliest": min(dates) if dates else None,
        "latest": max(dates) if dates else None,
    }


def _extract_metric_series(view: Mapping[str, Any], row: Mapping[str, Any]) -> list[dict[str, Any]]:
    series: list[dict[str, Any]] = []
    cells = row.get("cells") or {}
    for per in view.get("periods") or []:
        pe = str(per.get("period_end") or "")
        if not pe:
            continue
        cell = cells.get(pe) or {}
        prov = cell.get("provenance") or {}
        series.append(
            {
                "period_end": pe,
                "period_label": per.get("label") or pe,
                "value": cell.get("value"),
                "unit": cell.get("unit") or row.get("unit") or "USD",
                "source": cell.get("source"),
                "restated": bool(cell.get("restated")),
                "concept": prov.get("concept"),
                "accession": prov.get("accession"),
                "filed": prov.get("filed"),
                "derivation": prov.get("derivation"),
                "sec_filing_url": prov.get("sec_filing_url"),
            }
        )
    return series


class PythiaToolkit:
    """High-level deterministic SEC EDGAR toolkit for LLM agents and apps."""

    def __init__(
        self,
        *,
        cache_dir: Path | str | None = None,
        offline: bool = False,
        default_as_of: date | str | None = None,
        user_agent: str | None = None,
        service: StatementService | None = None,
    ) -> None:
        if service is not None:
            self.service = service
        else:
            resolved_cache = Path(cache_dir) if cache_dir is not None else None
            self.service = StatementService(
                cache_dir=resolved_cache,
                allow_network=not offline,
                user_agent=user_agent,
            )
        self.default_as_of = (
            default_as_of if isinstance(default_as_of, date) else _normalize_as_of(default_as_of)
        )

    def _resolve_as_of(self, as_of: date | str | None) -> date | None:
        if as_of is None:
            return self.default_as_of
        if isinstance(as_of, date):
            return as_of
        return _normalize_as_of(as_of)

    def get_company_profile(
        self,
        ticker: str,
        *,
        as_of: date | str | None = None,
    ) -> dict[str, Any]:
        """Return SEC entity metadata, SIC classification, template, and filing coverage."""

        sym = _normalize_ticker(ticker)
        as_of_date = self._resolve_as_of(as_of)
        cik = self.service.resolve_cik(sym)
        submissions = self.service.get_submissions(cik)
        facts = self.service.get_company_facts(cik)
        sic = submissions.get("sic")

        annual_view = build_standardized_view(
            facts,
            "income",
            symbol=sym,
            sic=sic,
            period_type="annual",
            limit=100,
            as_of=as_of_date,
        )
        quarter_view = build_standardized_view(
            facts,
            "income",
            symbol=sym,
            sic=sic,
            period_type="quarter",
            limit=100,
            as_of=as_of_date,
        )
        filing_dir, latest_accn = find_cached_filing_dir(cik, cache_dir=self.service.cache_dir)

        return {
            "symbol": sym,
            "cik": int(cik),
            "entity_name": submissions.get("name") or getattr(facts, "entity_name", None) or sym,
            "sic": str(sic).strip() if sic is not None and str(sic).strip() else None,
            "sic_description": submissions.get("sicDescription"),
            "currency": annual_view.get("currency") or "USD",
            "statement_template": annual_view.get("statement_template") or "standard",
            "annual_periods": _summarize_periods(annual_view.get("periods") or []),
            "quarterly_periods": _summarize_periods(quarter_view.get("periods") or []),
            "as_filed_available": filing_dir is not None,
            "as_filed_accession": latest_accn,
            "as_of": as_of_date.isoformat() if as_of_date is not None else None,
        }

    def get_financial_statement(
        self,
        ticker: str,
        *,
        statement: str = "income",
        period: str = "annual",
        basis: str = "latest",
        view: str = "standardized",
        limit: int | str = 8,
        as_of: date | str | None = None,
        format: str = "markdown",
    ) -> dict[str, Any]:
        """Retrieve a full Income Statement, Balance Sheet, or Cash Flow statement."""

        as_of_date = self._resolve_as_of(as_of)
        fmt = str(format or "markdown").strip().lower()
        if fmt not in {"markdown", "md", "json", "records"}:
            raise ValueError(f"Unsupported format {format!r}; expected 'markdown', 'json', or 'records'")

        payload = self.service.load_view(
            ticker,
            statement=statement,
            period=period,
            basis=basis,
            view=view,
            limit=limit,
            as_of=as_of_date,
        )
        ts = payload.get("tie_out_summary") or {}
        tie_outs_passed = int(ts.get("variance") or 0) == 0 and int(ts.get("passed") or 0) > 0

        if fmt == "json":
            return {**payload, "tie_outs_passed": tie_outs_passed}
        if fmt == "records":
            return {
                "symbol": payload.get("symbol"),
                "cik": payload.get("cik"),
                "statement": payload.get("statement"),
                "period_type": payload.get("period_type"),
                "basis": payload.get("basis"),
                "view_mode": payload.get("view_mode"),
                "currency": payload.get("currency"),
                "tie_out_summary": ts,
                "tie_outs_passed": tie_outs_passed,
                "records": list(_iter_export_records(payload)),
            }

        return {
            "symbol": payload.get("symbol"),
            "cik": payload.get("cik"),
            "statement": payload.get("statement"),
            "statement_template": payload.get("statement_template"),
            "period_type": payload.get("period_type"),
            "basis": payload.get("basis"),
            "view_mode": payload.get("view_mode"),
            "currency": payload.get("currency"),
            "periods": payload.get("periods") or [],
            "source_summary": payload.get("source_summary") or {},
            "tie_out_summary": ts,
            "tie_outs_passed": tie_outs_passed,
            "markdown": export_statement_markdown(payload),
        }

    def get_metric_history(
        self,
        ticker: str,
        metric: str,
        *,
        statement: str | None = None,
        period: str = "annual",
        basis: str = "latest",
        limit: int | str = 8,
        as_of: date | str | None = None,
    ) -> dict[str, Any]:
        """Return a metric time series with per-period SEC XBRL tag and filing URL."""

        clean_metric = str(metric or "").strip()
        if not clean_metric:
            raise ValueError("metric must be a non-empty canonical line key or label")

        as_of_date = self._resolve_as_of(as_of)
        candidates = _infer_statement_candidates(clean_metric, statement)
        for stmt_name in candidates:
            payload = self.service.load_view(
                ticker,
                statement=stmt_name,
                period=period,
                basis=basis,
                view="standardized",
                limit=limit,
                as_of=as_of_date,
            )
            row = _find_matching_row(payload.get("rows") or [], clean_metric)
            if row is not None:
                return {
                    "symbol": payload.get("symbol"),
                    "cik": payload.get("cik"),
                    "metric": row.get("line"),
                    "label": row.get("label"),
                    "statement": payload.get("statement"),
                    "statement_template": payload.get("statement_template"),
                    "period_type": payload.get("period_type"),
                    "basis": payload.get("basis"),
                    "currency": payload.get("currency") or "USD",
                    "unit": row.get("unit") or payload.get("currency") or "USD",
                    "series": _extract_metric_series(payload, row),
                }

        raise ValueError(f"Metric {metric!r} was not found on ticker {ticker!r}")

    def verify_accounting_tie_outs(
        self,
        ticker: str,
        *,
        period: str = "annual",
        basis: str = "latest",
        limit: int | str = 8,
        as_of: date | str | None = None,
    ) -> dict[str, Any]:
        """Run deterministic accounting tie-outs across Income, Balance Sheet, and Cash Flow."""

        as_of_date = self._resolve_as_of(as_of)
        by_statement: dict[str, dict[str, Any]] = {}
        variances: list[dict[str, Any]] = []
        total_passed = 0
        total_variance = 0
        resolved_symbol = _normalize_ticker(ticker)
        resolved_cik: int | None = None
        resolved_period = _normalize_period(period)
        resolved_basis = _normalize_basis(basis)

        for stmt_name in ("income", "balance", "cashflow"):
            payload = self.service.load_view(
                resolved_symbol,
                statement=stmt_name,
                period=resolved_period,
                basis=resolved_basis,
                view="standardized",
                limit=limit,
                as_of=as_of_date,
            )
            if resolved_cik is None and payload.get("cik") is not None:
                resolved_cik = int(payload["cik"])
            ts = dict(payload.get("tie_out_summary") or {})
            total_passed += int(ts.get("passed") or 0)
            total_variance += int(ts.get("variance") or 0)
            by_statement[stmt_name] = {
                "template": payload.get("statement_template"),
                "tie_out_summary": ts,
            }
            for item in payload.get("tie_outs") or []:
                if str(item.get("status") or "").lower() == "variance":
                    variances.append({"statement": stmt_name, **item})

        return {
            "symbol": resolved_symbol,
            "cik": resolved_cik,
            "period_type": resolved_period,
            "basis": resolved_basis,
            "as_of": as_of_date.isoformat() if as_of_date is not None else None,
            "all_passed": total_variance == 0 and total_passed > 0,
            "total_passed": total_passed,
            "total_variance": total_variance,
            "by_statement": by_statement,
            "variances": variances,
        }

    def compare_companies(
        self,
        tickers: Sequence[str],
        metrics: Sequence[str],
        *,
        period: str = "annual",
        basis: str = "latest",
        limit: int | str = 5,
        as_of: date | str | None = None,
    ) -> dict[str, Any]:
        """Compare 1-20 companies across 1-20 canonical metrics with SEC provenance."""

        clean_tickers = [_normalize_ticker(t) for t in tickers if str(t).strip()]
        clean_metrics = [str(m).strip() for m in metrics if str(m).strip()]
        if not clean_tickers or len(clean_tickers) > 20:
            raise ValueError("tickers must contain between 1 and 20 symbols")
        if not clean_metrics or len(clean_metrics) > 20:
            raise ValueError("metrics must contain between 1 and 20 line names")

        as_of_date = self._resolve_as_of(as_of)
        resolved_period = _normalize_period(period)
        resolved_basis = _normalize_basis(basis)
        clamped_limit = _normalize_limit(limit, default=5)

        companies: dict[str, dict[str, Any]] = {}
        latest_snapshot: dict[str, dict[str, Any]] = {}
        errors: dict[str, str] = {}

        for sym in clean_tickers:
            companies[sym] = {}
            latest_snapshot[sym] = {}
            for metric in clean_metrics:
                try:
                    hist = self.get_metric_history(
                        sym,
                        metric,
                        period=resolved_period,
                        basis=resolved_basis,
                        limit=clamped_limit,
                        as_of=as_of_date,
                    )
                    series = hist["series"]
                    companies[sym][metric] = {
                        "label": hist["label"],
                        "statement": hist["statement"],
                        "currency": hist["currency"],
                        "unit": hist["unit"],
                        "series": series,
                    }
                    latest = series[0] if series else {}
                    latest_snapshot[sym][metric] = {
                        "period_end": latest.get("period_end"),
                        "value": latest.get("value"),
                        "unit": latest.get("unit") or hist["unit"],
                        "concept": latest.get("concept"),
                        "sec_filing_url": latest.get("sec_filing_url"),
                    }
                except (ValueError, SecEdgarError) as exc:
                    errors[f"{sym}:{metric}"] = str(exc)

        md_headers = ["Ticker", *clean_metrics]
        md_lines = [
            "| " + " | ".join(md_headers) + " |",
            "| " + " | ".join(["---"] * len(md_headers)) + " |",
        ]
        for sym in clean_tickers:
            cells = [sym]
            for metric in clean_metrics:
                snap = latest_snapshot.get(sym, {}).get(metric) or {}
                val = snap.get("value")
                unit = str(snap.get("unit") or "")
                if val is None:
                    cells.append("—")
                elif "shares" in unit.lower() and "/" not in unit.lower():
                    cells.append(f"{float(val) / 1e6:,.1f}M sh")
                elif "/" in unit.lower():
                    cells.append(f"{float(val):.2f}")
                else:
                    cells.append(f"{float(val) / 1e6:,.1f}M ({snap.get('period_end')})")
            md_lines.append("| " + " | ".join(cells) + " |")

        return {
            "period_type": resolved_period,
            "basis": resolved_basis,
            "as_of": as_of_date.isoformat() if as_of_date is not None else None,
            "metrics": clean_metrics,
            "companies": companies,
            "latest_snapshot": latest_snapshot,
            "markdown": "\n".join(md_lines),
            "errors": errors,
        }

    def execute(self, tool_name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Dispatch a tool call by name with JSON-serializable dict arguments."""

        args = dict(arguments or {})
        if tool_name == "get_company_profile":
            return self.get_company_profile(
                args["ticker"],
                as_of=args.get("as_of"),
            )
        if tool_name == "get_financial_statement":
            return self.get_financial_statement(
                args["ticker"],
                statement=args.get("statement", "income"),
                period=args.get("period", "annual"),
                basis=args.get("basis", "latest"),
                view=args.get("view", "standardized"),
                limit=args.get("limit", 8),
                as_of=args.get("as_of"),
                format=args.get("format", "markdown"),
            )
        if tool_name == "get_metric_history":
            return self.get_metric_history(
                args["ticker"],
                args["metric"],
                statement=args.get("statement"),
                period=args.get("period", "annual"),
                basis=args.get("basis", "latest"),
                limit=args.get("limit", 8),
                as_of=args.get("as_of"),
            )
        if tool_name == "verify_accounting_tie_outs":
            return self.verify_accounting_tie_outs(
                args["ticker"],
                period=args.get("period", "annual"),
                basis=args.get("basis", "latest"),
                limit=args.get("limit", 8),
                as_of=args.get("as_of"),
            )
        if tool_name == "compare_companies":
            return self.compare_companies(
                args["tickers"],
                args["metrics"],
                period=args.get("period", "annual"),
                basis=args.get("basis", "latest"),
                limit=args.get("limit", 5),
                as_of=args.get("as_of"),
            )
        raise ValueError(f"Unknown pythia-xbrl tool {tool_name!r}")


_TOOL_SPECS: tuple[dict[str, Any], ...] = (
    {
        "name": "get_company_profile",
        "description": (
            "Get SEC EDGAR company metadata (CIK, entity name, SIC code, currency, "
            "statement template, available annual/quarterly periods, and As-Filed availability)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string", "description": "Stock ticker symbol (e.g. AAPL, BAC, BRK-B)."},
                "as_of": {"type": "string", "description": "Optional ISO YYYY-MM-DD point-in-time filing cutoff."},
            },
            "required": ["ticker"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_financial_statement",
        "description": (
            "Retrieve a full SEC EDGAR Income Statement, Balance Sheet, or Cash Flow statement "
            "with accounting tie-out status and cell-level XBRL provenance. Supports up to ~20 years via limit='all'."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string", "description": "Stock ticker symbol (e.g. AAPL, BAC)."},
                "statement": {
                    "type": "string",
                    "enum": ["income", "balance", "cashflow"],
                    "description": "Financial statement to retrieve.",
                    "default": "income",
                },
                "period": {
                    "type": "string",
                    "enum": ["annual", "quarter"],
                    "description": "Reporting frequency.",
                    "default": "annual",
                },
                "basis": {
                    "type": "string",
                    "enum": ["latest", "as_reported"],
                    "description": "Latest restated numbers or originally filed figures.",
                    "default": "latest",
                },
                "view": {
                    "type": "string",
                    "enum": ["standardized", "as_filed"],
                    "description": "Canonical normalized layout or literal SEC 10-K/10-Q presentation.",
                    "default": "standardized",
                },
                "limit": {
                    "type": ["integer", "string"],
                    "description": "Number of periods (1-100) or 'all' for full SEC history.",
                    "default": 8,
                },
                "as_of": {"type": "string", "description": "Optional ISO YYYY-MM-DD point-in-time cutoff."},
                "format": {
                    "type": "string",
                    "enum": ["markdown", "json", "records"],
                    "description": "Compact Markdown table, full JSON view, or flat provenance records.",
                    "default": "markdown",
                },
            },
            "required": ["ticker"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_metric_history",
        "description": (
            "Fetch the historical series for one financial line item (e.g. revenue, net_income, "
            "cash_and_equivalents, free_cash_flow, shares_outstanding) with SEC XBRL tag and filing URL per period."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string", "description": "Stock ticker symbol."},
                "metric": {
                    "type": "string",
                    "description": "Canonical line name (e.g. revenue, free_cash_flow, long_term_debt) or label.",
                },
                "statement": {
                    "type": "string",
                    "enum": ["income", "balance", "cashflow"],
                    "description": "Optional statement override; inferred automatically when omitted.",
                },
                "period": {"type": "string", "enum": ["annual", "quarter"], "default": "annual"},
                "basis": {"type": "string", "enum": ["latest", "as_reported"], "default": "latest"},
                "limit": {"type": ["integer", "string"], "default": 8},
                "as_of": {"type": "string", "description": "Optional ISO YYYY-MM-DD point-in-time cutoff."},
            },
            "required": ["ticker", "metric"],
            "additionalProperties": False,
        },
    },
    {
        "name": "verify_accounting_tie_outs",
        "description": (
            "Audit a company across Income, Balance Sheet, and Cash Flow for deterministic GAAP "
            "accounting identity tie-outs (Assets=L+E, GP=Rev-COGS, NetIncome=Pretax-Tax, FCF=OCF-CapEx)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string", "description": "Stock ticker symbol."},
                "period": {"type": "string", "enum": ["annual", "quarter"], "default": "annual"},
                "basis": {"type": "string", "enum": ["latest", "as_reported"], "default": "latest"},
                "limit": {"type": ["integer", "string"], "default": 8},
                "as_of": {"type": "string", "description": "Optional ISO YYYY-MM-DD point-in-time cutoff."},
            },
            "required": ["ticker"],
            "additionalProperties": False,
        },
    },
    {
        "name": "compare_companies",
        "description": (
            "Compare multiple public companies side-by-side on specified canonical financial metrics "
            "with SEC EDGAR provenance and a peer summary table."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "tickers": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "1 to 20 ticker symbols (e.g. ['AAPL', 'MSFT', 'GOOGL']).",
                },
                "metrics": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "1 to 20 metric names (e.g. ['revenue', 'net_income', 'free_cash_flow']).",
                },
                "period": {"type": "string", "enum": ["annual", "quarter"], "default": "annual"},
                "basis": {"type": "string", "enum": ["latest", "as_reported"], "default": "latest"},
                "limit": {"type": ["integer", "string"], "default": 5},
                "as_of": {"type": "string", "description": "Optional ISO YYYY-MM-DD point-in-time cutoff."},
            },
            "required": ["tickers", "metrics"],
            "additionalProperties": False,
        },
    },
)


def get_tool_definitions() -> list[dict[str, Any]]:
    """Return MCP-compatible tool definitions (`name`, `description`, `inputSchema`)."""

    return [dict(spec) for spec in _TOOL_SPECS]


def get_openai_tools() -> list[dict[str, Any]]:
    """Return tool schemas formatted for OpenAI Chat Completions / Responses APIs."""

    return [
        {
            "type": "function",
            "function": {
                "name": spec["name"],
                "description": spec["description"],
                "parameters": spec["inputSchema"],
            },
        }
        for spec in _TOOL_SPECS
    ]


def get_anthropic_tools() -> list[dict[str, Any]]:
    """Return tool schemas formatted for Anthropic Messages API (`tools` parameter)."""

    return [
        {
            "name": spec["name"],
            "description": spec["description"],
            "input_schema": spec["inputSchema"],
        }
        for spec in _TOOL_SPECS
    ]


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle_mcp_message(
    message: Mapping[str, Any],
    toolkit: PythiaToolkit,
) -> dict[str, Any] | None:
    """Process a single MCP JSON-RPC 2.0 request and return the response frame (or ``None`` for notifications)."""

    if not isinstance(message, Mapping) or message.get("jsonrpc") != "2.0":
        return _jsonrpc_error(
            message.get("id") if isinstance(message, Mapping) else None,
            -32600,
            "Invalid JSON-RPC 2.0 request",
        )

    method = message.get("method")
    if not isinstance(method, str) or not method:
        return _jsonrpc_error(message.get("id"), -32600, "Missing JSON-RPC method")

    has_id = "id" in message
    req_id = message.get("id")
    params = message.get("params") if isinstance(message.get("params"), Mapping) else {}

    if not has_id or method.startswith("notifications/"):
        return None

    if method == "initialize":
        client_proto = str(params.get("protocolVersion") or "").strip()
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": client_proto or "2024-11-05",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "pythia-xbrl", "version": _package_version()},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": get_tool_definitions()}}

    if method == "tools/call":
        tool_name = params.get("name")
        if not isinstance(tool_name, str) or not tool_name:
            return _jsonrpc_error(req_id, -32602, "Missing tool name in tools/call params")
        arguments = params.get("arguments")
        if arguments is not None and not isinstance(arguments, Mapping):
            return _jsonrpc_error(req_id, -32602, "Tool arguments must be a JSON object")
        try:
            result = toolkit.execute(tool_name, arguments)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(result, allow_nan=False)}],
                    "isError": False,
                },
            }
        except (ValueError, KeyError, TypeError, SecEdgarError) as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                },
            }

    return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")


def run_mcp_server(
    *,
    cache_dir: Path | str | None = None,
    offline: bool = False,
    default_as_of: date | str | None = None,
    user_agent: str | None = None,
    toolkit: PythiaToolkit | None = None,
    stdin: IO[str] | None = None,
    stdout: IO[str] | None = None,
) -> int:
    """Run a stdio JSON-RPC 2.0 MCP server reading newline-delimited frames."""

    kit = toolkit or PythiaToolkit(
        cache_dir=cache_dir,
        offline=offline,
        default_as_of=default_as_of,
        user_agent=user_agent,
    )
    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout

    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            frame = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = _jsonrpc_error(None, -32700, f"Parse error: {exc.msg}")
            out_stream.write(json.dumps(resp, allow_nan=False) + "\n")
            out_stream.flush()
            continue

        resp = handle_mcp_message(frame, kit)
        if resp is not None:
            out_stream.write(json.dumps(resp, allow_nan=False) + "\n")
            out_stream.flush()

    return 0
