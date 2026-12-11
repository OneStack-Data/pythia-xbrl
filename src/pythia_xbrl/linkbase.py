"""Pure Python parsers for SEC EDGAR XBRL linkbases and statement HTML (Stage 1B).

Parses ``FilingSummary.xml``, ``*_cal.xml``, ``*_pre.xml``, ``*_lab.xml``, and
rendered ``R*.htm`` tables using Python's standard library XML and HTML parsers.
"""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from urllib.parse import urlsplit

from pythia_xbrl.concepts import STATEMENT_LINES_BY_NAME
from pythia_xbrl.facts import (
    CompanyFacts,
    XbrlFact,
    detect_reporting_currency,
    resolve_unit_for_currency,
)
from pythia_xbrl.mappings import CompanyMappingRule, MappingTerm

XLINK_NS = "http://www.w3.org/1999/xlink"
STANDARD_INSTANCE_PREFIXES = frozenset(
    {
        "us-gaap",
        "dei",
        "srt",
        "ifrs-full",
        "xbrli",
        "link",
        "ix",
        "iso4217",
        "utr",
        "country",
        "currency",
        "exch",
        "naics",
        "sic",
        "stpr",
        "ecd",
        "ffd",
    }
)


@dataclass(frozen=True, slots=True)
class FilingReportEntry:
    short_name: str
    long_name: str
    html_file_name: str
    menu_category: str
    role: str


@dataclass(frozen=True, slots=True)
class CalculationArc:
    role: str
    parent_taxonomy: str
    parent_concept: str
    child_taxonomy: str
    child_concept: str
    weight: Decimal
    order: Decimal


@dataclass(frozen=True, slots=True)
class PresentationArc:
    role: str
    parent_taxonomy: str
    parent_concept: str
    child_taxonomy: str
    child_concept: str
    order: Decimal


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _xlink(elem: ET.Element, attr: str) -> str:
    return elem.attrib.get(f"{{{XLINK_NS}}}{attr}") or elem.attrib.get(attr, "")


def _parse_decimal(value: str, default: str) -> Decimal:
    try:
        return Decimal(str(value or default).strip())
    except (InvalidOperation, ValueError):
        return Decimal(default)


def parse_concept_href(href: str) -> tuple[str, str] | None:
    """Extract ``(taxonomy, concept)`` from an XBRL locator ``xlink:href``."""

    raw = str(href or "").strip()
    if not raw:
        return None
    fragment = urlsplit(raw).fragment or raw.rsplit("#", 1)[-1]
    if "_" in fragment:
        taxonomy, concept = fragment.split("_", 1)
        if taxonomy and concept:
            return taxonomy, concept
    if ":" in fragment:
        taxonomy, concept = fragment.split(":", 1)
        if taxonomy and concept:
            return taxonomy, concept
    return None


def _child_text(elem: ET.Element, tag_name: str) -> str:
    for child in elem:
        if _local_name(child.tag) == tag_name:
            return (child.text or "").strip()
    return ""


def parse_filing_summary(xml_text: str) -> tuple[FilingReportEntry, ...]:
    """Parse ``FilingSummary.xml`` into structured report entries."""

    root = ET.fromstring(xml_text)
    entries: list[FilingReportEntry] = []
    for elem in root.iter():
        if _local_name(elem.tag) != "Report":
            continue
        html_file = _child_text(elem, "HtmlFileName")
        if not html_file:
            continue
        entries.append(
            FilingReportEntry(
                short_name=_child_text(elem, "ShortName"),
                long_name=_child_text(elem, "LongName"),
                html_file_name=html_file,
                menu_category=_child_text(elem, "MenuCategory"),
                role=_child_text(elem, "Role"),
            )
        )
    return tuple(entries)


def select_statement_reports(entries: Iterable[FilingReportEntry]) -> tuple[FilingReportEntry, ...]:
    """Filter ``FilingSummary.xml`` entries to financial statements."""

    return tuple(
        entry for entry in entries if entry.menu_category.strip().lower() == "statements"
    )


