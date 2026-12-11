"""Canonical statement lines and their ordered XBRL concept fallbacks.

Fallbacks are resolved *per period*, not per company: filers switch tags over
time (for example ``SalesRevenueNet`` to ``RevenueFromContractWithCustomer...``
after ASC 606), so each period takes the first candidate that reported it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum


class PeriodKind(str, Enum):
    DURATION = "duration"
    INSTANT = "instant"


class StatementSection(str, Enum):
    INCOME = "income"
    BALANCE_SHEET = "balance_sheet"
    CASH_FLOW = "cash_flow"
    SHARES = "shares"


@dataclass(frozen=True, slots=True)
class ConceptRef:
    taxonomy: str
    concept: str


@dataclass(frozen=True, slots=True)
class StatementLine:
    name: str
    section: StatementSection
    kind: PeriodKind
    unit: str
    candidates: tuple[ConceptRef, ...]
    additive: bool = True
    non_negative: bool = False


def _gaap(*concepts: str) -> tuple[ConceptRef, ...]:
    return tuple(ConceptRef("us-gaap", concept) for concept in concepts)


def _ifrs(*concepts: str) -> tuple[ConceptRef, ...]:
    return tuple(ConceptRef("ifrs-full", concept) for concept in concepts)


_FINANCIAL_SIC_MIN = 6000
_FINANCIAL_SIC_MAX = 6799
_BANK_SIC_MIN = 6000
_BANK_SIC_MAX = 6219
_INSURANCE_SIC_MIN = 6300
_INSURANCE_SIC_MAX = 6399
_MANAGED_CARE_SIC = 6324


def _parse_sic_code(sic: int | str | None) -> int | None:
    if sic is None:
        return None
    try:
        return int(str(sic).strip())
    except (TypeError, ValueError):
        return None


def is_financial_sic_code(sic: int | str | None) -> bool:
    """True for SEC SIC codes 6000-6799 (finance, insurance, and real estate)."""

    code = _parse_sic_code(sic)
    return code is not None and _FINANCIAL_SIC_MIN <= code <= _FINANCIAL_SIC_MAX


def is_bank_sic_code(sic: int | str | None) -> bool:
    """True for SEC SIC codes 6000-6219 (banks, credit, and broker-dealers; excludes asset managers 6282)."""

    code = _parse_sic_code(sic)
    return code is not None and _BANK_SIC_MIN <= code <= _BANK_SIC_MAX


def is_insurance_sic_code(sic: int | str | None) -> bool:
    """True for SEC SIC codes 6300-6399 excluding managed care (6324)."""

    code = _parse_sic_code(sic)
    return (
        code is not None
        and _INSURANCE_SIC_MIN <= code <= _INSURANCE_SIC_MAX
        and code != _MANAGED_CARE_SIC
    )


FINANCIAL_LINE_OVERRIDES: dict[str, tuple[ConceptRef, ...]] = {
    "revenue": _gaap(
        "RevenuesNetOfInterestExpense",
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "SalesRevenueNet",
        "SalesRevenueGoodsNet",
        "SalesRevenueServicesNet",
    ),
    "cash_and_equivalents": _gaap(
        "CashCashEquivalentsAndFederalFundsSold",
        "CashAndCashEquivalentsAtCarryingValue",
        "Cash",
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsIncludingDisposalGroupAndDiscontinuedOperations",
        "CashAndDueFromBanks",
    ),
    "interest_expense": _gaap(
        "InterestExpenseOperating",
        "InterestExpense",
        "InterestExpenseDebt",
    ),
}


_BANK_EXCLUDED_REVENUE_CONCEPTS = frozenset(
    {
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
    }
)


def line_for_sic(line: StatementLine, sic: int | str | None = None) -> StatementLine:
    """Return ``line`` with sector-specific concept candidates when applicable."""

    if is_financial_sic_code(sic):
        override = FINANCIAL_LINE_OVERRIDES.get(line.name)
        if override is not None:
            merged: list[ConceptRef] = list(override)
            seen = set(override)
            for ref in line.candidates:
                if ref not in seen:
                    merged.append(ref)
                    seen.add(ref)
            if line.name == "revenue" and is_bank_sic_code(sic):
                merged = [
                    ref for ref in merged if ref.concept not in _BANK_EXCLUDED_REVENUE_CONCEPTS
                ]
            return replace(line, candidates=tuple(merged))
    return line


USD = "USD"
SHARES = "shares"
USD_PER_SHARE = "USD/shares"

STATEMENT_LINES: tuple[StatementLine, ...] = (
    StatementLine(
        "revenue",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "Revenues",
                "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax",
                "RevenuesNetOfInterestExpense",
                "SalesRevenueNet",
                "SalesRevenueGoodsNet",
                "SalesRevenueServicesNet",
                "RegulatedAndUnregulatedOperatingRevenue",
            ),
            *_ifrs("Revenue", "RevenueFromContractsWithCustomers"),
        ),
        non_negative=True,
    ),
    StatementLine(
        "cost_of_revenue",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "CostOfRevenue",
                "CostOfGoodsAndServicesSold",
                "CostOfGoodsSold",
                "CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization",
            ),
            *_ifrs("CostOfSales"),
        ),
    ),
    StatementLine(
        "gross_profit",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (*_gaap("GrossProfit"), *_ifrs("GrossProfit")),
    ),
    StatementLine(
        "operating_income",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (*_gaap("OperatingIncomeLoss"), *_ifrs("ProfitLossFromOperatingActivities")),
    ),
    StatementLine(
        "net_income",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "NetIncomeLoss",
                "ProfitLoss",
                "NetIncomeLossAvailableToCommonStockholdersBasic",
            ),
            *_ifrs("ProfitLossAttributableToOwnersOfParent", "ProfitLoss"),
        ),
    ),
    StatementLine(
        "eps_diluted",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD_PER_SHARE,
        (*_gaap("EarningsPerShareDiluted"), *_ifrs("DilutedEarningsLossPerShare")),
        additive=False,
    ),
    StatementLine(
        "weighted_diluted_shares",
        StatementSection.SHARES,
        PeriodKind.DURATION,
        SHARES,
        (
            *_gaap("WeightedAverageNumberOfDilutedSharesOutstanding"),
            *_ifrs("AdjustedWeightedAverageShares", "WeightedAverageShares"),
        ),
        additive=False,
    ),
    StatementLine(
        "total_assets",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (*_gaap("Assets"), *_ifrs("Assets")),
        non_negative=True,
    ),
    StatementLine(
        "total_liabilities",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (*_gaap("Liabilities"), *_ifrs("Liabilities")),
    ),
    StatementLine(
        "total_equity",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (
            *_gaap(
                "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
                "StockholdersEquity",
            ),
            *_ifrs("Equity", "EquityAttributableToOwnersOfParent"),
        ),
    ),
    StatementLine(
        "stockholders_equity",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (
            *_gaap("StockholdersEquity"),
            *_ifrs("EquityAttributableToOwnersOfParent", "Equity"),
        ),
    ),
    StatementLine(
        "temporary_equity",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap(
            "TemporaryEquityCarryingAmountIncludingPortionAttributableToNoncontrollingInterest",
            "TemporaryEquityCarryingAmountAttributableToParent",
            "RedeemableNoncontrollingInterestEquityCarryingAmount",
        ),
    ),
    StatementLine(
        "liabilities_and_equity",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (*_gaap("LiabilitiesAndStockholdersEquity"), *_ifrs("EquityAndLiabilities")),
    ),
    StatementLine(
        "cash_and_equivalents",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (
            *_gaap(
                "CashAndCashEquivalentsAtCarryingValue",
                "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
                "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsIncludingDisposalGroupAndDiscontinuedOperations",
            ),
            *_ifrs("CashAndCashEquivalents"),
        ),
    ),
    StatementLine(
        "long_term_debt",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (
            *_gaap(
                "LongTermDebtNoncurrent",
                "LongTermDebt",
                "LongTermDebtAndCapitalLeaseObligations",
                "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities",
                "DebtAndCapitalLeaseObligations",
                "DebtLongtermAndShorttermCombinedAmount",
                "NotesPayable",
                "SeniorNotes",
                "UnsecuredLongTermDebt",
                "LongTermNotesPayable",
            ),
            *_ifrs("LongtermBorrowings", "NoncurrentBorrowings", "Borrowings"),
        ),
    ),
    StatementLine(
        "net_interest_income",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        _gaap("InterestIncomeExpenseNet", "InterestRevenueExpenseNet"),
    ),
    StatementLine(
        "noninterest_income",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        _gaap("NoninterestIncome"),
    ),
    StatementLine(
        "interest_income",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "InterestAndDividendIncomeOperating",
                "InterestIncomeOperating",
                "InterestAndFeeIncomeLoansAndLeases",
            ),
            *_ifrs(
                "InterestRevenueCalculatedUsingEffectiveInterestMethod",
                "InterestIncome",
            ),
        ),
    ),
    StatementLine(
        "provision_for_credit_losses",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "ProvisionForLoanLeaseAndOtherLosses",
                "ProvisionForCreditLosses",
                "ProvisionForLoanLossesExpensed",
            ),
            *_ifrs(
                "ImpairmentLossImpairmentGainAndReversalOfImpairmentLossDeterminedInAccordanceWithIFRS9",
            ),
        ),
    ),
    StatementLine(
        "noninterest_expense",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        _gaap("NoninterestExpense"),
    ),
    StatementLine(
        "pretax_income",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
            ),
            *_ifrs("ProfitLossBeforeTax"),
        ),
    ),
    StatementLine(
        "pretax_income_domestic",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        _gaap("IncomeLossFromContinuingOperationsBeforeIncomeTaxesDomestic"),
    ),
    StatementLine(
        "pretax_income_foreign",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        _gaap("IncomeLossFromContinuingOperationsBeforeIncomeTaxesForeign"),
    ),
    StatementLine(
        "consolidated_net_income",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (*_gaap("ProfitLoss"), *_ifrs("ProfitLoss")),
    ),
    StatementLine(
        "premiums_earned",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "PremiumsEarnedNet",
                "PremiumsEarnedNetPropertyAndCasualty",
                "PremiumsEarnedNetLife",
            ),
            *_ifrs("InsuranceRevenue"),
        ),
    ),
    StatementLine(
        "net_investment_income",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        _gaap("NetInvestmentIncome", "InvestmentIncomeNet"),
    ),
    StatementLine(
        "policyholder_benefits_and_claims",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "PolicyholderBenefitsAndClaimsIncurredNet",
                "BenefitsLossesAndExpensesPolicyholderBenefits",
            ),
            *_ifrs("InsuranceServiceExpenses"),
        ),
    ),
    StatementLine(
        "policy_acquisition_costs",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        _gaap(
            "DeferredPolicyAcquisitionCostAmortizationExpense",
            "PolicyAcquisitionCosts",
        ),
    ),
    StatementLine(
        "total_benefits_and_expenses",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        _gaap("BenefitsLossesAndExpenses"),
    ),
    StatementLine(
        "minority_interest",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (
            *_gaap(
                "MinorityInterest",
                "StockholdersEquityAttributableToNoncontrollingInterest",
            ),
            *_ifrs("NoncontrollingInterests"),
        ),
    ),
    StatementLine(
        "current_assets",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (*_gaap("AssetsCurrent"), *_ifrs("CurrentAssets")),
        non_negative=True,
    ),
    StatementLine(
        "current_liabilities",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (*_gaap("LiabilitiesCurrent"), *_ifrs("CurrentLiabilities")),
    ),
    StatementLine(
        "noncurrent_liabilities",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (*_gaap("LiabilitiesNoncurrent"), *_ifrs("NoncurrentLiabilities")),
    ),
    StatementLine(
        "short_term_debt",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (
            *_gaap(
                "ShortTermBorrowings",
                "DebtCurrent",
                "LongTermDebtCurrent",
                "LongTermDebtAndCapitalLeaseObligationsCurrent",
                "CommercialPaper",
                "ShortTermDebtOther",
                "ShortTermNonBankLoansAndNotesPayable",
                "OtherShortTermBorrowings",
            ),
            *_ifrs(
                "CurrentBorrowingsAndCurrentPortionOfNoncurrentBorrowings",
                "CurrentPortionOfLongtermBorrowings",
            ),
        ),
    ),
    StatementLine(
        "total_debt",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (),
        additive=False,
    ),
    StatementLine(
        "depreciation_and_amortization",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "DepreciationDepletionAndAmortization",
                "DepreciationAndAmortization",
                "Depreciation",
                "DepreciationAmortizationAndAccretionNet",
                "DepreciationAndAmortizationDiscontinuedOperations",
                "AmortizationOfIntangibleAssets",
            ),
            *_ifrs(
                "DepreciationAndAmortisationExpense",
                "AdjustmentsForDepreciationAndAmortisationExpense",
                "AdjustmentsForDepreciationExpense",
            ),
        ),
    ),
    StatementLine(
        "interest_expense",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "InterestExpense",
                "InterestExpenseDebt",
                "InterestAndDebtExpense",
                "InterestExpenseNonoperating",
                "InterestExpenseBorrowings",
                "InterestExpenseDebtExcludingAmortization",
                "InterestExpenseOperating",
                "InterestExpenseOther",
                "InterestAndOtherDebtExpense",
            ),
            *_ifrs("FinanceCosts", "InterestExpense", "InterestExpenseOnBorrowings"),
        ),
    ),
    StatementLine(
        "income_tax_expense",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap("IncomeTaxExpenseBenefit"),
            *_ifrs("IncomeTaxExpenseContinuingOperations", "IncomeTaxExpenseIncome"),
        ),
    ),
    StatementLine(
        "discontinued_operations",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "IncomeLossFromDiscontinuedOperationsNetOfTax",
                "IncomeLossFromDiscontinuedOperationsNetOfTaxAttributableToReportingEntity",
            ),
            *_ifrs("ProfitLossFromDiscontinuedOperations"),
        ),
    ),
    StatementLine(
        "equity_method_investments",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap("IncomeLossFromEquityMethodInvestments"),
            *_ifrs("ShareOfProfitLossOfAssociatesAndJointVenturesAccountedForUsingEquityMethod"),
        ),
    ),
    StatementLine(
        "operating_cash_flow",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "NetCashProvidedByUsedInOperatingActivities",
                "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
            ),
            *_ifrs("CashFlowsFromUsedInOperatingActivities"),
        ),
    ),
    StatementLine(
        "capital_expenditure",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "PaymentsToAcquirePropertyPlantAndEquipment",
                "PaymentsToAcquireProductiveAssets",
                "PaymentsToAcquireSoftware",
                "PaymentsToDevelopSoftware",
                "PaymentsToExploreAndDevelopOilAndGasProperties",
                "PaymentsToAcquireOilAndGasPropertyAndEquipment",
            ),
            *_ifrs("PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"),
        ),
    ),
    StatementLine(
        "free_cash_flow",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        (),
    ),
    StatementLine(
        "shares_outstanding",
        StatementSection.SHARES,
        PeriodKind.INSTANT,
        SHARES,
        (
            *_gaap("CommonStockSharesOutstanding"),
            *_ifrs("NumberOfSharesOutstanding", "NumberOfSharesIssued"),
            ConceptRef("dei", "EntityCommonStockSharesOutstanding"),
        ),
        additive=False,
    ),
    StatementLine(
        "common_stock_shares_issued",
        StatementSection.SHARES,
        PeriodKind.INSTANT,
        SHARES,
        (*_gaap("CommonStockSharesIssued"), *_ifrs("NumberOfSharesIssued")),
        additive=False,
    ),
    StatementLine(
        "treasury_stock_shares",
        StatementSection.SHARES,
        PeriodKind.INSTANT,
        SHARES,
        _gaap("TreasuryStockCommonShares", "TreasuryStockShares"),
        additive=False,
    ),
    # Expanded Income Statement accounts (+8)
    StatementLine(
        "research_and_development",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "ResearchAndDevelopmentExpense",
                "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost",
            ),
            *_ifrs("ResearchAndDevelopmentExpense"),
        ),
    ),
    StatementLine(
        "selling_general_and_admin",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "SellingGeneralAndAdministrativeExpense",
                "GeneralAndAdministrativeExpense",
                "SellingAndMarketingExpense",
            ),
            *_ifrs("AdministrativeExpense"),
        ),
    ),
    StatementLine(
        "total_operating_expenses",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        _gaap("OperatingExpenses", "CostsAndExpenses"),
    ),
    StatementLine(
        "interest_income_nonoperating",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        _gaap("InvestmentIncomeInterest", "InterestIncomeOther"),
    ),
    StatementLine(
        "nonoperating_income_expense",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        _gaap("NonoperatingIncomeExpense", "OtherNonoperatingIncomeExpense"),
    ),
    StatementLine(
        "net_income_nci",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap("NetIncomeLossAttributableToNoncontrollingInterest"),
            *_ifrs("ProfitLossAttributableToNoncontrollingInterests"),
        ),
    ),
    StatementLine(
        "eps_basic",
        StatementSection.INCOME,
        PeriodKind.DURATION,
        USD_PER_SHARE,
        (*_gaap("EarningsPerShareBasic"), *_ifrs("BasicEarningsLossPerShare")),
        additive=False,
    ),
    StatementLine(
        "weighted_basic_shares",
        StatementSection.SHARES,
        PeriodKind.DURATION,
        SHARES,
        (
            *_gaap("WeightedAverageNumberOfSharesOutstandingBasic"),
            *_ifrs("WeightedAverageShares"),
        ),
        additive=False,
    ),
    # Expanded Balance Sheet accounts (+23)
    StatementLine(
        "short_term_investments",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap(
            "ShortTermInvestments",
            "MarketableSecuritiesCurrent",
            "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
        ),
    ),
    StatementLine(
        "accounts_receivable",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap(
            "AccountsReceivableNetCurrent",
            "ReceivablesNetCurrent",
            "AccountsNotesAndLoansReceivableNetCurrent",
        ),
    ),
    StatementLine(
        "inventory",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (
            *_gaap("InventoryNet", "InventoryFinishedGoodsAndWorkInProcess", "Inventories"),
            *_ifrs("Inventories"),
        ),
    ),
    StatementLine(
        "other_current_assets",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap("PrepaidExpenseAndOtherAssetsCurrent", "OtherAssetsCurrent"),
    ),
    StatementLine(
        "ppe_net",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (
            *_gaap(
                "PropertyPlantAndEquipmentNet",
                "PropertyPlantAndEquipmentAndFinanceLeaseRightOfUseAssetAfterAccumulatedDepreciationAndAmortization",
            ),
            *_ifrs("PropertyPlantAndEquipment"),
        ),
    ),
    StatementLine(
        "operating_lease_rou_assets",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap("OperatingLeaseRightOfUseAsset"),
    ),
    StatementLine(
        "goodwill",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (*_gaap("Goodwill"), *_ifrs("Goodwill")),
    ),
    StatementLine(
        "intangible_assets_net",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (
            *_gaap("IntangibleAssetsNetExcludingGoodwill", "FiniteLivedIntangibleAssetsNet"),
            *_ifrs("IntangibleAssetsOtherThanGoodwill"),
        ),
    ),
    StatementLine(
        "long_term_investments",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap(
            "LongTermInvestments",
            "MarketableSecuritiesNoncurrent",
            "AvailableForSaleSecuritiesDebtSecuritiesNoncurrent",
            "Investments",
        ),
    ),
    StatementLine(
        "other_noncurrent_assets",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap("OtherAssetsNoncurrent", "DeferredIncomeTaxAssetsNet"),
    ),
    StatementLine(
        "loans_net",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap(
            "FinancingReceivableExcludingAccruedInterestAfterAllowanceForCreditLoss",
            "LoansAndLeasesReceivableNetReportedAmount",
        ),
    ),
    StatementLine(
        "deposits",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap("Deposits"),
    ),
    StatementLine(
        "accounts_payable",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (
            *_gaap("AccountsPayableCurrent", "AccountsPayableAndAccruedLiabilitiesCurrent"),
            *_ifrs("TradeAndOtherCurrentPayables"),
        ),
    ),
    StatementLine(
        "accrued_liabilities",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap("AccruedLiabilitiesCurrent", "EmployeeRelatedLiabilitiesCurrent"),
    ),
    StatementLine(
        "deferred_revenue_current",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap("ContractWithCustomerLiabilityCurrent", "DeferredRevenueCurrent"),
    ),
    StatementLine(
        "other_current_liabilities",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap("OtherLiabilitiesCurrent"),
    ),
    StatementLine(
        "operating_lease_liabilities",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap("OperatingLeaseLiabilityNoncurrent", "OperatingLeaseLiability"),
    ),
    StatementLine(
        "deferred_tax_liabilities",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap("DeferredIncomeTaxLiabilitiesNet"),
    ),
    StatementLine(
        "other_noncurrent_liabilities",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap("OtherLiabilitiesNoncurrent"),
    ),
    StatementLine(
        "common_stock_and_apic",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap(
            "CommonStocksIncludingAdditionalPaidInCapital",
            "AdditionalPaidInCapitalCommonStock",
            "AdditionalPaidInCapital",
        ),
    ),
    StatementLine(
        "retained_earnings",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        (*_gaap("RetainedEarningsAccumulatedDeficit"), *_ifrs("RetainedEarnings")),
    ),
    StatementLine(
        "treasury_stock",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap("TreasuryStockCommonValue", "TreasuryStockValue"),
    ),
    StatementLine(
        "aoci",
        StatementSection.BALANCE_SHEET,
        PeriodKind.INSTANT,
        USD,
        _gaap("AccumulatedOtherComprehensiveIncomeLossNetOfTax"),
    ),
    # Expanded Cash Flow Statement accounts (+13)
    StatementLine(
        "stock_based_compensation",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        _gaap("ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"),
    ),
    StatementLine(
        "deferred_income_taxes",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        _gaap("DeferredIncomeTaxExpenseBenefit", "DeferredIncomeTaxesAndTaxCredits"),
    ),
    StatementLine(
        "acquisitions_net",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        _gaap(
            "PaymentsToAcquireBusinessesNetOfCashAcquired",
            "PaymentsToAcquireBusinessesAndInterestInAffiliates",
        ),
    ),
    StatementLine(
        "purchases_of_investments",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        _gaap(
            "PaymentsToAcquireMarketableSecurities",
            "PaymentsToAcquireAvailableForSaleSecuritiesDebt",
            "PaymentsToAcquireInvestments",
        ),
    ),
    StatementLine(
        "sales_maturities_of_investments",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        _gaap(
            "ProceedsFromSaleAndMaturityOfMarketableSecurities",
            "ProceedsFromMaturitiesPrepaymentsAndCallsOfAvailableForSaleSecurities",
            "ProceedsFromSaleOfAvailableForSaleSecuritiesDebt",
        ),
    ),
    StatementLine(
        "investing_cash_flow",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "NetCashProvidedByUsedInInvestingActivities",
                "NetCashProvidedByUsedInInvestingActivitiesContinuingOperations",
            ),
            *_ifrs("CashFlowsFromUsedInInvestingActivities"),
        ),
    ),
    StatementLine(
        "debt_issued",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        _gaap(
            "ProceedsFromIssuanceOfLongTermDebt",
            "ProceedsFromDebtNetOfIssuanceCosts",
            "ProceedsFromIssuanceOfDebt",
        ),
    ),
    StatementLine(
        "debt_repaid",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        _gaap("RepaymentsOfLongTermDebt", "RepaymentsOfDebt", "RepaymentsOfShortTermDebt"),
    ),
    StatementLine(
        "share_repurchases",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        _gaap("PaymentsForRepurchaseOfCommonStock"),
    ),
    StatementLine(
        "dividends_paid",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        _gaap("PaymentsOfDividendsCommonStock", "PaymentsOfDividends"),
    ),
    StatementLine(
        "financing_cash_flow",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        (
            *_gaap(
                "NetCashProvidedByUsedInFinancingActivities",
                "NetCashProvidedByUsedInFinancingActivitiesContinuingOperations",
            ),
            *_ifrs("CashFlowsFromUsedInFinancingActivities"),
        ),
    ),
    StatementLine(
        "fx_effect_on_cash",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        _gaap(
            "EffectOfExchangeRateOnCashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsIncludingDisposalGroupAndDiscontinuedOperations",
            "EffectOfExchangeRateOnCashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsDisposalGroupIncludingDiscontinuedOperations",
            "EffectOfExchangeRateOnCashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
            "EffectOfExchangeRateOnCashAndCashEquivalents",
        ),
    ),
    StatementLine(
        "cash_flow_discontinued_operations",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        _gaap("NetCashProvidedByUsedInDiscontinuedOperations"),
    ),
    StatementLine(
        "net_change_in_cash",
        StatementSection.CASH_FLOW,
        PeriodKind.DURATION,
        USD,
        _gaap(
            "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecreaseIncludingExchangeRateEffect",
            "CashAndCashEquivalentsPeriodIncreaseDecrease",
        ),
    ),
)

STATEMENT_LINES_BY_NAME: dict[str, StatementLine] = {line.name: line for line in STATEMENT_LINES}
