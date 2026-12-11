from __future__ import annotations

from datetime import date

from pythia_xbrl import PERIODIC_REPORT_FORMS, build_standardized_view, parse_company_facts


def _row(val: int, end: str, filed: str, *, start: str | None = None, form: str = "10-K") -> dict:
    r = {"val": val, "end": end, "filed": filed, "form": form, "accn": "0000001-26-000001", "fy": int(end[:4]), "fp": "FY"}
    if start:
        r["start"] = start
    return r


def test_sector_templates_avoid_misrouting_and_reconcile_bridges():
    # Airline (SIC 4512) with InterestIncomeOther stays corporate (not routed to bank layout).
    dal_cf = parse_company_facts(
        {
            "cik": 27904,
            "entityName": "Delta Air Lines",
            "facts": {
                "us-gaap": {
                    "Revenues": {"units": {"USD": [_row(60_000_000_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}},
                    "OperatingIncomeLoss": {"units": {"USD": [_row(5_500_000_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}},
                    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": {
                        "units": {"USD": [_row(4_500_000_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}
                    },
                    "IncomeTaxExpenseBenefit": {"units": {"USD": [_row(1_000_000_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}},
                    "NetIncomeLoss": {"units": {"USD": [_row(3_500_000_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}},
                    "InvestmentIncomeInterest": {"units": {"USD": [_row(50_000_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}},
                }
            },
        },
        forms=PERIODIC_REPORT_FORMS,
    )
    view = build_standardized_view(dal_cf, "income", symbol="DAL", sic="4512", as_of=date(2026, 3, 1))
    assert view["statement_template"] == "single_step"
    assert view["tie_out_summary"] == {"passed": 1, "variance": 0, "insufficient_data": 0}


def test_discontinued_ops_cashflow_and_reit_equity_method_bridges():
    cf = parse_company_facts(
        {
            "cik": 2969,
            "entityName": "Air Products",
            "facts": {
                "us-gaap": {
                    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments": {
                        "units": {"USD": [_row(493_000_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}
                    },
                    "IncomeLossFromEquityMethodInvestments": {
                        "units": {"USD": [_row(96_800_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}
                    },
                    "IncomeTaxExpenseBenefit": {
                        "units": {"USD": [_row(1_000_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}
                    },
                    "ProfitLoss": {"units": {"USD": [_row(588_800_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}},
                    "Revenues": {"units": {"USD": [_row(2_000_000_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}},
                    "OperatingIncomeLoss": {"units": {"USD": [_row(770_000_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}},
                    "NetIncomeLoss": {"units": {"USD": [_row(584_700_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}},
                    "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations": {
                        "units": {"USD": [_row(3_170_600_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}
                    },
                    "PaymentsToAcquirePropertyPlantAndEquipment": {
                        "units": {"USD": [_row(1_000_000_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}
                    },
                    "NetCashProvidedByUsedInInvestingActivitiesContinuingOperations": {
                        "units": {"USD": [_row(-3_857_200_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}
                    },
                    "NetCashProvidedByUsedInFinancingActivitiesContinuingOperations": {
                        "units": {"USD": [_row(-1_000_600_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}
                    },
                    "EffectOfExchangeRateOnCashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents": {
                        "units": {"USD": [_row(-130_300_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}
                    },
                    "NetCashProvidedByUsedInDiscontinuedOperations": {
                        "units": {"USD": [_row(59_600_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}
                    },
                    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecreaseIncludingExchangeRateEffect": {
                        "units": {"USD": [_row(-1_757_900_000, "2025-12-31", "2026-02-15", start="2025-01-01")]}
                    },
                }
            },
        },
        forms=PERIODIC_REPORT_FORMS,
    )
    inc = build_standardized_view(cf, "income", symbol="KIM", sic="6798", as_of=date(2026, 3, 1))
    assert inc["tie_out_summary"]["variance"] == 0
    assert inc["tie_out_summary"]["passed"] == 1

    cf_view = build_standardized_view(cf, "cashflow", symbol="APD", as_of=date(2026, 3, 1))
    assert cf_view["tie_out_summary"] == {"passed": 2, "variance": 0, "insufficient_data": 0}


def test_consolidated_revenues_and_bank_aggregate_cash_priority():
    retail_cf = parse_company_facts(
        {
            "cik": 104169,
            "entityName": "Walmart Inc",
            "facts": {
                "us-gaap": {
                    "Revenues": {
                        "units": {"USD": [_row(713_163_000_000, "2026-01-31", "2026-03-20", start="2025-02-01")]}
                    },
                    "RevenueFromContractWithCustomerExcludingAssessedTax": {
                        "units": {"USD": [_row(706_413_000_000, "2026-01-31", "2026-03-20", start="2025-02-01")]}
                    },
                    "CostOfRevenue": {
                        "units": {"USD": [_row(535_395_000_000, "2026-01-31", "2026-03-20", start="2025-02-01")]}
                    },
                }
            },
        },
        forms=PERIODIC_REPORT_FORMS,
    )
    wmt = build_standardized_view(retail_cf, "income", symbol="WMT", sic="5331", as_of=date(2026, 4, 1))
    rev_cell = next(r for r in wmt["rows"] if r["line"] == "revenue")["cells"]["2026-01-31"]
    assert rev_cell["value"] == 713_163_000_000.0
    assert rev_cell["concept"] == "us-gaap:Revenues"

    bank_agg_cf = parse_company_facts(
        {
            "cik": 70858,
            "entityName": "Bank of America",
            "facts": {
                "us-gaap": {
                    "NetIncomeLoss": {
                        "units": {"USD": [_row(27_000_000_000, "2025-12-31", "2026-02-25", start="2025-01-01")]}
                    },
                    "CashAndDueFromBanks": {
                        "units": {"USD": [_row(28_595_000_000, "2025-12-31", "2026-02-25")]}
                    },
                    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents": {
                        "units": {"USD": [_row(231_845_000_000, "2025-12-31", "2026-02-25")]}
                    },
                }
            },
        },
        forms=PERIODIC_REPORT_FORMS,
    )
    bac_bal = build_standardized_view(bank_agg_cf, "balance", symbol="BAC", sic="6021", as_of=date(2026, 4, 1))
    bac_cash = next(r for r in bac_bal["rows"] if r["line"] == "cash_and_equivalents")["cells"]["2025-12-31"]
    assert bac_cash["value"] == 231_845_000_000.0

    bank_fallback_cf = parse_company_facts(
        {
            "cik": 93751,
            "entityName": "State Street",
            "facts": {
                "us-gaap": {
                    "NetIncomeLoss": {
                        "units": {"USD": [_row(2_700_000_000, "2025-12-31", "2026-02-19", start="2025-01-01")]}
                    },
                    "CashAndDueFromBanks": {
                        "units": {"USD": [_row(4_433_000_000, "2025-12-31", "2026-02-19")]}
                    },
                }
            },
        },
        forms=PERIODIC_REPORT_FORMS,
    )
    stt_bal = build_standardized_view(bank_fallback_cf, "balance", symbol="STT", sic="6021", as_of=date(2026, 4, 1))
    stt_cash = next(r for r in stt_bal["rows"] if r["line"] == "cash_and_equivalents")["cells"]["2025-12-31"]
    assert stt_cash["value"] == 4_433_000_000.0
