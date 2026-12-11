"""CSV and XLSX financial statement exporters with cell-level XBRL provenance."""

from __future__ import annotations

import base64
import csv
import functools
import importlib.resources
import io
import json
from collections.abc import Iterable, Mapping
from typing import Any

_VALID_WIDGET_THEMES = frozenset({"terminal", "slate", "broadsheet"})


@functools.lru_cache(maxsize=1)
def _pythia_logo_data_uri() -> str:
    try:
        raw = importlib.resources.files("pythia_xbrl").joinpath("pythia_logo.png").read_bytes()
    except OSError:
        return ""
    encoded = base64.b64encode(raw).decode("ascii")
    return f"data:image/png;base64,{encoded}"

EXPORT_COLUMNS: tuple[str, ...] = (
    "symbol",
    "statement",
    "period_type",
    "basis",
    "section",
    "line",
    "label",
    "row_kind",
    "period_end",
    "period_label",
    "value",
    "unit",
    "source",
    "concept",
    "is_custom_extension",
    "accession",
    "filed",
    "derivation",
    "source_tier",
    "restated",
    "as_reported_value",
    "latest_value",
    "sec_filing_url",
)


def _to_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _iter_export_records(view: Mapping[str, Any]) -> Iterable[dict[str, Any]]:
    symbol = view.get("symbol")
    statement = view.get("statement")
    period_type = view.get("period_type")
    basis = view.get("basis") or "latest"
    periods = list(view.get("periods") or [])
    for row in view.get("rows") or []:
        cells = row.get("cells") or {}
        for period in periods:
            pe = str(period.get("period_end") or "")
            cell = cells.get(pe) or {}
            prov = cell.get("provenance") or {}
            yield {
                "symbol": symbol,
                "statement": statement,
                "period_type": period_type,
                "basis": basis,
                "section": row.get("section"),
                "line": row.get("line"),
                "label": row.get("label"),
                "row_kind": row.get("row_kind"),
                "period_end": pe,
                "period_label": period.get("label"),
                "value": cell.get("value"),
                "unit": cell.get("unit"),
                "source": cell.get("source"),
                "concept": prov.get("concept") or cell.get("concept"),
                "is_custom_extension": prov.get("is_custom_extension"),
                "accession": prov.get("accession") or cell.get("accession"),
                "filed": prov.get("filed") or cell.get("filed"),
                "derivation": prov.get("derivation") or cell.get("derivation"),
                "source_tier": prov.get("source_tier") or cell.get("source_tier"),
                "restated": cell.get("restated"),
                "as_reported_value": cell.get("as_reported_value"),
                "latest_value": cell.get("latest_value"),
                "sec_filing_url": prov.get("sec_filing_url"),
            }


def export_statement_csv(view: Mapping[str, Any]) -> str:
    """Export the visible statement and per-cell provenance columns as UTF-8 CSV."""

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=EXPORT_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for record in _iter_export_records(view):
        writer.writerow(record)
    return buf.getvalue()


def export_statement_xlsx(view: Mapping[str, Any]) -> bytes:
    """Export a 2-sheet XLSX workbook: formatted Statement plus flat Provenance audit."""

    try:
        import xlsxwriter
    except ImportError as exc:
        raise ImportError(
            'XLSX export requires xlsxwriter; install with `pip install "pythia-xbrl[excel]"`.'
        ) from exc

    buf = io.BytesIO()
    workbook = xlsxwriter.Workbook(buf, {"in_memory": True})

    bold_fmt = workbook.add_format({"bold": True})
    section_fmt = workbook.add_format({"bold": True, "bg_color": "#EEF2F6"})
    indent_fmt = workbook.add_format({"indent": 1})
    num_fmt = workbook.add_format({"num_format": "#,##0"})
    num_bold_fmt = workbook.add_format({"num_format": "#,##0", "bold": True})
    eps_fmt = workbook.add_format({"num_format": "#,##0.00"})

    stmt_ws = workbook.add_worksheet("Statement")
    periods = list(view.get("periods") or [])
    stmt_ws.write(
        0,
        0,
        f"{view.get('symbol')} - {str(view.get('statement') or '').title()}",
        bold_fmt,
    )
    stmt_ws.write(
        0,
        1,
        f"View: {view.get('view_mode')} | Period: {view.get('period_type')} | Basis: {view.get('basis') or 'latest'}",
    )

    stmt_ws.write(2, 0, "Line Item", bold_fmt)
    stmt_ws.write(2, 1, "Unit", bold_fmt)
    for col_idx, period in enumerate(periods, start=2):
        header = f"{period.get('label')} ({period.get('period_end')})"
        stmt_ws.write(2, col_idx, header, bold_fmt)

    row_cursor = 3
    last_section: str | None = None
    for row in view.get("rows") or []:
        section = str(row.get("section") or "")
        if section and section != last_section:
            stmt_ws.write(row_cursor, 0, section, section_fmt)
            row_cursor += 1
            last_section = section

        row_kind = row.get("row_kind")
        is_summary = row_kind in {"subtotal", "total"}
        label_fmt = (
            bold_fmt
            if is_summary
            else (indent_fmt if int(row.get("depth") or 0) > 0 else None)
        )
        stmt_ws.write(row_cursor, 0, str(row.get("label") or row.get("line") or ""), label_fmt)
        stmt_ws.write(row_cursor, 1, str(row.get("unit") or ""))

        cells = row.get("cells") or {}
        for col_idx, period in enumerate(periods, start=2):
            pe = str(period.get("period_end") or "")
            val = _to_float((cells.get(pe) or {}).get("value"))
            if val is not None:
                val_fmt = (
                    eps_fmt
                    if row.get("unit")
                    and "shares" in str(row.get("unit"))
                    and row_kind == "per_share"
                    else (num_bold_fmt if is_summary else num_fmt)
                )
                stmt_ws.write_number(row_cursor, col_idx, val, val_fmt)
            else:
                stmt_ws.write(row_cursor, col_idx, "")
        row_cursor += 1

    stmt_ws.set_column(0, 0, 36)
    stmt_ws.set_column(1, 1, 12)
    if periods:
        stmt_ws.set_column(2, 1 + len(periods), 18)

    prov_ws = workbook.add_worksheet("Provenance")
    for col_idx, col_name in enumerate(EXPORT_COLUMNS):
        prov_ws.write(0, col_idx, col_name, bold_fmt)
    for row_idx, record in enumerate(_iter_export_records(view), start=1):
        for col_idx, col_name in enumerate(EXPORT_COLUMNS):
            value = record.get(col_name)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                prov_ws.write_number(row_idx, col_idx, float(value))
            elif value is None:
                prov_ws.write(row_idx, col_idx, "")
            else:
                prov_ws.write(row_idx, col_idx, str(value))

    workbook.close()
    return buf.getvalue()


