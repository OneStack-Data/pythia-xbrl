"""Deterministic accounting integrity checks over point-in-time statements.

Checks return structured findings and never mutate or "repair" values.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

from pythia_xbrl.concepts import STATEMENT_LINES, PeriodKind
from pythia_xbrl.facts import CompanyFacts
from pythia_xbrl.statements import (
    CompanyStatements,
    PeriodStatement,
    cumulative_quarter_count,
    resolve_line_facts,
)

DEFAULT_RELATIVE_TOLERANCE = Decimal("0.001")
DEFAULT_ABSOLUTE_TOLERANCE = Decimal("1")


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"


class IntegrityCheck(str, Enum):
    BALANCE_SHEET_TOTAL = "balance_sheet_total"
    BALANCE_SHEET_COMPONENTS = "balance_sheet_components"
    CUMULATIVE_ROLLUP = "cumulative_rollup"
    NEGATIVE_VALUE = "negative_value"


@dataclass(frozen=True, slots=True)
class IntegrityFinding:
    check: IntegrityCheck
    severity: Severity
    fiscal_year: int
    fiscal_quarter: int | None
    period_end: date
    line: str
    expected: Decimal
    actual: Decimal
    message: str

    @property
    def difference(self) -> Decimal:
        return self.actual - self.expected


def _within_tolerance(
    expected: Decimal, actual: Decimal, relative: Decimal, absolute: Decimal
) -> bool:
    return abs(actual - expected) <= max(absolute, abs(expected) * relative)


def check_balance_sheet(
    statement: PeriodStatement,
    *,
    relative_tolerance: Decimal = DEFAULT_RELATIVE_TOLERANCE,
    absolute_tolerance: Decimal = DEFAULT_ABSOLUTE_TOLERANCE,
) -> list[IntegrityFinding]:
    """``Assets = Liabilities + Equity`` in two forms.

    * error: ``Assets`` differs from the reported ``LiabilitiesAndStockholdersEquity`` total.
    * warning: ``Assets`` differs from ``Liabilities + Equity (+ temporary equity)``; a
      gap usually means an untagged mezzanine or other balance-sheet component.
    """

    findings: list[IntegrityFinding] = []
    assets = statement.get("total_assets")
    if assets is None:
        return findings
    total = statement.get("liabilities_and_equity")
    if total is not None and not _within_tolerance(
        assets, total, relative_tolerance, absolute_tolerance
    ):
        findings.append(
            IntegrityFinding(
                IntegrityCheck.BALANCE_SHEET_TOTAL,
                Severity.ERROR,
                statement.fiscal_year,
                statement.fiscal_quarter,
                statement.end,
                "liabilities_and_equity",
                assets,
                total,
                "Total assets differ from reported liabilities and equity.",
            )
        )
    liabilities = statement.get("total_liabilities")
    equity = statement.get("total_equity")
    if liabilities is not None and equity is not None:
        components = liabilities + equity + (statement.get("temporary_equity") or Decimal(0))
        if not _within_tolerance(assets, components, relative_tolerance, absolute_tolerance):
            findings.append(
                IntegrityFinding(
                    IntegrityCheck.BALANCE_SHEET_COMPONENTS,
                    Severity.WARNING,
                    statement.fiscal_year,
                    statement.fiscal_quarter,
                    statement.end,
                    "total_liabilities+total_equity",
                    assets,
                    components,
                    "Total assets differ from liabilities plus equity components.",
                )
            )
    return findings


def check_non_negative(statement: PeriodStatement) -> list[IntegrityFinding]:
    findings: list[IntegrityFinding] = []
    for line in STATEMENT_LINES:
        value = statement.get(line.name)
        if line.non_negative and value is not None and value < 0:
            findings.append(
                IntegrityFinding(
                    IntegrityCheck.NEGATIVE_VALUE,
                    Severity.WARNING,
                    statement.fiscal_year,
                    statement.fiscal_quarter,
                    statement.end,
                    line.name,
                    Decimal(0),
                    value,
                    f"{line.name} is negative.",
                )
            )
    return findings


def check_cumulative_rollups(
    facts: CompanyFacts,
    statements: CompanyStatements,
    *,
    relative_tolerance: Decimal = DEFAULT_RELATIVE_TOLERANCE,
    absolute_tolerance: Decimal = DEFAULT_ABSOLUTE_TOLERANCE,
) -> list[IntegrityFinding]:
    """Discrete quarters must sum to each independently reported cumulative value.

    For every reported 6-, 9- and 12-month value of an additive line, the sum of
    the discrete quarters it covers is compared with it, but only when none of
    those quarters was itself derived from that cumulative value (otherwise the
    comparison would be true by construction).
    """

    findings: list[IntegrityFinding] = []
    quarters_by_year: dict[int, dict[int, PeriodStatement]] = {}
    year_starts: dict[int, date] = {}
    for item in statements.quarterly:
        if item.fiscal_quarter is not None:
            quarters_by_year.setdefault(item.fiscal_year, {})[item.fiscal_quarter] = item
            if item.fiscal_quarter == 1:
                year_starts[item.fiscal_year] = item.start
    for line in STATEMENT_LINES:
        if line.kind is not PeriodKind.DURATION or not line.additive:
            continue
        merged = resolve_line_facts(facts, line, statements.as_of)
        for fiscal_year, quarters in quarters_by_year.items():
            year_start = year_starts.get(fiscal_year)
            if year_start is None:
                continue
            for (start, end), cumulative in merged.items():
                if start != year_start:
                    continue
                count = cumulative_quarter_count(year_start, end)
                if count is None or count < 2:
                    continue
                covered = [quarters.get(index) for index in range(1, count + 1)]
                if any(item is None or item.end > end for item in covered):
                    continue
                values = [item.values.get(line.name) for item in covered if item is not None]
                if len(values) != count or any(value is None for value in values):
                    continue
                present = [value for value in values if value is not None]
                if any(cumulative.period_key in value.inputs for value in present):
                    continue
                total = sum((value.value for value in present), Decimal(0))
                if not _within_tolerance(
                    cumulative.value, total, relative_tolerance, absolute_tolerance
                ):
                    findings.append(
                        IntegrityFinding(
                            IntegrityCheck.CUMULATIVE_ROLLUP,
                            Severity.ERROR,
                            fiscal_year,
                            count,
                            end,
                            line.name,
                            cumulative.value,
                            total,
                            f"Quarters 1-{count} of {line.name} do not sum to the reported "
                            f"{count * 3}-month value.",
                        )
                    )
    return findings


def run_integrity_checks(
    facts: CompanyFacts,
    statements: CompanyStatements,
    *,
    relative_tolerance: Decimal = DEFAULT_RELATIVE_TOLERANCE,
    absolute_tolerance: Decimal = DEFAULT_ABSOLUTE_TOLERANCE,
) -> list[IntegrityFinding]:
    findings: list[IntegrityFinding] = []
    for statement in (*statements.annual, *statements.quarterly):
        findings.extend(
            check_balance_sheet(
                statement,
                relative_tolerance=relative_tolerance,
                absolute_tolerance=absolute_tolerance,
            )
        )
        findings.extend(check_non_negative(statement))
    findings.extend(
        check_cumulative_rollups(
            facts,
            statements,
            relative_tolerance=relative_tolerance,
            absolute_tolerance=absolute_tolerance,
        )
    )
    # A fiscal-year-end balance sheet belongs to both the annual and the Q4
    # statement; report each distinct finding once (the annual one wins).
    unique: list[IntegrityFinding] = []
    seen: set[tuple[IntegrityCheck, str, date, Decimal, Decimal]] = set()
    for finding in findings:
        key = (finding.check, finding.line, finding.period_end, finding.expected, finding.actual)
        if key not in seen:
            seen.add(key)
            unique.append(finding)
    unique.sort(key=lambda f: (f.period_end, f.check.value, f.line))
    return unique
