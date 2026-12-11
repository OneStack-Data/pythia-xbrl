"""Native HTTP REST + OpenAPI 3.1 API server for ``pythia-xbrl``.

Zero external web-framework dependencies: exposes versioned ``/v1/*`` JSON,
Markdown, CSV, HTML widget, and XLSX financial statement endpoints alongside
machine-readable OpenAPI 3.1 schemas and an interactive API reference page.
"""

from __future__ import annotations

import hmac
import importlib.metadata
import json
import logging
from collections.abc import Mapping
from datetime import date
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from pythia_xbrl.ai import PythiaToolkit
from pythia_xbrl.client import SecEdgarConfigError, SecEdgarError, SecEdgarNotFoundError
from pythia_xbrl.export import (
    _iter_export_records,
    export_statement_csv,
    export_statement_html,
    export_statement_markdown,
    export_statement_xlsx,
)
from pythia_xbrl.viewer import (
    StatementService,
    _normalize_as_of,
    _normalize_limit,
    _normalize_theme,
    _normalize_ticker,
    xlsx_export_available,
)

logger = logging.getLogger(__name__)

_FALLBACK_VERSION = "0.1.0"
_VALID_API_FORMATS = frozenset({"json", "records", "csv", "md", "html", "xlsx"})


def _package_version() -> str:
    try:
        return importlib.metadata.version("pythia-xbrl")
    except importlib.metadata.PackageNotFoundError:
        return _FALLBACK_VERSION


