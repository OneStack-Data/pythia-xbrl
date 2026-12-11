from __future__ import annotations

from pathlib import Path

from pythia_xbrl import PERIODIC_REPORT_FORMS, build_as_filed_statement_view, parse_company_facts


def _write_embedded_xsd_and_empty_10ka(cache_dir: Path) -> None:
    empty_dir = cache_dir / "filings" / "CIK0000789019" / "000119312526999999"
    empty_dir.mkdir(parents=True, exist_ok=True)
    (empty_dir / "FilingSummary.xml").write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<FilingSummary><MyReports><Report>
  <ShortName>Cover Page</ShortName><MenuCategory>Cover</MenuCategory>
  <Role>http://microsoft.com/role/Cover</Role><HtmlFileName>R1.htm</HtmlFileName>
</Report></MyReports></FilingSummary>""",
        encoding="utf-8",
    )

    xsd_dir = cache_dir / "filings" / "CIK0000789019" / "000119312526323660"
    xsd_dir.mkdir(parents=True, exist_ok=True)
    (xsd_dir / "FilingSummary.xml").write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<FilingSummary><MyReports><Report>
  <ShortName>INCOME STATEMENTS</ShortName><LongName>INCOME STATEMENTS</LongName>
  <MenuCategory>Statements</MenuCategory>
  <Role>http://microsoft.com/role/IncomeStatements</Role><HtmlFileName>R2.htm</HtmlFileName>
</Report></MyReports></FilingSummary>""",
        encoding="utf-8",
    )
    (xsd_dir / "msft-20260630.xsd").write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"
           xmlns:link="http://www.xbrl.org/2003/linkbase"
           xmlns:xlink="http://www.w3.org/1999/xlink">
  <xs:annotation><xs:appinfo><link:linkbase>
    <link:presentationLink xlink:type="extended" xlink:role="http://microsoft.com/role/IncomeStatements">
      <link:loc xlink:type="locator" xlink:href="#us-gaap_IncomeStatementAbstract" xlink:label="root" />
      <link:loc xlink:type="locator" xlink:href="#us-gaap_Revenues" xlink:label="rev" />
      <link:loc xlink:type="locator" xlink:href="#us-gaap_CostOfRevenue" xlink:label="cor" />
      <link:loc xlink:type="locator" xlink:href="#us-gaap_GrossProfit" xlink:label="gp" />
      <link:presentationArc xlink:type="arc" xlink:from="root" xlink:to="rev" order="1" />
      <link:presentationArc xlink:type="arc" xlink:from="root" xlink:to="cor" order="2" />
      <link:presentationArc xlink:type="arc" xlink:from="root" xlink:to="gp" order="3" />
    </link:presentationLink>
    <link:labelLink xlink:type="extended" xlink:role="http://www.xbrl.org/2003/role/link">
      <link:loc xlink:type="locator" xlink:href="#us-gaap_Revenues" xlink:label="loc_rev" />
      <link:label xlink:type="resource" xlink:label="lbl_rev" xlink:role="http://www.xbrl.org/2003/role/label">Revenue (Microsoft)</link:label>
      <link:labelArc xlink:type="arc" xlink:from="loc_rev" xlink:to="lbl_rev" />
    </link:labelLink>
    <link:calculationLink xlink:type="extended" xlink:role="http://microsoft.com/role/IncomeStatements">
      <link:loc xlink:type="locator" xlink:href="#us-gaap_GrossProfit" xlink:label="gp" />
      <link:loc xlink:type="locator" xlink:href="#us-gaap_Revenues" xlink:label="rev" />
      <link:loc xlink:type="locator" xlink:href="#us-gaap_CostOfRevenue" xlink:label="cor" />
      <link:calculationArc xlink:type="arc" xlink:from="gp" xlink:to="rev" order="1" weight="1" />
      <link:calculationArc xlink:type="arc" xlink:from="gp" xlink:to="cor" order="2" weight="-1" />
    </link:calculationLink>
  </link:linkbase></xs:appinfo></xs:annotation>
</xs:schema>""",
        encoding="utf-8",
    )


def test_as_filed_embedded_xsd_and_quarterly_ytd_derivation(tmp_path):
    _write_embedded_xsd_and_empty_10ka(tmp_path)
    cf = parse_company_facts(
        {
            "cik": 789019,
            "entityName": "Microsoft Corp",
            "facts": {
                "us-gaap": {
                    "Revenues": {
                        "units": {
                            "USD": [
                                {"start": "2025-07-01", "end": "2025-09-30", "val": 70_000_000_000, "filed": "2025-10-30", "accn": "0001193125-25-100001", "form": "10-Q"},
                                {"start": "2025-07-01", "end": "2025-12-31", "val": 145_000_000_000, "filed": "2026-01-30", "accn": "0001193125-26-100002", "form": "10-Q"},
                                {"start": "2025-07-01", "end": "2026-03-31", "val": 215_000_000_000, "filed": "2026-04-30", "accn": "0001193125-26-100003", "form": "10-Q"},
                                {"start": "2025-07-01", "end": "2026-06-30", "val": 280_000_000_000, "filed": "2026-07-30", "accn": "0001193125-26-323660", "form": "10-K"},
                            ]
                        }
                    },
                    "CostOfRevenue": {
                        "units": {
                            "USD": [
                                {"start": "2025-07-01", "end": "2026-06-30", "val": 85_000_000_000, "filed": "2026-07-30", "accn": "0001193125-26-323660", "form": "10-K"}
                            ]
                        }
                    },
                    "GrossProfit": {
                        "units": {
                            "USD": [
                                {"start": "2025-07-01", "end": "2026-06-30", "val": 195_000_000_000, "filed": "2026-07-30", "accn": "0001193125-26-323660", "form": "10-K"}
                            ]
                        }
                    },
                }
            },
        },
        forms=PERIODIC_REPORT_FORMS,
    )
    annual = build_as_filed_statement_view(
        symbol="MSFT",
        statement_type="income",
        period_type="annual",
        cik=789019,
        cache_dir=tmp_path,
        company_facts=cf,
    )
    assert annual["as_filed_available"] is True
    assert annual["as_filed_accession"] == "0001193125-26-323660"
    assert [r["label"] for r in annual["rows"]][0] == "Revenue (Microsoft)"
    assert annual["tie_out_summary"] == {"passed": 1, "variance": 0, "insufficient_data": 0}

    quarterly = build_as_filed_statement_view(
        symbol="MSFT",
        statement_type="income",
        period_type="quarter",
        cik=789019,
        cache_dir=tmp_path,
        company_facts=cf,
    )
    rev_cells = quarterly["rows"][0]["cells"]
    assert rev_cells["2025-12-31"]["value"] == 75_000_000_000.0
    assert rev_cells["2025-12-31"]["provenance"]["derivation"] == "derived_from_cumulative"
    assert rev_cells["2026-06-30"]["value"] == 65_000_000_000.0