def _currency_prefix(unit: str) -> str:
    if unit in {"USD", "USD/shares"}:
        return "$"
    if unit in {"EUR", "EUR/shares"}:
        return "€"
    if unit in {"GBP", "GBP/shares"}:
        return "£"
    return ""


def _format_markdown_value(
    value: Any,
    unit: str,
    row_kind: str,
    sign: str,
) -> str:
    num = _to_float(value)
    if num is None:
        return "—"
    abs_val = abs(num)
    neg_display = (
        (num != 0)
        if sign == "outflow"
        else (num > 0 if sign == "expense" else num < 0)
    )
    prefix = _currency_prefix(unit)
    if row_kind == "per_share" or str(unit).endswith("/shares"):
        text = f"{prefix}{abs_val:,.2f}"
        return f"({text})" if num < 0 else text
    if unit == "shares":
        if abs_val >= 1_000_000:
            sign_ch = "-" if num < 0 else ""
            return f"{sign_ch}{abs_val / 1_000_000:,.1f}M"
        return f"{num:,.0f}"
    if abs_val >= 1_000_000:
        body = f"{prefix}{round(abs_val / 1_000_000):,}M"
    else:
        body = f"{prefix}{abs_val:,.0f}"
    return f"({body})" if neg_display else body


def export_statement_markdown(view: Mapping[str, Any]) -> str:
    """Render a GFM Markdown financial statement table with SEC provenance footer."""

    symbol = str(view.get("symbol") or "").strip() or "UNKNOWN"
    stmt = str(view.get("statement") or "statement").title()
    view_mode = str(view.get("view_mode") or "standardized")
    period_type = str(view.get("period_type") or "annual")
    currency = str(view.get("currency") or "USD")
    periods = list(view.get("periods") or [])
    rows = list(view.get("rows") or [])
    tsum = view.get("tie_out_summary") or {}
    ssum = view.get("source_summary") or {}

    descriptor = (
        view.get("as_filed_report_name")
        if view_mode == "as_filed" and view.get("as_filed_report_name")
        else f"template:{view.get('statement_template') or 'standard'}"
    )
    lines = [
        f"### {symbol} — {stmt} ({view_mode}, {period_type}, {currency})",
        "",
        (
            f"**{descriptor}** | SEC XBRL cells: `{ssum.get('xbrl', 0)}` | "
            f"Unresolved: `{ssum.get('unresolved', 0)}` | "
            f"Tie-outs: `{tsum.get('passed', 0)} passed`, `{tsum.get('variance', 0)} variance`"
        ),
        "",
    ]

    if not periods or not rows:
        note = view.get("basis_note") or "No statement rows available."
        lines.append(f"*{note}*")
        return "\n".join(lines) + "\n"

    header = ["Line Item", *(f"{p.get('label')}{'*' if p.get('restated') else ''}" for p in periods)]
    align = ["---", *(":---:"[1:] for _ in periods)]
    lines.append("| " + " | ".join(header) + " |")
    lines.append("| " + " | ".join(align) + " |")

    accessions: list[str] = []
    seen_acc: set[str] = set()
    last_section = ""
    for row in rows:
        section = str(row.get("section") or "")
        if section and section != last_section:
            blanks = [" " for _ in periods]
            lines.append("| " + " | ".join([f"**{section}**", *blanks]) + " |")
            last_section = section

        depth = min(2, int(row.get("depth") or 0))
        indent = "\u00a0\u00a0" * depth
        label = str(row.get("label") or row.get("line") or "")
        is_summary = row.get("row_kind") in {"subtotal", "total"}
        label_cell = f"{indent}**{label}**" if is_summary else f"{indent}{label}"

        cells = row.get("cells") or {}
        row_vals: list[str] = []
        for per in periods:
            pe = str(per.get("period_end") or "")
            cell = cells.get(pe) or {}
            prov = cell.get("provenance") or {}
            acc = prov.get("accession") or cell.get("accession")
            if acc and acc not in seen_acc:
                seen_acc.add(str(acc))
                accessions.append(str(acc))
            txt = _format_markdown_value(
                cell.get("value"),
                str(row.get("unit") or currency),
                str(row.get("row_kind") or "line"),
                str(row.get("sign") or "normal"),
            )
            if cell.get("restated"):
                txt = f"{txt}*"
            row_vals.append(f"**{txt}**" if is_summary else txt)
        lines.append("| " + " | ".join([label_cell, *row_vals]) + " |")

    if accessions:
        sample_acc = ", ".join(accessions[:5])
        suffix = f" (+{len(accessions) - 5} more)" if len(accessions) > 5 else ""
        lines.extend(["", f"SEC EDGAR Accessions: `{sample_acc}`{suffix}"])
    return "\n".join(lines) + "\n"