def build_openapi_spec(server_url: str = "http://127.0.0.1:8766") -> dict[str, Any]:
    """Build an OpenAPI 3.1.0 specification covering all ``/v1/*`` endpoints."""

    clean_server = server_url.rstrip("/") or "http://127.0.0.1:8766"
    as_of_param = {
        "name": "as_of",
        "in": "query",
        "required": False,
        "schema": {"type": "string", "format": "date"},
        "description": "Point-in-time SEC filing cutoff date (YYYY-MM-DD) to eliminate lookahead bias.",
    }
    period_param = {
        "name": "period",
        "in": "query",
        "required": False,
        "schema": {"type": "string", "enum": ["annual", "quarter"], "default": "annual"},
    }
    basis_param = {
        "name": "basis",
        "in": "query",
        "required": False,
        "schema": {"type": "string", "enum": ["latest", "as_reported"], "default": "latest"},
    }
    limit_param = {
        "name": "limit",
        "in": "query",
        "required": False,
        "schema": {"type": "string", "default": "8"},
        "description": "Number of periods (1-100) or 'all' for full SEC EDGAR archive history.",
    }
    ticker_path_param = {
        "name": "ticker",
        "in": "path",
        "required": True,
        "schema": {"type": "string"},
        "example": "AAPL",
    }

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "pythia-xbrl SEC EDGAR Financial Statement API",
            "version": _package_version(),
            "description": (
                "Deterministic SEC EDGAR XBRL financial statements, historical time series, "
                "accounting tie-out verification, and peer comparison built by Pythia Analytics."
            ),
            "contact": {"name": "Pythia Analytics", "url": "https://pythia-analytics.com"},
            "license": {"name": "Apache-2.0"},
        },
        "servers": [{"url": clean_server}],
        "components": {
            "securitySchemes": {
                "BearerAuth": {"type": "http", "scheme": "bearer"},
                "ApiKeyAuth": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
            }
        },
        "paths": {
            "/v1/health": {
                "get": {
                    "operationId": "getHealth",
                    "summary": "Service health & SEC cache status",
                    "responses": {"200": {"description": "Service status JSON"}},
                }
            },
            "/v1/tickers": {
                "get": {
                    "operationId": "searchTickers",
                    "summary": "Search cached or built-in SEC tickers",
                    "parameters": [
                        {"name": "q", "in": "query", "required": False, "schema": {"type": "string"}},
                        {"name": "limit", "in": "query", "required": False, "schema": {"type": "integer", "default": 50}},
                    ],
                    "responses": {"200": {"description": "Matching tickers and CIKs"}},
                }
            },
            "/v1/companies/{ticker}": {
                "get": {
                    "operationId": "getCompanyProfile",
                    "summary": "SEC company profile, SIC classification, template, and period range",
                    "parameters": [ticker_path_param, as_of_param],
                    "responses": {"200": {"description": "Company profile"}, "404": {"description": "Ticker not found"}},
                }
            },
            "/v1/companies/{ticker}/statements/{statement}": {
                "get": {
                    "operationId": "getFinancialStatement",
                    "summary": "Full financial statement with cell-level provenance and accounting tie-outs",
                    "parameters": [
                        ticker_path_param,
                        {
                            "name": "statement",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string", "enum": ["income", "balance", "cashflow"]},
                        },
                        period_param,
                        basis_param,
                        {
                            "name": "view",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "string", "enum": ["standardized", "as_filed"], "default": "standardized"},
                        },
                        limit_param,
                        as_of_param,
                        {
                            "name": "format",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "string", "enum": ["json", "records", "csv", "md", "html", "xlsx"], "default": "json"},
                        },
                        {
                            "name": "theme",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "string", "enum": ["terminal", "slate", "broadsheet"], "default": "terminal"},
                        },
                    ],
                    "responses": {"200": {"description": "Statement payload or exported artifact"}},
                }
            },
            "/v1/companies/{ticker}/metrics/{metric}": {
                "get": {
                    "operationId": "getMetricHistory",
                    "summary": "Historical time series for one canonical financial metric",
                    "parameters": [
                        ticker_path_param,
                        {"name": "metric", "in": "path", "required": True, "schema": {"type": "string"}, "example": "revenue"},
                        {"name": "statement", "in": "query", "required": False, "schema": {"type": "string", "enum": ["income", "balance", "cashflow"]}},
                        period_param,
                        basis_param,
                        limit_param,
                        as_of_param,
                    ],
                    "responses": {"200": {"description": "Metric history with per-period SEC filing URLs"}},
                }
            },
            "/v1/companies/{ticker}/tie-outs": {
                "get": {
                    "operationId": "verifyAccountingTieOuts",
                    "summary": "Verify GAAP accounting identities across Income, Balance Sheet, and Cash Flow",
                    "parameters": [ticker_path_param, period_param, basis_param, limit_param, as_of_param],
                    "responses": {"200": {"description": "Tie-out pass/variance summary"}},
                }
            },
            "/v1/compare": {
                "post": {
                    "operationId": "compareCompanies",
                    "summary": "Compare up to 20 companies across up to 20 canonical metrics",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["tickers", "metrics"],
                                    "properties": {
                                        "tickers": {"type": "array", "items": {"type": "string"}},
                                        "metrics": {"type": "array", "items": {"type": "string"}},
                                        "period": {"type": "string", "enum": ["annual", "quarter"], "default": "annual"},
                                        "basis": {"type": "string", "enum": ["latest", "as_reported"], "default": "latest"},
                                        "limit": {"type": ["integer", "string"], "default": 5},
                                        "as_of": {"type": "string", "format": "date"},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "Peer comparison matrix & latest snapshot"}},
                }
            },
        },
    }


