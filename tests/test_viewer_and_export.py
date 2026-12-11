from __future__ import annotations

import csv
import io
import json
import threading
import urllib.request
from datetime import date
from pathlib import Path

from pythia_xbrl import (
    PERIODIC_REPORT_FORMS,
    build_standardized_view,
    create_viewer_server,
    export_statement_csv,
    parse_company_facts,
)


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


def _sample_companyfacts_payload() -> dict:
    return {
        "cik": 9990001,
        "entityName": "Test Industrial Corp",
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            _fact(1_000_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010"),
                            _fact(1_050_000_000, "2024-12-31", "2026-02-15", "0009990001-26-000010"),
                        ]
                    }
                },
                "CostOfRevenue": {
                    "units": {
                        "USD": [
                            _fact(600_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010"),
                            _fact(600_000_000, "2024-12-31", "2026-02-15", "0009990001-26-000010"),
                        ]
                    }
                },
                "GrossProfit": {
                    "units": {
                        "USD": [
                            _fact(400_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010"),
                            _fact(450_000_000, "2024-12-31", "2026-02-15", "0009990001-26-000010"),
                        ]
                    }
                },
                "OperatingIncomeLoss": {
                    "units": {
                        "USD": [
                            _fact(200_000_000, "2024-12-31", "2026-02-15", "0009990001-26-000010"),
                        ]
                    }
                },
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": {
                    "units": {
                        "USD": [
                            _fact(180_000_000, "2024-12-31", "2026-02-15", "0009990001-26-000010"),
                        ]
                    }
                },
                "IncomeTaxExpenseBenefit": {
                    "units": {
                        "USD": [
                            _fact(36_000_000, "2024-12-31", "2026-02-15", "0009990001-26-000010"),
                        ]
                    }
                },
                "NetIncomeLoss": {
                    "units": {
                        "USD": [
                            _fact(144_000_000, "2024-12-31", "2026-02-15", "0009990001-26-000010"),
                        ]
                    }
                },
            }
        },
    }


def test_standardized_restatement_provenance_and_basis():
    cf = parse_company_facts(_sample_companyfacts_payload(), forms=PERIODIC_REPORT_FORMS)

    latest = build_standardized_view(
        cf,
        "income",
        symbol="TEST",
        sic="3550",
        basis="latest",
        as_of=date(2026, 3, 1),
    )
    rev_row = next(r for r in latest["rows"] if r["line"] == "revenue")
    rev_cell = rev_row["cells"]["2024-12-31"]
    assert rev_cell["value"] == 1_050_000_000.0
    assert rev_cell["restated"] is True
    assert rev_cell["as_reported_value"] == 1_000_000_000.0
    assert rev_cell["latest_value"] == 1_050_000_000.0
    assert rev_cell["restatement_delta"] == 50_000_000.0
    assert rev_cell["provenance"]["concept"] == "us-gaap:Revenues"
    assert (
        rev_cell["provenance"]["sec_filing_url"]
        == "https://www.sec.gov/Archives/edgar/data/9990001/000999000126000010/0009990001-26-000010-index.htm"
    )
    assert latest["periods"][0]["restated"] is True

    as_rep = build_standardized_view(
        cf,
        "income",
        symbol="TEST",
        sic="3550",
        basis="as_reported",
        as_of=date(2026, 3, 1),
    )
    rep_cell = next(r for r in as_rep["rows"] if r["line"] == "revenue")["cells"]["2024-12-31"]
    assert rep_cell["value"] == 1_000_000_000.0
    assert rep_cell["filed"] == "2025-02-15"
    assert rep_cell["accession"] == "0009990001-25-000010"
    assert as_rep["basis_note"] is not None


def test_export_statement_csv_includes_provenance():
    cf = parse_company_facts(_sample_companyfacts_payload(), forms=PERIODIC_REPORT_FORMS)
    view = build_standardized_view(cf, "income", symbol="TEST", sic="3550", as_of=date(2026, 3, 1))
    csv_text = export_statement_csv(view)
    records = list(csv.DictReader(io.StringIO(csv_text)))
    rev_records = [r for r in records if r["line"] == "revenue" and r["period_end"] == "2024-12-31"]
    assert len(rev_records) == 1
    rec = rev_records[0]
    assert rec["symbol"] == "TEST"
    assert rec["concept"] == "us-gaap:Revenues"
    assert rec["restated"] == "True"
    assert rec["sec_filing_url"].endswith("0009990001-26-000010-index.htm")


def test_viewer_server_offline_routes_and_website_links(tmp_path: Path):
    cf_dir = tmp_path / "companyfacts"
    sub_dir = tmp_path / "submissions"
    cf_dir.mkdir(parents=True)
    sub_dir.mkdir(parents=True)
    (cf_dir / "CIK0009990001.json").write_text(
        json.dumps(_sample_companyfacts_payload()), encoding="utf-8"
    )
    (sub_dir / "CIK0009990001.json").write_text(
        json.dumps({"cik": "0009990001", "tickers": ["TEST"], "sic": "3550"}),
        encoding="utf-8",
    )

    server = create_viewer_server(
        host="127.0.0.1",
        port=0,
        cache_dir=tmp_path,
        default_ticker="TEST",
        allow_network=False,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"{base}/") as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
            assert "https://pythia-analytics.com" in html
            assert "github.com" not in html

        with opener.open(f"{base}/api/health") as resp:
            assert resp.status == 200
            health = json.loads(resp.read().decode("utf-8"))
            assert health["ok"] is True
            assert health["allow_network"] is False

        with opener.open(
            f"{base}/api/statements?ticker=TEST&statement=income&view=standardized"
        ) as resp:
            assert resp.status == 200
            payload = json.loads(resp.read().decode("utf-8"))
            assert payload["ok"] is True
            assert payload["symbol"] == "TEST"
            assert payload["tie_out_summary"]["variance"] == 0

        with opener.open(
            f"{base}/api/statements?ticker=TEST&statement=income&view=as_filed"
        ) as resp:
            assert resp.status == 200
            af_payload = json.loads(resp.read().decode("utf-8"))
            assert af_payload["ok"] is True
            assert af_payload["view_mode"] == "as_filed"

        with opener.open(
            f"{base}/api/export?ticker=TEST&statement=income&view=standardized&format=csv"
        ) as resp:
            assert resp.status == 200
            csv_body = resp.read().decode("utf-8")
            assert "us-gaap:Revenues" in csv_body
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
