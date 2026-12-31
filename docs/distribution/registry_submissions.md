# `pythia-xbrl` Distribution, Registry & Awesome-List Submission Kit

All commands and drafts below are **owner-reviewed execution drafts**. Do not run PyPI publishes, GitHub Release creation, or external third-party PRs/submissions until the internal packaging PR merges to `main` and PyPI Trusted Publishing is configured.

---

## Release & Submission Sequence

1. Merge the internal packaging PR (`feat/pypi-seo-mcp-packaging` -> `main`) in `OneStack-Data/pythia-xbrl`.
2. Update GitHub repository homepage & topics (Section 1).
3. Configure PyPI Trusted Publishing (`pypi` environment on `OneStack-Data/pythia-xbrl`, workflow `publish.yml`) and publish GitHub Release `v0.1.0` so `.github/workflows/publish.yml` uploads `pythia-xbrl==0.1.0` to PyPI.
4. Publish `server.json` to the Official MCP Registry via `mcp-publisher` (Section 2).
5. Submit to Smithery, Glama, and PulseMCP (Sections 3–5).
6. Open PRs to `punkpeye/awesome-mcp-servers` and `wilsonfreitas/awesome-quant` (Sections 6–7).

---

## 1. GitHub Repository Settings & Topics (`OneStack-Data/pythia-xbrl`)

Target metadata:
- **Website / Homepage:** `https://pythia-analytics.com/pythia-xbrl`
- **Topics (10):** `xbrl`, `sec-edgar`, `financial-statements`, `mcp`, `mcp-server`, `python`, `quant`, `fundamental-analysis`, `accounting`, `ai-agents`

Copy-paste-ready `gh` CLI commands:

```bash
gh repo edit OneStack-Data/pythia-xbrl \
  --homepage "https://pythia-analytics.com/pythia-xbrl" \
  --add-topic xbrl \
  --add-topic sec-edgar \
  --add-topic financial-statements \
  --add-topic mcp \
  --add-topic mcp-server \
  --add-topic python \
  --add-topic quant \
  --add-topic fundamental-analysis \
  --add-topic accounting \
  --add-topic ai-agents
```

Verify applied settings:

```bash
gh repo view OneStack-Data/pythia-xbrl --json homepageUrl,repositoryTopics,description
```

---

## 2. Official MCP Registry (`mcp-publisher`)

Prerequisite: `pythia-xbrl==0.1.0` must already be live on PyPI (`.github/workflows/publish.yml` via OIDC Trusted Publishing) so the MCP Registry package verification step passes for `registryType: "pypi"` / `identifier: "pythia-xbrl"`.

Manifest at repository root: `server.json` (`io.github.OneStack-Data/pythia-xbrl`, schema `2025-12-11`).

Copy-paste-ready CLI commands:

```bash
# Install mcp-publisher (Homebrew on macOS/Linux, or download release binary from modelcontextprotocol/registry)
brew install mcp-publisher

# Authenticate using GitHub organization/namespace ownership (OneStack-Data)
mcp-publisher login github

# Validate server.json locally before publishing
mcp-publisher validate server.json

# Publish io.github.OneStack-Data/pythia-xbrl v0.1.0
mcp-publisher publish
```

Verify listing:

```bash
curl -s "https://registry.modelcontextprotocol.io/v0.1/servers?search=pythia-xbrl" | python -m json.tool
```

---

## 3. Smithery (`smithery.ai`)

Submission URL: `https://smithery.ai/new` (or Smithery CLI `npx @smithery/cli publish` if using GitHub app integration).

Copy-paste submission fields:
- **Repository URL:** `https://github.com/OneStack-Data/pythia-xbrl`
- **Qualified Name:** `OneStack-Data/pythia-xbrl`
- **Display Name:** `Pythia XBRL`
- **Homepage / Docs:** `https://pythia-analytics.com/pythia-xbrl`
- **Transport:** `stdio`
- **Start Command:** `pythia-xbrl mcp` (PyPI package: `pythia-xbrl`)
- **Summary (short):** `Deterministic SEC EDGAR XBRL financial statements, accounting tie-outs, and cell-level provenance for AI agents.`
- **Environment Variable:**
  - `SEC_USER_AGENT` (optional when using `--offline --cache-dir`): `SEC EDGAR User-Agent with contact email (e.g. "YourApp you@example.com")`
