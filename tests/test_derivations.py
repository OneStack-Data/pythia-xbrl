from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from pythia_xbrl import (
    build_statements,
    is_bank_sic_code,
    is_insurance_sic_code,
    line_for_sic,
    parse_company_facts,
)
from pythia_xbrl.concepts import STATEMENT_LINES_BY_NAME


def _row(
    val: int | float | str,
    end: str,
    filed: str,
    *,
    start: str | None = None,
    form: str = "10-K",
    accn: str = "0000001-25-000001",
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "val": val,
        "end": end,
        "filed": filed,
        "form": form,
        "accn": accn,
        "fy": int(end[:4]),
        "fp": "FY" if form == "10-K" else "Q",
    }
    if start is not None:
        row["start"] = start
    return row


def _payload(concepts: dict[str, list[dict[str, Any]]], *, cik: int = 999, unit: str = "USD") -> dict[str, Any]:
    return {
        "cik": cik,
        "entityName": "Synthetic Corp",
        "facts": {"us-gaap": {k: {"units": {unit: v}} for k, v in concepts.items()}},
    }


def test_bank_skips_asc606_fee_revenue_and_derives_nii_plus_noninterest():
    assert is_bank_sic_code("6022") is True
    assert is_bank_sic_code("6282") is False
    assert is_insurance_sic_code("6331") is True
    assert is_insurance_sic_code("6324") is False

    bank_rev_line = line_for_sic(STATEMENT_LINES_BY_NAME["revenue"], sic="6022")
    assert all("RevenueFromContractWithCustomer" not in c.concept for c in bank_rev_line.candidates)

    facts = parse_company_facts(
        _payload(
            {
                "RevenueFromContractWithCustomerIncludingAssessedTax": [
                    _row(577, "2024-12-31", "2025-02-15", start="2024-01-01")
                ],
                "InterestIncomeExpenseNet": [
                    _row(5827, "2024-12-31", "2025-02-15", start="2024-01-01")
                ],
                "NoninterestIncome": [_row(2881, "2024-12-31", "2025-02-15", start="2024-01-01")],
            }
        )
    )
    stmt = build_statements(facts, date(2025, 3, 1), sic="6022").annual[0]
    assert stmt.get("revenue") == Decimal(8708)
    assert stmt.values["revenue"].concept == "derived:InterestIncomeExpenseNet+NoninterestIncome"


def test_multinational_domestic_plus_foreign_pretax_derivation():
    facts = parse_company_facts(
        _payload(
            {
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesDomestic": [
                    _row(3291, "2025-12-31", "2026-02-20", start="2025-01-01")
                ],
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesForeign": [
                    _row(7606, "2025-12-31", "2026-02-20", start="2025-01-01")
                ],
            }
        )
    )
    stmt = build_statements(facts, date(2026, 3, 1), sic="5812").annual[0]
    assert stmt.get("pretax_income") == Decimal(10897)
    assert stmt.values["pretax_income"].concept == "derived:PretaxDomestic+PretaxForeign"


def test_gross_profit_revenue_coherence_guard():
    adm = parse_company_facts(
        _payload(
            {
                "RevenueFromContractWithCustomerExcludingAssessedTax": [
                    _row(24_956_000_000, "2025-12-31", "2026-02-20", start="2025-01-01")
                ],
                "Revenues": [_row(80_269_000_000, "2025-12-31", "2026-02-20", start="2025-01-01")],
                "CostOfRevenue": [_row(75_236_000_000, "2025-12-31", "2026-02-20", start="2025-01-01")],
                "GrossProfit": [_row(5_033_000_000, "2025-12-31", "2026-02-20", start="2025-01-01")],
            }
        )
    )
    assert build_statements(adm, date(2026, 3, 1), sic="2040").annual[0].get("revenue") == Decimal(80_269_000_000)

    tap = parse_company_facts(
        _payload(
            {
                "RevenueFromContractWithCustomerExcludingAssessedTax": [
                    _row(13_040_300_000, "2025-12-31", "2026-02-20", start="2025-01-01")
                ],
                "RevenueFromContractWithCustomerIncludingAssessedTax": [
                    _row(11_140_800_000, "2025-12-31", "2026-02-20", start="2025-01-01")
                ],
                "CostOfGoodsAndServicesSold": [_row(6_866_200_000, "2025-12-31", "2026-02-20", start="2025-01-01")],
                "GrossProfit": [_row(4_274_600_000, "2025-12-31", "2026-02-20", start="2025-01-01")],
            }
        )
    )
    assert build_statements(tap, date(2026, 3, 1), sic="2082").annual[0].get("revenue") == Decimal(11_140_800_000)


