from __future__ import annotations

import http.client
import json
import threading
from datetime import date
from pathlib import Path

from pythia_xbrl import StatementResult, Ticker, create_viewer_server, export_statement_html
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


def _sample_payload() -> dict:
    return {
        "cik": 9990003,
        "entityName": "Demo </script><script>alert(1)</script> Corp",
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            _fact(2_000_000_000, "2024-12-31", "2025-02-15", "0009990003-25-000010"),
                            _fact(2_100_000_000, "2024-12-31", "2026-02-15", "0009990003-26-000010"),
                        ]
                    }
                },
                "CostOfRevenue": {
                    "units": {
                        "USD": [
                            _fact(1_200_000_000, "2024-12-31", "2025-02-15", "0009990003-25-000010"),
                            _fact(1_200_000_000, "2024-12-31", "2026-02-15", "0009990003-26-000010"),
                        ]
                    }
                },
                "GrossProfit": {
                    "units": {
                        "USD": [
                            _fact(800_000_000, "2024-12-31", "2025-02-15", "0009990003-25-000010"),
                            _fact(900_000_000, "2024-12-31", "2026-02-15", "0009990003-26-000010"),
                        ]
                    }
                },
                "Assets": {
                    "units": {
                        "USD": [
                            _fact(5_000_000_000, "2024-12-31", "2026-02-15", "0009990003-26-000010", start=None),
                        ]
                    }
                },
                "LiabilitiesAndStockholdersEquity": {
                    "units": {
                        "USD": [
                            _fact(5_000_000_000, "2024-12-31", "2026-02-15", "0009990003-26-000010", start=None),
                        ]
                    }
                },
                "NetCashProvidedByUsedInOperatingActivities": {
                    "units": {
                        "USD": [
                            _fact(400_000_000, "2024-12-31", "2026-02-15", "0009990003-26-000010"),
                        ]
                    }
                },
                "PaymentsToAcquirePropertyPlantAndEquipment": {
                    "units": {
                        "USD": [
                            _fact(100_000_000, "2024-12-31", "2026-02-15", "0009990003-26-000010"),
                        ]
                    }
                },
            }
        },
    }


def _seed_cache(cache_dir: Path) -> None:
    cf_dir = cache_dir / "companyfacts"
    sub_dir = cache_dir / "submissions"
    cf_dir.mkdir(parents=True)
    sub_dir.mkdir(parents=True)
    (cf_dir / "CIK0009990003.json").write_text(json.dumps(_sample_payload()), encoding="utf-8")
    (sub_dir / "CIK0009990003.json").write_text(
        json.dumps({"cik": "0009990003", "tickers": ["DEMO"], "sic": "3571"}),
        encoding="utf-8",
    )


def test_ticker_sdk_financials_and_exporters(tmp_path: Path):
    _seed_cache(tmp_path)
    t = Ticker("DEMO", cache_dir=tmp_path, offline=True)
    assert t.cik == 9990003
    assert t.sic == "3571"

    fins = t.financials(period="annual")
    assert set(fins.keys()) == {"income", "balance", "cashflow"}
    inc = fins["income"]
    assert isinstance(inc, StatementResult)
    assert inc.tie_outs_passed is True
    assert inc.value("revenue") == 2_100_000_000.0
    assert inc.value("Revenue") == 2_100_000_000.0
    prov = inc.provenance("revenue") or {}
    assert prov["concept"] == "us-gaap:Revenues"
    assert prov["accession"] == "0009990003-26-000010"

    # Point-in-time string & date cutoffs match
    inc_str = t.income_statement(as_of="2025-06-01")
    inc_dt = t.income_statement(as_of=date(2025, 6, 1))
    assert inc_str.value("revenue") == 2_000_000_000.0
    assert inc_dt.value("revenue") == 2_000_000_000.0

    # DataFrame adapters
    df = inc.to_dataframe()
    assert "revenue" in df.index
    assert list(df.columns) == ["2024-12-31"]
    assert float(df.loc["revenue", "2024-12-31"]) == 2_100_000_000.0
    prov_df = inc.to_provenance_dataframe()
    assert "sec_filing_url" in prov_df.columns
    assert len(inc.to_records()) == len(inc.rows)

    # Markdown & embeddable HTML widget checks
    md = inc.to_markdown()
    assert "### DEMO — Income" in md
    assert "$2,100M" in md
    assert "0009990003-26-000010" in md

    html_full = inc.to_html(standalone=True, show_branding=True)
    assert "<!DOCTYPE html>" in html_full
    assert "https://pythia-analytics.com" in html_full
    assert "py-xbrl-embed" in inc._repr_html_()

    xss_html = export_statement_html(
        {"symbol": "TEST", "statement": "income", "as_filed_report_name": "Foo</script><script>alert(1)</script>", "periods": [], "rows": []}
    )
    assert "<script>alert(1)</script>" not in xss_html
    assert "<\\/script>" in xss_html


