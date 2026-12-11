"""Deterministic accounting-identity and component derivations (Stage 1A).

Runs after direct ``companyfacts`` resolution and verified per-CIK mappings,
deriving missing totals cleanly in pure Python while preserving exact
point-in-time ``filed`` dates, currency units, and input provenance.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pythia_xbrl.statements import (
        CompanyStatements,
        PeriodKey,
        PeriodStatement,
        StatementValue,
    )

DEFAULT_RELATIVE_TOLERANCE = Decimal("0.001")
DEFAULT_ABSOLUTE_TOLERANCE = Decimal("1")
SOURCE_TIER_DERIVED = "deterministic_derived"


def _within_tolerance(
    expected: Decimal,
    actual: Decimal,
    relative: Decimal = DEFAULT_RELATIVE_TOLERANCE,
    absolute: Decimal = DEFAULT_ABSOLUTE_TOLERANCE,
) -> bool:
    return abs(actual - expected) <= max(absolute, abs(expected) * relative)


def _same_unit(*items: StatementValue) -> bool:
    return len({item.unit for item in items if item.unit}) <= 1


def _merge_inputs(*items: StatementValue) -> tuple[PeriodKey, ...]:
    merged: set[PeriodKey] = set()
    for item in items:
        merged.update(item.inputs)
    return tuple(sorted(merged, key=lambda key: (key[1], key[0] or key[1])))


def _latest_item(*items: StatementValue) -> StatementValue:
    return max(items, key=lambda item: (item.filed, item.accession))


def _derive_total_liabilities(values: dict[str, StatementValue]) -> StatementValue | None:
    from pythia_xbrl.statements import Derivation, StatementValue

    if "total_liabilities" in values:
        return None

    assets = values.get("total_assets")
    equity = values.get("total_equity")
    temp_equity = values.get("temporary_equity")
    curr = values.get("current_liabilities")
    noncurr = values.get("noncurrent_liabilities")

    if curr is not None and noncurr is not None and _same_unit(curr, noncurr):
        candidate = curr.value + noncurr.value
        balanced = True
        if assets is not None and equity is not None and _same_unit(curr, assets, equity):
            temp_val = (
                temp_equity.value
                if temp_equity is not None and _same_unit(curr, temp_equity)
                else Decimal(0)
            )
            components = candidate + equity.value + temp_val
            balanced = _within_tolerance(assets.value, components)
        if balanced:
            latest = _latest_item(curr, noncurr)
            return StatementValue(
                line="total_liabilities",
                value=candidate,
                unit=latest.unit,
                concept="derived:LiabilitiesCurrent+LiabilitiesNoncurrent",
                start=None,
                end=latest.end,
                filed=latest.filed,
                accession=latest.accession,
                derivation=Derivation.DERIVED_FROM_COMPONENTS,
                inputs=_merge_inputs(curr, noncurr),
                source_tier=SOURCE_TIER_DERIVED,
            )

    if assets is not None and equity is not None and _same_unit(assets, equity):
        liab_and_eq = values.get("liabilities_and_equity")
        if (
            liab_and_eq is not None
            and _same_unit(assets, liab_and_eq)
            and not _within_tolerance(assets.value, liab_and_eq.value)
        ):
            return None
        used: list[StatementValue] = [assets, equity]
        temp_val = Decimal(0)
        if temp_equity is not None and _same_unit(assets, temp_equity):
            used.append(temp_equity)
            temp_val = temp_equity.value
        derived_value = assets.value - equity.value - temp_val
        latest = _latest_item(*used)
        return StatementValue(
            line="total_liabilities",
            value=derived_value,
            unit=latest.unit,
            concept="derived:Assets-Equity",
            start=None,
            end=latest.end,
            filed=latest.filed,
            accession=latest.accession,
            derivation=Derivation.DERIVED_FROM_IDENTITY,
            inputs=_merge_inputs(*used),
            source_tier=SOURCE_TIER_DERIVED,
        )

    return None


def _derive_noncurrent_liabilities(
    values: dict[str, StatementValue],
) -> StatementValue | None:
    from pythia_xbrl.statements import Derivation, StatementValue

    if "noncurrent_liabilities" in values:
        return None
    total_liab = values.get("total_liabilities")
    curr_liab = values.get("current_liabilities")
    if (
        total_liab is None
        or curr_liab is None
        or not _same_unit(total_liab, curr_liab)
    ):
        return None
    latest = _latest_item(total_liab, curr_liab)
    return StatementValue(
        line="noncurrent_liabilities",
        value=total_liab.value - curr_liab.value,
        unit=latest.unit,
        concept="derived:Liabilities-LiabilitiesCurrent",
        start=None,
        end=latest.end,
        filed=latest.filed,
        accession=latest.accession,
        derivation=Derivation.DERIVED_FROM_IDENTITY,
        inputs=_merge_inputs(total_liab, curr_liab),
        source_tier=SOURCE_TIER_DERIVED,
    )


def _derive_stockholders_equity(values: dict[str, StatementValue]) -> StatementValue | None:
    from pythia_xbrl.statements import Derivation, StatementValue

    if "stockholders_equity" in values:
        return None
    total_equity = values.get("total_equity")
    if total_equity is None:
        return None
    nci = values.get("minority_interest")
    used: list[StatementValue] = [total_equity]
    nci_val = Decimal(0)
    if nci is not None:
        if not _same_unit(total_equity, nci):
            return None
        used.append(nci)
        nci_val = nci.value
    latest = _latest_item(*used)
    return StatementValue(
        line="stockholders_equity",
        value=total_equity.value - nci_val,
        unit=latest.unit,
        concept="derived:TotalEquity-MinorityInterest",
        start=None,
        end=latest.end,
        filed=latest.filed,
        accession=latest.accession,
        derivation=Derivation.DERIVED_FROM_IDENTITY,
        inputs=_merge_inputs(*used),
        source_tier=SOURCE_TIER_DERIVED,
    )


def _derive_pretax_income(
    statement: PeriodStatement, values: dict[str, StatementValue]
) -> StatementValue | None:
    from pythia_xbrl.statements import Derivation, StatementValue

    if "pretax_income" in values:
        return None
    domestic = values.get("pretax_income_domestic")
    foreign = values.get("pretax_income_foreign")
    if domestic is None or foreign is None or not _same_unit(domestic, foreign):
        return None
    latest = _latest_item(domestic, foreign)
    return StatementValue(
        line="pretax_income",
        value=domestic.value + foreign.value,
        unit=latest.unit,
        concept="derived:PretaxDomestic+PretaxForeign",
        start=statement.start,
        end=statement.end,
        filed=latest.filed,
        accession=latest.accession,
        derivation=Derivation.DERIVED_FROM_COMPONENTS,
        inputs=_merge_inputs(domestic, foreign),
        source_tier=SOURCE_TIER_DERIVED,
    )


def _derive_net_interest_income(
    statement: PeriodStatement, values: dict[str, StatementValue]
) -> StatementValue | None:
    from pythia_xbrl.statements import Derivation, StatementValue

    if "net_interest_income" in values:
        return None
    interest_inc = values.get("interest_income")
    interest_exp = values.get("interest_expense")
    if (
        interest_inc is None
        or interest_exp is None
        or not _same_unit(interest_inc, interest_exp)
    ):
        return None
    latest = _latest_item(interest_inc, interest_exp)
    return StatementValue(
        line="net_interest_income",
        value=interest_inc.value - abs(interest_exp.value),
        unit=latest.unit,
        concept="derived:InterestIncome-InterestExpense",
        start=statement.start,
        end=statement.end,
        filed=latest.filed,
        accession=latest.accession,
        derivation=Derivation.DERIVED_FROM_IDENTITY,
        inputs=_merge_inputs(interest_inc, interest_exp),
        source_tier=SOURCE_TIER_DERIVED,
    )


def _derive_bank_revenue(
    statement: PeriodStatement, values: dict[str, StatementValue]
) -> StatementValue | None:
    from pythia_xbrl.statements import Derivation, StatementValue

    if "revenue" in values:
        return None
    nii = values.get("net_interest_income")
    nonint = values.get("noninterest_income")
    if nii is None or nonint is None or not _same_unit(nii, nonint):
        return None
    latest = _latest_item(nii, nonint)
    return StatementValue(
        line="revenue",
        value=nii.value + nonint.value,
        unit=latest.unit,
        concept="derived:InterestIncomeExpenseNet+NoninterestIncome",
        start=statement.start,
        end=statement.end,
        filed=latest.filed,
        accession=latest.accession,
        derivation=Derivation.DERIVED_FROM_COMPONENTS,
        inputs=_merge_inputs(nii, nonint),
        source_tier=SOURCE_TIER_DERIVED,
    )


def _derive_provision_for_credit_losses(
    statement: PeriodStatement, values: dict[str, StatementValue]
) -> StatementValue | None:
    from pythia_xbrl.statements import Derivation, StatementValue

    if "provision_for_credit_losses" in values:
        return None
    revenue = values.get("revenue")
    nii = values.get("net_interest_income")
    nonint = values.get("noninterest_income")
    nonint_exp = values.get("noninterest_expense")
    pretax = values.get("pretax_income")
    if (
        revenue is None
        or nii is None
        or nonint is None
        or nonint_exp is None
        or pretax is None
        or not _same_unit(revenue, nii, nonint, nonint_exp, pretax)
    ):
        return None
    used = (revenue, nonint_exp, pretax)
    latest = _latest_item(*used)
    return StatementValue(
        line="provision_for_credit_losses",
        value=revenue.value - nonint_exp.value - pretax.value,
        unit=latest.unit,
        concept="derived:Revenues-NoninterestExpense-PretaxIncome",
        start=statement.start,
        end=statement.end,
        filed=latest.filed,
        accession=latest.accession,
        derivation=Derivation.DERIVED_FROM_IDENTITY,
        inputs=_merge_inputs(*used),
        source_tier=SOURCE_TIER_DERIVED,
    )


def _derive_gross_profit(
    statement: PeriodStatement, values: dict[str, StatementValue]
) -> StatementValue | None:
    from pythia_xbrl.statements import Derivation, StatementValue

    if "gross_profit" in values:
        return None
    revenue = values.get("revenue")
    cost_of_revenue = values.get("cost_of_revenue")
    if revenue is None or cost_of_revenue is None or not _same_unit(revenue, cost_of_revenue):
        return None
    latest = _latest_item(revenue, cost_of_revenue)
    return StatementValue(
        line="gross_profit",
        value=revenue.value - cost_of_revenue.value,
        unit=latest.unit,
        concept="derived:Revenues-CostOfRevenue",
        start=statement.start,
        end=statement.end,
        filed=latest.filed,
        accession=latest.accession,
        derivation=Derivation.DERIVED_FROM_IDENTITY,
        inputs=_merge_inputs(revenue, cost_of_revenue),
        source_tier=SOURCE_TIER_DERIVED,
    )


def _derive_free_cash_flow(
    statement: PeriodStatement, values: dict[str, StatementValue]
) -> StatementValue | None:
    from pythia_xbrl.statements import Derivation, StatementValue

    if "free_cash_flow" in values:
        return None
    ocf = values.get("operating_cash_flow")
    capex = values.get("capital_expenditure")
    if ocf is None or capex is None or not _same_unit(ocf, capex):
        return None
    latest = _latest_item(ocf, capex)
    return StatementValue(
        line="free_cash_flow",
        value=ocf.value - abs(capex.value),
        unit=latest.unit,
        concept="derived:OperatingCashFlow-CapEx",
        start=statement.start,
        end=statement.end,
        filed=latest.filed,
        accession=latest.accession,
        derivation=Derivation.DERIVED_FROM_IDENTITY,
        inputs=_merge_inputs(ocf, capex),
        source_tier=SOURCE_TIER_DERIVED,
    )


def _derive_total_debt(values: dict[str, StatementValue]) -> StatementValue | None:
    from pythia_xbrl.statements import Derivation, StatementValue

    if "total_debt" in values:
        return None
    st_debt = values.get("short_term_debt")
    lt_debt = values.get("long_term_debt")
    present = [item for item in (st_debt, lt_debt) if item is not None]
    if not present or not _same_unit(*present):
        return None
    latest = _latest_item(*present)
    total = (st_debt.value if st_debt is not None else Decimal(0)) + (
        lt_debt.value if lt_debt is not None else Decimal(0)
    )
    return StatementValue(
        line="total_debt",
        value=total,
        unit=latest.unit,
        concept="derived:ShortTermDebt+LongTermDebt",
        start=None,
        end=latest.end,
        filed=latest.filed,
        accession=latest.accession,
        derivation=Derivation.DERIVED_FROM_COMPONENTS,
        inputs=_merge_inputs(*present),
        source_tier=SOURCE_TIER_DERIVED,
    )


def _derive_shares_outstanding(values: dict[str, StatementValue]) -> StatementValue | None:
    from pythia_xbrl.statements import Derivation, StatementValue

    if "shares_outstanding" in values:
        return None
    issued = values.get("common_stock_shares_issued")
    if issued is None or issued.value <= Decimal(0):
        return None
    treasury_shares = values.get("treasury_stock_shares")
    if treasury_shares is not None:
        if not _same_unit(issued, treasury_shares):
            return None
        net_shares = issued.value - abs(treasury_shares.value)
        if net_shares <= Decimal(0):
            return None
        latest = _latest_item(issued, treasury_shares)
        return StatementValue(
            line="shares_outstanding",
            value=net_shares,
            unit=latest.unit,
            concept="derived:CommonStockSharesIssued-TreasuryStockShares",
            start=None,
            end=latest.end,
            filed=latest.filed,
            accession=latest.accession,
            derivation=Derivation.DERIVED_FROM_IDENTITY,
            inputs=_merge_inputs(issued, treasury_shares),
            source_tier=SOURCE_TIER_DERIVED,
        )
    treasury_val = values.get("treasury_stock")
    if treasury_val is not None and treasury_val.value != Decimal(0):
        return None
    return StatementValue(
        line="shares_outstanding",
        value=issued.value,
        unit=issued.unit,
        concept="derived:CommonStockSharesIssued",
        start=None,
        end=issued.end,
        filed=issued.filed,
        accession=issued.accession,
        derivation=Derivation.DERIVED_FROM_IDENTITY,
        inputs=_merge_inputs(issued),
        source_tier=SOURCE_TIER_DERIVED,
    )


def _derive_operating_income(
    statement: PeriodStatement, values: dict[str, StatementValue]
) -> StatementValue | None:
    from pythia_xbrl.statements import Derivation, StatementValue

    if "operating_income" in values:
        return None
    opex = values.get("total_operating_expenses")
    if opex is None:
        return None
    gross_profit = values.get("gross_profit")
    if (
        gross_profit is not None
        and opex.concept == "us-gaap:OperatingExpenses"
        and _same_unit(gross_profit, opex)
    ):
        latest = _latest_item(gross_profit, opex)
        return StatementValue(
            line="operating_income",
            value=gross_profit.value - abs(opex.value),
            unit=latest.unit,
            concept="derived:GrossProfit-OperatingExpenses",
            start=statement.start,
            end=statement.end,
            filed=latest.filed,
            accession=latest.accession,
            derivation=Derivation.DERIVED_FROM_IDENTITY,
            inputs=_merge_inputs(gross_profit, opex),
            source_tier=SOURCE_TIER_DERIVED,
        )
    revenue = values.get("revenue")
    if (
        gross_profit is None
        and revenue is not None
        and opex.concept == "us-gaap:CostsAndExpenses"
        and _same_unit(revenue, opex)
    ):
        latest = _latest_item(revenue, opex)
        return StatementValue(
            line="operating_income",
            value=revenue.value - abs(opex.value),
            unit=latest.unit,
            concept="derived:Revenues-CostsAndExpenses",
            start=statement.start,
            end=statement.end,
            filed=latest.filed,
            accession=latest.accession,
            derivation=Derivation.DERIVED_FROM_IDENTITY,
            inputs=_merge_inputs(revenue, opex),
            source_tier=SOURCE_TIER_DERIVED,
        )
    return None


def derive_period_statement(statement: PeriodStatement) -> PeriodStatement:
    """Return ``statement`` enriched with deterministic Stage 1A derivations."""

    values = dict(statement.values)
    for deriver in (
        lambda vals: _derive_total_liabilities(vals),
        lambda vals: _derive_noncurrent_liabilities(vals),
        lambda vals: _derive_stockholders_equity(vals),
        lambda vals: _derive_pretax_income(statement, vals),
        lambda vals: _derive_net_interest_income(statement, vals),
        lambda vals: _derive_bank_revenue(statement, vals),
        lambda vals: _derive_provision_for_credit_losses(statement, vals),
        lambda vals: _derive_gross_profit(statement, vals),
        lambda vals: _derive_operating_income(statement, vals),
        lambda vals: _derive_free_cash_flow(statement, vals),
        lambda vals: _derive_total_debt(vals),
        lambda vals: _derive_shares_outstanding(vals),
    ):
        candidate = deriver(values)
        if candidate is not None:
            values[candidate.line] = candidate
    if len(values) == len(statement.values):
        return statement
    return replace(statement, values=values)


def apply_deterministic_derivations(statements: CompanyStatements) -> CompanyStatements:
    """Apply Stage 1A deterministic derivations across all annual & quarterly statements."""

    return replace(
        statements,
        annual=tuple(derive_period_statement(stmt) for stmt in statements.annual),
        quarterly=tuple(derive_period_statement(stmt) for stmt in statements.quarterly),
    )