- **Tools Exposed:**
  - `get_company_profile` — SEC CIK, SIC classification, template, and period availability
  - `get_financial_statement` — Income, Balance Sheet, and Cash Flow statements (`standardized` or `as_filed`, point-in-time `as_of`, ~20 yrs history)
  - `get_metric_history` — Single-line historical series with XBRL tag, accession, filed date, and SEC URL
  - `verify_accounting_tie_outs` — Deterministic GAAP tie-out audit (`Assets = L + E`, `GP = Rev - COGS`, `NetIncome = Pretax - Tax`, `FCF = OCF - CapEx`)
  - `compare_companies` — Multi-ticker peer financial comparison with SEC provenance
- **Tags:** `finance`, `sec-edgar`, `xbrl`, `accounting`, `quantitative-finance`, `equity-research`

---

## 4. Glama (`glama.ai/mcp`)

Submission URL: `https://glama.ai/mcp/servers` ("Submit Server").

Copy-paste submission fields:
- **GitHub Repository:** `https://github.com/OneStack-Data/pythia-xbrl`
- **Server Name:** `pythia-xbrl`
- **Homepage URL:** `https://pythia-analytics.com/pythia-xbrl`
- **Category:** `Finance & Economics` / `Data & Analytics`
- **License:** `Apache-2.0`
- **Install / Run Command:**
  ```json
  {
    "mcpServers": {
      "pythia-xbrl": {
        "command": "pythia-xbrl",
        "args": ["mcp"],
        "env": {
          "SEC_USER_AGENT": "MyResearchApp research@example.com"
        }
      }
    }
  }
  ```
- **Description:**
  > Zero-dependency Python & MCP server for SEC EDGAR XBRL financial statements (`pythia-xbrl`). Tested across 513 S&P 500 companies with 99.02% verified accounting tie-outs, point-in-time `as_of` filtering, native 10-K/10-Q As-Filed linkbases, and per-cell SEC filing provenance. Built by OneStack Data LLC for Pythia Analytics (`https://pythia-analytics.com/pythia-xbrl`).

---

## 5. PulseMCP (`pulsemcp.com`)

Submission URL: `https://www.pulsemcp.com/servers/submit`

Copy-paste submission fields:
- **Server Name:** `Pythia XBRL (pythia-xbrl)`
- **Source Code URL:** `https://github.com/OneStack-Data/pythia-xbrl`
- **Package / Registry URL:** `https://pypi.org/project/pythia-xbrl/`
- **Documentation / Homepage URL:** `https://pythia-analytics.com/pythia-xbrl`
- **Organization / Maintainer:** `OneStack Data LLC` (`https://onestackdata.com/`)
- **Short Description:**
  > Deterministic SEC EDGAR XBRL financial statements MCP server with 99.02% S&P 500 accounting tie-outs, point-in-time `as_of` replay, and per-cell SEC provenance.
- **MCP Client Config Example:**
  ```json
  {
    "mcpServers": {
      "pythia-xbrl": {
        "command": "pythia-xbrl",
        "args": ["mcp"],
        "env": {
          "SEC_USER_AGENT": "MyResearchApp research@example.com"
        }
      }
    }
  }
  ```

---

## 6. `punkpeye/awesome-mcp-servers` PR Draft

Target repository: `https://github.com/punkpeye/awesome-mcp-servers`  
Target section: `💰 Finance & Fintech` (alphabetical order under `pythia-xbrl` / `OneStack-Data/pythia-xbrl`).

### Entry Line (check upstream formatting before opening PR)

