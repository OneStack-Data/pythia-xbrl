from __future__ import annotations

import http.client
import json
import threading
import urllib.request
from datetime import date
from pathlib import Path

from pythia_xbrl import (
    PERIODIC_REPORT_FORMS,
    StatementService,
    build_as_filed_statement_view,
    build_standardized_view,
    create_viewer_server,
    parse_company_facts,
)
from pythia_xbrl.cli import main as cli_main


def _fact(
    val: int,
    end: str,
    filed: str,
    accn: str,
    *,
    start: str | None = "2024-01-01",
    form: str = "10-K",
) -> dict:
    row = {
        "val": val,
        "end": end,
        "filed": filed,
        "form": form,
        "accn": accn,
        "fy": int(end[:4]),
        "fp": "FY",
    }
    if start:
        row["start"] = start
    return row


def _restated_with_derived_inputs_payload() -> dict:
    # Revenue and CostOfRevenue are restated; GrossProfit is omitted so it must be
    # derived. Similarly OCF and CapEx are restated so FCF must be re-derived cleanly.
    return {
        "cik": 9990002,
        "entityName": "Restated Derivations Corp",
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            _fact(1_000_000_000, "2024-12-31", "2025-02-15", "0009990002-25-000010"),
                            _fact(1_100_000_000, "2024-12-31", "2026-02-15", "0009990002-26-000010"),
                        ]
                    }
                },
                "CostOfRevenue": {
                    "units": {
                        "USD": [
                            _fact(600_000_000, "2024-12-31", "2025-02-15", "0009990002-25-000010"),
                            _fact(650_000_000, "2024-12-31", "2026-02-15", "0009990002-26-000010"),
                        ]
                    }
                },
                "NetCashProvidedByUsedInOperatingActivities": {
                    "units": {
                        "USD": [
                            _fact(300_000_000, "2024-12-31", "2025-02-15", "0009990002-25-000010"),
                            _fact(340_000_000, "2024-12-31", "2026-02-15", "0009990002-26-000010"),
                        ]
                    }
                },
                "PaymentsToAcquirePropertyPlantAndEquipment": {
                    "units": {
                        "USD": [
                            _fact(100_000_000, "2024-12-31", "2025-02-15", "0009990002-25-000010"),
                            _fact(120_000_000, "2024-12-31", "2026-02-15", "0009990002-26-000010"),
                        ]
                    }
                },
            }
        },
    }


def test_as_reported_basis_rederives_identities_cleanly():
    cf = parse_company_facts(_restated_with_derived_inputs_payload(), forms=PERIODIC_REPORT_FORMS)

    inc_ar = build_standardized_view(
        cf,
        "income",
        symbol="RDRV",
        sic="3550",
        basis="as_reported",
        as_of=date(2026, 3, 1),
    )
    gp_cell = next(r for r in inc_ar["rows"] if r["line"] == "gross_profit")["cells"]["2024-12-31"]
    assert gp_cell["value"] == 400_000_000.0
    assert gp_cell["latest_value"] == 450_000_000.0
    assert gp_cell["restated"] is True
    assert inc_ar["tie_out_summary"]["variance"] == 0

    cf_ar = build_standardized_view(
        cf,
        "cashflow",
        symbol="RDRV",
        sic="3550",
        basis="as_reported",
        as_of=date(2026, 3, 1),
    )
    fcf_cell = next(r for r in cf_ar["rows"] if r["line"] == "free_cash_flow")["cells"]["2024-12-31"]
    assert fcf_cell["value"] == 200_000_000.0
    assert fcf_cell["latest_value"] == 220_000_000.0
    assert cf_ar["tie_out_summary"] == {"passed": 1, "variance": 0, "insufficient_data": 0}


def test_as_filed_respects_as_of_cutoff(tmp_path: Path):
    acc_dir = tmp_path / "filings" / "CIK0009990002" / "000999000226000010"
    acc_dir.mkdir(parents=True)
    (acc_dir / "FilingSummary.xml").write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<FilingSummary><MyReports>
  <Report><ShortName>INCOME STATEMENTS</ShortName><LongName>INCOME STATEMENTS</LongName>
    <MenuCategory>Statements</MenuCategory><Role>http://example.com/role/Income</Role>
    <HtmlFileName>R2.htm</HtmlFileName>
  </Report>
