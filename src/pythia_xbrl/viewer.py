"""Local web viewer and statement service for pythia-xbrl."""

from __future__ import annotations

import importlib.resources
import importlib.util
import json
import logging
import re
import threading
import webbrowser
from collections import OrderedDict
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from pythia_xbrl.as_filed import build_as_filed_statement_view, find_cached_filing_dir
from pythia_xbrl.client import (
    DEFAULT_CACHE_DIR,
    FALLBACK_TICKER_CIKS,
    PREDECESSOR_CIKS,
    TICKER_ALIAS_MAP,
    SecEdgarClient,
    SecEdgarConfigError,
    SecEdgarError,
    SecEdgarNotFoundError,
)
from pythia_xbrl.export import (
    export_statement_csv,
    export_statement_html,
    export_statement_markdown,
    export_statement_xlsx,
)
from pythia_xbrl.facts import PERIODIC_REPORT_FORMS, CompanyFacts, parse_company_facts_bundle
from pythia_xbrl.standardized import build_standardized_view

logger = logging.getLogger(__name__)

TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.-]{0,14}$")
VALID_STATEMENTS = frozenset({"income", "balance", "cashflow"})
VALID_BASES = frozenset({"latest", "as_reported"})
VALID_VIEW_MODES = frozenset({"standardized", "as_filed"})
VALID_EXPORT_FORMATS = frozenset({"csv", "xlsx", "html", "md"})
VALID_THEMES = frozenset({"terminal", "slate", "broadsheet"})
FLAGSHIP_TICKERS: tuple[str, ...] = (
    "AAPL",
    "BAC",
    "MSFT",
    "MCD",
    "BRK-B",
    "ADM",
    "FITB",
    "GD",
    "ABT",
)


def _normalize_ticker(raw: Any) -> str:
    candidate = str(raw or "").strip().upper().replace(".", "-")
    if not TICKER_RE.match(candidate):
        raise ValueError(f"Invalid stock ticker {raw!r}")
    return candidate


def _normalize_statement(raw: Any) -> str:
    stmt = str(raw or "income").strip().lower()
    if stmt == "cash_flow":
        stmt = "cashflow"
    if stmt not in VALID_STATEMENTS:
        raise ValueError(f"Unsupported statement {raw!r}; expected one of {sorted(VALID_STATEMENTS)}")
    return stmt


def _normalize_period(raw: Any) -> str:
    val = str(raw or "annual").strip().lower()
    return "quarter" if val.startswith("q") else "annual"


def _normalize_basis(raw: Any) -> str:
    val = str(raw or "latest").strip().lower()
    if val not in VALID_BASES:
        raise ValueError(f"Unsupported basis {raw!r}; expected 'latest' or 'as_reported'")
    return val


def _normalize_view_mode(raw: Any) -> str:
    val = str(raw or "standardized").strip().lower()
    if val not in VALID_VIEW_MODES:
        raise ValueError(f"Unsupported view {raw!r}; expected 'standardized' or 'as_filed'")
    return val


def xlsx_export_available() -> bool:
    """True when the optional ``xlsxwriter`` dependency is importable."""

    return importlib.util.find_spec("xlsxwriter") is not None


def _normalize_as_of(raw: Any) -> date | None:
    if raw is None or not str(raw).strip():
        return None
    text = str(raw).strip()
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"Invalid as_of date {raw!r}; expected ISO YYYY-MM-DD") from exc


def _normalize_limit(raw: Any, default: int = 8) -> int:
    if raw is None or not str(raw).strip():
        return default
    text = str(raw).strip().lower()
    if text in {"all", "max", "full"}:
        return 100
    try:
        parsed = int(text)
    except ValueError as exc:
        raise ValueError(f"Invalid limit parameter {raw!r}") from exc
    if parsed == 0:
        return 100
    return max(1, min(100, parsed))


def _normalize_theme(raw: Any, default: str = "terminal") -> str:
    if raw is None or not str(raw).strip():
        return default
    val = str(raw).strip().lower()
    if val not in VALID_THEMES:
        raise ValueError(
            f"Unsupported theme {raw!r}; expected one of {sorted(VALID_THEMES)}"
        )
    return val