def test_shares_operating_income_and_disposal_group_fx_derivations():
    facts = parse_company_facts(
        {
            "cik": 1800,
            "entityName": "Synthetic Industrial",
            "facts": {
                "us-gaap": {
                    "Revenues": {"units": {"USD": [_row(1000, "2025-12-31", "2026-02-15", start="2025-01-01")]}},
                    "CostOfRevenue": {"units": {"USD": [_row(600, "2025-12-31", "2026-02-15", start="2025-01-01")]}},
                    "GrossProfit": {"units": {"USD": [_row(400, "2025-12-31", "2026-02-15", start="2025-01-01")]}},
                    "OperatingExpenses": {"units": {"USD": [_row(250, "2025-12-31", "2026-02-15", start="2025-01-01")]}},
                    "CommonStockSharesIssued": {"units": {"shares": [_row(1996, "2025-12-31", "2026-02-15")]}},
                    "TreasuryStockCommonShares": {"units": {"shares": [_row(260, "2025-12-31", "2026-02-15")]}},
                    "EffectOfExchangeRateOnCashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsDisposalGroupIncludingDiscontinuedOperations": {
                        "units": {"USD": [_row(84, "2025-12-31", "2026-02-15", start="2025-01-01")]}
                    },
                    "CommercialPaper": {"units": {"USD": [_row(400, "2025-12-31", "2026-02-15")]}},
                    "SeniorNotes": {"units": {"USD": [_row(2100, "2025-12-31", "2026-02-15")]}},
                }
            },
        }
    )
    stmt = build_statements(facts, date(2026, 3, 1), sic="3571").annual[0]
    assert stmt.get("operating_income") == Decimal(150)
    assert stmt.get("shares_outstanding") == Decimal(1736)
    assert stmt.get("fx_effect_on_cash") == Decimal(84)
    assert stmt.get("total_debt") == Decimal(2500)


def test_point_in_time_as_of_prevents_lookahead_and_computes_discrete_q4():
    facts = parse_company_facts(
        _payload(
            {
                "Revenues": [
                    _row(420, "2024-12-31", "2025-02-15", start="2024-01-01", form="10-K"),
                    _row(100, "2025-03-31", "2025-05-01", start="2025-01-01", form="10-Q"),
                    _row(120, "2025-06-30", "2025-08-01", start="2025-04-01", form="10-Q"),
                    _row(130, "2025-09-30", "2025-11-01", start="2025-07-01", form="10-Q"),
                    _row(500, "2025-12-31", "2026-02-15", start="2025-01-01", form="10-K"),
                    _row(510, "2025-12-31", "2027-02-15", start="2025-01-01", form="10-K"),
                ]
            }
        )
    )
    early = build_statements(facts, date(2025, 10, 1))
    assert [a.fiscal_year for a in early.annual] == [2024]
    assert [q.fiscal_quarter for q in early.quarterly] == [1, 2]

    full_2026 = build_statements(facts, date(2026, 3, 1))
    assert full_2026.annual[-1].get("revenue") == Decimal(500)
    assert full_2026.quarterly[-1].fiscal_quarter == 4
    assert full_2026.quarterly[-1].get("revenue") == Decimal(150)
