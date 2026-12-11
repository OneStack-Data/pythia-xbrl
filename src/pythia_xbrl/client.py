"""SEC EDGAR client for ticker-to-CIK lookup and XBRL ``companyfacts`` payloads.

SEC fair-access rules require a declared ``User-Agent`` that identifies the
requester with contact details, and at most 10 requests per second.  The
User-Agent is never hard-coded: pass it explicitly or set
``PYTHIA_SEC_USER_AGENT`` (for example ``"Pythia Research admin@example.com"``).

Responses are cached as JSON files under ``~/.cache/pythia_xbrl/sec_edgar`` by default so
repeated runs do not re-download unchanged data.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import requests

USER_AGENT_ENV = "SEC_USER_AGENT"
COMPANY_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
COMPANY_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
COMPANY_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
FILING_ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession_nodash}/{filename}"
FINANCIAL_SIC_RANGE = (6000, 6799)
DEFAULT_CACHE_DIR = Path.home() / ".cache" / "pythia_xbrl" / "sec_edgar"
DEFAULT_MIN_INTERVAL_SECONDS = 0.11
DEFAULT_CACHE_TTL_SECONDS = 24 * 60 * 60
DEFAULT_TIMEOUT_SECONDS = 30.0
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})

# Curated SEC ticker/CIK registries for renamed tickers, omissions from
# SEC's company_tickers.json, and holding-company predecessor CIKs.
TICKER_ALIAS_MAP: dict[str, str] = {
    "BK": "BNY",
    "EQR": "VMRK",
    "MMC": "MRSH",
    "PSKY": "SKYD",
}

FALLBACK_TICKER_CIKS: dict[str, int] = {
    "AVB": 915912,
    "CTRA": 858470,
    "DAY": 1725057,
    "EA": 712515,
    "HOLX": 859737,
    "KVUE": 1944048,
    "WBD": 1437107,
}

PREDECESSOR_CIKS: dict[int, tuple[int, ...]] = {
    2115436: (34088,),  # XOM: ExxonMobil Holdings Corp <- Exxon Mobil Corp
}


class SecEdgarError(RuntimeError):
    pass


class SecEdgarConfigError(SecEdgarError):
    pass


class SecEdgarNotFoundError(SecEdgarError):
    pass


def resolve_user_agent(user_agent: str | None = None) -> str:
    value = (user_agent if user_agent is not None else os.getenv(USER_AGENT_ENV) or os.getenv("PYTHIA_SEC_USER_AGENT", "")).strip()
    if not value or "@" not in value:
        raise SecEdgarConfigError(
            f"SEC requires a User-Agent with contact details; set {USER_AGENT_ENV} "
            "to something like 'Pythia Research admin@example.com'."
        )
    return value


def is_financial_sic(sic: Any) -> bool:
    """True for SEC SIC codes 6000-6799 (finance, insurance and real estate)."""

    try:
        code = int(str(sic).strip())
    except (TypeError, ValueError):
        return False
    return FINANCIAL_SIC_RANGE[0] <= code <= FINANCIAL_SIC_RANGE[1]


def accession_nodash(accession: str) -> str:
    """Normalize an SEC accession number by removing dashes (18 digits)."""

    cleaned = str(accession or "").strip().replace("-", "")
    if not cleaned:
        raise ValueError(f"Invalid SEC accession number: {accession!r}")
    return cleaned


def filing_archive_url(cik: int, accession: str, filename: str) -> str:
    """SEC EDGAR Archives URL for an individual filing artifact."""

    name = str(filename or "").strip().lstrip("/")
    if not name or ".." in name.split("/"):
        raise ValueError(f"Invalid filing artifact filename: {filename!r}")
    return FILING_ARCHIVE_URL.format(
        cik=int(cik),
        accession_nodash=accession_nodash(accession),
        filename=name,
    )


class SecEdgarClient:
    def __init__(
        self,
        user_agent: str | None = None,
        *,
        cache_dir: Path | None = DEFAULT_CACHE_DIR,
        session: requests.Session | None = None,
        min_interval_seconds: float = DEFAULT_MIN_INTERVAL_SECONDS,
        cache_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
        max_retries: int = 3,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
        ticker_aliases: Mapping[str, str] | None = None,
        fallback_ciks: Mapping[str, int] | None = None,
        predecessor_ciks: Mapping[int, Sequence[int]] | None = None,
    ) -> None:
        self._user_agent = resolve_user_agent(user_agent)
        self._cache_dir = cache_dir
        self._session = session or requests.Session()
        self._min_interval = max(0.0, min_interval_seconds)
        self._cache_ttl = cache_ttl_seconds
        self._max_retries = max(0, max_retries)
        self._timeout = timeout_seconds
        self._clock = clock
        self._wall_clock = wall_clock
        self._sleep = sleep
        self._last_request_at: float | None = None
        self._tickers: dict[str, int] | None = None
        self._lock = threading.RLock()
        self._ticker_aliases = (
            {str(k).upper(): str(v).upper() for k, v in ticker_aliases.items()}
            if ticker_aliases is not None
            else dict(TICKER_ALIAS_MAP)
        )
        self._fallback_ciks = (
            {str(k).upper(): int(v) for k, v in fallback_ciks.items()}
            if fallback_ciks is not None
            else dict(FALLBACK_TICKER_CIKS)
        )
        self._predecessor_ciks = (
            {int(k): tuple(int(c) for c in v) for k, v in predecessor_ciks.items()}
            if predecessor_ciks is not None
            else dict(PREDECESSOR_CIKS)
        )

    @property
    def user_agent(self) -> str:
        return self._user_agent

    def _cache_path(self, name: str) -> Path | None:
        return None if self._cache_dir is None else self._cache_dir / name

    def _read_cache_text(self, path: Path | None) -> str | None:
        if path is None or not path.is_file():
            return None
        if self._wall_clock() - path.stat().st_mtime > self._cache_ttl:
            return None
        try:
            return path.read_text(encoding="utf-8")
        except OSError:
            return None

    def _read_cache(self, path: Path | None) -> Any | None:
        raw = self._read_cache_text(path)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None

    def _write_cache_text(self, path: Path | None, content: str) -> None:
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.parent / f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        tmp.write_text(content, encoding="utf-8")
        try:
            os.replace(tmp, path)
        except OSError:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
            raise

    def _write_cache(self, path: Path | None, payload: Any) -> None:
        self._write_cache_text(path, json.dumps(payload))

    def _throttle(self) -> None:
        with self._lock:
            if self._last_request_at is not None:
                wait = self._min_interval - (self._clock() - self._last_request_at)
                if wait > 0:
                    self._sleep(wait)
            self._last_request_at = self._clock()

    def _request(self, url: str) -> requests.Response:
        headers = {"User-Agent": self._user_agent, "Accept-Encoding": "gzip, deflate"}
        last_error: str = ""
        for attempt in range(self._max_retries + 1):
            self._throttle()
            try:
                response = self._session.get(url, headers=headers, timeout=self._timeout)
            except requests.RequestException as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            else:
                if response.status_code == 404:
                    raise SecEdgarNotFoundError(f"SEC returned 404 for {url}")
                if response.status_code not in RETRYABLE_STATUS:
                    if response.status_code >= 400:
                        raise SecEdgarError(f"SEC returned HTTP {response.status_code} for {url}")
                    return response
                last_error = f"HTTP {response.status_code}"
            if attempt < self._max_retries:
                self._sleep(min(2.0**attempt, 30.0))
        raise SecEdgarError(f"SEC request failed after retries for {url}: {last_error}")

    def _get_json(self, url: str) -> Any:
        response = self._request(url)
        try:
            return response.json()
        except ValueError as exc:
            raise SecEdgarError(f"SEC returned invalid JSON for {url}") from exc

    def _get_text(self, url: str) -> str:
        response = self._request(url)
        text = getattr(response, "text", None)
        if not isinstance(text, str):
            raise SecEdgarError(f"SEC returned non-text payload for {url}")
        return text

    def _cached_json(self, cache_name: str, url: str, *, refresh: bool) -> Any:
        path = self._cache_path(cache_name)
        if not refresh:
            cached = self._read_cache(path)
            if cached is not None:
                return cached
        payload = self._get_json(url)
        self._write_cache(path, payload)
        return payload

    def _cached_text(self, cache_name: str, url: str, *, refresh: bool) -> str:
        path = self._cache_path(cache_name)
        if not refresh:
            cached = self._read_cache_text(path)
            if cached is not None:
                return cached
        content = self._get_text(url)
        self._write_cache_text(path, content)
        return content

    def company_tickers(self, *, refresh: bool = False) -> dict[str, int]:
        """Upper-case ticker to CIK, from SEC's ``company_tickers.json``."""

        with self._lock:
            if self._tickers is not None and not refresh:
                return self._tickers
        payload = self._cached_json("company_tickers.json", COMPANY_TICKERS_URL, refresh=refresh)
        rows = payload.values() if isinstance(payload, dict) else payload
        tickers: dict[str, int] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            ticker, cik = row.get("ticker"), row.get("cik_str")
            if isinstance(ticker, str) and isinstance(cik, int):
                tickers.setdefault(ticker.upper(), cik)
        with self._lock:
            self._tickers = tickers
            return self._tickers

    def resolve_cik(self, ticker: str) -> int:
        normalized = ticker.strip().upper().replace(".", "-")
        tickers = self.company_tickers()
        cik = tickers.get(normalized)
        if cik is None:
            alias = self._ticker_aliases.get(normalized)
            if alias is not None:
                cik = tickers.get(alias)
        if cik is None:
            cik = self._fallback_ciks.get(normalized)
        if cik is None:
            raise SecEdgarNotFoundError(f"No SEC CIK for ticker {ticker!r}")
        return cik

    def predecessor_ciks(self, cik: int) -> tuple[int, ...]:
        """Registered predecessor CIKs for holding-company reorganizations."""

        return self._predecessor_ciks.get(int(cik), ())

    def company_facts(self, cik: int, *, refresh: bool = False) -> dict[str, Any]:
        payload = self._cached_json(
            f"companyfacts/CIK{cik:010d}.json", COMPANY_FACTS_URL.format(cik=cik), refresh=refresh
        )
        if not isinstance(payload, dict):
            raise SecEdgarError(f"Unexpected companyfacts payload for CIK {cik}")
        return payload

    def company_facts_with_predecessors(
        self, cik: int, *, refresh: bool = False
    ) -> tuple[dict[str, Any], ...]:
        """Primary ``companyfacts`` payload followed by any registered predecessor CIKs."""

        payloads: list[dict[str, Any]] = [self.company_facts(cik, refresh=refresh)]
        for pred_cik in self.predecessor_ciks(cik):
            try:
                payloads.append(self.company_facts(pred_cik, refresh=refresh))
            except SecEdgarNotFoundError:
                continue
        return tuple(payloads)

    def company_submissions(self, cik: int, *, refresh: bool = False) -> dict[str, Any]:
        """Filer metadata (including ``sic``) from SEC's ``submissions`` endpoint."""

        payload = self._cached_json(
            f"submissions/CIK{cik:010d}.json",
            COMPANY_SUBMISSIONS_URL.format(cik=cik),
            refresh=refresh,
        )
        if not isinstance(payload, dict):
            raise SecEdgarError(f"Unexpected submissions payload for CIK {cik}")
        return payload

    def filing_index(
        self, cik: int, accession: str, *, refresh: bool = False
    ) -> dict[str, Any]:
        """Filing directory listing ``index.json`` for one SEC accession."""

        nodash = accession_nodash(accession)
        url = filing_archive_url(cik, nodash, "index.json")
        payload = self._cached_json(
            f"filings/CIK{int(cik):010d}/{nodash}/index.json", url, refresh=refresh
        )
        if not isinstance(payload, dict):
            raise SecEdgarError(f"Unexpected filing index payload for CIK {cik} {accession}")
        return payload

    def filing_document_text(
        self, cik: int, accession: str, filename: str, *, refresh: bool = False
    ) -> str:
        """Fetch and cache a filing XML or HTML artifact (linkbase, summary, R*.htm)."""

        nodash = accession_nodash(accession)
        clean_name = str(filename or "").strip().lstrip("/")
        url = filing_archive_url(cik, nodash, clean_name)
        return self._cached_text(
            f"filings/CIK{int(cik):010d}/{nodash}/{clean_name}", url, refresh=refresh
        )

    def filing_summary_xml(self, cik: int, accession: str, *, refresh: bool = False) -> str:
        """Fetch and cache ``FilingSummary.xml`` for one SEC accession."""

        return self.filing_document_text(cik, accession, "FilingSummary.xml", refresh=refresh)

    def warm_filing_linkbases(
        self,
        cik: int,
        *,
        accession: str | None = None,
        forms: tuple[str, ...] = ("10-K", "20-F", "40-F", "10-KT"),
    ) -> str | None:
        """Download and cache SEC FilingSummary + linkbases (including *.xsd inside *-xbrl.zip)."""

        import io
        import zipfile

        from pythia_xbrl.linkbase import parse_filing_summary, select_statement_reports

        linkbase_suffixes = (
            "_pre.xml", "-pre.xml",
            "_lab.xml", "-lab.xml",
            "_cal.xml", "-cal.xml",
            "_htm.xml", "-htm.xml",
        )
        target_cik = int(cik)
        selected_acc = accession
        if selected_acc is None:
            sub = self.company_submissions(target_cik)
            recent = (sub.get("filings") or {}).get("recent") or {}
            best: tuple[str, str] | None = None
            for f, a, fd in zip(
                recent.get("form") or [],
                recent.get("accessionNumber") or [],
                recent.get("filingDate") or [],
                strict=False,
            ):
                if f and a and str(f).strip().upper() in forms:
                    cand = (str(fd or ""), str(a).strip())
                    if best is None or cand > best:
                        best = cand
            selected_acc = best[1] if best is not None else None
        if not selected_acc or self._cache_dir is None:
            return None

        nodash = accession_nodash(selected_acc)
        idx_payload = self.filing_index(target_cik, selected_acc)
        fs_xml = self.filing_summary_xml(target_cik, selected_acc)
        if not select_statement_reports(parse_filing_summary(fs_xml)):
            return None

        dest_dir = self._cache_dir / "filings" / f"CIK{target_cik:010d}" / nodash
        dest_dir.mkdir(parents=True, exist_ok=True)
        items = ((idx_payload.get("directory") or {}).get("item")) or []
        names = [str(it.get("name") or "") for it in items if isinstance(it, dict)]
        has_pre = False
        for name in names:
            if name.lower().endswith(linkbase_suffixes):
                self.filing_document_text(target_cik, selected_acc, name)
                if name.lower().endswith(("_pre.xml", "-pre.xml")):
                    has_pre = True
        if not has_pre:
            zip_name = next((n for n in names if n.endswith("-xbrl.zip")), None)
            if zip_name:
                self._throttle()
                url = filing_archive_url(target_cik, nodash, zip_name)
                resp = self._session.get(
                    url,
                    headers={"User-Agent": self._user_agent, "Accept-Encoding": "gzip, deflate"},
                    timeout=self._timeout,
                )
                resp.raise_for_status()
                with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
                    for member in zf.namelist():
                        clean = Path(member).name
                        if clean.lower().endswith((".xsd", *linkbase_suffixes)):
                            (dest_dir / clean).write_bytes(zf.read(member))
        return selected_acc