def _load_viewer_html(config: dict[str, Any]) -> str:
    template = importlib.resources.files("pythia_xbrl").joinpath("viewer_ui.html").read_text(encoding="utf-8")
    safe_json = json.dumps(config).replace("</", "<\\/")
    injection = f"<script>window.__PYTHIA_XBRL_CONFIG__ = {safe_json};</script>"
    if "</head>" in template:
        return template.replace("</head>", f"{injection}\n</head>", 1)
    return injection + template


class StatementService:
    """In-memory and disk-backed SEC EDGAR XBRL statement loader for CLI and Web UI."""

    def __init__(
        self,
        *,
        cache_dir: Path | None = None,
        allow_network: bool = True,
        user_agent: str | None = None,
        max_cached_ciks: int = 32,
    ) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
        self.allow_network = bool(allow_network)
        self._user_agent = user_agent
        self._max_cached_ciks = max(1, int(max_cached_ciks))
        self._client: SecEdgarClient | None = None
        self._lock = threading.Lock()
        self._ticker_map: dict[str, int] | None = None
        self._submissions_by_cik: OrderedDict[int, dict[str, Any]] = OrderedDict()
        self._facts_by_cik: OrderedDict[int, CompanyFacts] = OrderedDict()

    def _lru_get(self, cache: OrderedDict[int, Any], key: int) -> Any | None:
        with self._lock:
            val = cache.get(key)
            if val is not None:
                cache.move_to_end(key)
            return val

    def _lru_put(self, cache: OrderedDict[int, Any], key: int, value: Any) -> None:
        with self._lock:
            cache[key] = value
            cache.move_to_end(key)
            while len(cache) > self._max_cached_ciks:
                cache.popitem(last=False)

    def _get_client(self) -> SecEdgarClient:
        if self._client is None:
            self._client = SecEdgarClient(self._user_agent, cache_dir=self.cache_dir)
        return self._client

    def _read_json_file(self, path: Path) -> Any | None:
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _load_disk_tickers(self) -> dict[str, int]:
        mapping: dict[str, int] = {}
        ct_path = self.cache_dir / "company_tickers.json"
        payload = self._read_json_file(ct_path)
        if payload is not None:
            rows = payload.values() if isinstance(payload, dict) else payload
            for row in rows:
                if not isinstance(row, dict):
                    continue
                ticker, cik = row.get("ticker"), row.get("cik_str")
                if isinstance(ticker, str) and isinstance(cik, int):
                    mapping.setdefault(ticker.upper().replace(".", "-"), cik)

        if mapping:
            return mapping

        sub_dir = self.cache_dir / "submissions"
        if sub_dir.is_dir():
            for path in sub_dir.glob("CIK*.json"):
                sub = self._read_json_file(path)
                if not isinstance(sub, dict):
                    continue
                digits = re.sub(r"[^0-9]", "", path.stem)
                if not digits:
                    continue
                cik_val = int(digits)
                for sym in sub.get("tickers") or ():
                    if isinstance(sym, str) and sym.strip():
                        mapping.setdefault(sym.strip().upper().replace(".", "-"), cik_val)

        return mapping

    def _ensure_ticker_map(self) -> dict[str, int]:
        if self._ticker_map is None:
            with self._lock:
                if self._ticker_map is None:
                    self._ticker_map = self._load_disk_tickers()
        return self._ticker_map

    def _cached_ciks(self) -> set[int]:
        cf_dir = self.cache_dir / "companyfacts"
        cached: set[int] = set()
        if cf_dir.is_dir():
            for p in cf_dir.glob("CIK*.json"):
                digits = re.sub(r"[^0-9]", "", p.stem)
                if digits:
                    cached.add(int(digits))
        return cached

    def list_cached_tickers(self, limit: int = 8) -> list[str]:
        """Return flagship or locally cached tickers for UI quick-switching."""

        ticker_map = self._ensure_ticker_map()
        cached_ciks = self._cached_ciks()

        chosen: list[str] = []
        for sym in FLAGSHIP_TICKERS:
            cik = ticker_map.get(sym) or FALLBACK_TICKER_CIKS.get(sym)
            if cik is not None and cik in cached_ciks:
                chosen.append(sym)
            if len(chosen) >= limit:
                return chosen

        for sym, cik in sorted(ticker_map.items()):
            if sym in chosen or cik not in cached_ciks:
                continue
            chosen.append(sym)
            if len(chosen) >= limit:
                break

        return chosen or list(FLAGSHIP_TICKERS[:limit])

    def search_tickers(self, query: str = "", limit: int = 50) -> list[dict[str, Any]]:
        """Search known/cached tickers by symbol prefix/substring or CIK digits."""

        ticker_map = self._ensure_ticker_map()
        cached_ciks = self._cached_ciks()
        clamped_limit = max(1, min(200, int(limit)))
        merged: dict[str, int] = dict(FALLBACK_TICKER_CIKS)
        merged.update(ticker_map)

        q = str(query or "").strip().upper()
        q_digits = re.sub(r"[^0-9]", "", q) if q else ""
        flagship_rank = {sym: idx for idx, sym in enumerate(FLAGSHIP_TICKERS)}

        results: list[tuple[tuple[int, int, int, str], dict[str, Any]]] = []
        for sym, cik in merged.items():
            if q and q not in sym and not (q_digits and q_digits in f"{cik:010d}"):
                continue
            is_cached = cik in cached_ciks
            exact_hit = 0 if (q and sym == q) else (1 if (q and sym.startswith(q)) else 2)
            cache_rank = 0 if is_cached else 1
            flag_rank = flagship_rank.get(sym, len(FLAGSHIP_TICKERS))
            results.append(
                (
                    (exact_hit, cache_rank, flag_rank, sym),
                    {"ticker": sym, "cik": int(cik), "cached": is_cached},
                )
            )
        results.sort(key=lambda item: item[0])
        return [item[1] for item in results[:clamped_limit]]

    def resolve_cik(self, symbol: str) -> int:
        sym = _normalize_ticker(symbol)
        if self._ticker_map is None:
            with self._lock:
                if self._ticker_map is None:
                    self._ticker_map = self._load_disk_tickers()

        cik = (
            self._ticker_map.get(sym)
            or self._ticker_map.get(TICKER_ALIAS_MAP.get(sym, ""))
            or FALLBACK_TICKER_CIKS.get(sym)
        )
        if cik is not None:
            return int(cik)

        if not self.allow_network:
            raise SecEdgarNotFoundError(
                f"Ticker {sym!r} was not found in local SEC cache ({self.cache_dir}) and network mode is disabled."
            )

        cik = self._get_client().resolve_cik(sym)
        with self._lock:
            self._ticker_map[sym] = cik
        return int(cik)

    def get_submissions(self, cik: int) -> dict[str, Any]:
        key = int(cik)
        cached = self._lru_get(self._submissions_by_cik, key)
        if cached is not None:
            return cached

        disk_payload = self._read_json_file(self.cache_dir / "submissions" / f"CIK{key:010d}.json")
        if isinstance(disk_payload, dict):
            self._lru_put(self._submissions_by_cik, key, disk_payload)
            return disk_payload

        if not self.allow_network:
            return {}

        payload = self._get_client().company_submissions(key)
        self._lru_put(self._submissions_by_cik, key, payload)
        return payload

    def get_company_facts(self, cik: int) -> CompanyFacts:
        key = int(cik)
        cached = self._lru_get(self._facts_by_cik, key)
        if cached is not None:
            return cached

        cf_path = self.cache_dir / "companyfacts" / f"CIK{key:010d}.json"
        primary = self._read_json_file(cf_path)
        if isinstance(primary, dict):
            payloads: list[dict[str, Any]] = [primary]
            for pred_cik in PREDECESSOR_CIKS.get(key, ()):
                pred_payload = self._read_json_file(
                    self.cache_dir / "companyfacts" / f"CIK{pred_cik:010d}.json"
                )
                if isinstance(pred_payload, dict):
                    payloads.append(pred_payload)
            parsed = parse_company_facts_bundle(payloads, forms=PERIODIC_REPORT_FORMS)
            self._lru_put(self._facts_by_cik, key, parsed)
            return parsed

        if not self.allow_network:
            raise SecEdgarNotFoundError(
                f"Company facts for CIK {key:010d} not found in local cache ({cf_path})."
            )

        bundle = self._get_client().company_facts_with_predecessors(key)
        parsed = parse_company_facts_bundle(bundle, forms=PERIODIC_REPORT_FORMS)
        self._lru_put(self._facts_by_cik, key, parsed)
        return parsed

    def load_view(
        self,
        symbol: str,
        *,
        statement: str = "income",
        period: str = "annual",
        basis: str = "latest",
        view: str = "standardized",
        limit: int | str | None = 8,
        as_of: date | None = None,
    ) -> dict[str, Any]:
        clean_symbol = _normalize_ticker(symbol)
        stmt_key = _normalize_statement(statement)
        period_key = _normalize_period(period)
        basis_key = _normalize_basis(basis)
        view_key = _normalize_view_mode(view)
        clamped_limit = 100 if limit is None else _normalize_limit(limit)

        cik = self.resolve_cik(clean_symbol)
        submissions = self.get_submissions(cik)
        facts = self.get_company_facts(cik)
        sic = submissions.get("sic")

        if view_key == "as_filed":
            filing_dir, accession = find_cached_filing_dir(
                cik,
                cache_dir=self.cache_dir,
            )
            if filing_dir is None and self.allow_network:
                try:
                    self._get_client().warm_filing_linkbases(cik)
                    filing_dir, accession = find_cached_filing_dir(
                        cik,
                        cache_dir=self.cache_dir,
                    )
                except SecEdgarError as exc:
                    logger.warning("Failed warming filing linkbases for %s (CIK %s): %s", clean_symbol, cik, exc)

            return build_as_filed_statement_view(
                symbol=clean_symbol,
                statement_type=stmt_key,
                period_type=period_key,
                basis=basis_key,
                limit=clamped_limit,
                as_of=as_of,
                cik=cik,
                company_facts=facts,
                cache_dir=self.cache_dir,
                filing_dir=filing_dir,
                accession=accession,
            )

        return build_standardized_view(
            facts,
            stmt_key,
            symbol=clean_symbol,
            sic=sic,
            period_type=period_key,
            basis=basis_key,
            limit=clamped_limit,
            as_of=as_of,
        )