_EMBED_CSS = """
.py-xbrl-embed,
.py-xbrl-embed[data-theme="terminal"] {
  color-scheme: dark;
  --pa-bg: #080d16;
  --pa-surface: #101827;
  --pa-surface-soft: #0c1320;
  --pa-surface-raised: #152030;
  --pa-border: #1f2a3a;
  --pa-hairline: #1a2434;
  --pa-ink-strong: #f8fafc;
  --pa-ink-body: #dbe4f0;
  --pa-ink-muted: #a6b6cc;
  --pa-ink-faint: #8b9bb4;
  --pa-accent: #38bdf8;
  --pa-accent-soft: #7dd3fc;
  --pa-positive: #4ade80;
  --pa-negative: #fb7185;
  --pa-warning: #fbbf24;
  --pa-violet: #a78bfa;
  --pa-accent-tint: rgba(56, 189, 248, 0.14);
  --pa-accent-border: rgba(56, 189, 248, 0.34);
  --pa-subtotal-bg: rgba(56, 189, 248, 0.05);
  --pa-total-bg: rgba(56, 189, 248, 0.10);
  --pa-section-bg: rgba(148, 163, 184, 0.07);
  --pa-hover-bg: rgba(56, 189, 248, 0.08);
  --pa-positive-tint: rgba(74, 222, 128, 0.12);
  --pa-negative-tint: rgba(251, 113, 133, 0.14);
  --pa-restated-tint: rgba(167, 139, 250, 0.12);
  --pa-font-display: "IBM Plex Sans", "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
  --pa-font-sans: "IBM Plex Sans", "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
  --pa-font-mono: "IBM Plex Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}
.py-xbrl-embed[data-theme="slate"] {
  color-scheme: dark;
  --pa-bg: #15171c;
  --pa-surface: #1d2027;
  --pa-surface-soft: #191b21;
  --pa-surface-raised: #232730;
  --pa-border: #2c313b;
  --pa-hairline: #23272f;
  --pa-ink-strong: #f2f1ee;
  --pa-ink-body: #d2d4dc;
  --pa-ink-muted: #a6aab5;
  --pa-ink-faint: #979ca8;
  --pa-accent: #c8a2f0;
  --pa-accent-soft: #d6bbf6;
  --pa-positive: #34d27b;
  --pa-negative: #f58a9e;
  --pa-warning: #f5c264;
  --pa-violet: #c8a2f0;
  --pa-accent-tint: rgba(200, 162, 240, 0.16);
  --pa-accent-border: rgba(200, 162, 240, 0.36);
  --pa-subtotal-bg: rgba(200, 162, 240, 0.05);
  --pa-total-bg: rgba(200, 162, 240, 0.11);
  --pa-section-bg: rgba(195, 198, 205, 0.07);
  --pa-hover-bg: rgba(200, 162, 240, 0.09);
  --pa-positive-tint: rgba(52, 210, 123, 0.12);
  --pa-negative-tint: rgba(245, 138, 158, 0.14);
  --pa-restated-tint: rgba(200, 162, 240, 0.14);
  --pa-font-display: "Space Grotesk", "IBM Plex Sans", -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
}
.py-xbrl-embed[data-theme="broadsheet"] {
  color-scheme: light;
  --pa-bg: #f2eee6;
  --pa-surface: #fbf9f4;
  --pa-surface-soft: #f7f1e7;
  --pa-surface-raised: #ffffff;
  --pa-border: #dbd2c1;
  --pa-hairline: #e4ddd0;
  --pa-ink-strong: #1a2230;
  --pa-ink-body: #2e3744;
  --pa-ink-muted: #4b5563;
  --pa-ink-faint: #596270;
  --pa-accent: #1f6fe0;
  --pa-accent-soft: #1553b0;
  --pa-positive: #0d7445;
  --pa-negative: #b52a40;
  --pa-warning: #8a4f04;
  --pa-violet: #6d28d9;
  --pa-accent-tint: rgba(31, 111, 224, 0.11);
  --pa-accent-border: rgba(31, 111, 224, 0.32);
  --pa-subtotal-bg: rgba(31, 111, 224, 0.045);
  --pa-total-bg: rgba(31, 111, 224, 0.085);
  --pa-section-bg: rgba(26, 34, 48, 0.055);
  --pa-hover-bg: rgba(31, 111, 224, 0.07);
  --pa-positive-tint: rgba(13, 116, 69, 0.10);
  --pa-negative-tint: rgba(181, 42, 64, 0.11);
  --pa-restated-tint: rgba(109, 40, 217, 0.09);
  --pa-font-display: Georgia, "Times New Roman", serif;
}
.py-xbrl-embed {
  font-family: var(--pa-font-sans);
  font-size: 13px;
  line-height: 1.45;
  color: var(--pa-ink-body);
  background: var(--pa-surface);
  border: 1px solid var(--pa-border);
  border-radius: 12px;
  padding: 15px 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  box-sizing: border-box;
}
.py-xbrl-embed *, .py-xbrl-embed *::before, .py-xbrl-embed *::after { box-sizing: border-box; }
.py-xbrl-embed-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; }
.py-xbrl-embed-brand { display: flex; align-items: center; gap: 10px; }
.py-xbrl-embed-logo { width: 32px; height: 32px; padding: 3px; border-radius: 8px; background: #ffffff; border: 1px solid var(--pa-border); object-fit: contain; flex: none; }
.py-xbrl-embed-title { margin: 0; font-family: var(--pa-font-display); font-size: 15px; font-weight: 700; color: var(--pa-ink-strong); }
.py-xbrl-embed-sub { margin: 2px 0 0; font-size: 12px; color: var(--pa-ink-muted); }
.py-xbrl-embed-themes { display: inline-flex; border: 1px solid var(--pa-border); border-radius: 7px; background: var(--pa-surface-soft); padding: 2px; gap: 2px; }
.py-xbrl-embed-tbtn { appearance: none; border: none; background: transparent; color: var(--pa-ink-muted); font-size: 11px; font-weight: 600; padding: 3px 8px; border-radius: 5px; cursor: pointer; }
.py-xbrl-embed-tbtn:hover { color: var(--pa-ink-strong); }
.py-xbrl-embed-tbtn.is-active { background: var(--pa-surface-raised); color: var(--pa-accent); box-shadow: inset 0 0 0 1px var(--pa-accent-border); }
.py-xbrl-embed-strip { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 7px 10px; border-radius: 8px; background: var(--pa-surface-soft); border: 1px solid var(--pa-hairline); }
.py-xbrl-embed-badges { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; }
.py-xbrl-embed .eb-badge { display: inline-flex; align-items: center; gap: 5px; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; border: 1px solid transparent; }
.py-xbrl-embed .eb-badge.is-xbrl { background: var(--pa-accent-tint); color: var(--pa-accent-soft); border-color: var(--pa-accent-border); }
.py-xbrl-embed .eb-badge.is-unresolved { background: var(--pa-section-bg); color: var(--pa-ink-muted); border-color: var(--pa-border); }
.py-xbrl-embed .eb-badge.is-restated { background: var(--pa-restated-tint); color: var(--pa-violet); border-color: rgba(167, 139, 250, 0.34); }
.py-xbrl-embed .eb-badge.is-custom { background: var(--pa-positive-tint); color: var(--pa-positive); border-color: rgba(74, 222, 128, 0.3); }
.py-xbrl-embed .eb-badge.is-tpl { background: var(--pa-section-bg); color: var(--pa-ink-body); border-color: var(--pa-border); font-family: var(--pa-font-mono); }
.py-xbrl-embed .eb-tie-btn { appearance: none; border: 1px solid transparent; padding: 3px 10px; border-radius: 999px; font-size: 11px; font-weight: 600; cursor: pointer; }
.py-xbrl-embed .eb-tie-btn.is-pass { background: var(--pa-positive-tint); border-color: var(--pa-positive); color: var(--pa-positive); }
.py-xbrl-embed .eb-tie-btn.is-variance { background: var(--pa-negative-tint); border-color: var(--pa-negative); color: var(--pa-negative); }
.py-xbrl-embed .eb-tie-btn.is-neutral { background: var(--pa-section-bg); border-color: var(--pa-border); color: var(--pa-ink-muted); }
.py-xbrl-embed .eb-tie-drawer { border: 1px solid var(--pa-border); border-radius: 8px; background: var(--pa-surface-soft); padding: 9px 11px; overflow-x: auto; }
.py-xbrl-embed .eb-tie-drawer table { width: 100%; border-collapse: collapse; font-size: 11px; font-variant-numeric: tabular-nums; }
.py-xbrl-embed .eb-tie-drawer th, .py-xbrl-embed .eb-tie-drawer td { padding: 4px 7px; border-bottom: 1px solid var(--pa-hairline); text-align: left; white-space: nowrap; }
.py-xbrl-embed .eb-tie-drawer th.num, .py-xbrl-embed .eb-tie-drawer td.num { text-align: right; font-family: var(--pa-font-mono); }
.py-xbrl-embed .eb-work { display: grid; grid-template-columns: minmax(0, 1fr) 290px; gap: 12px; align-items: start; }
@media (max-width: 980px) { .py-xbrl-embed .eb-work { grid-template-columns: minmax(0, 1fr); } }
.py-xbrl-embed .eb-twrap { overflow-x: auto; border: 1px solid var(--pa-border); border-radius: 9px; background: var(--pa-surface); }
.py-xbrl-embed .eb-tbl { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; font-size: 12.5px; }
.py-xbrl-embed .eb-tbl th, .py-xbrl-embed .eb-tbl td { padding: 7px 9px; border-bottom: 1px solid var(--pa-hairline); white-space: nowrap; }
.py-xbrl-embed .eb-tbl thead th { text-align: right; font-size: 11px; font-weight: 600; color: var(--pa-ink-muted); background: var(--pa-surface-soft); }
.py-xbrl-embed .eb-tbl thead th:first-child, .py-xbrl-embed .eb-tbl td.eb-line { position: sticky; left: 0; z-index: 2; text-align: left; background: inherit; }
.py-xbrl-embed .eb-tbl thead th:first-child { background: var(--pa-surface-soft); min-width: 210px; }
.py-xbrl-embed .eb-sec td { background: var(--pa-section-bg); font-size: 10.5px; font-weight: 700; letter-spacing: 0.04em; text-transform: uppercase; color: var(--pa-ink-muted); padding: 5px 9px; }
.py-xbrl-embed .eb-row { background: var(--pa-surface); }
.py-xbrl-embed .eb-row.is-subtotal { background: var(--pa-subtotal-bg); font-weight: 600; }
.py-xbrl-embed .eb-row.is-total { background: var(--pa-total-bg); font-weight: 700; }
.py-xbrl-embed .eb-lbl { color: var(--pa-ink-strong); }
.py-xbrl-embed .eb-lbl.d1 { padding-left: 14px; color: var(--pa-ink-body); }
.py-xbrl-embed .eb-lbl.d2 { padding-left: 26px; color: var(--pa-ink-muted); }
.py-xbrl-embed .eb-ctd { text-align: right; padding: 2px 3px !important; }
.py-xbrl-embed .eb-cbtn { appearance: none; width: 100%; border: 1px solid transparent; background: transparent; color: var(--pa-ink-strong); font: inherit; font-variant-numeric: tabular-nums; text-align: right; padding: 4px 6px; border-radius: 5px; cursor: pointer; display: inline-flex; align-items: center; justify-content: flex-end; gap: 5px; }
.py-xbrl-embed .eb-cbtn:hover { background: var(--pa-hover-bg); }
.py-xbrl-embed .eb-cbtn.is-selected { border-color: var(--pa-accent); background: var(--pa-accent-tint); }
.py-xbrl-embed .eb-cbtn.is-unresolved { color: var(--pa-ink-faint); }
.py-xbrl-embed .eb-dot { width: 5px; height: 5px; border-radius: 999px; flex: none; }
.py-xbrl-embed .eb-dot.is-xbrl { background: var(--pa-accent); }
.py-xbrl-embed .eb-dot.is-unresolved { background: var(--pa-ink-faint); }
.py-xbrl-embed .eb-insp { border: 1px solid var(--pa-border); border-radius: 9px; background: var(--pa-surface-soft); padding: 11px 12px; display: flex; flex-direction: column; gap: 8px; }
.py-xbrl-embed .eb-insp h4 { margin: 0; font-size: 13px; font-weight: 600; color: var(--pa-ink-strong); }
.py-xbrl-embed .eb-ival { font-size: 18px; font-weight: 700; font-variant-numeric: tabular-nums; color: var(--pa-ink-strong); }
.py-xbrl-embed .eb-dl { margin: 0; display: flex; flex-direction: column; gap: 6px; }
.py-xbrl-embed .eb-dl dt { font-size: 10.5px; color: var(--pa-ink-muted); }
.py-xbrl-embed .eb-dl dd { margin: 1px 0 0; font-size: 11.5px; color: var(--pa-ink-body); font-family: var(--pa-font-mono); word-break: break-word; }
.py-xbrl-embed .eb-rbox { padding: 7px 9px; border-radius: 7px; background: var(--pa-restated-tint); border: 1px solid rgba(167, 139, 250, 0.28); font-size: 11.5px; display: flex; flex-direction: column; gap: 2px; }
.py-xbrl-embed .eb-slink { display: inline-flex; align-items: center; justify-content: center; gap: 5px; padding: 6px 9px; border-radius: 6px; border: 1px solid var(--pa-accent-border); background: var(--pa-accent-tint); color: var(--pa-accent-soft); font-size: 11.5px; font-weight: 600; text-decoration: none; }
.py-xbrl-embed-foot { display: flex; justify-content: space-between; align-items: center; font-size: 11px; color: var(--pa-ink-faint); }
.py-xbrl-embed-foot a { color: var(--pa-accent-soft); text-decoration: none; }
"""

