<div align="center">
  <img src="https://raw.githubusercontent.com/OneStack-Data/pythia-xbrl/main/docs/assets/pythia-logo.png" alt="Pythia Analytics" width="76" />
</div>

# pythia-xbrl

**Drop-in SEC EDGAR XBRL financial statements for Python apps & AI agents — built as a deterministic replacement for `yfinance` and paid vendor financial APIs, with Pythia Analytics institutional controls.**

[![PyPI version](https://img.shields.io/pypi/v/pythia-xbrl.svg)](https://pypi.org/project/pythia-xbrl/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](https://github.com/OneStack-Data/pythia-xbrl/blob/main/LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://github.com/OneStack-Data/pythia-xbrl/blob/main/pyproject.toml)

*Built by [OneStack Data LLC](https://onestackdata.com/) to power [Pythia Analytics](https://pythia-analytics.com/) — institutional equity research with zero paid financial-statement vendor fallbacks. Documentation & benchmarks: [pythia-analytics.com/pythia-xbrl](https://pythia-analytics.com/pythia-xbrl).*

```bash
pip install pythia-xbrl
```

```python
from pythia_xbrl import Ticker

bac = Ticker("BAC")
inc = bac.income_statement()              # Sector-aware bank layout, verified tie-outs
df = inc.to_dataframe()                   # Drop-in replacement for yfinance DataFrames
html_widget = inc.to_html()               # Embeddable Pythia dark-mode interactive widget
```

---

## Why App Builders Switch From `yfinance` / Paid Vendor APIs

| Capability | `yfinance` / Commercial Vendor APIs | `pythia-xbrl` |
|---|---|---|
| **API Keys & Rate Cost** | Paid tier or brittle undocumented scrape | **Free public SEC EDGAR API** (rate-limited + cached) |
| **Per-Cell Provenance** | Opaque aggregated numbers | **Exact `us-gaap`/`ifrs` tag, accession, filed date, EDGAR URL** |
| **Point-in-Time (`as_of`)** | Lookahead bias from silent restatements | **Strict `filed <= as_of`** + **As Reported ↔ Latest Restated** |
| **Historical Depth** | Often capped at 4–5 years | **Full SEC EDGAR archive** (~20 years annual, 70+ quarters via `limit="all"`) |
| **Accounting Identity Tie-Outs** | Unverified (`Cost + GrossProfit` silently wrong on banks/commodities) | **99.02% verified pass rate** across S&P 500 with audit trail |
| **As-Filed 10-K Presentation** | Standardized guess only | **Native 10-K/10-Q linkbases + custom company extension tags** |
| **UI Integration** | Build tables yourself | **3 Pythia colorways** (`Terminal`, `Slate`, `Broadsheet`) in `.to_html()` & `pythia-xbrl view` |

---

## S&P 500 Benchmark Results (513 Companies, Pure SEC XBRL)

Across **513 S&P 500 companies** over **8 annual periods** with **zero third-party vendor gap-filling**:

| Metric | Raw First-Pass Baseline | `pythia-xbrl` v0.1.0 | Improvement |
|---|---:|---:|---:|
| **Core Required Standardized Fill** | 91.80% (`94,527 / 102,972`) | **96.02%** (`90,253 / 93,998`) | **+4.22 pts** |
| — Income Statement Core Fill | 90.56% | **94.39%** | +3.83 pts |
| — Balance Sheet Core Fill | 92.66% | **96.88%** | +4.22 pts |
| — Cash Flow Core Fill | 91.87% | **96.73%** | +4.86 pts |
| **All 84-Line Standardized Fill** | 92.76% (`225,253 / 242,843`) | **94.33%** (`230,114 / 243,943`) | **+4,861 XBRL cells** |
| **Accounting Tie-Out Pass Rate** | 98.35% (`248` variances) | **99.02%** (`14,947 / 15,095`, `148` vars) | **−40% variances** |
| — Income Tie-Outs | 96.85% (`120` vars) | **98.15%** (`70` vars) | −42% variances |
| — Balance Sheet Tie-Outs | 99.83% (`7` vars) | **99.83%** (`4,002 / 4,009`) | Held |
| — Cash Flow Tie-Outs | 98.33% (`121` vars) | **99.03%** (`71` vars) | −41% variances |
| **As-Filed 10-K/10-Q Linkbase Match** | 466 / 513 (90.8%) | **512 / 513 (99.81%)** | Embedded `*.xsd` + `10-K/A` skip |
| **As-Filed `*_cal.xml` Tie-Out Pass** | 97.72% (`25,116` passed) | **97.71%** (`27,317` passed) | Full S&P 500 coverage |

Read the full research write-up & post-mortem on all 10 real-world SEC XBRL traps in **[docs/sp500_xbrl_benchmark.md](https://github.com/OneStack-Data/pythia-xbrl/blob/main/docs/sp500_xbrl_benchmark.md)**.

---

## Cross-Source Audit: `pythia-xbrl` vs. EODHD & `yfinance` (25 S&P 500 Companies)

To verify how pure SEC EDGAR XBRL compares against established market-data feeds, we ran a **3-way cross-source tie-out** (`1,584` aligned cells across **25 S&P 500 companies**, `FY2021–FY2026`, `0.5%` / `$1M` tolerance) comparing `pythia-xbrl` against commercial API **EODHD** and Yahoo Finance (**`yfinance`**), then adjudicated every disagreement directly against primary **SEC Form 10-K** filings:

| Audit Metric | `pythia-xbrl` v0.1.0 | EODHD | `yfinance` |
|---|---:|---:|---:|
| **Average Annual History Depth** | **18.6 years** (`70+` quarters) | `5.1 years` (benchmark window) | `5.0 years` |
| **Gross Profit Self-Consistency (`GP == Rev - COGS`)** | **100.0%** (`76 / 76`) | `97.7%` (`125 / 128`) | **83.3%** (`60 / 72`) |
| **Free Cash Flow Self-Consistency (`FCF == OCF - \|CapEx\|`)** | **100.0%** (`115 / 115`) | `98.4%` (`126 / 128`) | **100.0%** (`88 / 88`) |
| **3-Way Vendor Consensus (`>= 1` vendor match)** | **95.52%** (`1,513 / 1,584`) | — | — |
| **Core GAAP Anchor Match (`yfinance` clean checks)** | **98.8%–100.0%** (Assets, Net Income, Equity, Pretax, Tax, Financing CF, Shares) | `20.6%` (`Shares`) | Reference |
| **Per-Cell SEC Filing Provenance** | **Exact XBRL tag, accession, URL** | None | None |

When sources diverged and we checked the **actual SEC Form 10-K face filings**:

- **137 EODHD solo errors caught (`8.65%` of aligned cells):** `pythia-xbrl` + `yfinance` matched the Form 10-K while EODHD drifted on core fields—including Apple Balance Sheet cash (`$7,667M` FY25 / `$2,744M` FY24 vs. 10-K **`$35,934M` / `$29,943M`**), Bank of America revenue (`$191,567M` gross vs. 10-K **`$113,097M`** net), and ending share counts (`20.6%` EODHD match vs. `98.8%` `pythia-xbrl` / `yfinance`).
- **43 `yfinance` solo errors caught (`2.71%` of aligned cells):** `pythia-xbrl` + EODHD matched the Form 10-K while `yfinance` blended unrealized investment gains into Berkshire Hathaway revenue (`$410,522M` vs. 10-K **`$371,444M`**), stripped Delta Air Lines refinery/other revenue (`$52,668M` vs. **`$63,364M`**), or substituted non-GAAP operating income (`NVDA` FY23 `$5,577M` vs. GAAP **`$4,224M`**; `KO` FY25 `$14,911M` vs. GAAP **`$13,762M`**).
- **Literal 10-K face accuracy even when *both* vendors deviated (`4.48%` remaining cells):** Primary Form 10-K checks verified `pythia-xbrl`'s exact XBRL match on `CAT` PP&E CapEx (`$2,821M` FY25 vs. EODHD `$1,465M` leased-equipment / `yfinance` `-$4,286M`) & Cost of Revenue (`$44,752M`), `FITB` CapEx (`$584M` FY25, `$348M` FY22 vs. EODHD `$472M` Net Change in Cash), `JPM` Net Revenue (`$177,556M` FY24), `XOM` Total Revenues (`$332,238M` FY25), `STT` Debt (`$18,839M`), and `DOV` continuing operating cash flow (`$1,087.8M`).
- **Transparent Analyst-Convention Caveats (~`1%` of cells):** Remaining clean convention choices are disclosed openly in per-cell provenance—`DAL` Long-Term Debt (`$11,936M` excl. finance leases vs. `$12,507M` incl. leases), `BRK-B` Cash (`$52,569M` total incl. `$692M` restricted cash vs. `$51,877M` unrestricted), and `XOM` single-step Operating Income (`$41,268M` equals pretax vs. vendor EBIT estimate `$33,938M`).

Read the full 18-line scorecard, 3-way adjudication table, and Form 10-K case studies in **[docs/vendor_tieout_audit.md](https://github.com/OneStack-Data/pythia-xbrl/blob/main/docs/vendor_tieout_audit.md)**.

---

## Why Naive SEC `companyfacts` Parsing Breaks

Most open-source EDGAR parsers map one US-GAAP tag per metric (`Revenues`, `Assets`, `NetIncomeLoss`). On real institutional filings, that silently breaks in repeatable ways that `pythia-xbrl` handles deterministically:

- **Banks vs. ASC 606 (`FITB`, `MTB`, `HBAN`, `KEY`, `STT`):** Regional banks often tag only wealth/fee income (`$577M` at FITB) under `RevenueFromContractWithCustomer*`, while reporting true banking revenue across `InterestIncomeExpenseNet + NoninterestIncome` (`$8,708M`).
- **Multinational Domestic Pretax Leaks (`MCD`):** Filers that report `Domestic` (`$3,291M`) + `Foreign` (`$7,606M`) without a consolidated pretax tag will leak US-only pretax if `Domestic` is treated as a fallback. `pythia-xbrl` removes that fallback and derives `domestic + foreign = $10,897M`.
- **Commodity & Beverage Excise Gross-Profit Mismatches (`ADM`, `TAP`):** When `CostOfRevenue + GrossProfit` (`$80,269M` at ADM) disagrees with the primary revenue tag (`$24,956M` ASC 606 subset), `pythia-xbrl` verifies coherence against `GrossProfit` and selects the reconciling revenue concept (`us-gaap:Revenues`, or `IncludingAssessedTax` for `TAP`).
- **Discontinued Operations & Disposal-Group FX (`ABT`, `AFL`, `APD`, `BAX`, `DOV`, `GD`, `AMD`):** Resolves disposal-group FX variants and bridges continuing-only Cash Flow (`NetCashProvidedByUsedInDiscontinuedOperations`) without double-counting consolidated CFO filers like `AMD`.
- **2026 DFIN Embedded `*.xsd` Linkbases & Cover-Only `10-K/A` Amendments (`MSFT`, `BRK-B`, `DVN`):** Modern filings increasingly embed `<link:presentationLink>`, `<link:labelLink>`, and `<link:calculationLink>` inside `*.xsd` schema bundles inside `*-xbrl.zip`, while Spring proxy `10-K/A` filings omit primary statements. `pythia-xbrl` handles both automatically.
- **YTD → Standalone Quarterly Derivation & Point-in-Time `as_of`:** Derives discrete `Q2 = 6M - Q1`, `Q3 = 9M - 6M`, and `Q4 = FY - 9M` in both Standardized and As-Filed modes, and strictly filters every fact by `filed <= as_of` so historical backtests never suffer lookahead bias.

---

## Installation

```bash
pip install pythia-xbrl

# With optional DataFrame (.to_dataframe) and Excel (.to_xlsx) support:
pip install "pythia-xbrl[all]"

# Or install directly from GitHub:
pip install git+https://github.com/OneStack-Data/pythia-xbrl.git
```

Set an SEC-compliant `User-Agent` environment variable before making live EDGAR requests:

```bash
export SEC_USER_AGENT="MyResearchApp research@example.com"
```

---

## Drop-In Integration Guide

### 1. Replacing `yfinance` / EODHD / Vendor Statements in Python

```python
from pythia_xbrl import Ticker

t = Ticker("AAPL")

# Standardized statements (annual or quarterly, point-in-time or full SEC archive)
income = t.income_statement(period="annual", as_of="2026-06-01")
full_history = t.income_statement(period="annual", limit=None)  # ~19-20 years (all filings)
balance = t.balance_sheet(period="quarter", limit="all")        # 70+ discrete quarters
cashflow = t.cash_flow(basis="as_reported")

print(income.value("revenue"))                  # Most recent period float
print(income.provenance("revenue"))             # Concept, accession, filed date, SEC URL
print(income.tie_outs_passed)                   # True when 0 accounting variances

# Drop-in formats for pandas, SQL/DuckDB/Polars, spreadsheets, or JSON APIs
df = income.to_dataframe()
records = income.to_records()
```

### 2. Embed in Your Web App, Notebook, or AI Agent

**FastAPI / Flask JSON backend route:**

```python
from pythia_xbrl import Ticker

payload = Ticker("BAC").income_statement(view="standardized").to_dict()
# Contains rows, periods, per-cell provenance, restatement deltas, and tie_outs
```

**Embeddable Pythia-styled UI widget (`Terminal`, `Slate`, or `Broadsheet` colorway — Streamlit, Dash, Jupyter, or HTML iframe):**

```python
from pythia_xbrl import Ticker

stmt = Ticker("BRK-B").balance_sheet(view="as_filed")

# Self-contained zero-CDN HTML widget with live Terminal / Slate / Broadsheet toggle
widget_html = stmt.to_html(standalone=False, theme="slate")

# Or write a standalone editorial paper report / render natively in Jupyter via _repr_html_()
with open("brk_balance.html", "w", encoding="utf-8") as f:
    f.write(stmt.to_html(standalone=True, theme="broadsheet"))
```

**LLM / AI Agent financial analysis tools (Markdown with accessions & tie-out status):**

```python
md_table = Ticker("MCD").income_statement().to_markdown()
```

**CLI Explorer & File Exports (Zero Frontend Dependencies):**

```bash
# Launch the interactive Pythia-themed local web explorer (Terminal, Slate, or Broadsheet)
pythia-xbrl view BAC --theme terminal

# Full ~20-year history replay or offline cache directory
pythia-xbrl view BRK-B --offline --cache-dir ~/.cache/pythia_xbrl/sec_edgar --as-of 2026-03-01

# Export full SEC EDGAR archive or custom colorway HTML reports
pythia-xbrl export BAC --statement income --limit all --format html --theme broadsheet -o bac_income.html
pythia-xbrl export BRK-B --statement balance --view as_filed --format xlsx
pythia-xbrl export AAPL --statement cashflow --period quarter --limit all --format md
```

See [examples/quickstart.py](https://github.com/OneStack-Data/pythia-xbrl/blob/main/examples/quickstart.py), [examples/embed_app_integration.py](https://github.com/OneStack-Data/pythia-xbrl/blob/main/examples/embed_app_integration.py), and [examples/api_and_ai_agents.py](https://github.com/OneStack-Data/pythia-xbrl/blob/main/examples/api_and_ai_agents.py) for runnable walkthroughs.

---

## Native REST API & AI Agent (MCP) Server

Installing `pythia-xbrl` ships both a versioned **OpenAPI 3.1 HTTP API** and a native **Model Context Protocol (MCP) server** out of the box—no FastAPI, Uvicorn, or extra SDK dependencies required.

### 1. Local / Self-Hosted REST API (`pythia-xbrl serve`)

```bash
# Start the threaded REST API + OpenAPI 3.1 docs server on http://127.0.0.1:8766
pythia-xbrl serve

# Optional CORS, bearer/X-API-Key protection, point-in-time freeze, or offline cache:
pythia-xbrl serve --port 8766 --cors-origin "*" --api-key "my-secret" --as-of 2026-06-01
```

Every `pythia-xbrl view` session also mounts all `/v1/*` routes automatically on the same port.

```bash
# Company profile, SIC classification, template, and EDGAR period depth
curl http://127.0.0.1:8766/v1/companies/BAC

# Standardized Income Statement (format=json|records|csv|md|html|xlsx)
curl "http://127.0.0.1:8766/v1/companies/AAPL/statements/income?limit=all&format=json"

# Single metric time series with per-period SEC filing URL
curl "http://127.0.0.1:8766/v1/companies/BAC/metrics/cash_and_equivalents?limit=5"

# Multi-company peer comparison
curl -X POST http://127.0.0.1:8766/v1/compare \
  -H "Content-Type: application/json" \
  -d '{"tickers": ["AAPL", "MSFT", "BAC"], "metrics": ["revenue", "net_income", "free_cash_flow"]}'

# OpenAPI 3.1 schema & interactive docs
# http://127.0.0.1:8766/v1/openapi.json
# http://127.0.0.1:8766/v1/docs
```

### 2. Native MCP Server (`pythia-xbrl mcp`) for Claude Desktop, Cursor & Antigravity

Add `pythia-xbrl` directly to any MCP-compatible AI coding agent or desktop client:

```json
{
  "mcpServers": {
    "pythia-xbrl": {
      "command": "pythia-xbrl",
      "args": ["mcp"]
    }
  }
}
```

Exposes 5 deterministic SEC EDGAR tools: `get_company_profile`, `get_financial_statement`, `get_metric_history`, `verify_accounting_tie_outs`, and `compare_companies`.

### 3. OpenAI / Anthropic / Python Agent SDK Integration

```python
from pythia_xbrl import PythiaToolkit, get_anthropic_tools, get_openai_tools

toolkit = PythiaToolkit()  # or PythiaToolkit(cache_dir="...", offline=True)
openai_tools = get_openai_tools()
anthropic_tools = get_anthropic_tools()

# Execute any tool-call returned by an LLM deterministically:
result = toolkit.execute("verify_accounting_tie_outs", {"ticker": "BAC"})
```

---

## Architecture

```text
SEC EDGAR APIs / Local Cache
  ├── companyfacts/CIK*.json ──▶ parse_company_facts() ──▶ build_statements(as_of, sic)
  │                                  │                         ├── Stage 1A derivations (NII, Bank Rev, Shares, OpInc, Pretax)
  │                                  │                         ├── Gross-profit revenue coherence guard
  │                                  │                         └── build_standardized_view() + 8 accounting tie-outs
  └── submissions + *-xbrl.zip / *_pre/_lab/_cal/_htm.xml
                                 └──▶ build_as_filed_statement_view()
                                           ├── Presentation DFS hierarchy & custom extensions
                                           ├── Embedded *.xsd linkbase fallback (2026+ DFIN filings)
                                           ├── YTD (6M/9M/FY) -> standalone Q2/Q3/Q4 Cash Flow & Income
                                           └── Scoped *_cal.xml parent == sum(weight * child) tie-outs
```

### Key Modules

| Module | Responsibility |
|---|---|
| `pythia_xbrl.ticker` | High-level `Ticker` & `StatementResult` developer SDK (`income_statement()`, `.to_dataframe()`, `.to_html()`, `.to_markdown()`, `.to_records()`) |
| `pythia_xbrl.concepts` | 84-line canonical financial statement taxonomy (`us-gaap`, `ifrs-full`, `dei`), SIC helpers (`is_bank_sic_code`, `is_insurance_sic_code`, `is_financial_sic_code`), sector overrides |
| `pythia_xbrl.facts` | Zero-lookahead `XbrlFact` parser (`filed <= as_of`), 20-F IFRS reporting currency detection, restatement history |
| `pythia_xbrl.statements` | Point-in-time annual & discrete Q1–Q4 builder, YTD subtraction, gross-profit revenue coherence guard, mapping overlay hook |
| `pythia_xbrl.derivations` | Deterministic Stage 1A derivations (`total_liabilities`, `noncurrent_liabilities`, `stockholders_equity`, `pretax_income`, `net_interest_income`, `bank revenue`, `operating_income`, `gross_profit`, `free_cash_flow`, `total_debt`, `shares_outstanding`) |
| `pythia_xbrl.standardized` | Sector-aware layout builder (`standard`, `single_step`, `bank`, `insurance`, `unclassified`) and 8 deterministic tie-outs with per-cell restatement & EDGAR provenance |
| `pythia_xbrl.as_filed` | Native SEC presentation (`*_pre.xml` / `*.xsd`), labels, calculation linkbase auditor, custom instance tag parser, and quarterly YTD derivation |
| `pythia_xbrl.viewer` | Local HTTP server & self-contained dark-mode XBRL statement explorer (`pythia-xbrl view`) with interactive tie-out drawer, `/v1/*` API mount & cell inspector |
| `pythia_xbrl.api` | Native zero-dependency versioned REST & OpenAPI 3.1 API server (`pythia-xbrl serve`) with bearer/header auth, CORS, and `/v1/docs` |
| `pythia_xbrl.ai` | `PythiaToolkit`, OpenAI/Anthropic/MCP tool schemas, and native stdio JSON-RPC 2.0 MCP server (`pythia-xbrl mcp`) |
| `pythia_xbrl.export` | Embeddable HTML widget (`export_statement_html`), Markdown (`export_statement_markdown`), CSV, and 2-sheet XLSX (`Statement` + `Provenance`) exporters |
| `pythia_xbrl.cli` | `pythia-xbrl` CLI entrypoint (`view`, `export`, `serve`, `mcp`) |
| `pythia_xbrl.client` | Rate-limited (<= 10 req/s) SEC EDGAR HTTP + disk cache client with predecessor-CIK support and linkbase/XSD zip warmer |
| `pythia_xbrl.mappings` | Deterministic `CompanyMappingRule` verification gate for optional per-CIK overrides |
| `pythia_xbrl.integrity` | Standalone balance sheet, cumulative rollup, and non-negative accounting checks |

---

## Reproducing the Benchmark & Running Tests

```bash
# Offline unit test suite (zero network calls)
pytest

# Linter
ruff check src tests benchmarks examples

# Benchmark against a local SEC EDGAR cache directory
python benchmarks/run_sp500_benchmark.py --cache-dir ~/.cache/pythia_xbrl/sec_edgar

# Reproduce the 25-company pythia-xbrl vs. yfinance tie-out audit (requires `pip install yfinance`)
python benchmarks/run_yfinance_tieout.py --cache-dir ~/.cache/pythia_xbrl/sec_edgar
```

---

## Built by OneStack Data & Pythia Analytics

`pythia-xbrl` is built by **[OneStack Data LLC](https://onestackdata.com/)** and powers the financial statement normalization and As-Filed SEC provenance engine inside **[Pythia Analytics](https://pythia-analytics.com/)**. Visit **[pythia-analytics.com/pythia-xbrl](https://pythia-analytics.com/pythia-xbrl)** for product documentation and benchmarks, or **[pythia-analytics.com](https://pythia-analytics.com/)** for full institutional equity research, multi-factor screening, valuation models, and live portfolio workflows.

## License

Licensed under the [Apache License 2.0](https://github.com/OneStack-Data/pythia-xbrl/blob/main/LICENSE).
