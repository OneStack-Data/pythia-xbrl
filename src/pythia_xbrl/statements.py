"""Point-in-time annual and discrete-quarter statements from XBRL facts.

Pure and deterministic: given ``CompanyFacts`` and an ``as_of`` date, every value
comes only from filings public on or before ``as_of``.

Discrete quarters
-----------------
10-Q filers report income items as 3-month values but cash-flow items as
fiscal-year-to-date (YTD) values, and the fourth quarter is almost never reported
on its own.  For additive lines a quarter that is not reported directly is
derived from the cumulative fact that ends with it::

    quarter_k = cumulative(fiscal_year_start .. end_k) - sum(quarter_1 .. quarter_{k-1})

so Q4 = FY - (Q1 + Q2 + Q3) and a cash-flow Q2 = H1 - Q1.  Non-additive lines
(EPS, weighted shares) are never derived.

Fiscal-year labels use the calendar year of the fiscal year end, except that a
52/53-week year ending in the first seven days of January belongs to the prior
year.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from enum import Enum
from typing import Any

from pythia_xbrl.concepts import (
    STATEMENT_LINES,
    STATEMENT_LINES_BY_NAME,
    PeriodKind,
    StatementLine,
    is_bank_sic_code,
    line_for_sic,
)
from pythia_xbrl.facts import (
    CompanyFacts,
    XbrlFact,
    detect_reporting_currency,
    latest_by_period,
    resolve_unit_for_currency,
)

PeriodKey = tuple[date | None, date]

# Inclusive day ranges for 3-, 6-, 9- and 12-month fiscal periods.
_CUMULATIVE_QUARTER_DAYS = ((80, 100), (170, 195), (260, 285), (350, 380))
_DIRECT_QUARTER_START_SLACK_DAYS = 7


class PeriodType(str, Enum):
    ANNUAL = "annual"
    QUARTER = "quarter"


class Derivation(str, Enum):
    REPORTED = "reported"
    DERIVED_FROM_CUMULATIVE = "derived_from_cumulative"
    DERIVED_FROM_COMPONENTS = "derived_from_components"
    DERIVED_FROM_IDENTITY = "derived_from_identity"
    COMPANY_MAPPING = "company_mapping"


@dataclass(frozen=True, slots=True)
class StatementValue:
    line: str
    value: Decimal
    unit: str
    concept: str
    start: date | None
    end: date
    filed: date
    accession: str
    derivation: Derivation
    inputs: tuple[PeriodKey, ...]
    mapping_id: str | None = None
    source_tier: str = "companyfacts_direct"


@dataclass(frozen=True, slots=True)
class PeriodStatement:
    period_type: PeriodType
    fiscal_year: int
    fiscal_quarter: int | None
    start: date
    end: date
    values: Mapping[str, StatementValue] = field(default_factory=dict)

    def get(self, line: str) -> Decimal | None:
        item = self.values.get(line)
        return item.value if item is not None else None


@dataclass(frozen=True, slots=True)
class CompanyStatements:
    cik: int
    entity_name: str
    as_of: date
    annual: tuple[PeriodStatement, ...]
    quarterly: tuple[PeriodStatement, ...]


@dataclass(frozen=True, slots=True)
class _FiscalYear:
    label: int
    start: date
    end: date | None


def cumulative_quarter_count(start: date, end: date) -> int | None:
    """1-4 when ``start..end`` spans roughly 3, 6, 9 or 12 months."""

    days = (end - start).days + 1
    for count, (low, high) in enumerate(_CUMULATIVE_QUARTER_DAYS, start=1):
        if low <= days <= high:
            return count
    return None


def fiscal_year_label(fiscal_year_end: date) -> int:
    if fiscal_year_end.month == 1 and fiscal_year_end.day <= 7:
        return fiscal_year_end.year - 1
    return fiscal_year_end.year


def resolve_line_facts(
    facts: CompanyFacts,
    line: StatementLine,
    as_of: date,
    *,
    sic: int | str | None = None,
    reporting_currency: str | None = None,
) -> dict[PeriodKey, XbrlFact]:
    """Per-period fact for ``line`` as of ``as_of``, honouring candidate order.

    For each period the first candidate concept that reported it wins; within a
    concept the most recent filing public by ``as_of`` wins.
    """

    effective_line = line_for_sic(line, sic)
    currency = reporting_currency or detect_reporting_currency(facts)
    target_unit = resolve_unit_for_currency(effective_line.unit, currency)
    merged: dict[PeriodKey, XbrlFact] = {}
    for candidate in effective_line.candidates:
        per_period = latest_by_period(
            facts.for_concept(candidate.taxonomy, candidate.concept, target_unit), as_of
        )
        for key, fact in per_period.items():
            if effective_line.kind is PeriodKind.INSTANT and not fact.is_instant:
                continue
            if effective_line.kind is PeriodKind.DURATION and fact.is_instant:
                continue
            merged.setdefault(key, fact)
    return merged


def _fiscal_years(resolved: Mapping[str, Mapping[PeriodKey, XbrlFact]]) -> list[_FiscalYear]:
    starts_by_end: dict[date, Counter[date]] = {}
    for line in STATEMENT_LINES:
        if line.kind is not PeriodKind.DURATION:
            continue
        for fact in resolved[line.name].values():
            if fact.start is not None and fact.is_annual_duration:
                starts_by_end.setdefault(fact.end, Counter())[fact.start] += 1
    closed: list[_FiscalYear] = []
    for end in sorted(starts_by_end):
        start = min(starts_by_end[end].most_common(), key=lambda item: (-item[1], item[0]))[0]
        if closed and closed[-1].end is not None and start <= closed[-1].end:
            continue
        closed.append(_FiscalYear(fiscal_year_label(end), start, end))
    if closed and closed[-1].end is not None:
        last = closed[-1]
        closed.append(_FiscalYear(last.label + 1, last.end + timedelta(days=1), None))
    return closed


def _within(year: _FiscalYear, fact: XbrlFact) -> bool:
    if fact.start is None or fact.start < year.start:
        return False
    return year.end is None or fact.end <= year.end


def _quarter_calendar(
    year: _FiscalYear, resolved: Mapping[str, Mapping[PeriodKey, XbrlFact]]
) -> dict[int, date]:
    ends_by_index: dict[int, Counter[date]] = {}
    for line in STATEMENT_LINES:
        if line.kind is not PeriodKind.DURATION:
            continue
        for fact in resolved[line.name].values():
            if not _within(year, fact):
                continue
            if fact.start != year.start and not fact.is_quarter_duration:
                continue
            index = cumulative_quarter_count(year.start, fact.end)
            if index is not None:
                ends_by_index.setdefault(index, Counter())[fact.end] += 1
    calendar = {
        index: min(counter.most_common(), key=lambda item: (-item[1], item[0]))[0]
        for index, counter in ends_by_index.items()
    }
    if year.end is not None:
        calendar[4] = year.end
    return calendar


def _value_from_fact(
    line: StatementLine,
    fact: XbrlFact,
    *,
    derivation: Derivation = Derivation.REPORTED,
    mapping_id: str | None = None,
    source_tier: str = "companyfacts_direct",
) -> StatementValue:
    return StatementValue(
        line=line.name,
        value=fact.value,
        unit=fact.unit,
        concept=f"{fact.taxonomy}:{fact.concept}",
        start=fact.start,
        end=fact.end,
        filed=fact.filed,
        accession=fact.accession,
        derivation=derivation,
        inputs=(fact.period_key,),
        mapping_id=mapping_id,
        source_tier=source_tier,
    )


def _direct_quarter(
    merged: Mapping[PeriodKey, tuple[XbrlFact, str | None]], start: date, end: date
) -> tuple[XbrlFact, str | None] | None:
    exact = merged.get((start, end))
    if exact is not None:
        return exact
    for (fact_start, fact_end), item in merged.items():
        fact = item[0]
        if (
            fact_end == end
            and fact_start is not None
            and fact.is_quarter_duration
            and abs((fact_start - start).days) <= _DIRECT_QUARTER_START_SLACK_DAYS
        ):
            return item
    return None


def _quarter_values(
    line: StatementLine,
    merged: Mapping[PeriodKey, tuple[XbrlFact, str | None]],
    year: _FiscalYear,
    quarters: Mapping[int, tuple[date, date]],
) -> dict[int, StatementValue]:
    values: dict[int, StatementValue] = {}
    for index in sorted(quarters):
        start, end = quarters[index]
        direct = _direct_quarter(merged, start, end)
        if direct is not None:
            fact, mapping_id = direct
            if mapping_id is not None:
                values[index] = _value_from_fact(
                    line,
                    fact,
                    derivation=Derivation.COMPANY_MAPPING,
                    mapping_id=mapping_id,
                    source_tier="company_mapping_verified",
                )
            else:
                values[index] = _value_from_fact(line, fact)
            continue
        if not line.additive:
            continue
        cumulative_item = merged.get((year.start, end))
        previous = [values.get(prior) for prior in range(1, index)]
        if cumulative_item is None or any(item is None for item in previous):
            continue
        cumulative, mapping_id = cumulative_item
        prior_values = [item for item in previous if item is not None]
        inputs = {cumulative.period_key}
        for item in prior_values:
            inputs.update(item.inputs)
        effective_mapping_id = mapping_id or next(
            (item.mapping_id for item in prior_values if item.mapping_id is not None), None
        )
        source_tier = (
            "company_mapping_verified" if effective_mapping_id is not None else "companyfacts_direct"
        )
        values[index] = StatementValue(
            line=line.name,
            value=cumulative.value - sum((item.value for item in prior_values), Decimal(0)),
            unit=cumulative.unit,
            concept=f"{cumulative.taxonomy}:{cumulative.concept}",
            start=start,
            end=end,
            filed=max([cumulative.filed, *(item.filed for item in prior_values)]),
            accession=cumulative.accession,
            derivation=Derivation.DERIVED_FROM_CUMULATIVE,
            inputs=tuple(sorted(inputs, key=lambda key: (key[1], key[0] or key[1]))),
            mapping_id=effective_mapping_id,
            source_tier=source_tier,
        )
    return values


def _resolve_with_mappings(
    facts: CompanyFacts,
    as_of: date,
    *,
    sic: int | str | None = None,
    company_mappings: Iterable[Any] = (),
) -> dict[str, dict[PeriodKey, tuple[XbrlFact, str | None]]]:
    currency = detect_reporting_currency(facts)
    rules = [rule for rule in company_mappings if getattr(rule, "status", None) == "verified"]
    resolved: dict[str, dict[PeriodKey, tuple[XbrlFact, str | None]]] = {}
    for line in STATEMENT_LINES:
        direct = resolve_line_facts(facts, line, as_of, sic=sic, reporting_currency=currency)
        combined: dict[PeriodKey, tuple[XbrlFact, str | None]] = {
            key: (fact, None) for key, fact in direct.items()
        }
        matching_rules = sorted(
            (rule for rule in rules if rule.canonical_line == line.name),
            key=lambda rule: rule.rule_version,
            reverse=True,
        )
        if matching_rules:
            from pythia_xbrl.mappings import evaluate_mapping_rule

            for rule in matching_rules:
                mapped = evaluate_mapping_rule(rule, facts, as_of)
                mapping_id = getattr(rule, "id", None) or (
                    f"cik:{rule.cik}:{rule.canonical_line}:v{rule.rule_version}"
                )
                for key, fact in mapped.items():
                    if rule.rule_kind == "sector_override" or key not in combined:
                        combined[key] = (fact, mapping_id)
        resolved[line.name] = combined
    return resolved


def _reconcile_revenue_with_gross_profit(
    values: dict[str, StatementValue],
    *,
    facts: CompanyFacts,
    as_of: date,
    sic: int | str | None,
    reporting_currency: str,
    year: _FiscalYear | None = None,
    quarter_index: int | None = None,
    quarters: Mapping[int, tuple[date, date]] | None = None,
) -> None:
    if is_bank_sic_code(sic):
        return
    revenue = values.get("revenue")
    cost_of_revenue = values.get("cost_of_revenue")
    gross_profit = values.get("gross_profit")
    if (
        revenue is None
        or cost_of_revenue is None
        or gross_profit is None
        or revenue.derivation is Derivation.COMPANY_MAPPING
        or gross_profit.derivation is Derivation.DERIVED_FROM_IDENTITY
    ):
        return
    if not (revenue.unit == cost_of_revenue.unit == gross_profit.unit):
        return
    expected_revenue = cost_of_revenue.value + gross_profit.value
    tolerance = max(Decimal("1000000"), abs(revenue.value) * Decimal("0.01"))
    if abs(revenue.value - expected_revenue) <= tolerance:
        return

    rev_line = line_for_sic(STATEMENT_LINES_BY_NAME["revenue"], sic)
    target_unit = resolve_unit_for_currency(rev_line.unit, reporting_currency)
    period_key: PeriodKey = (revenue.start, revenue.end)
    for candidate in rev_line.candidates:
        concept_name = f"{candidate.taxonomy}:{candidate.concept}"
        if concept_name == revenue.concept:
            continue
        per_period = latest_by_period(
            facts.for_concept(candidate.taxonomy, candidate.concept, target_unit),
            as_of,
        )
        filtered = {key: fact for key, fact in per_period.items() if not fact.is_instant}
        if year is None or quarter_index is None or quarters is None:
            alt_fact = filtered.get(period_key)
            if alt_fact is None:
                continue
            alt_value = _value_from_fact(rev_line, alt_fact)
        else:
            tagged = {key: (fact, None) for key, fact in filtered.items()}
            alt_value = _quarter_values(rev_line, tagged, year, quarters).get(quarter_index)
            if alt_value is None:
                continue
        if alt_value.value <= Decimal(0):
            continue
        match_tolerance = max(Decimal("1000000"), abs(alt_value.value) * Decimal("0.005"))
        if abs(alt_value.value - expected_revenue) <= match_tolerance:
            values["revenue"] = alt_value
            return


def build_statements(
    facts: CompanyFacts,
    as_of: date,
    *,
    sic: int | str | None = None,
    company_mappings: Iterable[Any] = (),
    apply_derivations: bool = True,
) -> CompanyStatements:
    """Annual and discrete-quarter statements known as of ``as_of``."""

    reporting_currency = detect_reporting_currency(facts)
    resolved_tagged = _resolve_with_mappings(
        facts, as_of, sic=sic, company_mappings=company_mappings
    )
    resolved_plain: dict[str, dict[PeriodKey, XbrlFact]] = {
        name: {key: pair[0] for key, pair in items.items()}
        for name, items in resolved_tagged.items()
    }
    annual: list[PeriodStatement] = []
    quarterly: list[PeriodStatement] = []
    for year in _fiscal_years(resolved_plain):
        if year.end is not None:
            values: dict[str, StatementValue] = {}
            for line in STATEMENT_LINES:
                key: PeriodKey = (
                    (None, year.end) if line.kind is PeriodKind.INSTANT else (year.start, year.end)
                )
                pair = resolved_tagged[line.name].get(key)
                if pair is not None:
                    fact, mapping_id = pair
                    if mapping_id is not None:
                        values[line.name] = _value_from_fact(
                            line,
                            fact,
                            derivation=Derivation.COMPANY_MAPPING,
                            mapping_id=mapping_id,
                            source_tier="company_mapping_verified",
                        )
                    else:
                        values[line.name] = _value_from_fact(line, fact)
            if values:
                _reconcile_revenue_with_gross_profit(
                    values,
                    facts=facts,
                    as_of=as_of,
                    sic=sic,
                    reporting_currency=reporting_currency,
                )
                annual.append(
                    PeriodStatement(
                        PeriodType.ANNUAL, year.label, None, year.start, year.end, values
                    )
                )

        calendar = _quarter_calendar(year, resolved_plain)
        quarters: dict[int, tuple[date, date]] = {}
        for index in sorted(calendar):
            if index == 1:
                quarters[index] = (year.start, calendar[index])
            elif index - 1 in calendar:
                quarters[index] = (calendar[index - 1] + timedelta(days=1), calendar[index])

        per_quarter: dict[int, dict[str, StatementValue]] = {index: {} for index in quarters}
        for line in STATEMENT_LINES:
            merged = resolved_tagged[line.name]
            if line.kind is PeriodKind.INSTANT:
                for index, (_, end) in quarters.items():
                    pair = merged.get((None, end))
                    if pair is not None:
                        fact, mapping_id = pair
                        if mapping_id is not None:
                            per_quarter[index][line.name] = _value_from_fact(
                                line,
                                fact,
                                derivation=Derivation.COMPANY_MAPPING,
                                mapping_id=mapping_id,
                                source_tier="company_mapping_verified",
                            )
                        else:
                            per_quarter[index][line.name] = _value_from_fact(line, fact)
                continue
            for index, value in _quarter_values(line, merged, year, quarters).items():
                per_quarter[index][line.name] = value
        for index in sorted(quarters):
            if per_quarter[index]:
                _reconcile_revenue_with_gross_profit(
                    per_quarter[index],
                    facts=facts,
                    as_of=as_of,
                    sic=sic,
                    reporting_currency=reporting_currency,
                    year=year,
                    quarter_index=index,
                    quarters=quarters,
                )
                start, end = quarters[index]
                quarterly.append(
                    PeriodStatement(
                        PeriodType.QUARTER, year.label, index, start, end, per_quarter[index]
                    )
                )

    statements = CompanyStatements(
        cik=facts.cik,
        entity_name=facts.entity_name,
        as_of=as_of,
        annual=tuple(annual),
        quarterly=tuple(quarterly),
    )
    if apply_derivations:
        from pythia_xbrl.derivations import apply_deterministic_derivations

        statements = apply_deterministic_derivations(statements)
    return statements


def statements_for_fiscal_year(
    statements: Iterable[PeriodStatement], fiscal_year: int
) -> tuple[PeriodStatement, ...]:
    return tuple(item for item in statements if item.fiscal_year == fiscal_year)
