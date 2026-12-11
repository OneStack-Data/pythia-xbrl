"""Native As-Filed (10-K / 10-Q linkbase) financial statement builder.

Renders a filer's actual SEC presentation hierarchy (``*_pre.xml``), labels
(``*_lab.xml``), calculation tie-outs (``*_cal.xml``), and custom extension
facts (``*_htm.xml``) directly from already-cached local SEC EDGAR artifacts
combined with ``companyfacts`` multi-year history. Makes zero live HTTP calls.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from pythia_xbrl.client import DEFAULT_CACHE_DIR as _SEC_CACHE_DIR
from pythia_xbrl.client import accession_nodash
from pythia_xbrl.facts import (
    CompanyFacts,
    XbrlFact,
    detect_reporting_currency,
)
from pythia_xbrl.linkbase import (
    STANDARD_INSTANCE_PREFIXES,
    CalculationArc,
    FilingReportEntry,
    PresentationArc,
    parse_calculation_linkbase,
    parse_filing_summary,
    parse_instance_custom_facts,
    parse_label_linkbase,
    parse_presentation_linkbase,
    select_statement_reports,
)
from pythia_xbrl.statements import cumulative_quarter_count, fiscal_year_label

logger = logging.getLogger(__name__)

_ANNUAL_FORMS = frozenset({"10-K", "10-K/A", "10-KT", "10-KT/A", "20-F", "20-F/A", "40-F", "40-F/A"})
_QUARTER_FORMS = frozenset({"10-Q", "10-Q/A", "10-QT", "10-QT/A"})
_STRUCTURAL_CONCEPT_SUFFIXES = (
    "Table",
    "Axis",
    "Domain",
    "Member",
    "LineItems",
)
_EXCLUDED_REPORT_KEYWORDS = (
    "parenthetical",
    "stockholders' equity",
    "shareholders' equity",
    "stockholders equity",
    "shareholders equity",
    "changes in equity",
    "changes in stockholders",
    "changes in shareholders",
    "deficit",
)


def _format_accession(raw_dir_name: str) -> str:
    cleaned = re.sub(r"[^0-9]", "", raw_dir_name)
    if len(cleaned) == 18:
        return f"{cleaned[:10]}-{cleaned[10:12]}-{cleaned[12:]}"
    return raw_dir_name


def _accession_sort_key(dir_path: Path) -> tuple[int, str]:
    digits = re.sub(r"[^0-9]", "", dir_path.name)
    if len(digits) == 18:
        return (int(digits[10:12]), digits)
    return (0, dir_path.name)


def _find_linkbase_file(filing_dir: Path, suffixes: tuple[str, ...]) -> Path | None:
    candidates = sorted(
        p
        for p in filing_dir.iterdir()
        if p.is_file() and any(p.name.lower().endswith(sfx) for sfx in suffixes)
    )
    return candidates[0] if candidates else None


def _find_embedded_xsd_linkbase(filing_dir: Path, marker: str) -> Path | None:
    """Locate a 2026+ XBRL schema ``*.xsd`` carrying embedded linkbase elements."""

    candidates = sorted(
        p for p in filing_dir.iterdir() if p.is_file() and p.name.lower().endswith(".xsd")
    )
    for cand in candidates:
        try:
            text = cand.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if marker in text:
            return cand
    return None


def _filing_has_statements(filing_dir: Path) -> bool:
    """Return True when ``FilingSummary.xml`` declares at least one primary statement."""

    fs_path = filing_dir / "FilingSummary.xml"
    if not fs_path.is_file():
        return False
    try:
        reports = parse_filing_summary(fs_path.read_text(encoding="utf-8", errors="ignore"))
        return bool(select_statement_reports(reports))
    except Exception:
        return False


def find_cached_filing_dir(
    cik: int | None,
    cache_dir: Path = _SEC_CACHE_DIR,
) -> tuple[Path | None, str | None]:
    """Return ``(filing_dir, formatted_accession)`` for the newest cached filing linkbase."""

    if cik is None or int(cik) <= 0:
        return None, None
    cik_dir = cache_dir / "filings" / f"CIK{int(cik):010d}"
    if not cik_dir.is_dir():
        return None, None
    sub_dirs = sorted(
        (d for d in cik_dir.iterdir() if d.is_dir()),
        key=_accession_sort_key,
        reverse=True,
    )
    for sub in sub_dirs:
        if not _filing_has_statements(sub):
            continue
        if (
            _find_linkbase_file(sub, ("_pre.xml", "-pre.xml")) is None
            and _find_embedded_xsd_linkbase(sub, "presentationLink") is None
        ):
            continue
        return sub, _format_accession(sub.name)
    return None, None


def select_as_filed_statement_report(
    reports: Sequence[FilingReportEntry],
    statement_type: str,
) -> FilingReportEntry | None:
    """Pick the primary statement report matching ``statement_type`` from ``FilingSummary``."""

    stmt_reports = select_statement_reports(reports)
    filtered: list[FilingReportEntry] = []
    for entry in stmt_reports:
        name = f"{entry.short_name} {entry.long_name}".lower()
        if any(bad in name for bad in _EXCLUDED_REPORT_KEYWORDS):
            continue
        filtered.append(entry)

    if statement_type == "balance":
        keywords = (
            "balance sheet",
            "financial position",
            "financial condition",
            "statement of condition",
            "assets and liabilities",
        )
        for entry in filtered:
            low = entry.short_name.lower()
            if any(k in low for k in keywords):
                return entry
        return None

    if statement_type == "cashflow":
        keywords = ("cash flow", "cashflow")
        for entry in filtered:
            low = entry.short_name.lower()
            if any(k in low for k in keywords):
                return entry
        return None

    # Income statement: prefer standalone income/operations, then combined comprehensive income.
    primary_keywords = ("income", "operations", "earnings", "profit and loss")
    fallback_entry: FilingReportEntry | None = None
    for entry in filtered:
        low = entry.short_name.lower()
        if not any(k in low for k in primary_keywords):
            continue
        if "comprehensive" in low:
            if fallback_entry is None:
                fallback_entry = entry
            continue
        return entry
    return fallback_entry


def _split_camel_case(concept: str) -> str:
    stripped = concept[:-8] if concept.endswith("Abstract") else concept
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", stripped)
    spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", spaced)
    return re.sub(r"\s+", " ", spaced).strip() or concept


def _safe_sec_filing_url(cik: int | None, accession: str | None) -> str | None:
    acc = str(accession or "").strip()
    if not acc:
        return None
    resolved_cik = cik
    if resolved_cik is None and "-" in acc:
        prefix = acc.split("-", 1)[0].strip()
        if prefix.isdigit() and int(prefix) > 0:
            resolved_cik = int(prefix)
    if resolved_cik is None or int(resolved_cik) <= 0:
        return None
    try:
        nodash = accession_nodash(acc)
    except ValueError:
        return None
    return f"https://www.sec.gov/Archives/edgar/data/{int(resolved_cik)}/{nodash}/{acc}-index.htm"


def _is_custom_ext(taxonomy: str) -> bool:
    clean = taxonomy.strip()
    return bool(clean and clean not in STANDARD_INSTANCE_PREFIXES)


def _dfs_presentation_nodes(
    role_pre_arcs: Sequence[PresentationArc],
    role_cal_arcs: Sequence[CalculationArc],
    labels: Mapping[tuple[str, str], str],
    default_section: str,
) -> list[dict[str, Any]]:
    """Build ordered leaf concept entries by DFS traversal of presentation arcs."""

    children_by_parent: dict[tuple[str, str], list[PresentationArc]] = {}
    parents_set: set[tuple[str, str]] = set()
    children_set: set[tuple[str, str]] = set()
    for arc in role_pre_arcs:
        p_key = (arc.parent_taxonomy, arc.parent_concept)
        c_key = (arc.child_taxonomy, arc.child_concept)
        children_by_parent.setdefault(p_key, []).append(arc)
        parents_set.add(p_key)
        children_set.add(c_key)

    for arcs in children_by_parent.values():
        arcs.sort(key=lambda a: (a.order, a.child_concept))

    roots = sorted(
        parents_set - children_set,
        key=lambda k: (
            min((a.order for a in children_by_parent.get(k, ())), default=Decimal(0)),
            k[1],
        ),
    )
    if not roots and role_pre_arcs:
        roots = [(role_pre_arcs[0].parent_taxonomy, role_pre_arcs[0].parent_concept)]

    calc_parents = {(a.parent_taxonomy, a.parent_concept) for a in role_cal_arcs}
    calc_children = {(a.child_taxonomy, a.child_concept) for a in role_cal_arcs}
    calc_weight_by_concept: dict[tuple[str, str], float] = {}
    for a in role_cal_arcs:
        calc_weight_by_concept.setdefault((a.child_taxonomy, a.child_concept), float(a.weight))

    rows: list[dict[str, Any]] = []
    emitted_concepts: set[tuple[str, str]] = set()

    def _visit(
        node: tuple[str, str],
        section: str,
        depth: int,
        order_val: Decimal | None,
        branch_seen: set[tuple[str, str]],
    ) -> None:
        if node in branch_seen:
            return
        next_seen = branch_seen | {node}
        tax, concept = node

        if concept.endswith(_STRUCTURAL_CONCEPT_SUFFIXES):
            for arc in children_by_parent.get(node, ()):
                _visit(
                    (arc.child_taxonomy, arc.child_concept),
                    section,
                    depth,
                    arc.order,
                    next_seen,
                )
            return

        node_label = labels.get(node) or _split_camel_case(concept)
        has_children = bool(children_by_parent.get(node))

        if concept.endswith("Abstract"):
            next_section = node_label if depth <= 2 else section
            for arc in children_by_parent.get(node, ()):
                _visit(
                    (arc.child_taxonomy, arc.child_concept),
                    next_section,
                    depth + 1 if depth > 0 else 0,
                    arc.order,
                    next_seen,
                )
            return

        if node not in emitted_concepts:
            emitted_concepts.add(node)
            is_top_calc = node in calc_parents and node not in calc_children
            if is_top_calc or node_label.lower().startswith("total "):
                row_kind = "total"
            elif node in calc_parents:
                row_kind = "subtotal"
            else:
                row_kind = "line"

            rows.append(
                {
                    "taxonomy": tax,
                    "concept": concept,
                    "line": f"{tax}:{concept}",
                    "section": section,
                    "label": node_label,
                    "depth": max(0, min(2, depth)),
                    "row_kind": row_kind,
                    "linkbase_order": float(order_val) if order_val is not None else None,
                    "calculation_weight": calc_weight_by_concept.get(node),
                }
            )

        if has_children:
            for arc in children_by_parent.get(node, ()):
                _visit(
                    (arc.child_taxonomy, arc.child_concept),
                    section,
                    depth + 1,
                    arc.order,
                    next_seen,
                )

    for root_node in roots:
        _visit(root_node, default_section, 0, None, set())

    return rows


def _filter_facts_for_period_type(
    facts: Sequence[XbrlFact],
    period_type: str,
    annual_ends: set[date],
) -> tuple[list[XbrlFact], bool]:
    """Select annual or quarterly facts for one concept (duration preferred over instant)."""

    duration_facts = [f for f in facts if not f.is_instant]
    instant_facts = [f for f in facts if f.is_instant]

    if duration_facts:
        if period_type == "annual":
            matched = [f for f in duration_facts if f.is_annual_duration]
        else:
            matched = [f for f in duration_facts if f.is_quarter_duration]
        return matched, False

    if period_type == "annual":
        matched = [
            f
            for f in instant_facts
            if f.form in _ANNUAL_FORMS or (annual_ends and f.end in annual_ends)
        ]
        return matched, True

    matched = [
        f
        for f in instant_facts
        if f.form in _QUARTER_FORMS or f.form in _ANNUAL_FORMS
    ]
    return matched, True


def _infer_fiscal_years_and_quarters(
    facts_by_concept: Mapping[tuple[str, str], Sequence[XbrlFact]],
) -> list[tuple[int, date, date | None, dict[int, date]]]:
    """Return chronological ``(fiscal_year, fy_start, fy_end, {q: q_end})`` windows."""

    fy_starts_by_end: dict[date, Counter[date]] = {}
    all_durations: list[XbrlFact] = []
    for group in facts_by_concept.values():
        for fact in group:
            if fact.start is None or fact.is_instant:
                continue
            all_durations.append(fact)
            if fact.is_annual_duration:
                fy_starts_by_end.setdefault(fact.end, Counter())[fact.start] += 1

    years: list[tuple[int, date, date | None]] = []
    for end in sorted(fy_starts_by_end):
        start = min(fy_starts_by_end[end].most_common(), key=lambda item: (-item[1], item[0]))[0]
        if years and years[-1][2] is not None and start <= years[-1][2]:
            continue
        years.append((fiscal_year_label(end), start, end))

    if years and years[-1][2] is not None:
        last_end = years[-1][2]
        next_start = last_end + timedelta(days=1)
        has_open = any(
            abs((f.start - next_start).days) <= 7 and f.end > last_end
            for f in all_durations
            if f.start is not None
        )
        if has_open:
            years.append((years[-1][0] + 1, next_start, None))

    windows: list[tuple[int, date, date | None, dict[int, date]]] = []
    for idx, (fy_label, fy_start, fy_end) in enumerate(years):
        prev_end = years[idx - 1][2] if idx > 0 else None
        q_counts: dict[int, Counter[date]] = {}
        for fact in all_durations:
            assert fact.start is not None
            if fy_end is not None and fact.end > fy_end:
                continue
            if prev_end is not None and fact.end <= prev_end:
                continue
            if abs((fact.start - fy_start).days) <= 7 or fact.is_quarter_duration:
                q_idx = cumulative_quarter_count(fy_start, fact.end)
                if q_idx in {1, 2, 3, 4}:
                    q_counts.setdefault(q_idx, Counter())[fact.end] += 1
        quarters = {
            q_idx: min(cnt.most_common(), key=lambda item: (-item[1], item[0]))[0]
            for q_idx, cnt in q_counts.items()
        }
        if fy_end is not None and 4 not in quarters:
            quarters[4] = fy_end
        windows.append((fy_label, fy_start, fy_end, quarters))
    return windows


def _infer_fiscal_meta(
    facts_by_concept: Mapping[tuple[str, str], Sequence[XbrlFact]],
    period_type: str,
) -> tuple[set[date], dict[str, tuple[int, int | None]]]:
    """Infer closed annual fiscal ends and ``(fiscal_year, fiscal_quarter)`` per date."""

    windows = _infer_fiscal_years_and_quarters(facts_by_concept)
    annual_ends: set[date] = {fy_end for _, _, fy_end, _ in windows if fy_end is not None}
    quarter_starts: dict[date, Counter[date]] = {}
    fp_by_end: dict[date, Counter[str]] = {}

    for group in facts_by_concept.values():
        for fact in group:
            if fact.is_quarter_duration and fact.start is not None:
                quarter_starts.setdefault(fact.end, Counter())[fact.start] += 1
            if fact.filing_fiscal_period:
                fp_by_end.setdefault(fact.end, Counter())[fact.filing_fiscal_period] += 1

    meta: dict[str, tuple[int, int | None]] = {}
    if period_type == "annual":
        for fy_label, _, fy_end, _ in windows:
            if fy_end is not None:
                meta[fy_end.isoformat()] = (fy_label, None)
        return annual_ends, meta

    for fy_label, _, _, quarters in windows:
        for q_idx, q_end in quarters.items():
            meta[q_end.isoformat()] = (fy_label, q_idx)

    for end in set(quarter_starts) | annual_ends:
        pe = end.isoformat()
        if pe in meta:
            continue
        fq: int | None = 4 if end in annual_ends else None
        if fq is None and end in fp_by_end:
            top_fp = fp_by_end[end].most_common(1)[0][0]
            if top_fp in {"Q1", "Q2", "Q3"}:
                fq = int(top_fp[1])
            elif top_fp == "FY":
                fq = 4
        meta[pe] = (fiscal_year_label(end), fq)
    return annual_ends, meta


def _synthesize_quarter_fact(
    cum_fact: XbrlFact,
    value: Decimal,
    start: date,
    end: date,
    filed: date,
) -> XbrlFact:
    return XbrlFact(
        taxonomy=cum_fact.taxonomy,
        concept=cum_fact.concept,
        unit=cum_fact.unit,
        value=value,
        start=start,
        end=end,
        filed=filed,
        accession=cum_fact.accession,
        form=cum_fact.form,
        filing_fiscal_year=cum_fact.filing_fiscal_year,
        filing_fiscal_period=cum_fact.filing_fiscal_period,
    )


def _derive_quarterly_node_periods(
    unit_facts: Sequence[XbrlFact],
    preferred_unit: str,
    fiscal_windows: Sequence[tuple[int, date, date | None, dict[int, date]]],
) -> tuple[dict[str, tuple[XbrlFact, XbrlFact, str]], set[str]]:
    """Build per-period ``(earliest, latest, unit)`` for quarterly duration facts.

    Derives standalone Q2/Q3/Q4 facts from cumulative YTD (6M/9M/FY) when
    discrete 3-month facts are absent (e.g. Cash Flow YTD and Q4 Income).
    """

    direct_by_end: dict[date, list[XbrlFact]] = {}
    for fact in unit_facts:
        if fact.is_quarter_duration:
            direct_by_end.setdefault(fact.end, []).append(fact)

    node_periods: dict[str, tuple[XbrlFact, XbrlFact, str]] = {}
    derived_periods: set[str] = set()
    for end, bucket in direct_by_end.items():
        ordered = sorted(bucket, key=lambda f: (f.filed, f.accession))
        node_periods[end.isoformat()] = (ordered[0], ordered[-1], preferred_unit)

    if preferred_unit == "shares" or preferred_unit.endswith("/shares"):
        return node_periods, derived_periods

    for _, fy_start, _, quarters in fiscal_windows:
        if not quarters:
            continue
        end_to_q = {q_end: q_idx for q_idx, q_end in quarters.items()}
        cum_pairs: dict[int, tuple[XbrlFact, XbrlFact]] = {}
        cum_buckets: dict[int, list[XbrlFact]] = {}
        for fact in unit_facts:
            if fact.start is None or fact.is_instant:
                continue
            if abs((fact.start - fy_start).days) > 7:
                continue
            q_idx = end_to_q.get(fact.end)
            if q_idx is None:
                continue
            if cumulative_quarter_count(fact.start, fact.end) == q_idx:
                cum_buckets.setdefault(q_idx, []).append(fact)
        for q_idx, bucket in cum_buckets.items():
            ordered = sorted(bucket, key=lambda f: (f.filed, f.accession))
            cum_pairs[q_idx] = (ordered[0], ordered[-1])

        standalone: dict[int, tuple[XbrlFact, XbrlFact]] = {}
        for q_idx, q_end in quarters.items():
            pair = node_periods.get(q_end.isoformat())
            if pair is not None:
                standalone[q_idx] = (pair[0], pair[1])
        if 1 in standalone and 1 not in cum_pairs:
            cum_pairs[1] = standalone[1]

        for q_idx in (2, 3, 4):
            q_end = quarters.get(q_idx)
            if q_end is None:
                continue
            pe = q_end.isoformat()
            if pe in node_periods:
                continue
            cum_pair = cum_pairs.get(q_idx)
            if cum_pair is None:
                continue
            cum_e, cum_l = cum_pair
            prev_pair = cum_pairs.get(q_idx - 1)
            prev_end = quarters.get(q_idx - 1)
            if prev_pair is not None and prev_end is not None:
                prev_e, prev_l = prev_pair
                syn_e = _synthesize_quarter_fact(
                    cum_e,
                    cum_e.value - prev_e.value,
                    prev_end + timedelta(days=1),
                    q_end,
                    max(cum_e.filed, prev_e.filed),
                )
                syn_l = _synthesize_quarter_fact(
                    cum_l,
                    cum_l.value - prev_l.value,
                    prev_end + timedelta(days=1),
                    q_end,
                    max(cum_l.filed, prev_l.filed),
                )
                standalone[q_idx] = (syn_e, syn_l)
                node_periods[pe] = (syn_e, syn_l, preferred_unit)
                derived_periods.add(pe)
            elif q_idx == 4 and all(k in standalone for k in (1, 2, 3)) and 3 in quarters:
                sum_e = sum((standalone[k][0].value for k in (1, 2, 3)), Decimal(0))
                sum_l = sum((standalone[k][1].value for k in (1, 2, 3)), Decimal(0))
                filed_e = max([cum_e.filed, *(standalone[k][0].filed for k in (1, 2, 3))])
                filed_l = max([cum_l.filed, *(standalone[k][1].filed for k in (1, 2, 3))])
                syn_e = _synthesize_quarter_fact(
                    cum_e,
                    cum_e.value - sum_e,
                    quarters[3] + timedelta(days=1),
                    q_end,
                    filed_e,
                )
                syn_l = _synthesize_quarter_fact(
                    cum_l,
                    cum_l.value - sum_l,
                    quarters[3] + timedelta(days=1),
                    q_end,
                    filed_l,
                )
                standalone[4] = (syn_e, syn_l)
                node_periods[pe] = (syn_e, syn_l, preferred_unit)
                derived_periods.add(pe)

    return node_periods, derived_periods


def _compute_as_filed_cal_tie_outs(
    role_cal_arcs: Sequence[CalculationArc],
    periods: Sequence[Mapping[str, Any]],
    rows_by_line: Mapping[str, Mapping[str, Any]],
    *,
    allowed_period_ends: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Evaluate calculation-linkbase ``parent == sum(weight * child)`` per period."""

    arcs_by_parent: dict[tuple[str, str], list[CalculationArc]] = {}
    for arc in role_cal_arcs:
        p_key = (arc.parent_taxonomy, arc.parent_concept)
        arcs_by_parent.setdefault(p_key, []).append(arc)

    checks: list[dict[str, Any]] = []
    for period in periods:
        pe = str(period["period_end"])
        if allowed_period_ends is not None and pe not in allowed_period_ends:
            continue
        for (p_tax, p_concept), arcs in arcs_by_parent.items():
            p_line = f"{p_tax}:{p_concept}"
            p_row = rows_by_line.get(p_line)
            if p_row is None:
                continue
            p_cell = (p_row.get("cells") or {}).get(pe)
            p_val = float(p_cell["value"]) if (p_cell and p_cell.get("value") is not None) else None
            if p_val is None:
                continue

            child_sum = 0.0
            missing_child = False
            any_child_present = False
            for arc in arcs:
                c_line = f"{arc.child_taxonomy}:{arc.child_concept}"
                c_row = rows_by_line.get(c_line)
                if c_row is None:
                    missing_child = True
                    continue
                c_cell = (c_row.get("cells") or {}).get(pe)
                c_val = float(c_cell["value"]) if (c_cell and c_cell.get("value") is not None) else None
                if c_val is None:
                    missing_child = True
                    continue
                any_child_present = True
                child_sum += float(arc.weight) * c_val

            if missing_child or not any_child_present:
                continue

            variance = p_val - child_sum
            tol = max(1_000_000.0, 0.005 * max(abs(p_val), 1.0))
            checks.append(
                {
                    "period_end": pe,
                    "check": f"cal:{p_concept}",
                    "status": "pass" if abs(variance) <= tol else "variance",
                    "expected": child_sum,
                    "actual": p_val,
                    "variance": variance,
                }
            )
    return checks