def create_viewer_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    cache_dir: Path | None = None,
    default_ticker: str = "AAPL",
    default_as_of: date | None = None,
    default_theme: str = "terminal",
    allow_network: bool = True,
    user_agent: str | None = None,
    max_cached_ciks: int = 32,
) -> ThreadingHTTPServer:
    """Create the local HTTP server serving the interactive HTML/JS XBRL viewer."""

    from pythia_xbrl.api import PythiaApiRouter

    service = StatementService(
        cache_dir=cache_dir,
        allow_network=allow_network,
        user_agent=user_agent,
        max_cached_ciks=max_cached_ciks,
    )
    clean_default = default_ticker.strip().upper().replace(".", "-") if default_ticker else "AAPL"
    clean_theme = _normalize_theme(default_theme)
    has_xlsx = xlsx_export_available()
    logo_bytes = (
        importlib.resources.files("pythia_xbrl").joinpath("pythia_logo.png").read_bytes()
    )
    api_router = PythiaApiRouter(
        service=service,
        default_as_of=default_as_of,
        default_theme=clean_theme,
    )
    html_csp = (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'"
    )

    class ViewerHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            logger.debug("pythia-xbrl viewer: " + format, *args)

        def _send_bytes(
            self,
            status: int,
            body: bytes,
            content_type: str,
            *,
            extra_headers: dict[str, str] | None = None,
            send_body: bool = True,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            if send_body:
                self.wfile.write(body)

        def _send_json(self, status: int, payload: Any, *, send_body: bool = True) -> None:
            raw = json.dumps(payload, allow_nan=False).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8", send_body=send_body)

        def _load_from_query(self, query: dict[str, list[str]]) -> dict[str, Any]:
            raw_ticker = (query.get("ticker") or [clean_default])[0]
            raw_stmt = (query.get("statement") or ["income"])[0]
            raw_period = (query.get("period") or ["annual"])[0]
            raw_basis = (query.get("basis") or ["latest"])[0]
            raw_view = (query.get("view") or ["standardized"])[0]
            raw_limit = (query.get("limit") or ["8"])[0]
            raw_as_of = (query.get("as_of") or [""])[0]
            parsed_as_of = _normalize_as_of(raw_as_of) if raw_as_of.strip() else default_as_of
            return service.load_view(
                raw_ticker,
                statement=raw_stmt,
                period=raw_period,
                basis=raw_basis,
                view=raw_view,
                limit=_normalize_limit(raw_limit),
                as_of=parsed_as_of,
            )

        def _handle_load_error(self, exc: Exception) -> None:
            if isinstance(exc, (ValueError, SecEdgarConfigError)):
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
            elif isinstance(exc, SecEdgarNotFoundError):
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": str(exc)})
            elif isinstance(exc, SecEdgarError):
                self._send_json(HTTPStatus.BAD_GATEWAY, {"ok": False, "error": str(exc)})
            else:
                logger.exception("Unexpected error building XBRL view")
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})

        def _handle_v1(self, method: str, *, send_body: bool = True) -> None:
            raw_len = self.headers.get("Content-Length") or "0"
            try:
                content_length = max(0, int(raw_len))
            except ValueError:
                content_length = 0
            body = b""
            if content_length > 0:
                to_read = min(content_length, api_router.MAX_BODY_BYTES + 1)
                body = self.rfile.read(to_read)
            host_hdr = self.headers.get("Host") or f"{self.server.server_address[0]}:{self.server.server_address[1]}"
            status, payload_bytes, ctype, extra = api_router.dispatch(
                method,
                self.path,
                headers=self.headers,
                body=body,
                base_url=f"http://{host_hdr}",
                content_length=content_length,
            )
            self._send_bytes(status, payload_bytes, ctype, extra_headers=extra, send_body=send_body)

        def do_OPTIONS(self) -> None:
            path = urlparse(self.path).path
            if path == "/v1" or path.startswith("/v1/"):
                self._handle_v1("OPTIONS", send_body=False)
                return
            self._send_bytes(HTTPStatus.METHOD_NOT_ALLOWED, b"", "application/json; charset=utf-8", send_body=False)

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            if path == "/v1" or path.startswith("/v1/"):
                self._handle_v1("POST", send_body=True)
                return
            self._send_json(HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False, "error": f"POST not supported on {path}"})

        def do_HEAD(self) -> None:
            path = urlparse(self.path).path
            if path == "/v1" or path.startswith("/v1/"):
                self._handle_v1("HEAD", send_body=False)
                return
            if path in {"/", "/index.html"}:
                self._send_bytes(
                    HTTPStatus.OK,
                    b"",
                    "text/html; charset=utf-8",
                    extra_headers={"Content-Security-Policy": html_csp},
                    send_body=False,
                )
                return
            if path == "/assets/pythia-logo.png":
                self._send_bytes(
                    HTTPStatus.OK,
                    b"",
                    "image/png",
                    extra_headers={"Cache-Control": "public, max-age=86400"},
                    send_body=False,
                )
                return
            if path == "/api/health":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "allow_network": service.allow_network,
                        "cache_dir": str(service.cache_dir),
                        "xlsx_available": has_xlsx,
                    },
                    send_body=False,
                )
                return
            self._send_bytes(HTTPStatus.NOT_FOUND, b"", "application/json; charset=utf-8", send_body=False)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)

            if path == "/v1" or path.startswith("/v1/"):
                self._handle_v1("GET", send_body=True)
                return

            if path == "/assets/pythia-logo.png":
                self._send_bytes(
                    HTTPStatus.OK,
                    logo_bytes,
                    "image/png",
                    extra_headers={"Cache-Control": "public, max-age=86400"},
                )
                return

            if path == "/" or path == "/index.html":
                config = {
                    "default_ticker": clean_default,
                    "default_as_of": default_as_of.isoformat() if default_as_of is not None else "",
                    "default_theme": clean_theme,
                    "allow_network": service.allow_network,
                    "xlsx_available": has_xlsx,
                    "suggested_tickers": service.list_cached_tickers(limit=8),
                }
                html = _load_viewer_html(config)
                self._send_bytes(
                    HTTPStatus.OK,
                    html.encode("utf-8"),
                    "text/html; charset=utf-8",
                    extra_headers={"Content-Security-Policy": html_csp},
                )
                return

            if path == "/api/health":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "allow_network": service.allow_network,
                        "cache_dir": str(service.cache_dir),
                        "xlsx_available": has_xlsx,
                    },
                )
                return

            if path == "/api/statements":
                try:
                    payload = self._load_from_query(query)
                except Exception as exc:
                    self._handle_load_error(exc)
                    return

                self._send_json(HTTPStatus.OK, payload)
                return

            if path == "/api/export":
                raw_format = (query.get("format") or ["csv"])[0].strip().lower()
                if raw_format not in VALID_EXPORT_FORMATS:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {
                            "ok": False,
                            "error": f"Unsupported format {raw_format!r}; use csv, xlsx, html, or md",
                        },
                    )
                    return

                try:
                    export_theme = _normalize_theme((query.get("theme") or [""])[0], default=clean_theme)
                    payload = self._load_from_query(query)
                except Exception as exc:
                    self._handle_load_error(exc)
                    return

                filename = f"{payload['symbol']}_{payload['statement']}_{payload['view_mode']}_{payload['period_type']}.{raw_format}"
                if raw_format == "html":
                    raw_bytes = export_statement_html(payload, theme=export_theme).encode("utf-8")
                    self._send_bytes(
                        HTTPStatus.OK,
                        raw_bytes,
                        "text/html; charset=utf-8",
                        extra_headers={"Content-Disposition": f'attachment; filename="{filename}"'},
                    )
                    return
                text_exporters = {
                    "csv": (export_statement_csv, "text/csv; charset=utf-8"),
                    "md": (export_statement_markdown, "text/markdown; charset=utf-8"),
                }
                if raw_format in text_exporters:
                    fn, mime = text_exporters[raw_format]
                    raw_bytes = fn(payload).encode("utf-8")
                    self._send_bytes(
                        HTTPStatus.OK,
                        raw_bytes,
                        mime,
                        extra_headers={"Content-Disposition": f'attachment; filename="{filename}"'},
                    )
                    return

                try:
                    xlsx_bytes = export_statement_xlsx(payload)
                except ImportError as exc:
                    self._send_json(HTTPStatus.NOT_IMPLEMENTED, {"ok": False, "error": str(exc)})
                    return
                self._send_bytes(
                    HTTPStatus.OK,
                    xlsx_bytes,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    extra_headers={"Content-Disposition": f'attachment; filename="{filename}"'},
                )
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": f"Unknown route: {path}"})

    return ThreadingHTTPServer((host, int(port)), ViewerHandler)