def select_note_reports(
    entries: Iterable[FilingReportEntry],
    keywords: Iterable[str] | None = None,
) -> tuple[FilingReportEntry, ...]:
    """Filter ``FilingSummary.xml`` entries to Notes/Tables, optionally keyword-filtered."""

    needle_set = tuple(k.strip().lower() for k in (keywords or ()) if k and k.strip())
    selected: list[FilingReportEntry] = []
    for entry in entries:
        category = entry.menu_category.strip().lower()
        if category not in {"notes", "tables"}:
            continue
        if needle_set:
            haystack = f"{entry.short_name} {entry.long_name}".lower()
            if not any(needle in haystack for needle in needle_set):
                continue
        selected.append(entry)
    return tuple(selected)


def _locators(link_elem: ET.Element) -> dict[str, tuple[str, str]]:
    locs: dict[str, tuple[str, str]] = {}
    for child in link_elem:
        if _local_name(child.tag) != "loc":
            continue
        label = _xlink(child, "label")
        parsed = parse_concept_href(_xlink(child, "href"))
        if label and parsed is not None:
            locs[label] = parsed
    return locs


def parse_calculation_linkbase(xml_text: str) -> tuple[CalculationArc, ...]:
    """Parse ``*_cal.xml`` signed calculation relationships."""

    root = ET.fromstring(xml_text)
    arcs: list[CalculationArc] = []
    for link in root.iter():
        if _local_name(link.tag) != "calculationLink":
            continue
        role = _xlink(link, "role")
        locs = _locators(link)
        for child in link:
            if _local_name(child.tag) != "calculationArc":
                continue
            parent = locs.get(_xlink(child, "from"))
            item = locs.get(_xlink(child, "to"))
            if parent is None or item is None:
                continue
            arcs.append(
                CalculationArc(
                    role=role,
                    parent_taxonomy=parent[0],
                    parent_concept=parent[1],
                    child_taxonomy=item[0],
                    child_concept=item[1],
                    weight=_parse_decimal(child.attrib.get("weight", "1"), "1"),
                    order=_parse_decimal(child.attrib.get("order", "0"), "0"),
                )
            )
    arcs.sort(key=lambda a: (a.role, a.parent_taxonomy, a.parent_concept, a.order, a.child_concept))
    return tuple(arcs)


def parse_presentation_linkbase(xml_text: str) -> tuple[PresentationArc, ...]:
    """Parse ``*_pre.xml`` presentation hierarchy relationships."""

    root = ET.fromstring(xml_text)
    arcs: list[PresentationArc] = []
    for link in root.iter():
        if _local_name(link.tag) != "presentationLink":
            continue
        role = _xlink(link, "role")
        locs = _locators(link)
        for child in link:
            if _local_name(child.tag) != "presentationArc":
                continue
            parent = locs.get(_xlink(child, "from"))
            item = locs.get(_xlink(child, "to"))
            if parent is None or item is None:
                continue
            arcs.append(
                PresentationArc(
                    role=role,
                    parent_taxonomy=parent[0],
                    parent_concept=parent[1],
                    child_taxonomy=item[0],
                    child_concept=item[1],
                    order=_parse_decimal(child.attrib.get("order", "0"), "0"),
                )
            )
    arcs.sort(key=lambda a: (a.role, a.parent_taxonomy, a.parent_concept, a.order, a.child_concept))
    return tuple(arcs)


def parse_label_linkbase(xml_text: str) -> dict[tuple[str, str], str]:
    """Parse ``*_lab.xml`` into ``{(taxonomy, concept): label}``."""

    root = ET.fromstring(xml_text)
    labels: dict[tuple[str, str], str] = {}
    for link in root.iter():
        if _local_name(link.tag) != "labelLink":
            continue
        locs = _locators(link)
        res_labels: dict[str, tuple[str, str]] = {}
        for child in link:
            if _local_name(child.tag) != "label":
                continue
            res_id = _xlink(child, "label")
            role = _xlink(child, "role")
            text = re.sub(r"\s+", " ", "".join(child.itertext())).strip()
            if res_id and text:
                existing = res_labels.get(res_id)
                if existing is None or existing[0].endswith("/label") is False and role.endswith("/label"):
                    res_labels[res_id] = (role, text)
        for child in link:
            if _local_name(child.tag) != "labelArc":
                continue
            concept = locs.get(_xlink(child, "from"))
            label_entry = res_labels.get(_xlink(child, "to"))
            if concept is not None and label_entry is not None:
                role, text = label_entry
                if concept not in labels or role.endswith("/label"):
                    labels[concept] = text
    return labels


