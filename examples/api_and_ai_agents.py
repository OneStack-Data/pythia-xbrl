"""Example: Native REST API, AI Agent Tooling (OpenAI/Anthropic), and MCP Server."""

from __future__ import annotations

import json
import threading
import urllib.request

from pythia_xbrl import (
    PythiaToolkit,
    create_api_server,
    get_anthropic_tools,
    get_openai_tools,
)


def main() -> None:
    # 1. Inspect AI Agent tool definitions (OpenAI / Anthropic / MCP)
    openai_tools = get_openai_tools()
    anthropic_tools = get_anthropic_tools()
    print(f"Exported {len(openai_tools)} OpenAI tools & {len(anthropic_tools)} Anthropic tools")

    # 2. Call tools directly in Python via PythiaToolkit (offline or live EDGAR)
    toolkit = PythiaToolkit(offline=True)
    profile = toolkit.get_company_profile("BAC")
    print(f"Profile: {profile['symbol']} | template={profile['statement_template']} | CIK={profile['cik']}")

    cash = toolkit.execute("get_metric_history", {"ticker": "BAC", "metric": "cash_and_equivalents", "limit": 3})
    print("Latest BAC cash:", cash["series"][0])

    # 3. Start an embedded local HTTP REST + OpenAPI 3.1 server in any app
    server = create_api_server(port=0, allow_network=True, cors_origin="*")
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/health", timeout=5) as resp:
            health = json.loads(resp.read().decode("utf-8"))
        print("REST /v1/health:", health)
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
