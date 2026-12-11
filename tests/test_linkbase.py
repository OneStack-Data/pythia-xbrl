from __future__ import annotations

from datetime import date
from decimal import Decimal

from pythia_xbrl import (
    parse_calculation_linkbase,
    parse_filing_summary,
    parse_instance_custom_facts,
    parse_label_linkbase,
    parse_presentation_linkbase,
    select_statement_reports,
)


def test_linkbase_and_custom_extension_parsers():
    fs = """<?xml version="1.0" encoding="utf-8"?>
<FilingSummary><MyReports>
  <Report><ShortName>Consolidated Statement of Condition</ShortName><MenuCategory>Statements</MenuCategory><Role>http://bank.example/role/BS</Role><HtmlFileName>R2.htm</HtmlFileName></Report>
  <Report><ShortName>Note 1</ShortName><MenuCategory>Notes</MenuCategory><Role>http://bank.example/role/Note1</Role><HtmlFileName>R10.htm</HtmlFileName></Report>
</MyReports></FilingSummary>"""
    reports = parse_filing_summary(fs)
    stmts = select_statement_reports(reports)
    assert len(stmts) == 1
    assert stmts[0].short_name == "Consolidated Statement of Condition"

    pre = """<?xml version="1.0" encoding="utf-8"?>
<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink">
  <link:presentationLink xlink:type="extended" xlink:role="http://bank.example/role/BS">
    <link:loc xlink:type="locator" xlink:href="#us-gaap_AssetsAbstract" xlink:label="root" />
    <link:loc xlink:type="locator" xlink:href="#stt_CustomCustodyAsset" xlink:label="custody" />
    <link:presentationArc xlink:type="arc" xlink:from="root" xlink:to="custody" order="1" />
  </link:presentationLink>
</link:linkbase>"""
    assert parse_presentation_linkbase(pre)[0].child_concept == "CustomCustodyAsset"

    cal = """<?xml version="1.0" encoding="utf-8"?>
<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink">
  <link:calculationLink xlink:type="extended" xlink:role="http://bank.example/role/BS">
    <link:loc xlink:type="locator" xlink:href="#us-gaap_Assets" xlink:label="assets" />
    <link:loc xlink:type="locator" xlink:href="#stt_CustomCustodyAsset" xlink:label="custody" />
    <link:calculationArc xlink:type="arc" xlink:from="assets" xlink:to="custody" order="1" weight="1" />
  </link:calculationLink>
</link:linkbase>"""
    assert parse_calculation_linkbase(cal)[0].weight == Decimal("1")

    lab = """<?xml version="1.0" encoding="utf-8"?>
<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink">
  <link:labelLink xlink:type="extended" xlink:role="http://www.xbrl.org/2003/role/link">
    <link:loc xlink:type="locator" xlink:href="#stt_CustomCustodyAsset" xlink:label="l1" />
    <link:label xlink:type="resource" xlink:label="r1" xlink:role="http://www.xbrl.org/2003/role/label">Custom Custody Asset</link:label>
    <link:labelArc xlink:type="arc" xlink:from="l1" xlink:to="r1" />
  </link:labelLink>
</link:linkbase>"""
    assert parse_label_linkbase(lab)[("stt", "CustomCustodyAsset")] == "Custom Custody Asset"

    htm = """<?xml version="1.0" encoding="utf-8"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:iso4217="http://www.xbrl.org/2003/iso4217" xmlns:stt="http://bank.example/2025">
  <xbrli:context id="c1"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0000093751</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:instant>2025-12-31</xbrli:instant></xbrli:period></xbrli:context>
  <xbrli:unit id="u1"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
  <stt:CustomCustodyAsset contextRef="c1" unitRef="u1">42000000</stt:CustomCustodyAsset>
</xbrli:xbrl>"""
    custom = parse_instance_custom_facts(htm, accession="0000093751-26-000010", filed=date(2026, 2, 20))
    assert len(custom) == 1
    assert custom[0].concept == "CustomCustodyAsset"
    assert custom[0].value == Decimal("42000000")