_EMBED_JS = """
(function (root) {
  if (!root) return;
  var payloadEl = root.querySelector("script.eb-payload");
  if (!payloadEl) return;
  var payload = JSON.parse(payloadEl.textContent || "{}");
  var state = { selected: null, showTieOuts: false };

  function esc(v) {
    return String(v ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }
  function cpfx(u) { return (u === "USD" || u === "USD/shares") ? "$" : ((u === "EUR" || u === "EUR/shares") ? "\\u20AC" : ((u === "GBP" || u === "GBP/shares") ? "\\u00A3" : "")); }
  function fmtVal(v, u, rk, sg) {
    if (v === null || v === undefined || !Number.isFinite(Number(v))) return "\\u2014";
    var n = Number(v), a = Math.abs(n), neg = sg === "outflow" ? (n !== 0) : (sg === "expense" ? n > 0 : n < 0);
    if (rk === "per_share" || String(u || "").endsWith("/shares")) {
      var t = cpfx(u) + a.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
      return n < 0 ? "(" + t + ")" : t;
    }
    if (u === "shares") {
      return a >= 1e6 ? (n < 0 ? "-" : "") + (a / 1e6).toLocaleString("en-US", { maximumFractionDigits: 1 }) + "M" : n.toLocaleString("en-US", { maximumFractionDigits: 0 });
    }
    var body = a >= 1e6 ? cpfx(u) + Math.round(a / 1e6).toLocaleString("en-US") + "M" : cpfx(u) + a.toLocaleString("en-US", { maximumFractionDigits: 0 });
    return neg ? "(" + body + ")" : body;
  }
  function fmtExact(v, u) {
    if (v === null || v === undefined || !Number.isFinite(Number(v))) return "\\u2014";
    var ps = String(u || "").endsWith("/shares");
    var f = Number(v).toLocaleString("en-US", { minimumFractionDigits: ps ? 2 : 0, maximumFractionDigits: ps ? 4 : 0 });
    return u ? f + " " + u : f;
  }

  var thead = root.querySelector(".eb-thead"), tbody = root.querySelector(".eb-tbody");
  var insp = root.querySelector(".eb-insp"), tieBtn = root.querySelector(".eb-tie-btn");
  var tieDrawer = root.querySelector(".eb-tie-drawer");

  function renderInspector(key) {
    if (!insp) return;
    if (!key) { insp.innerHTML = "<div class='py-xbrl-embed-sub'>Select any cell to inspect SEC XBRL provenance.</div>"; return; }
    var row = (payload.rows || []).find(function (r) { return r.line === key.line; });
    var per = (payload.periods || []).find(function (p) { return p.period_end === key.pe; });
    var cell = row && row.cells ? row.cells[key.pe] : null;
    if (!row || !per || !cell) return;
    var prov = cell.provenance || {}, isX = cell.source === "xbrl";
    var pills = [];
    if (prov.is_custom_extension) pills.push("<span class='eb-badge is-custom'>Custom Extension</span>");
    if (cell.restated) pills.push("<span class='eb-badge is-restated'>Restated</span>");
    var rBox = "";
    if (cell.restated) {
      rBox = "<div class='eb-rbox'><strong>Restatement Comparison</strong>"
        + "<span>As reported (" + esc(prov.as_reported_filed || "\\u2014") + "): " + esc(fmtExact(cell.as_reported_value, cell.unit)) + "</span>"
        + "<span>Latest (" + esc(prov.latest_filed || "\\u2014") + "): " + esc(fmtExact(cell.latest_value, cell.unit)) + "</span></div>";
    }
    var sLink = prov.sec_filing_url ? "<a class='eb-slink' href='" + esc(prov.sec_filing_url) + "' target='_blank' rel='noopener noreferrer'>Open SEC Filing &#8599;</a>" : "";
    insp.innerHTML = "<div><div style='display:flex;justify-content:space-between;gap:6px;align-items:center'><h4>" + esc(row.label) + "</h4><span class='eb-badge " + (isX ? "is-xbrl" : "is-unresolved") + "'>" + (isX ? "SEC XBRL" : "Unresolved") + "</span></div>"
      + "<div class='py-xbrl-embed-sub'>" + esc(per.label) + " (" + esc(per.period_end) + ")</div>"
      + "<div class='eb-ival'>" + esc(fmtExact(cell.value, cell.unit)) + "</div></div>"
      + (pills.length ? "<div style='display:flex;gap:5px;flex-wrap:wrap'>" + pills.join("") + "</div>" : "")
      + "<dl class='eb-dl'>"
      + "<div><dt>XBRL Concept</dt><dd>" + esc(prov.concept || cell.concept || "None") + "</dd></div>"
      + "<div><dt>Derivation</dt><dd>" + esc(prov.derivation_label || cell.derivation || "\\u2014") + "</dd></div>"
      + "<div><dt>Accession</dt><dd>" + esc(prov.accession || cell.accession || "\\u2014") + "</dd></div>"
      + "<div><dt>Filed Date</dt><dd>" + esc(prov.filed || cell.filed || "\\u2014") + "</dd></div></dl>"
      + rBox + sLink;
  }

  var periods = payload.periods || [], rows = payload.rows || [];
  if (thead && periods.length && rows.length) {
    thead.innerHTML = "<tr><th scope='col'>Line Item</th>" + periods.map(function (p) {
      return "<th scope='col'><div>" + esc(p.label) + (p.restated ? " *" : "") + "</div><div style='font-size:10px;opacity:.7'>" + esc(p.period_end) + "</div></th>";
    }).join("") + "</tr>";
    var firstPe = periods[0].period_end;
    var firstPop = rows.find(function (r) { return r.cells && r.cells[firstPe] && r.cells[firstPe].value !== null; }) || rows[0];
    state.selected = { line: firstPop.line, pe: firstPe };

    var lastSec = "", parts = [];
    rows.forEach(function (row, rIdx) {
      if (row.section && row.section !== lastSec) {
        parts.push("<tr class='eb-sec'><td colspan='" + (periods.length + 1) + "'>" + esc(row.section) + "</td></tr>");
        lastSec = row.section;
      }
      var tone = row.row_kind === "total" ? "is-total" : (row.row_kind === "subtotal" ? "is-subtotal" : "");
      var dCls = "d" + Math.min(2, Number(row.depth || 0));
      var tds = periods.map(function (p, cIdx) {
        var c = row.cells ? row.cells[p.period_end] : null;
        var src = (c && c.source === "xbrl") ? "is-xbrl" : "is-unresolved";
        var sel = state.selected.line === row.line && state.selected.pe === p.period_end;
        return "<td class='eb-ctd'><button type='button' class='eb-cbtn " + src + (sel ? " is-selected" : "") + "' data-line='" + esc(row.line) + "' data-pe='" + esc(p.period_end) + "' data-r='" + rIdx + "' data-c='" + cIdx + "'><span class='eb-dot " + src + "'></span><span>" + esc(fmtVal(c ? c.value : null, row.unit, row.row_kind, row.sign)) + "</span></button></td>";
      }).join("");
      parts.push("<tr class='eb-row " + tone + "'><td class='eb-line'><span class='eb-lbl " + dCls + "'>" + esc(row.label) + "</span></td>" + tds + "</tr>");
    });
    tbody.innerHTML = parts.join("");
    renderInspector(state.selected);

    tbody.addEventListener("click", function (e) {
      var btn = e.target.closest("button[data-line][data-pe]");
      if (!btn) return;
      state.selected = { line: btn.dataset.line, pe: btn.dataset.pe };
      root.querySelectorAll(".eb-cbtn.is-selected").forEach(function (b) { b.classList.remove("is-selected"); });
      btn.classList.add("is-selected");
      renderInspector(state.selected);
    });
    tbody.addEventListener("keydown", function (e) {
      var btn = e.target.closest("button[data-r][data-c]");
      if (!btn) return;
      var dr = e.key === "ArrowUp" ? -1 : (e.key === "ArrowDown" ? 1 : 0);
      var dc = e.key === "ArrowLeft" ? -1 : (e.key === "ArrowRight" ? 1 : 0);
      if (!dr && !dc) return;
      e.preventDefault();
      var next = tbody.querySelector("button[data-r='" + (Number(btn.dataset.r) + dr) + "'][data-c='" + (Number(btn.dataset.c) + dc) + "']");
      if (next) { next.focus(); next.click(); }
    });
  }

  var themeWrap = root.querySelector(".py-xbrl-embed-themes");
  if (themeWrap) {
    themeWrap.addEventListener("click", function (e) {
      var btn = e.target.closest("button[data-theme]");
      if (!btn) return;
      var t = btn.dataset.theme;
      root.setAttribute("data-theme", t);
      themeWrap.querySelectorAll("button[data-theme]").forEach(function (b) {
        b.classList.toggle("is-active", b.dataset.theme === t);
      });
      if (document.body && root.parentElement === document.body) {
        document.body.style.background = t === "broadsheet" ? "#f2eee6" : (t === "slate" ? "#15171c" : "#080d16");
      }
    });
  }

  if (tieBtn && tieDrawer) {
    tieBtn.addEventListener("click", function () {
      state.showTieOuts = !state.showTieOuts;
      var checks = payload.tie_outs || [];
      if (!state.showTieOuts || !checks.length) { tieDrawer.hidden = true; tieDrawer.innerHTML = ""; return; }
      tieDrawer.hidden = false;
      tieDrawer.innerHTML = "<table><thead><tr><th>Period</th><th>Check</th><th class='num'>Expected</th><th class='num'>Actual</th><th class='num'>Variance</th><th>Status</th></tr></thead><tbody>"
        + checks.map(function (c) {
          return "<tr><td>" + esc(c.period_end) + "</td><td><code>" + esc(c.check) + "</code></td><td class='num'>" + esc(fmtExact(c.expected, payload.currency)) + "</td><td class='num'>" + esc(fmtExact(c.actual, payload.currency)) + "</td><td class='num'>" + esc(fmtExact(c.variance, payload.currency)) + "</td><td>" + esc(c.status) + "</td></tr>";
        }).join("") + "</tbody></table>";
    });
  }
})(document.currentScript ? document.currentScript.previousElementSibling : null);
"""


