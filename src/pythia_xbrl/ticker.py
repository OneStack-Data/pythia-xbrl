"""High-level developer SDK facade for ``pythia-xbrl``.

Designed as a drop-in replacement for vendor/wrapper financial statement APIs
(``yfinance``, commercial REST APIs), powered purely by SEC EDGAR XBRL with
deterministic tie-outs, point-in-time ``as_of`` guarantees, and embeddable
Pythia-themed interactive HTML widgets.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pythia_xbrl.export import (
    EXPORT_COLUMNS,
    _iter_export_records,
    export_statement_csv,
    export_statement_html,
    export_statement_markdown,
    export_statement_xlsx,
)
from pythia_xbrl.facts import CompanyFacts
from pythia_xbrl.viewer import (
    StatementService,
    _normalize_as_of,
    _normalize_ticker,
    serve_viewer,
)


def _coerce_as_of(as_of: date | datetime | str | None) -> date | None:
    if as_of is None:
        return None
    if isinstance(as_of, datetime):
        return as_of.date()
    if isinstance(as_of, date):
        return as_of
    return _normalize_as_of(as_of)


class StatementResult:
    """Structured financial statement with provenance lookup and multi-format exporters."""

    def __init__(self, payload: Mapping[str, Any]) -> None:
        self._payload = dict(payload)

    @property
    def symbol(self) -> str:
        return str(self._payload.get("symbol") or "")

    @property
    def cik(self) -> int | None:
        raw = self._payload.get("cik")
        return int(raw) if raw is not None else None

    @property
    def statement(self) -> str:
        return str(self._payload.get("statement") or "")

    @property
    def statement_template(self) -> str:
        return str(self._payload.get("statement_template") or "")

    @property
    def view_mode(self) -> str:
        return str(self._payload.get("view_mode") or "standardized")

    @property
    def period_type(self) -> str:
        return str(self._payload.get("period_type") or "annual")

    @property
    def basis(self) -> str:
        return str(self._payload.get("basis") or "latest")

    @property
    def currency(self) -> str:
        return str(self._payload.get("currency") or "USD")

    @property
    def periods(self) -> list[dict[str, Any]]:
        return list(self._payload.get("periods") or [])

    @property
    def rows(self) -> list[dict[str, Any]]:
        return list(self._payload.get("rows") or [])

    @property
    def source_summary(self) -> dict[str, int]:
        return dict(self._payload.get("source_summary") or {})

    @property
    def tie_outs(self) -> list[dict[str, Any]]:
        return list(self._payload.get("tie_outs") or [])

    @property
    def tie_out_summary(self) -> dict[str, int]:
        return dict(self._payload.get("tie_out_summary") or {})

    @property
    def tie_outs_passed(self) -> bool:
        ts = self.tie_out_summary
        return int(ts.get("variance") or 0) == 0 and int(ts.get("passed") or 0) > 0

    def _resolve_period_end(self, period_end: str | None) -> str | None:
        periods = self.periods
        if not periods:
            return None
        if period_end is None:
            return str(periods[0].get("period_end") or "")
        target = str(period_end).strip()
        for per in periods:
            pe = str(per.get("period_end") or "")
            if pe == target or str(per.get("label") or "").upper() == target.upper():
                return pe
        return target

    def _find_row(self, line: str) -> dict[str, Any] | None:
        target = str(line or "").strip()
        if not target:
            return None
        target_low = target.lower()
        rows = self.rows
        for row in rows:
            if str(row.get("line") or "") == target:
                return row
        for row in rows:
            row_line = str(row.get("line") or "").lower()
            row_lbl = str(row.get("label") or "").lower()
            if row_line == target_low or row_lbl == target_low:
                return row
        for row in rows:
            row_line = str(row.get("line") or "")
            if ":" in row_line and row_line.split(":", 1)[1].lower() == target_low:
                return row
        return None

    def cell(self, line: str, period_end: str | None = None) -> dict[str, Any] | None:
        """Return the full cell dict (value, unit, restated, provenance) for ``line``."""

        row = self._find_row(line)
        pe = self._resolve_period_end(period_end)
        if row is None or pe is None:
            return None
        cell = (row.get("cells") or {}).get(pe)
        return dict(cell) if isinstance(cell, Mapping) else None

    def value(self, line: str, period_end: str | None = None) -> float | None:
        """Return numeric value for ``line`` (defaults to the most recent period)."""

        cell = self.cell(line, period_end=period_end)
        if cell is None or cell.get("value") is None:
            return None
        return float(cell["value"])

    def provenance(self, line: str, period_end: str | None = None) -> dict[str, Any] | None:
        """Return SEC EDGAR provenance metadata for ``line``."""

        cell = self.cell(line, period_end=period_end)
        if cell is None:
            return None
        prov = cell.get("provenance")
        return dict(prov) if isinstance(prov, Mapping) else None

    def to_dict(self) -> dict[str, Any]:
        """Return JSON-serializable statement payload dictionary."""

        return dict(self._payload)

    def to_records(self) -> list[dict[str, Any]]:
        """Return flat cell records with per-cell provenance (Polars/DuckDB/SQL ready)."""

        return list(_iter_export_records(self._payload))

    def to_dataframe(self, *, use_labels: bool = False) -> Any:
        """Return a ``pandas.DataFrame`` indexed by line item across periods."""

        try:
            import pandas as pd
        except ImportError as exc:
            raise ImportError(
                'DataFrame conversion requires pandas; install with `pip install "pythia-xbrl[pandas]"`.'
            ) from exc

        periods = [str(p.get("period_end") or "") for p in self.periods]
        index: list[str] = []
        data: list[list[float | None]] = []
        for row in self.rows:
            key = str(row.get("label") or row.get("line") or "") if use_labels else str(row.get("line") or "")
            index.append(key)
            cells = row.get("cells") or {}
            row_vals: list[float | None] = []
            for pe in periods:
                raw_val = (cells.get(pe) or {}).get("value")
                row_vals.append(float(raw_val) if raw_val is not None else None)
            data.append(row_vals)
        return pd.DataFrame(data, index=index, columns=periods)

    def to_provenance_dataframe(self) -> Any:
        """Return a flat ``pandas.DataFrame`` with one row per cell and full SEC lineage."""

        try:
            import pandas as pd
        except ImportError as exc:
            raise ImportError(
                'DataFrame conversion requires pandas; install with `pip install "pythia-xbrl[pandas]"`.'
            ) from exc

        return pd.DataFrame(self.to_records(), columns=list(EXPORT_COLUMNS))

    def to_csv(self) -> str:
        return export_statement_csv(self._payload)

    def to_xlsx(self) -> bytes:
        return export_statement_xlsx(self._payload)

    def to_markdown(self) -> str:
        return export_statement_markdown(self._payload)

    def to_html(
        self,
        *,
        standalone: bool = True,
        show_branding: bool = True,
        theme: str = "terminal",
    ) -> str:
        return export_statement_html(
            self._payload,
            standalone=standalone,
            show_branding=show_branding,
            theme=theme,
        )

    def _repr_html_(self) -> str:
        return self.to_html(standalone=False, show_branding=True)

    def __repr__(self) -> str:
        ts = self.tie_out_summary
        return (
            f"StatementResult(symbol={self.symbol!r}, statement={self.statement!r}, "
            f"view={self.view_mode!r}, period={self.period_type!r}, "
            f"rows={len(self.rows)}, tie_outs={ts.get('passed', 0)}/{ts.get('passed', 0) + ts.get('variance', 0)})"
        )


class Ticker:
    """Ergonomic developer entrypoint for SEC EDGAR XBRL statements."""

    def __init__(
        self,
        symbol: str,
        *,
        cache_dir: Path | str | None = None,
        offline: bool = False,
        user_agent: str | None = None,
        service: StatementService | None = None,
    ) -> None:
        self._symbol = _normalize_ticker(symbol)
        if service is not None:
            self._service = service
        else:
            resolved_cache = Path(cache_dir) if cache_dir is not None else None
            self._service = StatementService(
                cache_dir=resolved_cache,
                allow_network=not offline,
                user_agent=user_agent,
            )

    @property
    def symbol(self) -> str:
        return self._symbol

    @property
    def cik(self) -> int:
        return self._service.resolve_cik(self._symbol)

    @property
    def submissions(self) -> dict[str, Any]:
        return self._service.get_submissions(self.cik)

    @property
    def sic(self) -> str | None:
        raw = self.submissions.get("sic")
        return str(raw).strip() if raw is not None and str(raw).strip() else None

    @property
    def facts(self) -> CompanyFacts:
        return self._service.get_company_facts(self.cik)

    def statement(
        self,
        statement_type: str = "income",
        *,
        period: str = "annual",
        basis: str = "latest",
        view: str = "standardized",
        limit: int | str | None = 8,
        as_of: date | datetime | str | None = None,
    ) -> StatementResult:
        """Load one Income Statement, Balance Sheet, or Cash Flow statement."""

        payload = self._service.load_view(
            self._symbol,
            statement=statement_type,
            period=period,
            basis=basis,
            view=view,
            limit=limit,
            as_of=_coerce_as_of(as_of),
        )
        return StatementResult(payload)

    def income_statement(
        self,
        *,
        period: str = "annual",
        basis: str = "latest",
        view: str = "standardized",
        limit: int | str | None = 8,
        as_of: date | datetime | str | None = None,
    ) -> StatementResult:
        return self.statement(
            "income",
            period=period,
            basis=basis,
            view=view,
            limit=limit,
            as_of=as_of,
        )

    def balance_sheet(
        self,
        *,
        period: str = "annual",
        basis: str = "latest",
        view: str = "standardized",
        limit: int | str | None = 8,
        as_of: date | datetime | str | None = None,
    ) -> StatementResult:
        return self.statement(
            "balance",
            period=period,
            basis=basis,
            view=view,
            limit=limit,
            as_of=as_of,
        )

    def cash_flow(
        self,
        *,
        period: str = "annual",
        basis: str = "latest",
        view: str = "standardized",
        limit: int | str | None = 8,
        as_of: date | datetime | str | None = None,
    ) -> StatementResult:
        return self.statement(
            "cashflow",
            period=period,
            basis=basis,
            view=view,
            limit=limit,
            as_of=as_of,
        )

    def financials(
        self,
        *,
        period: str = "annual",
        basis: str = "latest",
        view: str = "standardized",
        limit: int | str | None = 8,
        as_of: date | datetime | str | None = None,
    ) -> dict[str, StatementResult]:
        """Return ``{'income': ..., 'balance': ..., 'cashflow': ...}`` in one call."""

        return {
            stmt: self.statement(
                stmt,
                period=period,
                basis=basis,
                view=view,
                limit=limit,
                as_of=as_of,
            )
            for stmt in ("income", "balance", "cashflow")
        }

    def view(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        open_browser: bool = True,
        as_of: date | datetime | str | None = None,
        theme: str = "terminal",
    ) -> None:
        """Launch the local interactive Pythia XBRL web viewer preloaded to this ticker."""

        serve_viewer(
            self._symbol,
            host=host,
            port=port,
            cache_dir=self._service.cache_dir,
            default_as_of=_coerce_as_of(as_of),
            default_theme=theme,
            open_browser=open_browser,
            allow_network=self._service.allow_network,
            user_agent=self._service._user_agent,  # noqa: SLF001
        )

    def __repr__(self) -> str:
        mode = "offline" if not self._service.allow_network else "live+cache"
        return f"Ticker({self._symbol!r}, mode={mode!r})"
