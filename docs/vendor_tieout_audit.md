# Cross-Source Audit: `pythia-xbrl` vs. EODHD & `yfinance` Against Primary SEC Form 10-K Filings

*Research Technical Report — [Pythia Analytics](https://pythia-analytics.com) (`pythia-xbrl` v0.1.0)*

---

## Executive Summary

When developers replace commercial market-data feeds or scraping wrappers with direct SEC EDGAR XBRL parsing, the first question is empirical: **how often does pure XBRL agree with established financial APIs—and when sources disagree, which one actually matches the SEC Form 10-K?**

We audited **`pythia-xbrl` v0.1.0** against both a commercial vendor API (**EODHD**) and Yahoo Finance (**`yfinance`**) across a **25-company multi-sector S&P 500 panel** (`1,584` 3-way aligned cells across FY2021–FY2026) and adjudicated every discrepancy directly against primary **SEC Form 10-K** XBRL facts and presentation linkbases:

- **95.52% (`1,513 / 1,584`) 3-Way Consensus Rate:** Across all cells present in all three sources, `pythia-xbrl` is corroborated by one or both independent vendors **95.52%** of the time.
- **100.0% Accounting Self-Consistency on Gross Profit & Free Cash Flow:** `pythia-xbrl` passed **100.0% (`76/76`)** of `GrossProfit == Revenue - CostOfRevenue` checks (vs. `97.7%` for EODHD and **83.3%** for `yfinance`) and **100.0% (`115/115`)** of `FCF == OCF - |CapEx|` checks (vs. `98.4%` for EODHD and `100.0%` for `yfinance`).
- **3.7× Longer Historical Depth (`18.6` Years vs. `5.0` Years):** `pythia-xbrl` exposes the full SEC EDGAR XBRL archive (`FY2007–FY2026`, averaging `18.6` annual periods and `70+` quarters via `limit="all"`), compared to **`5.0` years** in `yfinance`.
- **180 Solo Vendor Errors Caught & Proven Against Form 10-K:** In the `180` cells where `pythia-xbrl` matched one vendor cleanly while the other diverged (`137` EODHD outliers + `43` `yfinance` outliers), primary Form 10-K verification confirmed systematic vendor defects—including EODHD cash understatements on Apple (`$7,667M` vs. **`$35,934M`**), EODHD gross-revenue inflation on Bank of America (`$191,567M` vs. **`$113,097M`**), `yfinance` unrealized-gain contamination on Berkshire Hathaway revenue (`$410,522M` vs. **`$371,444M`**), and non-GAAP operating income substitutions on `NVDA`/`KO`.
- **Literal 10-K Face Accuracy Even When Both Vendors Deviate:** Across the remaining `4.48%` (`71 / 1,584` cells), `pythia-xbrl` matched the exact SEC Form 10-K face line on major divergences (`CAT` PP&E CapEx & Cost of Revenue, `FITB` CapEx, `JPM` & `XOM` Revenue, `STT` ending cash & LT debt, `CB` revenue & cash, `DOV` continuing operating cash flow), leaving ~`1%` of cells attributable to transparent analyst-convention choices (`DAL` finance leases, `BRK-B` restricted cash inclusion, `XOM` single-step EBIT).

---

## 1. Benchmark Methodology & 25-Company Panel

### Company Panel
We selected **25 large-cap S&P 500 issuers** intentionally spanning standard corporates, money-center and regional banks, insurance carriers, airlines, industrials, retail, beverages, healthcare, energy, and agribusiness—including known SEC XBRL stress cases:

- **Technology:** `AAPL`, `MSFT`, `GOOGL`, `AMZN`, `NVDA`
- **Banks & Diversified Financials:** `BAC`, `JPM`, `FITB`, `STT`, `BRK-B`
- **Insurance:** `PGR`, `CB`
- **Industrials & Aerospace/Airlines:** `CAT`, `GD`, `DAL`, `DOV`
- **Consumer & Retail:** `WMT`, `MCD`, `KO`, `TAP`
- **Healthcare:** `JNJ`, `ABT`
- **Energy & Materials/Agribusiness:** `XOM`, `ADM`, `APD`

### Alignment & Tolerance Rules
1. **Window & Calendar Alignment:** Annual periods from `FY2021` through `FY2026`, matching period-end dates within a `15`-day calendar window to accommodate `52/53`-week fiscal calendars (`AAPL`, `NVDA`, `WMT`).
2. **Comparison Tolerances:**
   - **Standardized audit tolerance:** `max($1M, 0.5%)` relative variance (matching standard institutional vendor QA).
   - **Strict tolerance:** `max($1M, 0.1%)` relative variance.
3. **Outflow Sign Normalization:** `capital_expenditure` and `income_tax_expense` are compared on absolute magnitude (`yfinance` reports CapEx as negative while many commercial feeds report CapEx as positive outflow).
4. **Zero Lookahead Bias:** `pythia-xbrl` ran strictly on cached SEC EDGAR `companyfacts` and `submissions` with `as_of=2026-12-31` and zero vendor fallbacks.
5. **Ground-Truth Adjudication:** Disagreements were cross-checked directly against each issuer's authoritative SEC Form 10-K `us-gaap` / `dei` facts and filing linkbases.

---

## 2. Overall Scorecard & Historical Depth

| Source | Avg. Annual History | `GP == Rev - COGS` Consistency | `FCF == OCF - \|CapEx\|` Consistency | Per-Cell SEC Provenance |
|---|---:|---:|---:|:---:|
| **`pythia-xbrl` v0.1.0** | **18.6 years** (`70+` Qs) | **100.0%** (`76 / 76`) | **100.0%** (`115 / 115`) | Exact XBRL tag, accession, URL |
| **EODHD** (commercial feed) | `5.1 years` (benchmark slice) | `97.7%` (`125 / 128`) | `98.4%` (`126 / 128`) | None |
| **`yfinance`** (Yahoo Finance) | `5.0 years` | `83.3%` (`60 / 72`) | **100.0%** (`88 / 88`) | None |

### Pairwise Agreement Summary (Post-Refinement)

| Comparison Pair | `0.5%` Tolerance Match | Strict `0.1%` Tolerance Match |
|---|---:|---:|
| **`pythia-xbrl` vs. `yfinance`** | **92.84%** (`1,504 / 1,620`) | **92.04%** (`1,491 / 1,620`) |
| **`pythia-xbrl` vs. EODHD** | **87.71%** (`1,834 / 2,091`) | **85.03%** (`1,778 / 2,091`) |

---

## 3. Full 18-Line Pairwise Match Breakdown (`0.5%` / `$1M` Tolerance)

| Canonical Line | `pythia-xbrl` vs. EODHD | `pythia-xbrl` vs. `yfinance` | Primary Cause of Any Gap |
|---|---:|---:|---|
| **`total_assets`** | **99.2%** (`127/128`) | **100.0%** (`100/100`) | GAAP anchor unanimous |
| **`net_income`** | **98.4%** (`126/128`) | **100.0%** (`100/100`) | GAAP anchor unanimous |
| **`stockholders_equity`** | **96.1%** (`123/128`) | **100.0%** (`100/100`) | GAAP anchor unanimous |
| **`financing_cash_flow`** | **96.9%** (`124/128`) | **100.0%** (`100/100`) | GAAP anchor unanimous |
| **`pretax_income`** | **97.7%** (`125/128`) | **100.0%** (`100/100`) | GAAP anchor unanimous |
| **`income_tax_expense`** | **96.9%** (`124/128`) | **100.0%** (`96/96`) | GAAP anchor unanimous |
| **`operating_cash_flow`** | **95.3%** (`122/128`) | **99.0%** (`99/100`) | Continuing-ops CF scope (`DOV`) |
| **`total_liabilities`** | **98.4%** (`126/128`) | **98.9%** (`91/92`) | Derived `Assets - Equity` on `ADM` |
| **`shares_outstanding`** | **20.6%** (`22/107`) | **98.8%** (`83/84`) | EODHD systematically mixes weighted vs. ending shares |
| **`investing_cash_flow`** | **93.8%** (`120/128`) | **98.0%** (`98/100`) | Continuing vs. discontinued ICF (`DOV`) |
| **`cost_of_revenue`** | **80.8%** (`59/73`) | **92.9%** (`52/56`) | Industrial finance-subsidiary cost blending (`CAT`) |
| **`gross_profit`** | **82.2%** (`60/73`) | **92.9%** (`52/56`) | Follows `cost_of_revenue` (`CAT`) & vendor overrides |
| **`capital_expenditure`** | **91.1%** (`102/112`) | **88.6%** (`78/88`) | Leased-equipment CapEx (`CAT`) & vendor bugs (`FITB`) |
| **`free_cash_flow`** | **85.7%** (`96/112`) | **87.5%** (`77/88`) | Propagated directly from `CapEx` & continuing OCF |
| **`cash_and_equivalents`** | **80.5%** (`103/128`) | **85.0%** (`85/100`) | EODHD short-term cash drops (`AAPL`), `BRK-B` restricted cash |
| **`long_term_debt`** | **81.3%** (`100/123`) | **84.4%** (`81/96`) | Operating/finance lease inclusion (`DAL`, `APD`) & current portion (`STT`, `XOM`) |
| **`operating_income`** | **89.2%** (`74/83`) | **67.2%** (`43/64`) | `yfinance` non-GAAP substitutions (`NVDA`, `KO`, `MCD`) + single-step `XOM` |
| **`revenue`** | **78.9%** (`101/128`) | **69.0%** (`69/100`) | Bank gross vs. net interest (`BAC`, `JPM`), `BRK-B` investment gains, `DAL` refinery/cargo netting |

---

## 4. Three-Way Cell Adjudication (`1,584` Aligned Cells)

Across the `1,584` ticker-period-line cells present simultaneously in `pythia-xbrl`, EODHD, and `yfinance`:

| Adjudication Bucket | Cell Count | Share | Verdict |
|---|---:|---:|---|
| **All 3 sources match** (`±0.5%`) | `1,333` | **84.15%** | Unanimous consensus |
| **`pythia-xbrl` + `yfinance` agree** (EODHD outlier) | `137` | **8.65%** | **EODHD solo error** — `pythia-xbrl` confirmed on 10-K |
| **`pythia-xbrl` + EODHD agree** (`yfinance` outlier) | `43` | **2.71%** | **`yfinance` solo error** — `pythia-xbrl` confirmed on 10-K |
| **Subtotal: `pythia-xbrl` corroborated (`>= 1` vendor)** | **`1,513`** | **`95.52%`** | — |
| **EODHD + `yfinance` agree, `pythia-xbrl` differs** | `54` | `3.41%` | Audited below against 10-K (mostly literal 10-K wins + 3 analyst-convention choices) |
| **All 3 sources differ** | `17` | `1.07%` | Audited below (`CAT`, `FITB`, `JPM`, `STT`, `NVDA` pre-split) |

*Remaining `EODHD == yfinance != pythia-xbrl` breakdown (`54` cells):* `cash_and_equivalents` (`14`), `long_term_debt` (`10`), `revenue` (`7`), `free_cash_flow` (`6`), `capital_expenditure` (`5`), `operating_income` (`4`), `cost_of_revenue` (`3`), `gross_profit` (`3`), `operating_cash_flow` (`1`), `investing_cash_flow` (`1`).

---

## 5. SEC Form 10-K Ground-Truth Case Studies

### 5.1 EODHD Solo Errors (`137` Cells — Proven Wrong on 10-K)
When EODHD disagreed with both `pythia-xbrl` and `yfinance`, the SEC Form 10-K repeatedly corroborated `pythia-xbrl`:

- **Apple (`AAPL`) Balance Sheet Cash (`FY2025`, `FY2024`):** EODHD reported **`$7,667M`** (`FY2025`) and **`$2,744M`** (`FY2024`). Both `pythia-xbrl` (`us-gaap:CashAndCashEquivalentsAtCarryingValue`) and `yfinance` report the exact 10-K Consolidated Balance Sheet line: **`$35,934M`** (`FY2025`) and **`$29,943M`** (`FY2024`).
- **Bank of America (`BAC`) Revenue (`FY2025`, `FY2024`):** EODHD reported gross interest + noninterest income (**`$191,567M`** in `FY2025`, **`$192,434M`** in `FY2024`) instead of bank revenue net of interest expense. Both `pythia-xbrl` (`us-gaap:Revenues`) and `yfinance` report the 10-K Income Statement total net revenue: **`$113,097M`** (`FY2025`) and **`$105,856M`** (`FY2024`).
- **Ending Common Shares (`20.6%` EODHD Match vs. `98.8%` `yfinance` Match):** Across `AAPL`, `GOOGL`, `AMZN`, `NVDA`, `MSFT`, and `BAC`, EODHD routinely populates balance-sheet share counts with diluted/basic *weighted-average* shares or stale counts (`AAPL` FY25: `15,004.7M` vs. actual **`14,773.3M`**; `GOOGL` FY25: `12,230.0M` vs. **`12,088.0M`**; `NVDA` FY26: `24,432.0M` vs. **`24,304.0M`**), whereas `pythia-xbrl` matches `yfinance` and Form 10-K period-end share counts **98.8%** of the time.

### 5.2 `yfinance` Solo Errors (`43` Cells — Proven Wrong on 10-K)
When `yfinance` disagreed with both `pythia-xbrl` and EODHD, `yfinance` had stripped operating items or mixed non-GAAP/mark-to-market aggregates:

- **Berkshire Hathaway (`BRK-B`) Total Revenue (`FY2022–FY2025`):** `yfinance` reported **`$410,522M`** (`FY2025`), **`$424,232M`** (`FY2024`), **`$439,337M`** (`FY2023`), and **`$234,121M`** (`FY2022`)—contaminating operating revenues with unrealized equity investment gains/losses. Both `pythia-xbrl` and EODHD report the 10-K top-line revenue: **`$371,444M`**, **`$371,433M`**, **`$364,482M`**, and **`$302,020M`**.
- **Delta Air Lines (`DAL`) Total Revenue (`FY2022–FY2025`):** `yfinance` stripped third-party refinery/other operating revenue to report **`$52,668M`** (`FY2025`) and **`$51,716M`** (`FY2024`), whereas both `pythia-xbrl` and EODHD match Delta's 10-K Consolidated Statement of Operations (`us-gaap:Revenues`): **`$63,364M`** (`FY2025`), **`$61,643M`** (`FY2024`), **`$58,048M`** (`FY2023`), and **`$50,582M`** (`FY2022`).
- **McDonald's (`MCD`) Revenue & Coca-Cola (`KO`) / NVIDIA (`NVDA`) Operating Income:** `yfinance` reported `MCD` FY2025 revenue at **`$26,238M`** vs. 10-K **`$26,885M`**, `KO` FY2025 operating income at **`$14,911M`** vs. GAAP 10-K **`$13,762M`**, and `NVDA` FY2023 operating income at **`$5,577M`** vs. GAAP 10-K **`$4,224M`** (substituting non-GAAP operating income or reclassifying restructuring charges).
- **State Street (`STT`) FY2022 Long-Term Debt:** `yfinance` reported **`$12,661M`** vs. 10-K and EODHD **`$14,996M`**.

### 5.3 Literal SEC Form 10-K Face Matches Even When *Both* Vendors Deviated
Auditing the remaining discrepancies directly against Form 10-K facts showed that in most of those rows, **`pythia-xbrl` reported the literal SEC 10-K tag** while vendors blended footnotes, swapped concepts, or applied undocumented adjustments:

- **Caterpillar (`CAT`) CapEx & Cost of Revenue (`FY2023–FY2025`):**
  - On the Cash Flow Statement, Caterpillar splits *Capital expenditures — excluding equipment leased to others* (`PaymentsToAcquirePropertyPlantAndEquipment` = **`$1,988M`** FY24, **`$2,821M`** FY25) from *Expenditures for equipment leased to others* (`PaymentsToAcquireEquipmentOnLease` = `$1,227M` FY24, `$1,465M` FY25). In FY25, EODHD grabbed only the leased-equipment line (`$1,465M`), while `yfinance` summed both (`-$4,286M`). `pythia-xbrl` reports exact PP&E CapEx (**`$2,821M`**).
  - On the Income Statement, Caterpillar's 10-K `us-gaap:CostOfRevenue` line is literally **`$40,199M`** (`FY2024`) and **`$44,752M`** (`FY2025`), whereas vendors add Machinery/Financial Products adjustments (`$41,485M` FY24 / `$45,730M`–`$46,111M` FY25).
- **Fifth Third Bancorp (`FITB`) CapEx (`FY2022`, `FY2025`):** Form 10-K `PaymentsToAcquirePropertyPlantAndEquipment` is literally **`$584M`** (`FY2025`) and **`$348M`** (`FY2022`). In FY2022, EODHD mapped FITB's **$472M *Net Change in Cash*** (`CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalentsPeriodIncreaseDecrease...`) into Capital Expenditures; both vendors differed in FY2025 (`$709M` / `-$709M`).
- **JPMorgan Chase (`JPM`) & ExxonMobil (`XOM`) & Chubb (`CB`) Total Revenue:**
  - `JPM` FY2024: Form 10-K `us-gaap:RevenuesNetOfInterestExpense` = **`$177,556M`** (EODHD reported gross `$270,789M`; `yfinance` reported `$169,439M`).
  - `STT` FY2024: Form 10-K `us-gaap:Revenues` = **`$13,000M`** (EODHD `$21,973M`; `yfinance` `$12,919M`).
  - `XOM` FY2025: Form 10-K `us-gaap:Revenues` (total revenues and other income) = **`$332,238M`** vs. `$323,905M` sales-only subtotal in both vendors.
  - `CB` FY2025: Form 10-K `us-gaap:Revenues` = **`$59,402M`** and Balance Sheet Cash (`Continuing Operation`) = **`$2,470M`** (vs. vendor `$59,783M`–`$60,071M` and `$2,272M`).
- **State Street (`STT`) Cash Flow Cash & FY2023 Debt:** `pythia-xbrl` matches the 10-K Cash & Due from Banks (`$4,433M` FY25) and `LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities` (**`$18,839M`** FY23 vs. EODHD `$15,480M` / `yfinance` `$17,675M`).
- **Dover (`DOV`) FY2024 Continuing Operating Cash Flow:** Form 10-K `NetCashProvidedByUsedInOperatingActivitiesContinuingOperations` = **`$1,087.8M`** (both vendors reported `$748.4M` after discontinued-operations netting).
- **NVIDIA (`NVDA`) FY2023 Pre-Split Shares:** `pythia-xbrl` preserves the **as-filed** SEC Form 10-K share count (`2,466.0M` before the 10-for-1 split) rather than silently rewriting history without provenance (`24,661.4M`).

### 5.4 Engine Refinements Validated Directly by This Audit
Two targeted precedence fixes uncovered during this 3-way audit shipped in `pythia-xbrl` v0.1.0:
1. **Aggregate Bank Cash (`BAC`, `JPM`):** Large banks tag narrow *Cash and Due from Banks* (`$28,595M` at `BAC` FY25, `$21,742M` at `JPM` FY25) alongside aggregate Balance Sheet Cash including interest-bearing deposits at central banks (**`$231,845M`** / **`$296,486M`** at `BAC` FY25/FY24; **`$343,338M`** at `JPM` FY25). Prioritizing `CashAndCashEquivalentsAtCarryingValue` and `CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents` ahead of `CashAndDueFromBanks` in `FINANCIAL_LINE_OVERRIDES` aligned `BAC` and `JPM` with institutional Balance Sheet cash totals.
2. **Retail Membership + Net Sales Revenue (`WMT`):** Prioritizing consolidated `Revenues` (**`$713,163M`** FY2026) ahead of `RevenueFromContractWithCustomerExcludingAssessedTax` (`$706,413M`, which excludes Sam's Club membership fees) aligned Walmart's consolidated top line and Gross Profit (**`$177,768M`**) across all sources.

*Measured impact on the 25-company panel:* Pairwise match vs. `yfinance` rose from `92.10%` to **`92.84%`**, vs. EODHD rose from `86.90%` to **`87.71%`**, and `EODHD == yfinance != pythia-xbrl` dropped from `66` cells to **`54`** (`3.41%`).

---

## 6. Transparent Disclosure — Remaining Analyst-Convention Differences (~1% of Cells)

We believe institutional tools should surface genuine accounting convention differences rather than hiding them:

- **Finance Lease Liabilities in Long-Term Debt (`DAL`):** Delta reports `LongTermDebtNoncurrent` at **`$11,936M`** (`FY2025`), while adding finance lease obligations brings it to **`$12,507M`** (reported by both vendors). Both numbers are explicitly distinguishable via `pythia-xbrl`'s cell provenance (`us-gaap:LongTermDebtNoncurrent`).
- **Restricted Cash in Berkshire Hathaway (`BRK-B`) Cash (`FY2025`):** `pythia-xbrl` extracts `CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents` (**`$52,569M`**), while vendors strip `$692M` of restricted cash to report **`$51,877M`** unrestricted cash.
- **Single-Step Income Statement Operating Income (`XOM`):** ExxonMobil files a single-step Consolidated Statement of Income (`Revenues - CostsAndExpenses = Pretax Income = $41,268M` in `FY2025`). Vendors back out interest/equity-method components to synthesize an implied EBIT (**`$33,938M`**), whereas `pythia-xbrl` keeps the single-step derivation (`derived:Revenues-CostsAndExpenses`) and marks the exact derivation formula in `.provenance("operating_income")`.

Every cell returned by `pythia-xbrl` includes its exact XBRL concept or derivation rule, SEC accession number, filing date, and direct EDGAR URL—so downstream models and analysts never have to guess which convention a number uses.

---

## 7. Reproduce the `yfinance` Tie-Out Locally

```bash
export SEC_USER_AGENT="YourName your@email.com"
pip install -e ".[all]" yfinance
python benchmarks/run_yfinance_tieout.py --cache-dir ~/.cache/pythia_xbrl/sec_edgar
```

Explore interactive SEC XBRL statements and provenance side-by-side at **[pythia-analytics.com](https://pythia-analytics.com)** or launch the local explorer with `pythia-xbrl view BAC --theme terminal`.