class _StatementTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[tuple[str, ...]] = []
        self._in_tr = False
        self._in_cell = False
        self._cell_parts: list[str] = []
        self._current_row: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower == "tr":
            self._in_tr = True
            self._current_row = []
        elif lower in {"td", "th"} and self._in_tr:
            self._in_cell = True
            self._cell_parts = []

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in {"td", "th"} and self._in_cell:
            raw = "".join(self._cell_parts).replace("\xa0", " ")
            text = re.sub(r"\s+", " ", raw).strip()
            if text and text != "$":
                self._current_row.append(text)
            self._in_cell = False
        elif lower == "tr" and self._in_tr:
            if self._current_row:
                self.rows.append(tuple(self._current_row))
            self._in_tr = False

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell_parts.append(data)


def extract_html_statement_table(html_text: str) -> tuple[tuple[str, ...], ...]:
    """Extract clean, non-empty table rows from rendered ``R*.htm`` statement HTML."""

    parser = _StatementTableParser()
    parser.feed(html_text)
    parser.close()
    return tuple(parser.rows)


def _parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def _normalize_instance_measure(measure: str) -> str:
    cleaned = measure.strip()
    if ":" in cleaned:
        prefix, _, local = cleaned.partition(":")
        if prefix.lower() == "iso4217":
            return local.upper()
        return local
    return cleaned


def _parse_unit_measure(unit_elem: ET.Element) -> str | None:
    measures: list[str] = []
    numerator: list[str] = []
    denominator: list[str] = []
    for child in unit_elem:
        name = _local_name(child.tag)
        if name == "measure" and child.text:
            measures.append(_normalize_instance_measure(child.text))
        elif name == "divide":
            for part in child:
                part_name = _local_name(part.tag)
                target = numerator if part_name == "unitNumerator" else denominator if part_name == "unitDenominator" else None
                if target is None:
                    continue
                for sub in part:
                    if _local_name(sub.tag) == "measure" and sub.text:
                        target.append(_normalize_instance_measure(sub.text))
    if numerator and denominator:
        return f"{numerator[0]}/{denominator[0]}"
    return measures[0] if measures else None


def parse_instance_custom_facts(
    xml_text: str,
    *,
    accession: str,
    filed: date,
    form: str = "10-K",
) -> tuple[XbrlFact, ...]:
    """Extract consolidated custom-namespace numeric facts from ``*_htm.xml``.

    SEC's ``companyfacts`` JSON strips company extension namespaces; this parser
    recovers consolidated non-dimensional custom tags cleanly with exact period
    context and unit bindings.
    """

    ns_map: dict[str, str] = {}
    root: ET.Element | None = None
    for event, obj in ET.iterparse(io.StringIO(xml_text), events=("start-ns", "start")):
        if event == "start-ns":
            prefix, uri = obj
            if uri and prefix:
                ns_map.setdefault(uri, prefix)
        elif event == "start" and root is None:
            root = obj
    if root is None:
        return ()

    contexts: dict[str, tuple[date | None, date]] = {}
    units: dict[str, str] = {}
    facts: list[XbrlFact] = []

    for child in root:
        tag_name = _local_name(child.tag)
        if tag_name == "context":
            ctx_id = child.attrib.get("id", "").strip()
            if not ctx_id:
                continue
            has_dimension = any(
                _local_name(desc.tag) in {"segment", "explicitMember", "typedMember"}
                for desc in child.iter()
            )
            if has_dimension:
                continue
            start_d: date | None = None
            end_d: date | None = None
            instant_d: date | None = None
            for sub in child.iter():
                sname = _local_name(sub.tag)
                if sname == "instant":
                    instant_d = _parse_iso_date(sub.text)
                elif sname == "startDate":
                    start_d = _parse_iso_date(sub.text)
                elif sname == "endDate":
                    end_d = _parse_iso_date(sub.text)
            if instant_d is not None:
                contexts[ctx_id] = (None, instant_d)
            elif start_d is not None and end_d is not None and start_d <= end_d:
                contexts[ctx_id] = (start_d, end_d)
        elif tag_name == "unit":
            unit_id = child.attrib.get("id", "").strip()
            measure = _parse_unit_measure(child)
            if unit_id and measure:
                units[unit_id] = measure

    for child in root:
        if "}" not in child.tag:
            continue
        uri, concept = child.tag[1:].split("}", 1)
        taxonomy = ns_map.get(uri, "")
        if not taxonomy or taxonomy.lower() in STANDARD_INSTANCE_PREFIXES:
            continue
        ctx_ref = child.attrib.get("contextRef", "").strip()
        unit_ref = child.attrib.get("unitRef", "").strip()
        if ctx_ref not in contexts or unit_ref not in units:
            continue
        raw_val = (child.text or "").strip()
        if not raw_val:
            continue
        try:
            value = Decimal(raw_val)
        except (InvalidOperation, ValueError):
            continue
        if not value.is_finite():
            continue
        start_d, end_d = contexts[ctx_ref]
        facts.append(
            XbrlFact(
                taxonomy=taxonomy,
                concept=concept,
                unit=units[unit_ref],
                value=value,
                start=start_d,
                end=end_d,
                filed=filed,
                accession=accession,
                form=form,
            )
        )

    facts.sort(key=lambda f: (f.taxonomy, f.concept, f.unit, f.end, f.start or f.end, f.filed))
    return tuple(facts)