def _empty_unavailable_payload(
    *,
    symbol: str,
    cik: int | None,
    statement_type: str,
    period_type: str,
    basis: str,
    currency: str,
    note: str,
) -> dict[str, Any]:
    return {
        "ok": True,
        "symbol": symbol,
        "cik": cik,
        "statement": statement_type,
        "statement_template": "as_filed",
        "view_mode": "as_filed",
        "as_filed_available": False,
        "as_filed_report_name": None,
        "as_filed_accession": None,
        "period_type": period_type,
        "basis": basis,
        "restatement_coverage": "latest_only",
        "basis_note": note,
        "currency": currency,
        "periods": [],
        "rows": [],
        "source_summary": {"xbrl": 0, "unresolved": 0},
        "tie_outs": [],
        "tie_out_summary": {"passed": 0, "variance": 0, "insufficient_data": 0},
    }


def build_as_filed_statement_view(
    *,
    symbol: str,
    statement_type: str,
    period_type: str = "annual",
    basis: str = "latest",
    limit: int | None = 8,
    as_of: date | None = None,
    cik: int | None = None,
    cache_dir: Path = _SEC_CACHE_DIR,
    company_facts: CompanyFacts | None = None,
    filing_dir: Path | None = None,
    accession: str | None = None,
) -> dict[str, Any]:
    """Build a statement view directly from a filer's cached SEC EDGAR linkbases."""

    clean_symbol = str(symbol or "").strip().upper()
    stmt_key = str(statement_type or "").strip().lower()
    period_key = "quarter" if str(period_type or "").strip().lower().startswith("q") else "annual"
    basis_key = str(basis or "latest").strip().lower()
    clamped_limit = 100 if (limit is None or int(limit) <= 0) else max(1, min(100, int(limit)))
    currency = detect_reporting_currency(company_facts) if company_facts is not None else "USD"

    target_dir = filing_dir
    resolved_acc = accession
    if target_dir is None:
        target_dir, resolved_acc = find_cached_filing_dir(cik, cache_dir=cache_dir)
    elif resolved_acc is None:
        resolved_acc = _format_accession(target_dir.name)

    if target_dir is None or not target_dir.is_dir():
        return _empty_unavailable_payload(
            symbol=clean_symbol,
            cik=cik,
            statement_type=stmt_key,
            period_type=period_key,
            basis=basis_key,
            currency=currency,
            note="No cached 10-K/10-Q linkbase files found locally for As-Filed rendering.",
        )

    fs_path = target_dir / "FilingSummary.xml"
    pre_path = _find_linkbase_file(target_dir, ("_pre.xml", "-pre.xml")) or _find_embedded_xsd_linkbase(
        target_dir, "presentationLink"
    )
    if not fs_path.is_file() or pre_path is None:
        return _empty_unavailable_payload(
            symbol=clean_symbol,
            cik=cik,
            statement_type=stmt_key,
            period_type=period_key,
            basis=basis_key,
            currency=currency,
            note="Incomplete cached filing linkbase artifacts (missing FilingSummary or presentation linkbase).",
        )

    reports = parse_filing_summary(fs_path.read_text(encoding="utf-8", errors="ignore"))
    selected_report = select_as_filed_statement_report(reports, stmt_key)
    if selected_report is None:
        return _empty_unavailable_payload(
            symbol=clean_symbol,
            cik=cik,
            statement_type=stmt_key,
            period_type=period_key,
            basis=basis_key,
            currency=currency,
            note=f"Could not match {stmt_key} statement report in cached FilingSummary.xml.",
        )

    text_cache: dict[Path, str] = {}

    def _read_xml_cached(path: Path) -> str:
        cached = text_cache.get(path)
        if cached is None:
            cached = path.read_text(encoding="utf-8", errors="ignore")
            text_cache[path] = cached
        return cached

    pre_arcs = parse_presentation_linkbase(_read_xml_cached(pre_path))
    role_pre_arcs = [a for a in pre_arcs if a.role == selected_report.role]

    lab_path = _find_linkbase_file(target_dir, ("_lab.xml", "-lab.xml")) or _find_embedded_xsd_linkbase(
        target_dir, "labelLink"
    )
    labels = parse_label_linkbase(_read_xml_cached(lab_path)) if lab_path is not None else {}

    cal_path = _find_linkbase_file(target_dir, ("_cal.xml", "-cal.xml")) or _find_embedded_xsd_linkbase(
        target_dir, "calculationLink"
    )
    role_cal_arcs: list[CalculationArc] = []
    if cal_path is not None:
        all_cal = parse_calculation_linkbase(_read_xml_cached(cal_path))
        role_cal_arcs = [a for a in all_cal if a.role == selected_report.role]

    default_section = selected_report.short_name or "As-Filed Statement"
    ordered_nodes = _dfs_presentation_nodes(
        role_pre_arcs,
        role_cal_arcs,
        labels,
        default_section,
    )

    # Combine multi-year companyfacts with custom extension facts from *_htm.xml.
    facts_by_concept: dict[tuple[str, str], list[XbrlFact]] = {}
    seen_keys: set[tuple[str, str, date | None, date, date, str]] = set()
    latest_filed: date | None = None
    if company_facts is not None:
        for fact in company_facts.facts:
            if as_of is not None and fact.filed > as_of:
                continue
            key = (fact.taxonomy, fact.concept)
            dedup = (fact.taxonomy, fact.concept, fact.start, fact.end, fact.filed, fact.accession)
            if dedup not in seen_keys:
                seen_keys.add(dedup)
                facts_by_concept.setdefault(key, []).append(fact)
            if latest_filed is None or fact.filed > latest_filed:
                latest_filed = fact.filed

    htm_path = _find_linkbase_file(target_dir, ("_htm.xml", "-htm.xml"))
    filing_period_ends: set[str] = set()
    if resolved_acc and company_facts is not None:
        filing_period_ends.update(
            f.end.isoformat()
            for f in company_facts.facts
            if f.accession == resolved_acc and (as_of is None or f.filed <= as_of)
        )
    if htm_path is not None:
        try:
            custom_facts = parse_instance_custom_facts(
                htm_path.read_text(encoding="utf-8", errors="ignore"),
                accession=resolved_acc or target_dir.name,
                filed=latest_filed or date.today(),
            )
            for fact in custom_facts:
                if as_of is not None and fact.filed > as_of:
                    continue
                filing_period_ends.add(fact.end.isoformat())
                key = (fact.taxonomy, fact.concept)
                dedup = (fact.taxonomy, fact.concept, fact.start, fact.end, fact.filed, fact.accession)
                if dedup not in seen_keys:
                    seen_keys.add(dedup)
                    facts_by_concept.setdefault(key, []).append(fact)
        except Exception as exc:
            logger.warning("Failed parsing %s for %s: %s", htm_path.name, clean_symbol, exc)

    fiscal_windows = _infer_fiscal_years_and_quarters(facts_by_concept)
    annual_ends, fiscal_meta = _infer_fiscal_meta(facts_by_concept, period_key)

    # First pass per concept to match candidate facts and collect period end dates.
    matched_by_node: list[
        tuple[dict[str, Any], dict[str, tuple[XbrlFact, XbrlFact, str]], set[str]]
    ] = []
    period_hits: Counter[str] = Counter()

    for node in ordered_nodes:
        key = (node["taxonomy"], node["concept"])
        group = facts_by_concept.get(key)
        if not group:
            continue
        duration_facts = [f for f in group if not f.is_instant]
        is_instant = not duration_facts

        if period_key == "quarter" and duration_facts:
            # Choose preferred unit over duration facts (supports YTD cumulative derivation).
            preferred_unit = currency if currency in {f.unit for f in duration_facts} else None
            if preferred_unit is None:
                unit_counts = Counter(f.unit for f in duration_facts)
                preferred_unit = unit_counts.most_common(1)[0][0]
            unit_facts = [f for f in duration_facts if f.unit == preferred_unit]
            node_periods, derived_periods = _derive_quarterly_node_periods(
                unit_facts, preferred_unit, fiscal_windows
            )
            for pe in node_periods:
                period_hits[pe] += 1
        else:
            matched_facts, is_instant = _filter_facts_for_period_type(group, period_key, annual_ends)
            if not matched_facts:
                continue

            # Group by preferred unit (first currency, then /shares, then shares).
            preferred_unit = currency if f"{currency}" in {f.unit for f in matched_facts} else None
            if preferred_unit is None:
                unit_counts = Counter(f.unit for f in matched_facts)
                preferred_unit = unit_counts.most_common(1)[0][0]
            unit_facts = [f for f in matched_facts if f.unit == preferred_unit]

            by_end: dict[str, list[XbrlFact]] = {}
            for fact in unit_facts:
                pe = fact.end.isoformat()
                by_end.setdefault(pe, []).append(fact)

            node_periods = {}
            derived_periods = set()
            for pe, bucket in by_end.items():
                ordered = sorted(bucket, key=lambda f: (f.filed, f.accession))
                node_periods[pe] = (ordered[0], ordered[-1], preferred_unit)
                if not is_instant or stmt_key == "balance":
                    period_hits[pe] += 1

        if node_periods:
            matched_by_node.append((node, node_periods, derived_periods))

    if not period_hits:
        return _empty_unavailable_payload(
            symbol=clean_symbol,
            cik=cik,
            statement_type=stmt_key,
            period_type=period_key,
            basis=basis_key,
            currency=currency,
            note=f"No {period_key} facts matched cached As-Filed presentation concepts for {clean_symbol}.",
        )

    # Keep genuine fiscal period-end dates (filter noisy one-off note dates on balance sheet).
    min_hits = 1 if len(matched_by_node) < 4 else max(2, len(matched_by_node) // 4)
    qualified_periods = [pe for pe, cnt in period_hits.items() if cnt >= min_hits]
    if not qualified_periods:
        qualified_periods = list(period_hits)
    all_periods = sorted(qualified_periods, reverse=True)[:clamped_limit]

    rendered_counts = {"xbrl": 0, "unresolved": 0}
    period_stats: dict[str, dict[str, Any]] = {
        pe: {
            "filed_dates": [],
            "restated": False,
            "xbrl_count": 0,
            "unresolved_count": 0,
        }
        for pe in all_periods
    }
    built_rows: list[dict[str, Any]] = []
    rows_by_line: dict[str, dict[str, Any]] = {}

    for node, node_periods, derived_periods in matched_by_node:
        if not any(pe in node_periods for pe in all_periods):
            continue
        tax = node["taxonomy"]
        concept_qname = f"{tax}:{node['concept']}"
        is_custom = _is_custom_ext(tax)
        sample_unit = next(iter(node_periods.values()))[2]
        row_kind = "per_share" if sample_unit.endswith("/shares") else node["row_kind"]

        cells: dict[str, dict[str, Any]] = {}
        for pe in all_periods:
            pair = node_periods.get(pe)
            if pair is None:
                rendered_counts["unresolved"] += 1
                period_stats[pe]["unresolved_count"] += 1
                cells[pe] = {
                    "value": None,
                    "unit": sample_unit,
                    "source": "unresolved",
                    "restated": False,
                    "as_reported_value": None,
                    "latest_value": None,
                    "restatement_delta": None,
                    "restatement_pct": None,
                    "provenance": {
                        "source": "unresolved",
                        "concept": concept_qname,
                        "is_custom_extension": is_custom,
                        "accession": None,
                        "filed": None,
                        "derivation": None,
                        "derivation_label": "Not Reported in Period",
                        "source_tier": None,
                        "mapping_id": None,
                        "mapping_rule_version": None,
                        "mapping_rule_kind": None,
                        "mapping_evidence_source": None,
                        "as_reported_filed": None,
                        "as_reported_accession": None,
                        "latest_filed": None,
                        "latest_accession": None,
                        "sec_filing_url": None,
                    },
                }
                continue

            earliest, latest, unit = pair
            e_val = float(earliest.value)
            l_val = float(latest.value)
            tol = 1e-4 if unit.endswith("/shares") else max(1.0, abs(e_val) * 1e-4)
            is_restated = abs(l_val - e_val) > tol
            delta = (l_val - e_val) if is_restated else None
            pct = ((delta / abs(e_val)) * 100.0) if (delta is not None and abs(e_val) > 0) else None

            display = earliest if basis_key == "as_reported" else latest
            display_filed = display.filed.isoformat()
            rendered_counts["xbrl"] += 1
            period_stats[pe]["xbrl_count"] += 1
            period_stats[pe]["filed_dates"].append(display_filed)
            if is_restated:
                period_stats[pe]["restated"] = True

            is_derived = pe in derived_periods
            derivation_mode = "derived_from_cumulative" if is_derived else "reported"
            derivation_label = (
                "Derived from YTD Cumulative"
                if is_derived
                else ("As-Filed Custom Extension" if is_custom else "As-Filed SEC XBRL")
            )
            source_tier = (
                "derived_from_cumulative"
                if is_derived
                else ("instance_custom" if is_custom else "companyfacts_direct")
            )
            cells[pe] = {
                "value": float(display.value),
                "unit": unit,
                "source": "xbrl",
                "restated": is_restated,
                "as_reported_value": e_val,
                "latest_value": l_val,
                "restatement_delta": delta,
                "restatement_pct": pct,
                "provenance": {
                    "source": "xbrl",
                    "concept": concept_qname,
                    "is_custom_extension": is_custom,
                    "accession": display.accession,
                    "filed": display_filed,
                    "derivation": derivation_mode,
                    "derivation_label": derivation_label,
                    "source_tier": source_tier,
                    "mapping_id": None,
                    "mapping_rule_version": None,
                    "mapping_rule_kind": None,
                    "mapping_evidence_source": "pre_linkbase",
                    "as_reported_filed": earliest.filed.isoformat(),
                    "as_reported_accession": earliest.accession,
                    "latest_filed": latest.filed.isoformat(),
                    "latest_accession": latest.accession,
                    "sec_filing_url": _safe_sec_filing_url(cik, display.accession),
                },
            }

        row_obj = {
            "section": node["section"],
            "line": node["line"],
            "label": node["label"],
            "depth": node["depth"],
            "row_kind": row_kind,
            "sign": "normal",
            "unit": sample_unit,
            "linkbase_order": node["linkbase_order"],
            "calculation_weight": node["calculation_weight"],
            "cells": cells,
        }
        built_rows.append(row_obj)
        rows_by_line[node["line"]] = row_obj

    periods_payload: list[dict[str, Any]] = []
    for pe in all_periods:
        fy, fq = fiscal_meta.get(pe, (int(pe[:4]), None))
        label = (
            f"FY{fy}"
            if period_key == "annual"
            else (f"Q{fq} {fy}" if fq in {1, 2, 3, 4} else pe)
        )
        stats = period_stats[pe]
        periods_payload.append(
            {
                "period_end": pe,
                "label": label,
                "fiscal_year": fy,
                "fiscal_quarter": fq,
                "filed_latest": max(stats["filed_dates"]) if stats["filed_dates"] else None,
                "restated": bool(stats["restated"]),
                "xbrl_count": stats["xbrl_count"],
                "unresolved_count": stats["unresolved_count"],
            }
        )

    rendered_ends = [str(p["period_end"]) for p in periods_payload]
    matched_filing_ends = filing_period_ends & set(rendered_ends)
    if matched_filing_ends:
        cal_allowed_ends = matched_filing_ends
    else:
        fallback_window = 3 if period_key == "annual" else 2
        cal_allowed_ends = set(rendered_ends[:fallback_window])

    tie_outs = _compute_as_filed_cal_tie_outs(
        role_cal_arcs,
        periods_payload,
        rows_by_line,
        allowed_period_ends=cal_allowed_ends,
    )
    tie_out_summary = {
        "passed": sum(1 for c in tie_outs if c["status"] == "pass"),
        "variance": sum(1 for c in tie_outs if c["status"] == "variance"),
        "insufficient_data": sum(1 for c in tie_outs if c["status"] == "insufficient_data"),
    }

    has_history = bool(company_facts is not None)
    return {
        "ok": True,
        "symbol": clean_symbol,
        "cik": cik,
        "statement": stmt_key,
        "statement_template": "as_filed",
        "view_mode": "as_filed",
        "as_filed_available": True,
        "as_filed_report_name": selected_report.short_name,
        "as_filed_accession": resolved_acc,
        "period_type": period_key,
        "basis": basis_key,
        "restatement_coverage": "full" if has_history else "latest_only",
        "basis_note": (
            f"As-Filed {selected_report.short_name} (Filing {resolved_acc}); "
            "custom extension tags reflect periods reported in the cached filing."
        ),
        "currency": currency,
        "periods": periods_payload,
        "rows": built_rows,
        "source_summary": rendered_counts,
        "tie_outs": tie_outs,
        "tie_out_summary": tie_out_summary,
    }
