"""Per-CIK XBRL normalization mapping registry, evaluator & verification gate.

Mappings turn resolved custom extension tags, missing rollups, or sector
overrides into reusable deterministic rules stored in
a local/JSON mapping store.  No LLM/agent executes on routine refreshes
once a rule is verified.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from pythia_xbrl.concepts import STATEMENT_LINES_BY_NAME, PeriodKind
from pythia_xbrl.facts import (
    CompanyFacts,
    XbrlFact,
    detect_reporting_currency,
    latest_by_period,
    resolve_unit_for_currency,
)

if TYPE_CHECKING:
    from pythia_xbrl.linkbase import CalculationArc, PresentationArc

PeriodKey = tuple[date | None, date]

VALID_RULE_KINDS = frozenset({"tag_alias", "weighted_sum", "derived_formula", "sector_override"})
VALID_EVIDENCE_SOURCES = frozenset({"cal_linkbase", "pre_linkbase", "statement_html", "manual"})
VALID_STATUSES = frozenset({"candidate", "verified", "rejected", "superseded"})
AUTO_PROMOTE_EVIDENCE_SOURCES = frozenset({"cal_linkbase"})
STANDARD_TAXONOMIES = frozenset({"us-gaap", "dei", "srt"})


@dataclass(frozen=True, slots=True)
class MappingTerm:
    taxonomy: str
    concept: str
    weight: Decimal = Decimal("1")

    def __post_init__(self) -> None:
        if not self.taxonomy.strip() or not self.concept.strip():
            raise ValueError("MappingTerm taxonomy and concept must be non-empty")
        if not isinstance(self.weight, Decimal):
            object.__setattr__(self, "weight", Decimal(str(self.weight)))

    def to_dict(self) -> dict[str, str]:
        return {
            "taxonomy": self.taxonomy,
            "concept": self.concept,
            "weight": str(self.weight),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> MappingTerm:
        try:
            weight = Decimal(str(payload.get("weight", "1")))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"Invalid MappingTerm weight: {payload.get('weight')!r}") from exc
        return cls(
            taxonomy=str(payload["taxonomy"]),
            concept=str(payload["concept"]),
            weight=weight,
        )


@dataclass(frozen=True, slots=True)
class CompanyMappingRule:
    cik: int
    symbol: str
    canonical_line: str
    rule_version: int
    rule_kind: str
    terms: tuple[MappingTerm, ...]
    effective_from_filed: date | None
    effective_to_filed: date | None
    source_accession: str
    source_filed: date
    evidence_source: str
    evidence_excerpt: str
    authored_by: str
    status: str = "candidate"
    id: str | None = None

    def __post_init__(self) -> None:
        if self.canonical_line not in STATEMENT_LINES_BY_NAME:
            raise ValueError(f"Unknown canonical statement line: {self.canonical_line!r}")
        if self.rule_kind not in VALID_RULE_KINDS:
            raise ValueError(f"Invalid rule_kind: {self.rule_kind!r}")
        if self.evidence_source not in VALID_EVIDENCE_SOURCES:
            raise ValueError(f"Invalid evidence_source: {self.evidence_source!r}")
        if self.status not in VALID_STATUSES:
            raise ValueError(f"Invalid mapping status: {self.status!r}")
        if self.rule_version < 1:
            raise ValueError(f"rule_version must be >= 1, got {self.rule_version}")
        if not self.terms:
            raise ValueError("CompanyMappingRule requires at least one MappingTerm")

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "cik": int(self.cik),
            "symbol": self.symbol.upper(),
            "canonical_line": self.canonical_line,
            "rule_version": int(self.rule_version),
            "rule_kind": self.rule_kind,
            "rule_json": [term.to_dict() for term in self.terms],
            "effective_from_filed": (
                self.effective_from_filed.isoformat() if self.effective_from_filed else None
            ),
            "effective_to_filed": (
                self.effective_to_filed.isoformat() if self.effective_to_filed else None
            ),
            "source_accession": self.source_accession,
            "source_filed": self.source_filed.isoformat(),
            "evidence_source": self.evidence_source,
            "evidence_excerpt": self.evidence_excerpt,
            "authored_by": self.authored_by,
            "status": self.status,
        }
        if self.id is not None:
            payload["id"] = self.id
        return payload

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> CompanyMappingRule:
        raw_terms = payload.get("rule_json")
        if raw_terms is None:
            raw_terms = payload.get("terms") or ()
        terms = tuple(MappingTerm.from_dict(item) for item in raw_terms)

        def _opt_date(val: Any) -> date | None:
            if val is None or val == "":
                return None
            return val if isinstance(val, date) else date.fromisoformat(str(val))

        src_filed = _opt_date(payload.get("source_filed"))
        if src_filed is None:
            raise ValueError("source_filed is required")
        return cls(
            id=str(payload["id"]) if payload.get("id") is not None else None,
            cik=int(payload["cik"]),
            symbol=str(payload["symbol"]).upper(),
            canonical_line=str(payload["canonical_line"]),
            rule_version=int(payload.get("rule_version", 1)),
            rule_kind=str(payload["rule_kind"]),
            terms=terms,
            effective_from_filed=_opt_date(payload.get("effective_from_filed")),
            effective_to_filed=_opt_date(payload.get("effective_to_filed")),
            source_accession=str(payload["source_accession"]),
            source_filed=src_filed,
            evidence_source=str(payload["evidence_source"]),
            evidence_excerpt=str(payload.get("evidence_excerpt", "")),
            authored_by=str(payload.get("authored_by", "unknown")),
            status=str(payload.get("status", "candidate")),
        )


@dataclass(frozen=True, slots=True)
class MappingVerificationResult:
    passed: bool
    auto_promote: bool
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    periods_evaluated: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "auto_promote": self.auto_promote,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "periods_evaluated": self.periods_evaluated,
        }


def _in_effective_window(rule: CompanyMappingRule, fact: XbrlFact) -> bool:
    if rule.effective_from_filed is not None and fact.filed < rule.effective_from_filed:
        return False
    if rule.effective_to_filed is not None and fact.filed > rule.effective_to_filed:
        return False
    return True


def _filtered_term_facts(
    rule: CompanyMappingRule,
    term: MappingTerm,
    facts: CompanyFacts,
    as_of: date,
    *,
    unit: str | None = None,
) -> dict[PeriodKey, XbrlFact]:
    line = STATEMENT_LINES_BY_NAME[rule.canonical_line]
    target_unit = unit or resolve_unit_for_currency(line.unit, detect_reporting_currency(facts))
    by_period = latest_by_period(facts.for_concept(term.taxonomy, term.concept, target_unit), as_of)
    filtered: dict[PeriodKey, XbrlFact] = {}
    for key, fact in by_period.items():
        if line.kind is PeriodKind.INSTANT and not fact.is_instant:
            continue
        if line.kind is PeriodKind.DURATION and fact.is_instant:
            continue
        if not _in_effective_window(rule, fact):
            continue
        filtered[key] = fact
    return filtered


def evaluate_mapping_rule(
    rule: CompanyMappingRule,
    facts: CompanyFacts,
    as_of: date,
) -> dict[PeriodKey, XbrlFact]:
    """Compute point-in-time synthetic facts produced by ``rule`` as of ``as_of``."""

    line = STATEMENT_LINES_BY_NAME[rule.canonical_line]
    target_unit = resolve_unit_for_currency(line.unit, detect_reporting_currency(facts))
    per_term = [_filtered_term_facts(rule, term, facts, as_of, unit=target_unit) for term in rule.terms]

    if rule.rule_kind in {"tag_alias", "sector_override"}:
        merged: dict[PeriodKey, XbrlFact] = {}
        for term, term_facts in zip(rule.terms, per_term, strict=True):
            for key, fact in term_facts.items():
                if key in merged:
                    continue
                if term.weight != Decimal("1"):
                    merged[key] = replace(fact, value=fact.value * term.weight)
                else:
                    merged[key] = fact
        return merged

    if not per_term or any(not items for items in per_term):
        return {}

    common_keys = set(per_term[0])
    for items in per_term[1:]:
        common_keys &= set(items)

    combined: dict[PeriodKey, XbrlFact] = {}
    for key in sorted(common_keys, key=lambda k: (k[1], k[0] or k[1])):
        components = [items[key] for items in per_term]
        total = sum(
            (fact.value * term.weight for term, fact in zip(rule.terms, components, strict=True)),
            Decimal(0),
        )
        latest = max(components, key=lambda f: (f.filed, f.accession))
        concept_summary = "+".join(
            f"{term.taxonomy}:{term.concept}" if term.weight == Decimal("1")
            else f"{term.weight}*{term.taxonomy}:{term.concept}"
            for term in rule.terms
        )
        combined[key] = XbrlFact(
            taxonomy="mapping",
            concept=concept_summary,
            unit=target_unit,
            value=total,
            start=latest.start,
            end=latest.end,
            filed=latest.filed,
            accession=latest.accession,
            form=latest.form,
            filing_fiscal_year=latest.filing_fiscal_year,
            filing_fiscal_period=latest.filing_fiscal_period,
            frame=latest.frame,
        )
    return combined


def verify_mapping_rule(
    rule: CompanyMappingRule,
    facts: CompanyFacts,
    as_of: date,
    *,
    cal_arcs: Iterable[CalculationArc] = (),
    sic: int | str | None = None,
) -> MappingVerificationResult:
    """Verify term provenance and accounting integrity before activating ``rule``."""

    from pythia_xbrl.integrity import Severity, run_integrity_checks
    from pythia_xbrl.statements import build_statements

    errors: list[str] = []
    warnings: list[str] = []

    accession_facts = [fact for fact in facts.facts if fact.accession == rule.source_accession]
    accession_concepts = {(fact.taxonomy, fact.concept) for fact in accession_facts}
    cal_arc_list = tuple(cal_arcs)
    cal_concepts = set()
    for arc in cal_arc_list:
        cal_concepts.add((arc.parent_taxonomy, arc.parent_concept))
        cal_concepts.add((arc.child_taxonomy, arc.child_concept))

    if (
        cal_arc_list
        and rule.evidence_source == "cal_linkbase"
        and rule.rule_kind == "weighted_sum"
    ):
        line = STATEMENT_LINES_BY_NAME[rule.canonical_line]
        candidate_parents = {(ref.taxonomy, ref.concept) for ref in line.candidates}
        rule_terms = {(t.taxonomy, t.concept) for t in rule.terms}
        groups: dict[tuple[str, str, str], set[tuple[str, str]]] = {}
        for arc in cal_arc_list:
            if (arc.parent_taxonomy, arc.parent_concept) in candidate_parents:
                groups.setdefault(
                    (arc.role, arc.parent_taxonomy, arc.parent_concept), set()
                ).add((arc.child_taxonomy, arc.child_concept))
        if groups:
            if not any(children == rule_terms for children in groups.values()):
                if any(rule_terms < children for children in groups.values()):
                    warnings.append("incomplete_cal_group")

    for term in rule.terms:
        key = (term.taxonomy, term.concept)
        if not facts.has_concept(term.taxonomy, term.concept):
            errors.append(f"Term {term.taxonomy}:{term.concept} is missing from companyfacts")
            continue
        if accession_concepts and key not in accession_concepts and key not in cal_concepts:
            errors.append(
                f"Term {term.taxonomy}:{term.concept} not present in source accession "
                f"{rule.source_accession} or calculation linkbase"
            )

    evaluated = evaluate_mapping_rule(rule, facts, as_of)
    periods_evaluated = len(evaluated)
    if periods_evaluated == 0:
        errors.append("Mapping rule matched zero point-in-time periods")

    if not errors:
        base_statements = build_statements(facts, as_of, sic=sic)
        base_findings = run_integrity_checks(facts, base_statements)
        base_signatures = {
            (f.check, f.severity, f.period_end, f.line, f.expected, f.actual)
            for f in base_findings
        }

        verified_candidate = replace(rule, status="verified")
        candidate_statements = build_statements(
            facts, as_of, sic=sic, company_mappings=(verified_candidate,)
        )
        candidate_findings = run_integrity_checks(facts, candidate_statements)
        touched_ends = {key[1] for key in evaluated}

        for finding in candidate_findings:
            signature = (
                finding.check,
                finding.severity,
                finding.period_end,
                finding.line,
                finding.expected,
                finding.actual,
            )
            is_new = signature not in base_signatures
            if finding.severity is Severity.ERROR and (is_new or finding.period_end in touched_ends):
                errors.append(
                    f"{finding.check.value} on {finding.period_end.isoformat()} ({finding.line}): "
                    f"{finding.message}"
                )
            elif finding.severity is Severity.WARNING and is_new:
                warnings.append(
                    f"{finding.check.value} on {finding.period_end.isoformat()} ({finding.line}): "
                    f"{finding.message}"
                )

    passed = len(errors) == 0 and periods_evaluated >= 1
    eligible_source = (
        rule.evidence_source in AUTO_PROMOTE_EVIDENCE_SOURCES
        or rule.rule_kind == "derived_formula"
    )
    auto_promote = passed and eligible_source and len(warnings) == 0

    return MappingVerificationResult(
        passed=passed,
        auto_promote=auto_promote,
        errors=tuple(errors),
        warnings=tuple(warnings),
        periods_evaluated=periods_evaluated,
    )


def build_agent_normalization_packet(
    ticker: str,
    cik: int,
    accession: str,
    missing_lines: Iterable[str],
    facts: CompanyFacts,
    cal_arcs: Iterable[CalculationArc],
    pre_arcs: Iterable[PresentationArc],
    labels: Mapping[tuple[str, str], str],
    statement_tables: Mapping[str, Iterable[Iterable[str]]],
    *,
    max_custom_facts: int = 60,
    max_table_rows: int = 45,
) -> dict[str, Any]:
    """Build a bounded context packet for Local CLI custom-tag normalization."""

    missing = tuple(missing_lines)
    custom_facts: list[dict[str, str]] = []
    for fact in facts.facts:
        if fact.accession != accession or fact.taxonomy in STANDARD_TAXONOMIES:
            continue
        custom_facts.append(
            {
                "taxonomy": fact.taxonomy,
                "concept": fact.concept,
                "label": labels.get((fact.taxonomy, fact.concept), ""),
                "unit": fact.unit,
                "value": str(fact.value),
                "start": fact.start.isoformat() if fact.start else "",
                "end": fact.end.isoformat(),
                "filed": fact.filed.isoformat(),
            }
        )
        if len(custom_facts) >= max_custom_facts:
            break

    cal_list = [
        {
            "role": arc.role,
            "parent": f"{arc.parent_taxonomy}:{arc.parent_concept}",
            "child": f"{arc.child_taxonomy}:{arc.child_concept}",
            "child_label": labels.get((arc.child_taxonomy, arc.child_concept), ""),
            "weight": str(arc.weight),
        }
        for arc in cal_arcs
    ][:120]

    pre_list = [
        {
            "role": arc.role,
            "parent": f"{arc.parent_taxonomy}:{arc.parent_concept}",
            "child": f"{arc.child_taxonomy}:{arc.child_concept}",
            "child_label": labels.get((arc.child_taxonomy, arc.child_concept), ""),
            "order": str(arc.order),
        }
        for arc in pre_arcs
    ][:120]

    tables = {
        name: [list(row) for row in list(rows)[:max_table_rows]]
        for name, rows in statement_tables.items()
    }

    return {
        "schema": "xbrl-normalization-packet-v1",
        "ticker": ticker.upper(),
        "cik": int(cik),
        "accession": accession,
        "missing_lines": list(missing),
        "custom_facts": custom_facts,
        "calculation_arcs": cal_list,
        "presentation_arcs": pre_list,
        "statement_tables": tables,
    }
