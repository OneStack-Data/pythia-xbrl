from __future__ import annotations

import http.client
import io
import json
import threading
from pathlib import Path

from pythia_xbrl import (
    PythiaToolkit,
    create_api_server,
    create_viewer_server,
    get_anthropic_tools,
    get_openai_tools,
    get_tool_definitions,
    run_mcp_server,
)
from pythia_xbrl.cli import build_parser


def _dur(val: int, end: str, filed: str, accn: str, start: str = "2024-01-01") -> dict:
    return {
        "val": val,
        "start": start,
        "end": end,
        "filed": filed,
        "form": "10-K",
        "accn": accn,
        "fy": int(end[:4]),
        "fp": "FY",
    }


def _inst(val: int, end: str, filed: str, accn: str) -> dict:
    return {
        "val": val,
        "end": end,
        "filed": filed,
        "form": "10-K",
        "accn": accn,
        "fy": int(end[:4]),
        "fp": "FY",
    }


def _write_test_cache(root: Path) -> Path:
    cf_dir = root / "companyfacts"
    sub_dir = root / "submissions"
    cf_dir.mkdir(parents=True, exist_ok=True)
    sub_dir.mkdir(parents=True, exist_ok=True)

    test_cf = {
        "cik": 9990001,
        "entityName": "Test Industrial Corp",
        "facts": {
            "us-gaap": {
                "Revenues": {"units": {"USD": [_dur(1_050_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}},
                "CostOfRevenue": {"units": {"USD": [_dur(600_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}},
                "GrossProfit": {"units": {"USD": [_dur(450_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}},
                "OperatingIncomeLoss": {"units": {"USD": [_dur(200_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}},
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": {
                    "units": {"USD": [_dur(180_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}
                },
                "IncomeTaxExpenseBenefit": {"units": {"USD": [_dur(36_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}},
                "NetIncomeLoss": {"units": {"USD": [_dur(144_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}},
                "Assets": {"units": {"USD": [_inst(2_000_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}},
                "Liabilities": {"units": {"USD": [_inst(800_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}},
                "StockholdersEquity": {"units": {"USD": [_inst(1_200_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}},
                "CashAndCashEquivalentsAtCarryingValue": {
                    "units": {"USD": [_inst(350_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}
                },
                "LongTermDebtNoncurrent": {"units": {"USD": [_inst(400_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}},
                "CommonStockSharesOutstanding": {
                    "units": {"shares": [_inst(100_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}
                },
                "NetCashProvidedByUsedInOperatingActivities": {
                    "units": {"USD": [_dur(250_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}
                },
                "PaymentsToAcquirePropertyPlantAndEquipment": {
                    "units": {"USD": [_dur(50_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}
                },
                "NetCashProvidedByUsedInInvestingActivities": {
                    "units": {"USD": [_dur(-80_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}
                },
                "NetCashProvidedByUsedInFinancingActivities": {
                    "units": {"USD": [_dur(-70_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}
                },
                "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecreaseIncludingExchangeRateEffect": {
                    "units": {"USD": [_dur(100_000_000, "2024-12-31", "2025-02-15", "0009990001-25-000010")]}
                },
            }
        },
    }
    peer_cf = {
        "cik": 9990002,
        "entityName": "Peer Manufacturing Inc",
        "facts": {
            "us-gaap": {
                "Revenues": {"units": {"USD": [_dur(2_100_000_000, "2024-12-31", "2025-02-20", "0009990002-25-000010")]}},
                "CostOfRevenue": {"units": {"USD": [_dur(1_200_000_000, "2024-12-31", "2025-02-20", "0009990002-25-000010")]}},
                "GrossProfit": {"units": {"USD": [_dur(900_000_000, "2024-12-31", "2025-02-20", "0009990002-25-000010")]}},
                "NetIncomeLoss": {"units": {"USD": [_dur(300_000_000, "2024-12-31", "2025-02-20", "0009990002-25-000010")]}},
            }
        },
    }

    (cf_dir / "CIK0009990001.json").write_text(json.dumps(test_cf), encoding="utf-8")
    (cf_dir / "CIK0009990002.json").write_text(json.dumps(peer_cf), encoding="utf-8")
    (sub_dir / "CIK0009990001.json").write_text(
        json.dumps({"cik": "0009990001", "name": "Test Industrial Corp", "tickers": ["TEST"], "sic": "3550", "sicDescription": "Special Industry Machinery"}),
        encoding="utf-8",
    )
    (sub_dir / "CIK0009990002.json").write_text(
        json.dumps({"cik": "0009990002", "name": "Peer Manufacturing Inc", "tickers": ["PEER"], "sic": "3550"}),
        encoding="utf-8",
    )
    (root / "company_tickers.json").write_text(
        json.dumps(
            {
                "0": {"cik_str": 9990001, "ticker": "TEST", "title": "Test Industrial Corp"},
                "1": {"cik_str": 9990002, "ticker": "PEER", "title": "Peer Manufacturing Inc"},
            }
        ),
        encoding="utf-8",
    )
    return root


def _request(port: int, method: str, path: str, *, headers: dict[str, str] | None = None, body: bytes | None = None) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        raw = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, raw
    finally:
        conn.close()


def test_rest_api_endpoints_and_formats(tmp_path: Path) -> None:
    cache_dir = _write_test_cache(tmp_path)
    server = create_api_server(
        host="127.0.0.1",
        port=0,
        cache_dir=cache_dir,
        allow_network=False,
        cors_origin="*",
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        status, headers, raw = _request(port, "GET", "/v1/health")
        assert status == 200
        assert headers.get("access-control-allow-origin") == "*"
        assert json.loads(raw)["ok"] is True

        status, _, _ = _request(port, "HEAD", "/v1/health")
        assert status == 200

        status, _, _ = _request(port, "OPTIONS", "/v1/compare")
        assert status == 204

        status, _, raw = _request(port, "GET", "/v1/openapi.json")
        assert status == 200
        spec = json.loads(raw)
        assert spec["openapi"] == "3.1.0"
        assert "/v1/companies/{ticker}/statements/{statement}" in spec["paths"]
        assert "/v1/compare" in spec["paths"]

        status, _, raw = _request(port, "GET", "/v1/docs")
        assert status == 200
        assert "https://pythia-analytics.com" in raw.decode("utf-8")

        status, _, raw = _request(port, "GET", "/v1/tickers?q=TEST")
        assert status == 200
        tickers_payload = json.loads(raw)
        assert tickers_payload["tickers"][0]["ticker"] == "TEST"
        assert tickers_payload["tickers"][0]["cached"] is True

        status, _, raw = _request(port, "GET", "/v1/companies/TEST")
        assert status == 200
        profile = json.loads(raw)
        assert profile["cik"] == 9990001
        assert profile["sic"] == "3550"
        assert profile["annual_periods"]["count"] == 1

        for fmt in ("json", "records", "csv", "md", "html"):
            status, _, raw = _request(port, "GET", f"/v1/companies/TEST/statements/income?format={fmt}")
            assert status == 200
            assert raw

        status, _, raw = _request(port, "GET", "/v1/companies/TEST/metrics/cash_and_equivalents")
        assert status == 200
        metric_payload = json.loads(raw)
        assert metric_payload["statement"] == "balance"
        assert metric_payload["series"][0]["value"] == 350_000_000.0
        assert metric_payload["series"][0]["concept"] == "us-gaap:CashAndCashEquivalentsAtCarryingValue"

        status, _, raw = _request(port, "GET", "/v1/companies/TEST/tie-outs")
        assert status == 200
        tie = json.loads(raw)
        assert tie["all_passed"] is True
        assert tie["total_variance"] == 0

        status, _, raw = _request(
            port,
            "POST",
            "/v1/compare",
            headers={"Content-Type": "application/json"},
            body=json.dumps({"tickers": ["TEST", "PEER", "MISSING"], "metrics": ["revenue", "net_income"]}).encode("utf-8"),
        )
        assert status == 200
        cmp_payload = json.loads(raw)
        assert cmp_payload["latest_snapshot"]["TEST"]["revenue"]["value"] == 1_050_000_000.0
        assert cmp_payload["latest_snapshot"]["PEER"]["revenue"]["value"] == 2_100_000_000.0
        assert "MISSING:revenue" in cmp_payload["errors"]

        status, _, _ = _request(
            port,
            "POST",
            "/v1/compare",
            headers={"Content-Type": "application/json"},
            body=b"{not-valid-json",
        )
        assert status == 400
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_rest_api_key_auth_and_viewer_v1_mount(tmp_path: Path) -> None:
    cache_dir = _write_test_cache(tmp_path)
    api_server = create_api_server(
        host="127.0.0.1",
        port=0,
        cache_dir=cache_dir,
        allow_network=False,
        api_key="secret-token",
    )
    api_thread = threading.Thread(target=api_server.serve_forever, daemon=True)
    api_thread.start()
    try:
        port = api_server.server_address[1]
        status, _, _ = _request(port, "GET", "/v1/health")
        assert status == 200

        status, _, _ = _request(port, "GET", "/v1/companies/TEST")
        assert status == 401

        status, _, _ = _request(port, "GET", "/v1/companies/TEST", headers={"Authorization": "Bearer secret-token"})
        assert status == 200

        status, _, _ = _request(port, "GET", "/v1/companies/TEST", headers={"X-API-Key": "secret-token"})
        assert status == 200
    finally:
        api_server.shutdown()
        api_server.server_close()
        api_thread.join(timeout=2)

    viewer_server = create_viewer_server(
        host="127.0.0.1",
        port=0,
        cache_dir=cache_dir,
        default_ticker="TEST",
        allow_network=False,
    )
    viewer_thread = threading.Thread(target=viewer_server.serve_forever, daemon=True)
    viewer_thread.start()
    try:
        v_port = viewer_server.server_address[1]
        status, _, raw = _request(v_port, "GET", "/v1/health")
        assert status == 200
        assert json.loads(raw)["ok"] is True

        status, _, raw = _request(v_port, "GET", "/v1/companies/TEST/metrics/revenue")
        assert status == 200
        assert json.loads(raw)["series"][0]["value"] == 1_050_000_000.0
    finally:
        viewer_server.shutdown()
        viewer_server.server_close()
        viewer_thread.join(timeout=2)


def test_ai_toolkit_schemas_mcp_and_cli(tmp_path: Path) -> None:
    cache_dir = _write_test_cache(tmp_path)
    mcp_defs = get_tool_definitions()
    openai_defs = get_openai_tools()
    anthropic_defs = get_anthropic_tools()
    assert len(mcp_defs) == len(openai_defs) == len(anthropic_defs) == 5
    assert all(d["type"] == "function" and "parameters" in d["function"] for d in openai_defs)
    assert all("input_schema" in d for d in anthropic_defs)

    toolkit = PythiaToolkit(cache_dir=cache_dir, offline=True)
    stmt = toolkit.execute("get_financial_statement", {"ticker": "TEST", "statement": "income", "format": "markdown"})
    assert stmt["tie_outs_passed"] is True
    assert "Revenues" in stmt["markdown"] or "1,050" in stmt["markdown"]

    frames = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "get_metric_history", "arguments": {"ticker": "TEST", "metric": "revenue"}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "get_company_profile", "arguments": {"ticker": "UNKNOWN"}}},
    ]
    raw_in = "\n".join(json.dumps(f) for f in frames) + "\n{bad-json\n"
    stdin_buf = io.StringIO(raw_in)
    stdout_buf = io.StringIO()
    exit_code = run_mcp_server(toolkit=toolkit, stdin=stdin_buf, stdout=stdout_buf)
    assert exit_code == 0

    responses = [json.loads(line) for line in stdout_buf.getvalue().splitlines() if line.strip()]
    # 5 requests + 1 parse error = 6 responses (notification emits nothing)
    assert len(responses) == 6
    assert responses[0]["result"]["serverInfo"]["name"] == "pythia-xbrl"
    assert responses[1]["result"] == {}
    assert len(responses[2]["result"]["tools"]) == 5
    call_ok = responses[3]["result"]
    assert call_ok["isError"] is False
    assert json.loads(call_ok["content"][0]["text"])["series"][0]["value"] == 1_050_000_000.0
    call_err = responses[4]["result"]
    assert call_err["isError"] is True
    assert responses[5]["error"]["code"] == -32700

    parser = build_parser()
    serve_args = parser.parse_args(["serve", "--port", "9000", "--cors-origin", "*", "--api-key", "abc", "--offline"])
    assert serve_args.command == "serve"
    assert serve_args.port == 9000
    mcp_args = parser.parse_args(["mcp", "--offline"])
    assert mcp_args.command == "mcp"
    assert mcp_args.offline is True