def render_api_docs_html(base_url: str = "http://127.0.0.1:8766") -> str:
    """Render a zero-CDN Pythia Terminal API reference page for ``GET /v1/docs``."""

    safe_base = escape(base_url.rstrip("/") or "http://127.0.0.1:8766")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>pythia-xbrl API Reference</title>
  <style>
    :root {{
      --bg: #080b10; --panel: #10151f; --border: #222c3c; --text: #eef2f8;
      --muted: #8f9bb0; --accent: #38bdf8; --good: #22c55e; --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }}
    body {{ margin: 0; padding: 32px; background: var(--bg); color: var(--text); font: 14px/1.6 system-ui, -apple-system, sans-serif; }}
    main {{ max-width: 960px; margin: 0 auto; }}
    h1, h2 {{ margin: 0 0 12px; letter-spacing: -0.02em; }}
    a {{ color: var(--accent); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    .card {{ background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 18px 20px; margin: 16px 0; }}
    .badge {{ display: inline-block; font: 700 11px/1 var(--mono); padding: 4px 8px; border-radius: 4px; margin-right: 8px; background: #16304b; color: var(--accent); }}
    .post {{ background: #163b28; color: var(--good); }}
    code, pre {{ font-family: var(--mono); font-size: 12.5px; }}
    pre {{ background: #05070b; border: 1px solid var(--border); border-radius: 8px; padding: 12px 14px; overflow-x: auto; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 8px; }}
    td, th {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }}
    th {{ color: var(--muted); font-size: 12px; text-transform: uppercase; }}
  </style>
</head>
<body>
  <main>
    <h1>pythia-xbrl REST &amp; AI Agent API</h1>
    <p style="color: var(--muted);">
      Deterministic SEC EDGAR XBRL endpoints powered by <a href="https://pythia-analytics.com" target="_blank" rel="noopener">Pythia Analytics</a>.
      Machine-readable OpenAPI 3.1 schema: <a href="/v1/openapi.json">/v1/openapi.json</a>
    </p>

    <div class="card">
      <h2>REST Endpoints (v1)</h2>
      <table>
        <thead><tr><th>Method</th><th>Path</th><th>Description</th></tr></thead>
        <tbody>
          <tr><td><span class="badge">GET</span></td><td><code><a href="/v1/health">/v1/health</a></code></td><td>Server status, cache directory, and capabilities</td></tr>
          <tr><td><span class="badge">GET</span></td><td><code><a href="/v1/tickers?q=AAPL">/v1/tickers</a></code></td><td>Search cached and fallback SEC tickers / CIKs</td></tr>
          <tr><td><span class="badge">GET</span></td><td><code>/v1/companies/{{ticker}}</code></td><td>Company profile, SIC template, and EDGAR period coverage</td></tr>
          <tr><td><span class="badge">GET</span></td><td><code>/v1/companies/{{ticker}}/statements/{{statement}}</code></td><td>Full Income, Balance, or Cash Flow (`format=json|records|csv|md|html|xlsx`)</td></tr>
          <tr><td><span class="badge">GET</span></td><td><code>/v1/companies/{{ticker}}/metrics/{{metric}}</code></td><td>Single-metric time series with SEC filing URL per period</td></tr>
          <tr><td><span class="badge">GET</span></td><td><code>/v1/companies/{{ticker}}/tie-outs</code></td><td>Accounting identity tie-out audit across all 3 statements</td></tr>
          <tr><td><span class="badge post">POST</span></td><td><code>/v1/compare</code></td><td>Multi-company side-by-side comparison JSON &amp; peer table</td></tr>
        </tbody>
      </table>
    </div>

    <div class="card">
      <h2>Quick curl Examples</h2>
      <pre>curl "{safe_base}/v1/companies/BAC/metrics/cash_and_equivalents?limit=5"
curl "{safe_base}/v1/companies/AAPL/statements/income?format=md"
curl -X POST "{safe_base}/v1/compare" \\
  -H "Content-Type: application/json" \\
  -d '{{"tickers": ["AAPL", "MSFT", "BAC"], "metrics": ["revenue", "net_income", "free_cash_flow"]}}'</pre>
    </div>

    <div class="card">
      <h2>Native MCP Server for AI Agents</h2>
      <pre>{{
  "mcpServers": {{
    "pythia-xbrl": {{
      "command": "pythia-xbrl",
      "args": ["mcp"]
    }}
  }}
}}</pre>
    </div>
  </main>
</body>
</html>"""


class PythiaApiRouter:
    """Framework-free router implementing all ``/v1/*`` REST & OpenAPI endpoints."""

    MAX_BODY_BYTES = 262_144

    def __init__(
        self,
        *,
        service: StatementService,
        default_as_of: date | None = None,
        default_theme: str = "terminal",
        cors_origin: str | None = None,
        api_key: str | None = None,
    ) -> None:
        self.service = service
        self.default_as_of = default_as_of
        self.default_theme = _normalize_theme(default_theme)
        self.cors_origin = cors_origin.strip() if isinstance(cors_origin, str) and cors_origin.strip() else None
        self.api_key = api_key if api_key else None
        self.toolkit = PythiaToolkit(service=service, default_as_of=default_as_of)

    def _base_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.cors_origin is not None:
            headers["Access-Control-Allow-Origin"] = self.cors_origin
            headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type, X-API-Key"
            headers["Access-Control-Allow-Methods"] = "GET, HEAD, POST, OPTIONS"
            headers["Vary"] = "Origin"
        return headers

    def _is_authorized(self, headers: Mapping[str, str] | None) -> bool:
        if not self.api_key:
            return True
        if headers is None:
            return False
        auth = str(headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
            if hmac.compare_digest(token, self.api_key):
                return True
        x_key = str(headers.get("X-API-Key") or "").strip()
        return bool(x_key) and hmac.compare_digest(x_key, self.api_key)

    def _json_response(
        self,
        status: int,
        payload: Any,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[int, bytes, str, dict[str, str]]:
        headers = self._base_headers()
        if extra_headers:
            headers.update(extra_headers)
        raw = json.dumps(payload, allow_nan=False).encode("utf-8")
        return status, raw, "application/json; charset=utf-8", headers

    def _error_response(self, exc: Exception) -> tuple[int, bytes, str, dict[str, str]]:
        if isinstance(exc, (ValueError, SecEdgarConfigError)):
            return self._json_response(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
        if isinstance(exc, SecEdgarNotFoundError):
            return self._json_response(HTTPStatus.NOT_FOUND, {"ok": False, "error": str(exc)})
        if isinstance(exc, SecEdgarError):
            return self._json_response(HTTPStatus.BAD_GATEWAY, {"ok": False, "error": str(exc)})
        if isinstance(exc, ImportError):
            return self._json_response(HTTPStatus.NOT_IMPLEMENTED, {"ok": False, "error": str(exc)})
        logger.exception("Unhandled pythia-xbrl API error")
        return self._json_response(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})

    def _parse_as_of_arg(self, query: dict[str, list[str]]) -> date | None:
        raw = (query.get("as_of") or [""])[0]
        return _normalize_as_of(raw) if raw.strip() else self.default_as_of

    def dispatch(
        self,
        method: str,
        raw_path: str,
        *,
        headers: Mapping[str, str] | None = None,
        body: bytes = b"",
        base_url: str = "http://127.0.0.1:8766",
        content_length: int = 0,
    ) -> tuple[int, bytes, str, dict[str, str]]:
        """Route one HTTP request to ``(status, body_bytes, content_type, headers)``."""

        verb = method.upper()
        parsed = urlparse(raw_path)
        path = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)
        base_headers = self._base_headers()

        if verb == "OPTIONS":
            return HTTPStatus.NO_CONTENT, b"", "text/plain; charset=utf-8", base_headers

        if path in {"/", "/v1/docs"} and verb in {"GET", "HEAD"}:
            html = render_api_docs_html(base_url=base_url)
            return HTTPStatus.OK, html.encode("utf-8"), "text/html; charset=utf-8", base_headers

        if path == "/v1/health" and verb in {"GET", "HEAD"}:
            return self._json_response(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "service": "pythia-xbrl",
                    "version": _package_version(),
                    "allow_network": self.service.allow_network,
                    "cache_dir": str(self.service.cache_dir),
                    "xlsx_available": xlsx_export_available(),
                },
            )

        if path == "/v1/openapi.json" and verb in {"GET", "HEAD"}:
            return self._json_response(HTTPStatus.OK, build_openapi_spec(server_url=base_url))

        if not self._is_authorized(headers):
            return self._json_response(
                HTTPStatus.UNAUTHORIZED,
                {"ok": False, "error": "Missing or invalid API key (Bearer token or X-API-Key)."},
                extra_headers={"WWW-Authenticate": "Bearer"},
            )

        try:
            if path == "/v1/tickers" and verb in {"GET", "HEAD"}:
                q = (query.get("q") or [""])[0]
                raw_lim = (query.get("limit") or ["50"])[0]
                try:
                    lim = int(raw_lim)
                except ValueError as exc:
                    raise ValueError(f"Invalid limit parameter {raw_lim!r}") from exc
                rows = self.service.search_tickers(query=q, limit=lim)
                return self._json_response(HTTPStatus.OK, {"ok": True, "count": len(rows), "tickers": rows})

            if path == "/v1/compare":
                if verb != "POST":
                    return self._json_response(
                        HTTPStatus.METHOD_NOT_ALLOWED,
                        {"ok": False, "error": "Use POST /v1/compare with a JSON body."},
                    )
                if content_length > self.MAX_BODY_BYTES or len(body) > self.MAX_BODY_BYTES:
                    return self._json_response(
                        HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                        {"ok": False, "error": f"Request body exceeds {self.MAX_BODY_BYTES} bytes limit."},
                    )
                try:
                    req = json.loads(body.decode("utf-8")) if body else {}
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ValueError(f"Invalid JSON request body: {exc}") from exc
                if not isinstance(req, Mapping):
                    raise ValueError("Request body must be a JSON object")
                if "tickers" not in req or "metrics" not in req:
                    raise ValueError("JSON body must include 'tickers' and 'metrics' lists")
                result = self.toolkit.compare_companies(
                    req["tickers"],
                    req["metrics"],
                    period=req.get("period", "annual"),
                    basis=req.get("basis", "latest"),
                    limit=req.get("limit", 5),
                    as_of=req.get("as_of") if req.get("as_of") is not None else self.default_as_of,
                )
                return self._json_response(HTTPStatus.OK, {"ok": True, **result})

            parts = [unquote(seg) for seg in path.lstrip("/").split("/") if seg]
            if len(parts) >= 3 and parts[0] == "v1" and parts[1] == "companies":
                ticker = parts[2]
                as_of_date = self._parse_as_of_arg(query)

                if len(parts) == 3 and verb in {"GET", "HEAD"}:
                    profile = self.toolkit.get_company_profile(ticker, as_of=as_of_date)
                    return self._json_response(HTTPStatus.OK, {"ok": True, **profile})

                if len(parts) == 4 and parts[3] == "tie-outs" and verb in {"GET", "HEAD"}:
                    period = (query.get("period") or ["annual"])[0]
                    basis = (query.get("basis") or ["latest"])[0]
                    limit_val = _normalize_limit((query.get("limit") or ["8"])[0])
                    tie_out = self.toolkit.verify_accounting_tie_outs(
                        ticker,
                        period=period,
                        basis=basis,
                        limit=limit_val,
                        as_of=as_of_date,
                    )
                    return self._json_response(HTTPStatus.OK, {"ok": True, **tie_out})

                if len(parts) == 5 and parts[3] == "statements" and verb in {"GET", "HEAD"}:
                    stmt = parts[4]
                    period = (query.get("period") or ["annual"])[0]
                    basis = (query.get("basis") or ["latest"])[0]
                    view_mode = (query.get("view") or ["standardized"])[0]
                    limit_val = _normalize_limit((query.get("limit") or ["8"])[0])
                    fmt = (query.get("format") or ["json"])[0].strip().lower()
                    if fmt not in _VALID_API_FORMATS:
                        raise ValueError(
                            f"Unsupported format {fmt!r}; expected one of {sorted(_VALID_API_FORMATS)}"
                        )
                    payload = self.service.load_view(
                        _normalize_ticker(ticker),
                        statement=stmt,
                        period=period,
                        basis=basis,
                        view=view_mode,
                        limit=limit_val,
                        as_of=as_of_date,
                    )
                    if fmt == "json":
                        return self._json_response(HTTPStatus.OK, payload)
                    if fmt == "records":
                        return self._json_response(
                            HTTPStatus.OK,
                            {
                                "ok": True,
                                "symbol": payload.get("symbol"),
                                "cik": payload.get("cik"),
                                "statement": payload.get("statement"),
                                "period_type": payload.get("period_type"),
                                "basis": payload.get("basis"),
                                "view_mode": payload.get("view_mode"),
                                "records": list(_iter_export_records(payload)),
                            },
                        )
                    if fmt == "html":
                        theme = _normalize_theme((query.get("theme") or [""])[0], default=self.default_theme)
                        html_bytes = export_statement_html(payload, theme=theme).encode("utf-8")
                        return HTTPStatus.OK, html_bytes, "text/html; charset=utf-8", base_headers
                    if fmt == "csv":
                        csv_bytes = export_statement_csv(payload).encode("utf-8")
                        return HTTPStatus.OK, csv_bytes, "text/csv; charset=utf-8", base_headers
                    if fmt == "md":
                        md_bytes = export_statement_markdown(payload).encode("utf-8")
                        return HTTPStatus.OK, md_bytes, "text/markdown; charset=utf-8", base_headers
                    xlsx_bytes = export_statement_xlsx(payload)
                    filename = f"{payload['symbol']}_{payload['statement']}_{payload['view_mode']}_{payload['period_type']}.xlsx"
                    xlsx_headers = {**base_headers, "Content-Disposition": f'attachment; filename="{filename}"'}
                    return (
                        HTTPStatus.OK,
                        xlsx_bytes,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        xlsx_headers,
                    )

                if len(parts) == 5 and parts[3] == "metrics" and verb in {"GET", "HEAD"}:
                    metric = parts[4]
                    stmt_override = (query.get("statement") or [""])[0].strip() or None
                    period = (query.get("period") or ["annual"])[0]
                    basis = (query.get("basis") or ["latest"])[0]
                    limit_val = _normalize_limit((query.get("limit") or ["8"])[0])
                    hist = self.toolkit.get_metric_history(
                        ticker,
                        metric,
                        statement=stmt_override,
                        period=period,
                        basis=basis,
                        limit=limit_val,
                        as_of=as_of_date,
                    )
                    return self._json_response(HTTPStatus.OK, {"ok": True, **hist})

            return self._json_response(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"Unknown API route: {verb} {path}"})
        except Exception as exc:
            return self._error_response(exc)


def create_api_server(
    host: str = "127.0.0.1",
    port: int = 8766,
    *,
    cache_dir: Path | None = None,
    default_as_of: date | None = None,
    default_theme: str = "terminal",
    cors_origin: str | None = None,
    api_key: str | None = None,
    allow_network: bool = True,
    user_agent: str | None = None,
    max_cached_ciks: int = 32,
) -> ThreadingHTTPServer:
    """Create the standalone threaded HTTP server exposing ``/v1/*`` REST & OpenAPI routes."""

    service = StatementService(
        cache_dir=cache_dir,
        allow_network=allow_network,
        user_agent=user_agent,
        max_cached_ciks=max_cached_ciks,
    )
    router = PythiaApiRouter(
        service=service,
        default_as_of=default_as_of,
        default_theme=default_theme,
        cors_origin=cors_origin,
        api_key=api_key,
    )

    class ApiHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            logger.debug("pythia-xbrl api: " + format, *args)

        def _handle(self, method: str, *, send_body: bool = True) -> None:
            raw_len = self.headers.get("Content-Length") or "0"
            try:
                content_length = max(0, int(raw_len))
            except ValueError:
                content_length = 0
            body = b""
            if content_length > 0:
                to_read = min(content_length, router.MAX_BODY_BYTES + 1)
                body = self.rfile.read(to_read)
            host_hdr = self.headers.get("Host") or f"{self.server.server_address[0]}:{self.server.server_address[1]}"
            status, payload, content_type, extra_headers = router.dispatch(
                method,
                self.path,
                headers=self.headers,
                body=body,
                base_url=f"http://{host_hdr}",
                content_length=content_length,
            )
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in extra_headers.items():
                self.send_header(k, v)
            self.end_headers()
            if send_body and payload:
                self.wfile.write(payload)

        def do_GET(self) -> None:
            self._handle("GET", send_body=True)

        def do_HEAD(self) -> None:
            self._handle("HEAD", send_body=False)

        def do_POST(self) -> None:
            self._handle("POST", send_body=True)

        def do_OPTIONS(self) -> None:
            self._handle("OPTIONS", send_body=False)

    return ThreadingHTTPServer((host, int(port)), ApiHandler)


def serve_api(
    *,
    host: str = "127.0.0.1",
    port: int = 8766,
    cache_dir: Path | None = None,
    default_as_of: date | None = None,
    cors_origin: str | None = None,
    api_key: str | None = None,
    allow_network: bool = True,
    user_agent: str | None = None,
) -> None:
    """Run the pythia-xbrl REST API server and block until Ctrl+C."""

    server = create_api_server(
        host=host,
        port=port,
        cache_dir=cache_dir,
        default_as_of=default_as_of,
        cors_origin=cors_origin,
        api_key=api_key,
        allow_network=allow_network,
        user_agent=user_agent,
    )
    actual_host, actual_port = server.server_address[:2]
    display_host = "127.0.0.1" if actual_host in {"0.0.0.0", ""} else actual_host
    base = f"http://{display_host}:{actual_port}"
    print(f"pythia-xbrl API listening at {base}", flush=True)
    print(f"  Docs:    {base}/v1/docs", flush=True)
    print(f"  OpenAPI: {base}/v1/openapi.json", flush=True)
    print(f"  Health:  {base}/v1/health", flush=True)
    print("Press Ctrl+C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