def propose_calculation_mappings(
    facts: CompanyFacts,
    cal_arcs: Iterable[CalculationArc],
    missing_lines: Iterable[str],
    *,
    cik: int,
    symbol: str,
    accession: str,
    as_of: date,
) -> tuple[CompanyMappingRule, ...]:
    """Propose deterministic ``weighted_sum`` rules from complete ``*_cal.xml`` groups.

    Only emits a rule when **100%** of a calculation parent's child concepts exist
    in ``facts`` for ``accession``, preventing partial calculation roll-ups.
    """

    grouped: dict[tuple[str, str, str], list[CalculationArc]] = {}
    for arc in cal_arcs:
        grouped.setdefault((arc.role, arc.parent_taxonomy, arc.parent_concept), []).append(arc)

    accession_facts = [
        fact for fact in facts.facts if fact.accession == accession and fact.filed <= as_of
    ]
    reported_concepts = {(fact.taxonomy, fact.concept, fact.unit) for fact in accession_facts}
    source_filed = max((fact.filed for fact in accession_facts), default=as_of)
    currency = detect_reporting_currency(facts)

    proposals: list[CompanyMappingRule] = []
    for line_name in missing_lines:
        line = STATEMENT_LINES_BY_NAME.get(line_name)
        if line is None:
            continue
        expected_unit = resolve_unit_for_currency(line.unit, currency)
        candidate_keys = {(ref.taxonomy, ref.concept) for ref in line.candidates}
        matching_groups = [
            (key, arcs)
            for key, arcs in grouped.items()
            if (key[1], key[2]) in candidate_keys
        ]
        for (role, parent_tax, parent_concept), arcs in matching_groups:
            if not arcs:
                continue
            if not all(
                (arc.child_taxonomy, arc.child_concept, expected_unit) in reported_concepts
                for arc in arcs
            ):
                continue
            terms = tuple(
                MappingTerm(
                    taxonomy=arc.child_taxonomy,
                    concept=arc.child_concept,
                    weight=arc.weight,
                )
                for arc in arcs
            )
            excerpt = "; ".join(
                f"{term.weight:+}*{term.taxonomy}:{term.concept}" for term in terms
            )
            proposals.append(
                CompanyMappingRule(
                    cik=int(cik),
                    symbol=symbol.upper(),
                    canonical_line=line_name,
                    rule_version=1,
                    rule_kind="weighted_sum",
                    terms=terms,
                    effective_from_filed=None,
                    effective_to_filed=None,
                    source_accession=accession,
                    source_filed=source_filed,
                    evidence_source="cal_linkbase",
                    evidence_excerpt=f"{parent_tax}:{parent_concept} ({role}) <- {excerpt}"[:500],
                    authored_by="deterministic_linkbase",
                    status="candidate",
                )
            )
            break
    return tuple(proposals)