```markdown
- [OneStack-Data/pythia-xbrl](https://github.com/OneStack-Data/pythia-xbrl) 🐍 🏠 - Deterministic SEC EDGAR XBRL financial statement engine and MCP server with 99.02% S&P 500 accounting tie-outs, point-in-time `as_of` filtering, and per-cell SEC filing provenance ([docs](https://pythia-analytics.com/pythia-xbrl)).
```

### Git & PR Commands

```bash
gh repo fork punkpeye/awesome-mcp-servers --clone
cd awesome-mcp-servers
git checkout -b add-pythia-xbrl
# Edit README.md to insert the bullet above in alphabetical order under Finance & Fintech
git add README.md
git commit -m "Add OneStack-Data/pythia-xbrl to Finance & Fintech"
git push -u origin add-pythia-xbrl
gh pr create \
  --repo punkpeye/awesome-mcp-servers \
  --title "Add pythia-xbrl (SEC EDGAR XBRL financial statements MCP server)" \
  --body-file - <<'EOF'
## Summary
Adds **[OneStack-Data/pythia-xbrl](https://github.com/OneStack-Data/pythia-xbrl)** (`pip install pythia-xbrl`, `pythia-xbrl mcp`) under **Finance & Fintech**.

- **Zero-dependency Python & stdio MCP server** exposing 5 deterministic SEC EDGAR tools: `get_company_profile`, `get_financial_statement`, `get_metric_history`, `verify_accounting_tie_outs`, and `compare_companies`.
- **Verified institutional controls:** Tested across 513 S&P 500 companies with 99.02% GAAP accounting tie-out pass rate, point-in-time `as_of` filtering, native 10-K/10-Q As-Filed linkbase parsing, and per-cell SEC filing URL provenance.
- **Docs & Registry:** [pythia-analytics.com/pythia-xbrl](https://pythia-analytics.com/pythia-xbrl) · [PyPI](https://pypi.org/project/pythia-xbrl/) · [server.json](https://github.com/OneStack-Data/pythia-xbrl/blob/main/server.json)
EOF
```

---

## 7. `wilsonfreitas/awesome-quant` PR Draft

Target repository: `https://github.com/wilsonfreitas/awesome-quant`  
Target section: `Python` → `Data Sources` (or `Financial Data` / `SEC Filings` subsection).

### Entry Line (check upstream indentation & bullet style before opening PR)

```markdown
* [pythia-xbrl](https://github.com/OneStack-Data/pythia-xbrl) - Deterministic SEC EDGAR XBRL financial statement engine (yfinance/vendor alternative) with point-in-time `as_of` filtering, 99.02% S&P 500 accounting tie-outs, and per-cell provenance ([docs](https://pythia-analytics.com/pythia-xbrl)).
```

### Git & PR Commands

```bash
gh repo fork wilsonfreitas/awesome-quant --clone
cd awesome-quant
git checkout -b add-pythia-xbrl
# Edit README.md to insert the bullet above in alphabetical order under Python -> Data Sources
git add README.md
git commit -m "Add pythia-xbrl under Python Data Sources"
git push -u origin add-pythia-xbrl
gh pr create \
  --repo wilsonfreitas/awesome-quant \
  --title "Add pythia-xbrl (SEC EDGAR XBRL financial statement engine)" \
  --body-file - <<'EOF'
## Summary
Adds **[pythia-xbrl](https://github.com/OneStack-Data/pythia-xbrl)** (`pip install pythia-xbrl`) under **Python / Data Sources**.

- Pure SEC EDGAR XBRL financial statements (`income_statement()`, `balance_sheet()`, `cash_flow()`) with `.to_dataframe()` drop-in compatibility for quantitative research workflows.
- Strict `filed <= as_of` point-in-time filtering and As-Reported vs. Latest-Restated views to eliminate lookahead bias in historical backtests.
- Benchmarked across 513 S&P 500 companies (`96.02%` core fill, `99.02%` accounting tie-outs across `15,095` checks) and audited 3-way against Form 10-K filings, EODHD, and `yfinance` ([docs](https://pythia-analytics.com/pythia-xbrl)).
EOF
```