</MyReports></FilingSummary>""",
        encoding="utf-8",
    )
    (acc_dir / "test_pre.xml").write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink">
  <link:presentationLink xlink:type="extended" xlink:role="http://example.com/role/Income">
    <link:loc xlink:type="locator" xlink:href="#us-gaap_IncomeStatementAbstract" xlink:label="root"/>
    <link:loc xlink:type="locator" xlink:href="#us-gaap_Revenues" xlink:label="rev"/>
    <link:loc xlink:type="locator" xlink:href="#us-gaap_CostOfRevenue" xlink:label="cor"/>
    <link:presentationArc xlink:type="arc" xlink:from="root" xlink:to="rev" order="1"/>
    <link:presentationArc xlink:type="arc" xlink:from="root" xlink:to="cor" order="2"/>
  </link:presentationLink>
</link:linkbase>""",
        encoding="utf-8",
    )
    cf = parse_company_facts(_restated_with_derived_inputs_payload(), forms=PERIODIC_REPORT_FORMS)
    view_early = build_as_filed_statement_view(
        symbol="RDRV",
        statement_type="income",
        as_of=date(2025, 6, 1),
        cik=9990002,
        cache_dir=tmp_path,
        company_facts=cf,
        filing_dir=acc_dir,
    )
    rev_early = next(r for r in view_early["rows"] if "Revenues" in r["line"])["cells"]["2024-12-31"]
    assert rev_early["value"] == 1_000_000_000.0
    assert rev_early["provenance"]["filed"] == "2025-02-15"


def test_statement_service_lru_eviction(tmp_path: Path):
    cf_dir = tmp_path / "companyfacts"
    sub_dir = tmp_path / "submissions"
    cf_dir.mkdir(parents=True)
    sub_dir.mkdir(parents=True)
    for idx, sym in enumerate(("AAA", "BBB", "CCC"), start=1):
        cik = 8000000 + idx
        payload = _restated_with_derived_inputs_payload()
        payload["cik"] = cik
        (cf_dir / f"CIK{cik:010d}.json").write_text(json.dumps(payload), encoding="utf-8")
        (sub_dir / f"CIK{cik:010d}.json").write_text(
            json.dumps({"cik": f"{cik:010d}", "tickers": [sym], "sic": "3550"}),
            encoding="utf-8",
        )

    svc = StatementService(cache_dir=tmp_path, allow_network=False, max_cached_ciks=2)
    svc.load_view("AAA")
    svc.load_view("BBB")
    assert list(svc._facts_by_cik.keys()) == [8000001, 8000002]
    svc.load_view("CCC")
    assert list(svc._facts_by_cik.keys()) == [8000002, 8000003]


def test_http_security_head_as_of_and_cli_errors(tmp_path: Path, capsys):
    cf_dir = tmp_path / "companyfacts"
    sub_dir = tmp_path / "submissions"
    cf_dir.mkdir(parents=True)
    sub_dir.mkdir(parents=True)
    (cf_dir / "CIK0009990002.json").write_text(
        json.dumps(_restated_with_derived_inputs_payload()), encoding="utf-8"
    )
    (sub_dir / "CIK0009990002.json").write_text(
        json.dumps({"cik": "0009990002", "tickers": ["RDRV"], "sic": "3550"}),
        encoding="utf-8",
    )

    server = create_viewer_server(
        host="127.0.0.1",
        port=0,
        cache_dir=tmp_path,
        default_ticker="RDRV",
        allow_network=False,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("HEAD", "/")
        r_head = conn.getresponse()
        assert r_head.status == 200
        assert r_head.getheader("X-Content-Type-Options") == "nosniff"
        assert r_head.getheader("X-Frame-Options") == "SAMEORIGIN"
        assert r_head.getheader("Content-Security-Policy") is not None
        assert r_head.read() == b""
        conn.close()

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/statements?ticker=RDRV&as_of=2025-99-99")
        r_bad = conn.getresponse()
        assert r_bad.status == 400
        conn.close()

        with opener.open(f"http://127.0.0.1:{port}/api/statements?ticker=RDRV&as_of=2025-06-01") as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            rev = next(r for r in payload["rows"] if r["line"] == "revenue")["cells"]["2024-12-31"]
            assert rev["value"] == 1_000_000_000.0
            assert rev["restated"] is False

        with opener.open(f"http://127.0.0.1:{port}/api/health") as resp:
            health = json.loads(resp.read().decode("utf-8"))
            assert isinstance(health["xlsx_available"], bool)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    # CLI error handling returns exit code 2 without raw tracebacks
    rc_bad_date = cli_main(["export", "RDRV", "--offline", "--cache-dir", str(tmp_path), "--as-of", "bad-date"])
    assert rc_bad_date == 2
    rc_missing = cli_main(["export", "MISSING999", "--offline", "--cache-dir", str(tmp_path)])
    assert rc_missing == 2
    err_text = capsys.readouterr().err
    assert "Error:" in err_text


def test_http_missing_user_agent_returns_400(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.delenv("PYTHIA_SEC_USER_AGENT", raising=False)
    server = create_viewer_server(
        host="127.0.0.1",
        port=0,
        cache_dir=tmp_path,
        default_ticker="AAPL",
        allow_network=True,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        conn.request("GET", "/api/statements?ticker=AAPL")
        resp = conn.getresponse()
        body = json.loads(resp.read().decode("utf-8"))
        assert resp.status == 400
        assert "SEC_USER_AGENT" in body["error"]
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