def export_statement_html(
    view: Mapping[str, Any],
    *,
    standalone: bool = True,
    show_branding: bool = True,
    theme: str = "terminal",
) -> str:
    """Export a self-contained interactive Pythia statement widget (Terminal/Slate/Broadsheet)."""

    import html as html_lib

    theme_key = str(theme or "terminal").strip().lower()
    if theme_key not in _VALID_WIDGET_THEMES:
        raise ValueError(
            f"Unsupported theme {theme!r}; expected one of {sorted(_VALID_WIDGET_THEMES)}"
        )

    symbol = html_lib.escape(str(view.get("symbol") or "UNKNOWN"))
    stmt = html_lib.escape(str(view.get("statement") or "statement").title())
    view_mode = str(view.get("view_mode") or "standardized")
    currency = html_lib.escape(str(view.get("currency") or "USD"))
    lead = (
        f"As-Filed: {view.get('as_filed_report_name')}"
        if view_mode == "as_filed" and view.get("as_filed_report_name")
        else f"Standardized ({view.get('statement_template') or 'standard'})"
    )
    tpl_badge = (
        str(view.get("as_filed_accession") or "as-filed")
        if view_mode == "as_filed"
        else f"template:{view.get('statement_template') or 'standard'}"
    )
    ssum = view.get("source_summary") or {}
    tsum = view.get("tie_out_summary") or {}
    passed = int(tsum.get("passed") or 0)
    variance = int(tsum.get("variance") or 0)
    if variance > 0:
        tie_cls = "is-variance"
        tie_lbl = f"{variance} Variance{'s' if variance != 1 else ''}"
    elif passed > 0:
        tie_cls = "is-pass"
        tie_lbl = f"{passed} Tie-Out{'s' if passed != 1 else ''} Passed"
    else:
        tie_cls = "is-neutral"
        tie_lbl = "Tie-outs partial"

    restated_periods = sum(1 for p in (view.get("periods") or []) if p.get("restated"))
    restated_badge = (
        f"<span class='eb-badge is-restated'>Restated ({restated_periods})</span>"
        if restated_periods > 0
        else ""
    )
    logo_uri = _pythia_logo_data_uri()
    logo_html = (
        f"<img src='{logo_uri}' alt='Pythia Analytics' class='py-xbrl-embed-logo' />"
        if logo_uri
        else ""
    )
    theme_buttons = "".join(
        f"<button type='button' class='py-xbrl-embed-tbtn{' is-active' if t == theme_key else ''}' data-theme='{t}'>{t.title()}</button>"
        for t in ("terminal", "slate", "broadsheet")
    )
    safe_json = json.dumps(dict(view), allow_nan=False).replace("</", "<\\/")
    branding_html = (
        "<div class='py-xbrl-embed-foot'>"
        "<span>Powered by <code>pythia-xbrl</code> &middot; "
        "<a href='https://pythia-analytics.com' target='_blank' rel='noopener noreferrer'>Pythia Analytics</a></span>"
        "<span>Zero paid vendor fallbacks</span></div>"
        if show_branding
        else ""
    )
    widget = (
        f"<div class='py-xbrl-embed' data-theme='{theme_key}' data-pythia-xbrl-widget='1'>"
        f"<script type='application/json' class='eb-payload'>{safe_json}</script>"
        f"<div class='py-xbrl-embed-head'><div class='py-xbrl-embed-brand'>{logo_html}<div>"
        f"<h3 class='py-xbrl-embed-title'>{symbol} &mdash; {stmt}</h3>"
        f"<p class='py-xbrl-embed-sub'>{html_lib.escape(lead)} &middot; {currency} &middot; Values in millions</p>"
        f"</div></div><div class='py-xbrl-embed-themes' role='group' aria-label='Pythia colorway'>{theme_buttons}</div></div>"
        f"<div class='py-xbrl-embed-strip'>"
        f"<div class='py-xbrl-embed-badges'>"
        f"<span class='eb-badge is-xbrl'>XBRL ({int(ssum.get('xbrl') or 0)})</span>"
        f"<span class='eb-badge is-unresolved'>Unresolved ({int(ssum.get('unresolved') or 0)})</span>"
        f"{restated_badge}"
        f"<span class='eb-badge is-tpl'>{html_lib.escape(tpl_badge)}</span>"
        f"</div>"
        f"<button type='button' class='eb-tie-btn {tie_cls}'>{html_lib.escape(tie_lbl)} &#9662;</button>"
        f"</div>"
        f"<div class='eb-tie-drawer' hidden></div>"
        f"<div class='eb-work'>"
        f"<div class='eb-twrap'><table class='eb-tbl'><thead class='eb-thead'></thead><tbody class='eb-tbody'></tbody></table></div>"
        f"<aside class='eb-insp'></aside>"
        f"</div>"
        f"{branding_html}"
        f"</div>"
        f"<script>{_EMBED_JS}</script>"
    )
    if not standalone:
        return f"<style>{_EMBED_CSS}</style>{widget}"
    body_bg = "#f2eee6" if theme_key == "broadsheet" else ("#15171c" if theme_key == "slate" else "#080d16")
    return (
        "<!DOCTYPE html>\n<html lang='en'>\n<head>\n<meta charset='utf-8'>\n"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>\n"
        f"<title>{symbol} - {stmt} | pythia-xbrl</title>\n"
        f"<style>body{{margin:0;padding:18px;background:{body_bg};}}{_EMBED_CSS}</style>\n"
        f"</head>\n<body>\n{widget}\n</body>\n</html>\n"
    )
