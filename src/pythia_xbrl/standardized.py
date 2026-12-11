"""Sector-aware Standardized SEC XBRL financial statement builder & tie-out auditor.

Constructs standardized Income Statement, Balance Sheet, and Cash Flow views from
``CompanyFacts`` with SIC-aware templates (Standard, Single-Step, Bank, Insurance,
and Unclassified Financial Balance Sheet), deterministic Stage 1A derivations, and
transparent accounting tie-out verification — with zero vendor fallbacks.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from pythia_xbrl.concepts import (
    STATEMENT_LINES,
    is_bank_sic_code,
    is_financial_sic_code,
    is_insurance_sic_code,
)
from pythia_xbrl.derivations import derive_period_statement
from pythia_xbrl.facts import CompanyFacts, XbrlFact, detect_reporting_currency
from pythia_xbrl.statements import Derivation, PeriodStatement, StatementValue, build_statements

_DERIVATION_LABELS: Mapping[str, str] = {
    Derivation.REPORTED.value: "Reported in XBRL",
    Derivation.DERIVED_FROM_CUMULATIVE.value: "Derived from YTD / FY",
    Derivation.DERIVED_FROM_COMPONENTS.value: "Derived from Components",
    Derivation.DERIVED_FROM_IDENTITY.value: "Derived from Accounting Identity",
    Derivation.COMPANY_MAPPING.value: "Verified Mapping Rule",
}
_STANDARD_PREFIXES = frozenset({"us-gaap", "ifrs-full", "dei", "srt"})


def _safe_sec_filing_url(cik: int | None, accession: str | None) -> str | None:
    if cik is None or not accession:
        return None
    nodash = str(accession).strip().replace("-", "")
    if not nodash or not nodash.isdigit():
        return None
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{nodash}/{accession.strip()}-index.htm"


def _is_custom_extension(concept: str | None) -> bool:
    if not concept or ":" not in concept:
        return False
    prefix = concept.split(":", 1)[0].strip().lower()
    return bool(prefix) and prefix not in _STANDARD_PREFIXES and not prefix.startswith("derived")


@dataclass(frozen=True, slots=True)
class LayoutSpec:
    section: str
    line: str
    label: str
    depth: int
    row_kind: str  # "line" | "subtotal" | "total" | "per_share"
    sign: str = "normal"  # "normal" | "outflow" | "expense"
    unit: str = "USD"
    optional: bool = False


BANK_INCOME_LAYOUT: tuple[LayoutSpec, ...] = (
    LayoutSpec("Interest & Revenue", "interest_income", "Interest Income", 1, "line", optional=True),
    LayoutSpec("Interest & Revenue", "interest_expense", "Interest Expense", 1, "line", sign="outflow"),
    LayoutSpec("Interest & Revenue", "net_interest_income", "Net Interest Income", 0, "subtotal"),
    LayoutSpec("Interest & Revenue", "noninterest_income", "Noninterest Income", 1, "line"),
    LayoutSpec("Interest & Revenue", "revenue", "Total Revenue, Net of Interest", 0, "subtotal"),
    LayoutSpec("Credit Provisions & Expenses", "provision_for_credit_losses", "Provision for Credit Losses", 1, "line", sign="expense"),
    LayoutSpec("Credit Provisions & Expenses", "noninterest_expense", "Noninterest Expense", 1, "line", sign="outflow"),
    LayoutSpec("Earnings", "pretax_income", "Income Before Taxes", 0, "subtotal"),
    LayoutSpec("Earnings", "income_tax_expense", "Income Tax Expense", 1, "line", sign="expense"),
    LayoutSpec("Earnings", "discontinued_operations", "Discontinued Operations", 1, "line", optional=True),
    LayoutSpec("Earnings", "equity_method_investments", "Equity Method Investments", 1, "line", optional=True),
    LayoutSpec("Earnings", "consolidated_net_income", "Consolidated Net Income", 0, "subtotal", optional=True),
    LayoutSpec("Earnings", "net_income", "Net Income", 0, "total"),
    LayoutSpec("Earnings", "net_income_nci", "Net Income Attributable to NCI", 1, "line", optional=True),
    LayoutSpec("Per Share & Shares", "eps_basic", "Basic EPS", 0, "per_share", unit="USD/shares", optional=True),
    LayoutSpec("Per Share & Shares", "eps_diluted", "Diluted EPS", 0, "per_share", unit="USD/shares"),
    LayoutSpec("Per Share & Shares", "weighted_basic_shares", "Weighted Basic Shares", 0, "line", unit="shares", optional=True),
    LayoutSpec("Per Share & Shares", "weighted_diluted_shares", "Weighted Diluted Shares", 0, "line", unit="shares"),
)

INSURANCE_INCOME_LAYOUT: tuple[LayoutSpec, ...] = (
    LayoutSpec("Premiums & Revenue", "premiums_earned", "Premiums Earned", 1, "line"),
    LayoutSpec("Premiums & Revenue", "net_investment_income", "Net Investment Income", 1, "line"),
    LayoutSpec("Premiums & Revenue", "revenue", "Total Revenues", 0, "subtotal"),
    LayoutSpec("Benefits, Claims & Expenses", "policyholder_benefits_and_claims", "Policyholder Benefits & Claims", 1, "line", sign="outflow", optional=True),
    LayoutSpec("Benefits, Claims & Expenses", "policy_acquisition_costs", "Policy Acquisition Costs (DAC)", 1, "line", sign="outflow", optional=True),
    LayoutSpec("Benefits, Claims & Expenses", "total_benefits_and_expenses", "Total Benefits, Losses & Expenses", 0, "subtotal", sign="outflow"),
    LayoutSpec("Earnings", "pretax_income", "Income Before Taxes", 0, "subtotal"),
    LayoutSpec("Earnings", "income_tax_expense", "Income Tax Expense", 1, "line", sign="expense"),
    LayoutSpec("Earnings", "discontinued_operations", "Discontinued Operations", 1, "line", optional=True),
    LayoutSpec("Earnings", "equity_method_investments", "Equity Method Investments", 1, "line", optional=True),
    LayoutSpec("Earnings", "consolidated_net_income", "Consolidated Net Income", 0, "subtotal", optional=True),
    LayoutSpec("Earnings", "net_income", "Net Income", 0, "total"),
    LayoutSpec("Earnings", "net_income_nci", "Net Income Attributable to NCI", 1, "line", optional=True),
    LayoutSpec("Per Share & Shares", "eps_basic", "Basic EPS", 0, "per_share", unit="USD/shares", optional=True),
    LayoutSpec("Per Share & Shares", "eps_diluted", "Diluted EPS", 0, "per_share", unit="USD/shares"),
    LayoutSpec("Per Share & Shares", "weighted_basic_shares", "Weighted Basic Shares", 0, "line", unit="shares", optional=True),
    LayoutSpec("Per Share & Shares", "weighted_diluted_shares", "Weighted Diluted Shares", 0, "line", unit="shares"),
)

SINGLE_STEP_INCOME_LAYOUT: tuple[LayoutSpec, ...] = (
    LayoutSpec("Revenue & Operating Income", "revenue", "Revenue", 0, "line"),
    LayoutSpec("Revenue & Operating Income", "research_and_development", "Research & Development", 1, "line", sign="outflow", optional=True),
    LayoutSpec("Revenue & Operating Income", "selling_general_and_admin", "Selling, General & Administrative", 1, "line", sign="outflow", optional=True),
    LayoutSpec("Revenue & Operating Income", "total_operating_expenses", "Total Operating Expenses", 0, "subtotal", sign="outflow", optional=True),
    LayoutSpec("Revenue & Operating Income", "operating_income", "Operating Income", 0, "subtotal"),
    LayoutSpec("Non-Operating & Net Income", "interest_income_nonoperating", "Interest Income", 1, "line", optional=True),
    LayoutSpec("Non-Operating & Net Income", "interest_expense", "Interest Expense", 1, "line", sign="outflow", optional=True),
    LayoutSpec("Non-Operating & Net Income", "nonoperating_income_expense", "Other Non-Operating Income / (Expense)", 1, "line", optional=True),
    LayoutSpec("Non-Operating & Net Income", "pretax_income", "Income Before Taxes", 0, "subtotal", optional=True),
    LayoutSpec("Non-Operating & Net Income", "income_tax_expense", "Income Tax Expense", 1, "line", sign="expense"),
    LayoutSpec("Non-Operating & Net Income", "discontinued_operations", "Discontinued Operations", 1, "line", optional=True),
    LayoutSpec("Non-Operating & Net Income", "equity_method_investments", "Equity Method Investments", 1, "line", optional=True),
    LayoutSpec("Non-Operating & Net Income", "consolidated_net_income", "Consolidated Net Income", 0, "subtotal", optional=True),
    LayoutSpec("Non-Operating & Net Income", "net_income", "Net Income", 0, "total"),
    LayoutSpec("Non-Operating & Net Income", "net_income_nci", "Net Income Attributable to NCI", 1, "line", optional=True),
    LayoutSpec("Per Share & Shares", "eps_basic", "Basic EPS", 0, "per_share", unit="USD/shares", optional=True),
    LayoutSpec("Per Share & Shares", "eps_diluted", "Diluted EPS", 0, "per_share", unit="USD/shares"),
    LayoutSpec("Per Share & Shares", "weighted_basic_shares", "Weighted Basic Shares", 0, "line", unit="shares", optional=True),
    LayoutSpec("Per Share & Shares", "weighted_diluted_shares", "Weighted Diluted Shares", 0, "line", unit="shares"),
)

STATEMENT_LAYOUTS: Mapping[str, tuple[LayoutSpec, ...]] = {
    "income": (
        LayoutSpec("Revenue & Gross Profit", "revenue", "Revenue", 0, "line"),
        LayoutSpec("Revenue & Gross Profit", "net_interest_income", "Net Interest Income", 1, "line", optional=True),
        LayoutSpec("Revenue & Gross Profit", "noninterest_income", "Noninterest Income", 1, "line", optional=True),
        LayoutSpec("Revenue & Gross Profit", "cost_of_revenue", "Cost of Revenue", 1, "line", sign="outflow"),
        LayoutSpec("Revenue & Gross Profit", "gross_profit", "Gross Profit", 0, "subtotal"),
        LayoutSpec("Operating & Net Income", "research_and_development", "Research & Development", 1, "line", sign="outflow", optional=True),
        LayoutSpec("Operating & Net Income", "selling_general_and_admin", "Selling, General & Administrative", 1, "line", sign="outflow", optional=True),
        LayoutSpec("Operating & Net Income", "total_operating_expenses", "Total Operating Expenses", 0, "subtotal", sign="outflow", optional=True),
        LayoutSpec("Operating & Net Income", "operating_income", "Operating Income", 0, "subtotal"),
        LayoutSpec("Operating & Net Income", "interest_income_nonoperating", "Interest Income", 1, "line", optional=True),
        LayoutSpec("Operating & Net Income", "interest_expense", "Interest Expense", 1, "line", sign="outflow", optional=True),
        LayoutSpec("Operating & Net Income", "nonoperating_income_expense", "Other Non-Operating Income / (Expense)", 1, "line", optional=True),
        LayoutSpec("Operating & Net Income", "pretax_income", "Income Before Taxes", 0, "subtotal", optional=True),
        LayoutSpec("Operating & Net Income", "income_tax_expense", "Income Tax Expense", 1, "line", sign="expense"),
        LayoutSpec("Operating & Net Income", "discontinued_operations", "Discontinued Operations", 1, "line", optional=True),
        LayoutSpec("Operating & Net Income", "equity_method_investments", "Equity Method Investments", 1, "line", optional=True),
        LayoutSpec("Operating & Net Income", "consolidated_net_income", "Consolidated Net Income", 0, "subtotal", optional=True),
        LayoutSpec("Operating & Net Income", "net_income", "Net Income", 0, "total"),
        LayoutSpec("Operating & Net Income", "net_income_nci", "Net Income Attributable to NCI", 1, "line", optional=True),
        LayoutSpec("Per Share & Shares", "eps_basic", "Basic EPS", 0, "per_share", unit="USD/shares", optional=True),
        LayoutSpec("Per Share & Shares", "eps_diluted", "Diluted EPS", 0, "per_share", unit="USD/shares"),
        LayoutSpec("Per Share & Shares", "weighted_basic_shares", "Weighted Basic Shares", 0, "line", unit="shares", optional=True),
        LayoutSpec("Per Share & Shares", "weighted_diluted_shares", "Weighted Diluted Shares", 0, "line", unit="shares"),
    ),
    "balance": (
        LayoutSpec("Assets", "cash_and_equivalents", "Cash & Cash Equivalents", 1, "line"),
        LayoutSpec("Assets", "short_term_investments", "Short-Term Investments", 1, "line", optional=True),
        LayoutSpec("Assets", "accounts_receivable", "Accounts Receivable, Net", 1, "line", optional=True),
        LayoutSpec("Assets", "inventory", "Inventory", 1, "line", optional=True),
        LayoutSpec("Assets", "other_current_assets", "Other Current Assets", 1, "line", optional=True),
        LayoutSpec("Assets", "current_assets", "Total Current Assets", 0, "subtotal"),
        LayoutSpec("Assets", "loans_net", "Loans & Leases Receivable, Net", 1, "line", optional=True),
        LayoutSpec("Assets", "ppe_net", "Property, Plant & Equipment, Net", 1, "line", optional=True),
        LayoutSpec("Assets", "operating_lease_rou_assets", "Operating Lease ROU Assets", 1, "line", optional=True),
        LayoutSpec("Assets", "goodwill", "Goodwill", 1, "line", optional=True),
        LayoutSpec("Assets", "intangible_assets_net", "Intangible Assets, Net", 1, "line", optional=True),
        LayoutSpec("Assets", "long_term_investments", "Long-Term Investments", 1, "line", optional=True),
        LayoutSpec("Assets", "other_noncurrent_assets", "Other Noncurrent Assets", 1, "line", optional=True),
        LayoutSpec("Assets", "total_assets", "Total Assets", 0, "total"),
        LayoutSpec("Liabilities", "accounts_payable", "Accounts Payable", 1, "line", optional=True),
        LayoutSpec("Liabilities", "accrued_liabilities", "Accrued Liabilities", 1, "line", optional=True),
        LayoutSpec("Liabilities", "deferred_revenue_current", "Deferred Revenue (Current)", 1, "line", optional=True),
        LayoutSpec("Liabilities", "short_term_debt", "Short-Term Debt", 1, "line", optional=True),
        LayoutSpec("Liabilities", "other_current_liabilities", "Other Current Liabilities", 1, "line", optional=True),
        LayoutSpec("Liabilities", "current_liabilities", "Total Current Liabilities", 0, "subtotal"),
        LayoutSpec("Liabilities", "deposits", "Deposits", 1, "line", optional=True),
        LayoutSpec("Liabilities", "long_term_debt", "Long-Term Debt", 1, "line"),
        LayoutSpec("Liabilities", "operating_lease_liabilities", "Operating Lease Liabilities", 1, "line", optional=True),
        LayoutSpec("Liabilities", "deferred_tax_liabilities", "Deferred Tax Liabilities", 1, "line", optional=True),
        LayoutSpec("Liabilities", "other_noncurrent_liabilities", "Other Noncurrent Liabilities", 1, "line", optional=True),
        LayoutSpec("Liabilities", "noncurrent_liabilities", "Total Noncurrent Liabilities", 0, "subtotal"),
        LayoutSpec("Liabilities", "total_debt", "Total Debt", 0, "subtotal"),
        LayoutSpec("Liabilities", "total_liabilities", "Total Liabilities", 0, "total"),
        LayoutSpec("Stockholders' Equity", "temporary_equity", "Temporary / Mezzanine Equity", 1, "line", optional=True),
        LayoutSpec("Stockholders' Equity", "minority_interest", "Noncontrolling Interest", 1, "line", optional=True),
        LayoutSpec("Stockholders' Equity", "common_stock_and_apic", "Common Stock & Paid-In Capital", 1, "line", optional=True),
        LayoutSpec("Stockholders' Equity", "retained_earnings", "Retained Earnings", 1, "line", optional=True),
        LayoutSpec("Stockholders' Equity", "treasury_stock", "Treasury Stock", 1, "line", optional=True),
        LayoutSpec("Stockholders' Equity", "aoci", "Accumulated Other Comprehensive Income", 1, "line", optional=True),
        LayoutSpec("Stockholders' Equity", "stockholders_equity", "Stockholders' Equity", 1, "line"),
        LayoutSpec("Stockholders' Equity", "total_equity", "Total Equity", 0, "subtotal"),
        LayoutSpec("Stockholders' Equity", "liabilities_and_equity", "Liabilities & Stockholders' Equity", 0, "total"),
        LayoutSpec("Share Count", "shares_outstanding", "Common Shares Outstanding", 0, "line", unit="shares"),
    ),
    "cashflow": (
        LayoutSpec("Operating Activities", "depreciation_and_amortization", "Depreciation & Amortization", 1, "line"),
        LayoutSpec("Operating Activities", "stock_based_compensation", "Stock-Based Compensation", 1, "line", optional=True),
        LayoutSpec("Operating Activities", "deferred_income_taxes", "Deferred Income Taxes", 1, "line", optional=True),
        LayoutSpec("Operating Activities", "operating_cash_flow", "Operating Cash Flow", 0, "total"),
        LayoutSpec("Investing Activities", "capital_expenditure", "Capital Expenditures", 1, "line", sign="outflow"),
        LayoutSpec("Investing Activities", "acquisitions_net", "Acquisitions, Net of Cash", 1, "line", sign="outflow", optional=True),
        LayoutSpec("Investing Activities", "purchases_of_investments", "Purchases of Investments", 1, "line", sign="outflow", optional=True),
        LayoutSpec("Investing Activities", "sales_maturities_of_investments", "Sales & Maturities of Investments", 1, "line", optional=True),
        LayoutSpec("Investing Activities", "investing_cash_flow", "Investing Cash Flow", 0, "subtotal", optional=True),
        LayoutSpec("Financing Activities", "debt_issued", "Debt Issued", 1, "line", optional=True),
        LayoutSpec("Financing Activities", "debt_repaid", "Debt Repaid", 1, "line", sign="outflow", optional=True),
        LayoutSpec("Financing Activities", "share_repurchases", "Share Repurchases", 1, "line", sign="outflow", optional=True),
        LayoutSpec("Financing Activities", "dividends_paid", "Dividends Paid", 1, "line", sign="outflow", optional=True),
        LayoutSpec("Financing Activities", "financing_cash_flow", "Financing Cash Flow", 0, "subtotal", optional=True),
        LayoutSpec("Summary & Free Cash Flow", "fx_effect_on_cash", "Effect of FX on Cash", 1, "line", optional=True),
        LayoutSpec("Summary & Free Cash Flow", "cash_flow_discontinued_operations", "Cash Flow from Discontinued Operations", 1, "line", optional=True),
        LayoutSpec("Summary & Free Cash Flow", "net_change_in_cash", "Net Change in Cash", 0, "subtotal", optional=True),
        LayoutSpec("Summary & Free Cash Flow", "free_cash_flow", "Free Cash Flow", 0, "total"),
    ),
}

_BANK_INCOME_SIGNAL_LINES = frozenset({"net_interest_income", "noninterest_income", "noninterest_expense"})
_INSURANCE_INCOME_SIGNAL_LINES = frozenset({"premiums_earned", "policyholder_benefits_and_claims", "policy_acquisition_costs"})
_MULTISTEP_CORP_SIGNAL_LINES = frozenset({"cost_of_revenue", "gross_profit"})
_UNCLASSIFIED_BALANCE_SKIP = frozenset({"current_assets", "current_liabilities", "noncurrent_liabilities", "short_term_debt"})
_FINANCIAL_CASHFLOW_OPTIONAL_LINES = frozenset({"capital_expenditure", "free_cash_flow", "depreciation_and_amortization"})


def _compute_tie_outs(
    statement_type: str,
    periods: Sequence[Mapping[str, Any]],
    rows_by_line: Mapping[str, Mapping[str, Any]],
    *,
    income_template: str = "standard",
    sic: int | str | None = None,
) -> list[dict[str, Any]]:
    def _val(line_name: str, pe: str) -> float | None:
        cell = (rows_by_line.get(line_name) or {}).get("cells", {}).get(pe)
        return float(cell["value"]) if (cell and cell.get("value") is not None) else None

    checks: list[dict[str, Any]] = []

    def _append_pretax_ni(pe: str, *, emit_insufficient: bool) -> None:
        pretax = _val("pretax_income", pe)
        tax = _val("income_tax_expense", pe)
        disc_ops = _val("discontinued_operations", pe) or 0.0
        eq_method = _val("equity_method_investments", pe)
        cons_ni = _val("consolidated_net_income", pe)
        ni = cons_ni if cons_ni is not None else _val("net_income", pe)
        if pretax is None or tax is None or ni is None:
            if emit_insufficient:
                checks.append(
                    {
                        "period_end": pe,
                        "check": "net_income_eq_pretax_minus_tax",
                        "status": "insufficient_data",
                        "expected": (pretax - tax + disc_ops) if (pretax is not None and tax is not None) else None,
                        "actual": ni,
                        "variance": None,
                    }
                )
            return
        expected_ni = pretax - tax + disc_ops
        tol_ni = max(1_000_000.0, 0.005 * max(abs(pretax), abs(ni), 1.0))
        if (
            eq_method is not None
            and abs(ni - (expected_ni + eq_method)) < abs(ni - expected_ni)
            and abs(ni - (expected_ni + eq_method)) <= tol_ni
        ):
            expected_ni = expected_ni + eq_method
        variance_ni = ni - expected_ni
        checks.append(
            {
                "period_end": pe,
                "check": "net_income_eq_pretax_minus_tax",
                "status": "pass" if abs(variance_ni) <= tol_ni else "variance",
                "expected": expected_ni,
                "actual": ni,
                "variance": variance_ni,
            }
        )

    for period in periods:
        pe = str(period["period_end"])
        if statement_type == "balance":
            assets = _val("total_assets", pe)
            liab_eq = _val("liabilities_and_equity", pe)
            if liab_eq is None:
                liab = _val("total_liabilities", pe)
                eq = _val("total_equity", pe)
                temp_eq = _val("temporary_equity", pe) or 0.0
                if liab is not None and eq is not None:
                    liab_eq = liab + eq + temp_eq
            if assets is None or liab_eq is None:
                checks.append(
                    {
                        "period_end": pe,
                        "check": "assets_eq_liabilities_plus_equity",
                        "status": "insufficient_data",
                        "expected": assets,
                        "actual": liab_eq,
                        "variance": None,
                    }
                )
            else:
                variance = assets - liab_eq
                tol = max(1_000_000.0, 0.005 * abs(assets))
                checks.append(
                    {
                        "period_end": pe,
                        "check": "assets_eq_liabilities_plus_equity",
                        "status": "pass" if abs(variance) <= tol else "variance",
                        "expected": assets,
                        "actual": liab_eq,
                        "variance": variance,
                    }
                )
        elif statement_type == "income":
            if income_template == "bank":
                rev, nii, nonint = _val("revenue", pe), _val("net_interest_income", pe), _val("noninterest_income", pe)
                if rev is None or nii is None or nonint is None:
                    checks.append({"period_end": pe, "check": "revenue_eq_nii_plus_noninterest", "status": "insufficient_data", "expected": rev, "actual": (nii + nonint) if (nii is not None and nonint is not None) else None, "variance": None})
                else:
                    exp = nii + nonint
                    var = rev - exp
                    tol = max(1_000_000.0, 0.005 * abs(rev))
                    checks.append({"period_end": pe, "check": "revenue_eq_nii_plus_noninterest", "status": "pass" if abs(var) <= tol else "variance", "expected": exp, "actual": rev, "variance": var})
                _append_pretax_ni(pe, emit_insufficient=False)
            elif income_template == "insurance":
                rev, ben, pretax = _val("revenue", pe), _val("total_benefits_and_expenses", pe), _val("pretax_income", pe)
                if rev is None or ben is None or pretax is None:
                    checks.append({"period_end": pe, "check": "pretax_eq_revenue_minus_benefits", "status": "insufficient_data", "expected": None, "actual": pretax, "variance": None})
                else:
                    exp = rev - abs(ben)
                    var = pretax - exp
                    tol = max(1_000_000.0, 0.005 * abs(rev))
                    checks.append({"period_end": pe, "check": "pretax_eq_revenue_minus_benefits", "status": "pass" if abs(var) <= tol else "variance", "expected": exp, "actual": pretax, "variance": var})
                _append_pretax_ni(pe, emit_insufficient=False)
            elif income_template == "single_step":
                _append_pretax_ni(pe, emit_insufficient=True)
            else:
                rev, cor, gp = _val("revenue", pe), _val("cost_of_revenue", pe), _val("gross_profit", pe)
                if rev is None or cor is None or gp is None:
                    checks.append({"period_end": pe, "check": "gross_profit_eq_revenue_minus_cost", "status": "insufficient_data", "expected": None, "actual": gp, "variance": None})
                else:
                    exp = rev - abs(cor)
                    var = gp - exp
                    tol = max(1_000_000.0, 0.005 * abs(rev))
                    checks.append({"period_end": pe, "check": "gross_profit_eq_revenue_minus_cost", "status": "pass" if abs(var) <= tol else "variance", "expected": exp, "actual": gp, "variance": var})
        else:  # cashflow
            ocf, capex, fcf = _val("operating_cash_flow", pe), _val("capital_expenditure", pe), _val("free_cash_flow", pe)
            if ocf is None or capex is None or fcf is None:
                if not (is_financial_sic_code(sic) and capex is None):
                    checks.append({"period_end": pe, "check": "fcf_eq_ocf_minus_capex", "status": "insufficient_data", "expected": None, "actual": fcf, "variance": None})
            else:
                exp = ocf - abs(capex)
                var = fcf - exp
                tol = max(1_000_000.0, 0.005 * abs(ocf))
                checks.append({"period_end": pe, "check": "fcf_eq_ocf_minus_capex", "status": "pass" if abs(var) <= tol else "variance", "expected": exp, "actual": fcf, "variance": var})
            icf, cff, net_chg = _val("investing_cash_flow", pe), _val("financing_cash_flow", pe), _val("net_change_in_cash", pe)
            if ocf is not None and icf is not None and cff is not None and net_chg is not None:
                fx = _val("fx_effect_on_cash", pe) or 0.0
                cf_disc = _val("cash_flow_discontinued_operations", pe)
                exp = ocf + icf + cff + fx
                tol = max(1_000_000.0, 0.005 * max(abs(ocf), abs(net_chg), 1.0))
                if (
                    cf_disc is not None
                    and abs(net_chg - (exp + cf_disc)) < abs(net_chg - exp)
                    and abs(net_chg - (exp + cf_disc)) <= tol
                ):
                    exp = exp + cf_disc
                var = net_chg - exp
                checks.append({"period_end": pe, "check": "net_change_in_cash_eq_sum_of_activities", "status": "pass" if abs(var) <= tol else "variance", "expected": exp, "actual": net_chg, "variance": var})
    return checks


def build_standardized_view(
    company_facts: CompanyFacts,
    statement_type: str = "income",
    *,
    symbol: str = "",
    sic: int | str | None = None,
    period_type: str = "annual",
    basis: str = "latest",
    limit: int | None = 8,
    as_of: date | None = None,
    company_mappings: Iterable[Any] = (),
    statements: Sequence[PeriodStatement] | None = None,
) -> dict[str, Any]:
    """Build a sector-aware standardized statement view with provenance & tie-out diagnostics."""

    stmt_key = statement_type.strip().lower()
    if stmt_key == "cash_flow":
        stmt_key = "cashflow"
    if stmt_key not in STATEMENT_LAYOUTS:
        raise ValueError(f"Unsupported statement_type {statement_type!r}")
    period_key = "quarter" if period_type.strip().lower().startswith("q") else "annual"
    basis_key = "as_reported" if str(basis or "").strip().lower() == "as_reported" else "latest"
    clamped_limit = 100 if (limit is None or int(limit) <= 0) else max(1, min(100, int(limit)))
    effective_as_of = as_of or date.today()
    clean_symbol = (symbol or company_facts.entity_name or f"CIK{company_facts.cik}").strip()

    if statements is None:
        built = build_statements(
            company_facts,
            effective_as_of,
            sic=sic,
            company_mappings=company_mappings,
        )
        period_stmts = built.annual if period_key == "annual" else built.quarterly
    else:
        period_stmts = tuple(statements)

    ordered_stmts = sorted(period_stmts, key=lambda s: s.end, reverse=True)[:clamped_limit]
    lines_present = {ln for st in ordered_stmts for ln in st.values}

    has_bank = bool(lines_present & _BANK_INCOME_SIGNAL_LINES)
    has_insurance = bool(lines_present & _INSURANCE_INCOME_SIGNAL_LINES)
    has_multistep = bool(lines_present & _MULTISTEP_CORP_SIGNAL_LINES)
    has_opinc = "operating_income" in lines_present
    has_sic = sic is not None and str(sic).strip().isdigit()

    statement_template = "standard"
    if stmt_key == "income":
        if has_sic:
            is_ins = is_insurance_sic_code(sic) and not has_multistep and (has_insurance or (not has_opinc and not has_bank))
            is_bank = (not is_ins) and is_bank_sic_code(sic) and not has_multistep and (has_bank or not has_opinc)
        else:
            is_ins = has_insurance and not has_multistep
            is_bank = (not is_ins) and has_bank and not has_multistep
        is_single = (not is_ins) and (not is_bank) and {"revenue", "operating_income", "net_income"}.issubset(lines_present) and not has_multistep
        if is_ins:
            statement_template = "insurance"
            layout_specs = INSURANCE_INCOME_LAYOUT
        elif is_bank:
            statement_template = "bank"
            layout_specs = BANK_INCOME_LAYOUT
        elif is_single:
            statement_template = "single_step"
            layout_specs = SINGLE_STEP_INCOME_LAYOUT
        else:
            layout_specs = STATEMENT_LAYOUTS["income"]
    elif stmt_key == "balance":
        is_uncls = is_financial_sic_code(sic) or (
            {"total_assets", "total_liabilities", "total_equity"}.issubset(lines_present)
            and not (lines_present & _UNCLASSIFIED_BALANCE_SKIP)
        )
        statement_template = "unclassified" if is_uncls else "standard"
        layout_specs = (
            tuple(s for s in STATEMENT_LAYOUTS["balance"] if not (s.line in _UNCLASSIFIED_BALANCE_SKIP and s.line not in lines_present))
            if is_uncls
            else STATEMENT_LAYOUTS["balance"]
        )
    elif stmt_key == "cashflow" and is_financial_sic_code(sic):
        layout_specs = tuple(
            replace(s, optional=True) if s.line in _FINANCIAL_CASHFLOW_OPTIONAL_LINES else s
            for s in STATEMENT_LAYOUTS["cashflow"]
        )
    else:
        layout_specs = STATEMENT_LAYOUTS[stmt_key]

    currency = detect_reporting_currency(company_facts)
    stmt_by_end = {s.end.isoformat(): s for s in ordered_stmts}
    all_periods = [s.end.isoformat() for s in ordered_stmts]
    unit_by_line = {line.name: line.unit for line in STATEMENT_LINES}

    fact_buckets: dict[tuple[str, date | None, date, str], list[XbrlFact]] = {}
    for fact in company_facts.facts:
        if fact.filed <= effective_as_of:
            key = (f"{fact.taxonomy}:{fact.concept}", fact.start, fact.end, fact.unit)
            fact_buckets.setdefault(key, []).append(fact)
    for bucket in fact_buckets.values():
        bucket.sort(key=lambda f: (f.filed, f.accession))

    display_stmt_by_end: dict[str, PeriodStatement] = {}
    if basis_key == "as_reported":
        for pe, stmt in stmt_by_end.items():
            base_vals: dict[str, StatementValue] = {}
            for line_name, l_sv in stmt.values.items():
                if l_sv.derivation in {Derivation.REPORTED, Derivation.COMPANY_MAPPING} and len(l_sv.inputs) == 1:
                    inp_start, inp_end = l_sv.inputs[0]
                    bucket = fact_buckets.get((l_sv.concept, inp_start, inp_end, l_sv.unit))
                    if bucket and len(bucket) > 1:
                        earliest_f = bucket[0]
                        base_vals[line_name] = replace(
                            l_sv,
                            value=earliest_f.value,
                            filed=earliest_f.filed,
                            accession=earliest_f.accession,
                        )
                    else:
                        base_vals[line_name] = l_sv
                elif l_sv.derivation == Derivation.DERIVED_FROM_CUMULATIVE:
                    base_vals[line_name] = l_sv
            display_stmt_by_end[pe] = derive_period_statement(replace(stmt, values=base_vals))
    else:
        display_stmt_by_end = stmt_by_end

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
    for spec in layout_specs:
        cells: dict[str, dict[str, Any]] = {}
        has_any = False
        effective_unit = currency if unit_by_line.get(spec.line, spec.unit) == "USD" else unit_by_line.get(spec.line, spec.unit)
        for pe in all_periods:
            sv = display_stmt_by_end[pe].values.get(spec.line)
            latest_sv = stmt_by_end[pe].values.get(spec.line)
            if sv is not None:
                has_any = True
                period_stats[pe]["xbrl_count"] += 1

                is_restated = False
                display_val = float(sv.value)
                display_filed = sv.filed.isoformat()
                display_acc = sv.accession

                as_reported_val: float | None = display_val
                latest_val: float | None = float(latest_sv.value) if latest_sv is not None else display_val
                delta: float | None = None
                pct: float | None = None
                as_reported_filed: str | None = display_filed
                as_reported_acc: str | None = display_acc
                latest_filed: str | None = latest_sv.filed.isoformat() if latest_sv is not None else display_filed
                latest_acc: str | None = latest_sv.accession if latest_sv is not None else display_acc

                if basis_key == "as_reported" and latest_sv is not None:
                    e_val = display_val
                    l_val = float(latest_sv.value)
                    tol = 1e-4 if sv.unit.endswith("/shares") else max(1.0, abs(e_val) * 1e-4)
                    is_restated = abs(l_val - e_val) > tol
                    if is_restated:
                        delta = l_val - e_val
                        pct = ((delta / abs(e_val)) * 100.0) if abs(e_val) > 0 else None
                        period_stats[pe]["restated"] = True
                elif sv.derivation in {Derivation.REPORTED, Derivation.COMPANY_MAPPING} and len(sv.inputs) == 1:
                    inp_start, inp_end = sv.inputs[0]
                    bucket = fact_buckets.get((sv.concept, inp_start, inp_end, sv.unit))
                    if bucket and len(bucket) > 1:
                        earliest_f = bucket[0]
                        latest_f = bucket[-1]
                        e_val = float(earliest_f.value)
                        l_val = float(latest_f.value)
                        tol = 1e-4 if sv.unit.endswith("/shares") else max(1.0, abs(e_val) * 1e-4)
                        is_restated = abs(l_val - e_val) > tol
                        as_reported_val = e_val
                        latest_val = l_val
                        as_reported_filed = earliest_f.filed.isoformat()
                        as_reported_acc = earliest_f.accession
                        latest_filed = latest_f.filed.isoformat()
                        latest_acc = latest_f.accession
                        if is_restated:
                            delta = l_val - e_val
                            pct = ((delta / abs(e_val)) * 100.0) if abs(e_val) > 0 else None
                            period_stats[pe]["restated"] = True

                period_stats[pe]["filed_dates"].append(display_filed)
                deriv_val = sv.derivation.value
                deriv_label = _DERIVATION_LABELS.get(deriv_val, deriv_val)
                sec_url = _safe_sec_filing_url(company_facts.cik, display_acc)
                is_custom = _is_custom_extension(sv.concept)

                cells[pe] = {
                    "value": display_val,
                    "unit": sv.unit,
                    "source": "xbrl",
                    "concept": sv.concept,
                    "accession": display_acc,
                    "filed": display_filed,
                    "derivation": deriv_val,
                    "source_tier": sv.source_tier,
                    "restated": is_restated,
                    "as_reported_value": as_reported_val,
                    "latest_value": latest_val,
                    "restatement_delta": delta,
                    "restatement_pct": pct,
                    "provenance": {
                        "source": "xbrl",
                        "concept": sv.concept,
                        "is_custom_extension": is_custom,
                        "accession": display_acc,
                        "filed": display_filed,
                        "derivation": deriv_val,
                        "derivation_label": deriv_label,
                        "source_tier": sv.source_tier,
                        "as_reported_filed": as_reported_filed,
                        "as_reported_accession": as_reported_acc,
                        "latest_filed": latest_filed,
                        "latest_accession": latest_acc,
                        "sec_filing_url": sec_url,
                    },
                }
            else:
                period_stats[pe]["unresolved_count"] += 1
                cells[pe] = {
                    "value": None,
                    "unit": effective_unit,
                    "source": "unresolved",
                    "concept": None,
                    "accession": None,
                    "filed": None,
                    "derivation": None,
                    "source_tier": None,
                    "restated": False,
                    "as_reported_value": None,
                    "latest_value": None,
                    "restatement_delta": None,
                    "restatement_pct": None,
                    "provenance": {
                        "source": "unresolved",
                        "concept": None,
                        "is_custom_extension": False,
                        "accession": None,
                        "filed": None,
                        "derivation": None,
                        "derivation_label": "Not Reported",
                        "source_tier": None,
                        "as_reported_filed": None,
                        "as_reported_accession": None,
                        "latest_filed": None,
                        "latest_accession": None,
                        "sec_filing_url": None,
                    },
                }
        if spec.optional and not has_any:
            continue
        row_obj = {
            "section": spec.section,
            "line": spec.line,
            "label": spec.label,
            "depth": spec.depth,
            "row_kind": spec.row_kind,
            "sign": spec.sign,
            "unit": effective_unit,
            "cells": cells,
        }
        built_rows.append(row_obj)
        rows_by_line[spec.line] = row_obj

    counts = {"xbrl": 0, "unresolved": 0}
    for row in built_rows:
        for cell in row["cells"].values():
            counts[cell["source"]] += 1

    periods_payload = []
    for s in ordered_stmts:
        pe = s.end.isoformat()
        stats = period_stats[pe]
        periods_payload.append(
            {
                "period_end": pe,
                "label": f"FY{s.fiscal_year}" if period_key == "annual" else (f"Q{s.fiscal_quarter} {s.fiscal_year}" if s.fiscal_quarter else pe),
                "fiscal_year": s.fiscal_year,
                "fiscal_quarter": s.fiscal_quarter,
                "filed_latest": max(stats["filed_dates"]) if stats["filed_dates"] else None,
                "restated": bool(stats["restated"]),
                "xbrl_count": stats["xbrl_count"],
                "unresolved_count": stats["unresolved_count"],
            }
        )
    tie_outs = _compute_tie_outs(stmt_key, periods_payload, rows_by_line, income_template=statement_template, sic=sic)
    basis_note = (
        "Showing earliest SEC As-Reported values per period where multiple filings exist (* denotes periods restated in later filings)."
        if basis_key == "as_reported"
        else None
    )
    return {
        "ok": True,
        "symbol": clean_symbol,
        "cik": company_facts.cik,
        "statement": stmt_key,
        "statement_template": statement_template,
        "view_mode": "standardized",
        "period_type": period_key,
        "basis": basis_key,
        "basis_note": basis_note,
        "currency": currency,
        "periods": periods_payload,
        "rows": built_rows,
        "source_summary": counts,
        "tie_outs": tie_outs,
        "tie_out_summary": {
            "passed": sum(1 for c in tie_outs if c["status"] == "pass"),
            "variance": sum(1 for c in tie_outs if c["status"] == "variance"),
            "insufficient_data": sum(1 for c in tie_outs if c["status"] == "insufficient_data"),
        },
        "required_lines": sorted({s.line for s in layout_specs if not s.optional}),
    }