def serve_viewer(
    ticker: str = "AAPL",
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    cache_dir: Path | None = None,
    default_as_of: date | None = None,
    default_theme: str = "terminal",
    open_browser: bool = True,
    allow_network: bool = True,
    user_agent: str | None = None,
) -> None:
    """Start the pythia-xbrl local web viewer and block until Ctrl+C."""

    server = create_viewer_server(
        host=host,
        port=port,
        cache_dir=cache_dir,
        default_ticker=ticker,
        default_as_of=default_as_of,
        default_theme=default_theme,
        allow_network=allow_network,
        user_agent=user_agent,
    )
    actual_host, actual_port = server.server_address[:2]
    display_host = "127.0.0.1" if actual_host in {"0.0.0.0", ""} else actual_host
    as_of_q = f"&as_of={default_as_of.isoformat()}" if default_as_of is not None else ""
    theme_q = f"&theme={_normalize_theme(default_theme)}" if default_theme else ""
    url = f"http://{display_host}:{actual_port}/?ticker={ticker.strip().upper()}{as_of_q}{theme_q}"
    print(f"pythia-xbrl viewer running at {url}", flush=True)
    print("Press Ctrl+C to stop.", flush=True)
    browser_timer: threading.Timer | None = None
    if open_browser:
        browser_timer = threading.Timer(0.4, webbrowser.open, args=(url,))
        browser_timer.daemon = True
        browser_timer.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if browser_timer is not None:
            browser_timer.cancel()
        server.server_close()