def test_viewer_http_and_cli_html_and_markdown_export(tmp_path: Path):
    _seed_cache(tmp_path)
    out_html = tmp_path / "demo.html"
    out_md = tmp_path / "demo.md"

    assert cli_main(["export", "DEMO", "--offline", "--cache-dir", str(tmp_path), "--format", "html", "-o", str(out_html)]) == 0
    assert cli_main(["export", "DEMO", "--offline", "--cache-dir", str(tmp_path), "--format", "md", "-o", str(out_md)]) == 0
    assert "https://pythia-analytics.com" in out_html.read_text(encoding="utf-8")
    assert "### DEMO — Income" in out_md.read_text(encoding="utf-8")

    server = create_viewer_server(
        host="127.0.0.1",
        port=0,
        cache_dir=tmp_path,
        default_ticker="DEMO",
        allow_network=False,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
        conn.request("GET", "/api/export?ticker=DEMO&statement=income&format=html")
        r_html = conn.getresponse()
        body_html = r_html.read().decode("utf-8")
        assert r_html.status == 200
        assert "text/html" in (r_html.getheader("Content-Type") or "")
        assert "py-xbrl-embed" in body_html

        conn.request("GET", "/api/export?ticker=DEMO&statement=income&format=md")
        r_md = conn.getresponse()
        body_md = r_md.read().decode("utf-8")
        assert r_md.status == 200
        assert "text/markdown" in (r_md.getheader("Content-Type") or "")
        assert "### DEMO — Income" in body_md

        conn.request("HEAD", "/assets/pythia-logo.png")
        r_logo_head = conn.getresponse()
        r_logo_head.read()
        assert r_logo_head.status == 200
        assert r_logo_head.getheader("Content-Type") == "image/png"

        conn.request("GET", "/assets/pythia-logo.png")
        r_logo = conn.getresponse()
        logo_bytes = r_logo.read()
        assert r_logo.status == 200
        assert logo_bytes.startswith(b"\x89PNG")

        conn.request("GET", "/api/export?ticker=DEMO&statement=income&format=html&theme=slate")
        r_slate = conn.getresponse()
        body_slate = r_slate.read().decode("utf-8")
        assert r_slate.status == 200
        assert "data-theme='slate'" in body_slate
        assert "data:image/png;base64," in body_slate
        assert '[data-theme="broadsheet"]' in body_slate
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_full_edgar_history_depth_and_widget_themes(tmp_path: Path):
    # Verify >12 periods are preserved cleanly via limit=20 / limit=None / "all".
    cf_dir = tmp_path / "companyfacts"
    sub_dir = tmp_path / "submissions"
    cf_dir.mkdir(parents=True)
    sub_dir.mkdir(parents=True)
    revs = [
        _fact(
            1_000_000_000 + yr * 1_000_000,
            f"{yr}-12-31",
            f"{yr + 1}-02-15",
            f"0009990004-{str(yr + 1)[-2:]}-000010",
            start=f"{yr}-01-01",
        )
        for yr in range(2011, 2026)  # 15 annual periods
    ]
    payload = {
        "cik": 9990004,
        "entityName": "Long History Corp",
        "facts": {"us-gaap": {"Revenues": {"units": {"USD": revs}}}},
    }
    (cf_dir / "CIK0009990004.json").write_text(json.dumps(payload), encoding="utf-8")
    (sub_dir / "CIK0009990004.json").write_text(
        json.dumps({"cik": "0009990004", "tickers": ["HIST"], "sic": "3571"}),
        encoding="utf-8",
    )

    t = Ticker("HIST", cache_dir=tmp_path, offline=True)
    assert len(t.income_statement(limit=8).periods) == 8
    assert len(t.income_statement(limit=20).periods) == 15
    assert len(t.income_statement(limit=None).periods) == 15
    res_all = t.income_statement(limit="all")
    assert len(res_all.periods) == 15

    broadsheet = res_all.to_html(theme="broadsheet")
    assert "data-theme='broadsheet'" in broadsheet
    assert "#f2eee6" in broadsheet
    assert "data:image/png;base64," in broadsheet
