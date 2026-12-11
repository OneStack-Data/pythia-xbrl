"""Typed, point-in-time facts parsed from SEC EDGAR XBRL ``companyfacts`` JSON.

This module performs no I/O.  It turns the ``data.sec.gov/api/xbrl/companyfacts``
payload into immutable ``XbrlFact`` records and answers one question
deterministically: *which value for this concept and period was publicly known
on a given date?*

Important: the ``fy``/``fp`` fields in companyfacts describe the *filing* that
reported a fact, not the fact's own period (a 10-K carries prior-year comparatives
tagged with the filing's ``fy``).  Period identity is therefore always taken from
the fact's ``start``/``end`` dates.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

CURRENCY_PROBE_CONCEPTS = (
    ("us-gaap", "Assets"),
    ("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"),
    ("us-gaap", "Revenues"),
    ("us-gaap", "NetIncomeLoss"),
    ("us-gaap", "StockholdersEquity"),
    ("ifrs-full", "Assets"),
    ("ifrs-full", "Revenue"),
)

PERIODIC_REPORT_FORMS = frozenset(
    {
        "10-K",
        "10-K/A",
        "10-KT",
        "10-KT/A",
        "10-Q",
        "10-Q/A",
        "10-QT",
        "10-QT/A",
        "20-F",
        "20-F/A",
        "40-F",
        "40-F/A",
        "6-K",
        "6-K/A",
    }
)

QUARTER_MIN_DAYS = 80
QUARTER_MAX_DAYS = 100
ANNUAL_MIN_DAYS = 350
ANNUAL_MAX_DAYS = 380


@dataclass(frozen=True, slots=True)
class XbrlFact:
    """One reported XBRL value with its exact public-availability date."""

    taxonomy: str
    concept: str
    unit: str
    value: Decimal
    start: date | None
    end: date
    filed: date
    accession: str
    form: str
    filing_fiscal_year: int | None = None
    filing_fiscal_period: str | None = None
    frame: str | None = None

    @property
    def is_instant(self) -> bool:
        return self.start is None

    @property
    def duration_days(self) -> int | None:
        if self.start is None:
            return None
        return (self.end - self.start).days + 1

    @property
    def is_quarter_duration(self) -> bool:
        days = self.duration_days
        return days is not None and QUARTER_MIN_DAYS <= days <= QUARTER_MAX_DAYS

    @property
    def is_annual_duration(self) -> bool:
        days = self.duration_days
        return days is not None and ANNUAL_MIN_DAYS <= days <= ANNUAL_MAX_DAYS

    @property
    def period_key(self) -> tuple[date | None, date]:
        return (self.start, self.end)


@dataclass(frozen=True, slots=True)
class CompanyFacts:
    cik: int
    entity_name: str
    facts: tuple[XbrlFact, ...]
    _by_concept: dict[tuple[str, str, str], tuple[XbrlFact, ...]] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        grouped: dict[tuple[str, str, str], list[XbrlFact]] = {}
        for fact in self.facts:
            grouped.setdefault((fact.taxonomy, fact.concept, fact.unit), []).append(fact)
        index = {key: tuple(values) for key, values in grouped.items()}
        object.__setattr__(self, "_by_concept", index)

    def for_concept(self, taxonomy: str, concept: str, unit: str) -> tuple[XbrlFact, ...]:
        return self._by_concept.get((taxonomy, concept, unit), ())

    def has_concept(self, taxonomy: str, concept: str) -> bool:
        return any(key[0] == taxonomy and key[1] == concept for key in self._by_concept)


def _parse_date(value: Any) -> date | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _parse_decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _parse_fiscal_year(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _parse_row(
    taxonomy: str, concept: str, unit: str, row: Mapping[str, Any], forms: frozenset[str]
) -> XbrlFact | None:
    form = row.get("form")
    if not isinstance(form, str) or form not in forms:
        return None
    end = _parse_date(row.get("end"))
    filed = _parse_date(row.get("filed"))
    value = _parse_decimal(row.get("val"))
    accession = row.get("accn")
    if end is None or filed is None or value is None or not isinstance(accession, str):
        return None
    start = _parse_date(row.get("start"))
    if start is not None and start > end:
        return None
    frame = row.get("frame")
    fiscal_period = row.get("fp")
    return XbrlFact(
        taxonomy=taxonomy,
        concept=concept,
        unit=unit,
        value=value,
        start=start,
        end=end,
        filed=filed,
        accession=accession,
        form=form,
        filing_fiscal_year=_parse_fiscal_year(row.get("fy")),
        filing_fiscal_period=fiscal_period if isinstance(fiscal_period, str) else None,
        frame=frame if isinstance(frame, str) else None,
    )


def parse_company_facts(
    payload: Mapping[str, Any], *, forms: Iterable[str] = PERIODIC_REPORT_FORMS
) -> CompanyFacts:
    """Parse a companyfacts payload, keeping only periodic-report facts.

    Malformed rows (missing dates, non-numeric values, unknown forms) are skipped
    rather than raising, because one bad row must not discard a company.
    """

    allowed_forms = frozenset(forms)
    cik_raw = payload.get("cik")
    try:
        cik = int(cik_raw)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"companyfacts payload has no valid cik: {cik_raw!r}") from exc
    entity_name = payload.get("entityName")
    facts: list[XbrlFact] = []
    taxonomies = payload.get("facts")
    if isinstance(taxonomies, Mapping):
        for taxonomy, concepts in taxonomies.items():
            if not isinstance(concepts, Mapping):
                continue
            for concept, body in concepts.items():
                units = body.get("units") if isinstance(body, Mapping) else None
                if not isinstance(units, Mapping):
                    continue
                for unit, rows in units.items():
                    if not isinstance(rows, list):
                        continue
                    for row in rows:
                        if not isinstance(row, Mapping):
                            continue
                        fact = _parse_row(taxonomy, concept, unit, row, allowed_forms)
                        if fact is not None:
                            facts.append(fact)
    facts.sort(key=lambda f: (f.taxonomy, f.concept, f.unit, f.end, f.start or f.end, f.filed))
    return CompanyFacts(
        cik=cik,
        entity_name=entity_name if isinstance(entity_name, str) else "",
        facts=tuple(facts),
    )


def known_as_of(facts: Iterable[XbrlFact], as_of: date) -> tuple[XbrlFact, ...]:
    """Facts whose filing was public on or before ``as_of``."""

    return tuple(fact for fact in facts if fact.filed <= as_of)


def latest_by_period(
    facts: Iterable[XbrlFact], as_of: date
) -> dict[tuple[date | None, date], XbrlFact]:
    """For each period, the value from the most recent filing public by ``as_of``.

    A later filing that restates a period supersedes the original only from its
    own ``filed`` date onward, so restated values never leak backwards in time.
    Ties on ``filed`` resolve to the lexicographically greatest accession number.
    """

    selected: dict[tuple[date | None, date], XbrlFact] = {}
    for fact in known_as_of(facts, as_of):
        current = selected.get(fact.period_key)
        if current is None or (fact.filed, fact.accession) > (current.filed, current.accession):
            selected[fact.period_key] = fact
    return selected


def merge_company_facts(base: CompanyFacts, extra: Iterable[XbrlFact]) -> CompanyFacts:
    """Return a new ``CompanyFacts`` merging ``base`` and deduplicated ``extra`` facts."""

    extras = tuple(extra)
    if not extras:
        return base
    seen = {
        (f.taxonomy, f.concept, f.unit, f.start, f.end, f.filed, f.accession, f.value): f
        for f in base.facts
    }
    for fact in extras:
        key = (
            fact.taxonomy,
            fact.concept,
            fact.unit,
            fact.start,
            fact.end,
            fact.filed,
            fact.accession,
            fact.value,
        )
        seen.setdefault(key, fact)
    merged = sorted(
        seen.values(),
        key=lambda f: (f.taxonomy, f.concept, f.unit, f.end, f.start or f.end, f.filed),
    )
    return CompanyFacts(cik=base.cik, entity_name=base.entity_name, facts=tuple(merged))


def parse_company_facts_bundle(
    payloads: Sequence[Mapping[str, Any]],
    *,
    forms: Iterable[str] = PERIODIC_REPORT_FORMS,
) -> CompanyFacts:
    """Parse and merge a primary ``companyfacts`` payload plus predecessor payloads."""

    if not payloads:
        raise ValueError("parse_company_facts_bundle requires at least one payload")
    combined = parse_company_facts(payloads[0], forms=forms)
    for payload in payloads[1:]:
        extra = parse_company_facts(payload, forms=forms)
        combined = merge_company_facts(combined, extra.facts)
    return combined


def load_company_facts(
    sec_client: Any,
    cik: int,
    *,
    forms: Iterable[str] = PERIODIC_REPORT_FORMS,
) -> CompanyFacts:
    """Load parsed ``CompanyFacts`` including predecessor CIKs when supported."""

    if hasattr(sec_client, "company_facts_with_predecessors"):
        return parse_company_facts_bundle(
            sec_client.company_facts_with_predecessors(cik), forms=forms
        )
    return parse_company_facts(sec_client.company_facts(cik), forms=forms)


def _is_iso_currency(unit: str) -> bool:
    return len(unit) == 3 and unit.isalpha() and unit.isupper()


def detect_reporting_currency(facts: CompanyFacts) -> str:
    """Detect the filer's primary reporting currency (``USD`` when reported)."""

    counts: Counter[str] = Counter()
    for taxonomy, concept in CURRENCY_PROBE_CONCEPTS:
        for (fact_tax, fact_concept, unit), group in facts._by_concept.items():
            if fact_tax == taxonomy and fact_concept == concept and _is_iso_currency(unit):
                counts[unit] += len(group)
    if counts.get("USD", 0) > 0:
        return "USD"
    if counts:
        return min(counts.most_common(), key=lambda item: (-item[1], item[0]))[0]
    fallback: Counter[str] = Counter()
    for (_, _, unit), group in facts._by_concept.items():
        if _is_iso_currency(unit):
            fallback[unit] += len(group)
    if fallback.get("USD", 0) > 0 or not fallback:
        return "USD"
    return min(fallback.most_common(), key=lambda item: (-item[1], item[0]))[0]


def resolve_unit_for_currency(canonical_unit: str, currency: str) -> str:
    """Map canonical USD unit specifications to the filer's reporting currency."""

    if canonical_unit == "USD":
        return currency
    if canonical_unit == "USD/shares":
        return f"{currency}/shares"
    return canonical_unit
