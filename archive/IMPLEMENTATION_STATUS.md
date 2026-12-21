# Implementation status

## Phase 1 — IPO dashboard and data foundation

### Implemented

- Python 3.11 and Streamlit app with a mainboard-first watchlist, distinct SME filtering, company and symbol search, calendar statuses, manual refresh and a labelled offline demo.
- Documented The IPO List catalog and on-demand details with day-wise subscription and offer-document links. Optional ipos.markets subscription snapshot preserves lower bounds and bids-only responses.
- SQLite caching for public feeds, provenance by field, status and timestamp validation, deduplication, request timeouts, bounded retries with exponential backoff, provider cooldown and cache fallback.
- CSV and manual inputs isolated per Streamlit session. Missing values stay unavailable.
- Deterministic tests for input validation, price-band arithmetic, subscription parsing, provenance, freshness, duplicate detection, API failures and Streamlit session isolation.

Live verification on 13 December 2026 validated 869 of 870 published catalog rows. One row failed date-order validation. The validated records included 209 mainboard, 392 SME, 7 SSE and 261 issues with unpublished board classification. The live tests also verified per-issue subscription history, offer-document links, a punctuated issue identifier and an ipos.markets subscription response. Counts are a point-in-time check and change as the source refreshes.

All 19 automated tests passed on Python 3.11.18. Chrome checks at 1,440 px and 390 px verified board filtering, opening issue details and the absence of page-wide horizontal overflow. Community Cloud deployment was documented and remains pending.

The public catalog has no GMP feed and does not establish the exact observation time for its overall subscription figure. Direct NSE/BSE collection is unavailable in the app. Filing links are available where the source provides them. Phase 2 added market-close uploads and human-reviewed PDF extraction.

Run and test from the repository root after installing the development requirements.

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
.\.venv\Scripts\python.exe -m pytest -q
```

For manual verification, select **Fictional demo** and toggle Mainboard and SME. Then select **Public and session data** and open the details of an issue. The [README](README.md) covers CSV, provenance, local setup and Community Cloud configuration.

## Phase 2 — IPO analysis, suitability and risk

- **Research inputs** include timestamped GMP and subscription histories, verified annual financials, post-issue capital, dated peers, reviewed disclosures and permitted market-close CSVs. RHP extraction displays candidate figures and section excerpts with PDF page references. Users review or correct each annual statement before it can score.
- **Analysis pipeline** projects issue and provider evidence to an analysis cutoff, calculates demand, fundamentals, valuation and market conditions, then produces explainable scores, separate severity-ranked risks and a gross/net exit scenario. The Streamlit-independent entry point is `IPOAnalysisService.analyse_ipo`.
- **Scoring** uses eight configurable weights and a 70% default coverage gate. The report exposes available points, assessed weight, conservative score bounds, explicit provisional/stale/conflicting or missing factors and separate risk classification. Score thresholds are preliminary heuristics.
- **App workflow** includes detailed Plotly charts, a scenario calculator, Markdown and JSON reports, comparison of up to five issues, JSON settings import/export and an isolated fictional dataset.
- **Storage** appends public cache snapshots in SQLite with cutoff-aware retrieval. Private observations, reports, risks and configuration versions use per-session SQLite. Restore settings from JSON after a restart and keep original inputs for re-import.

### Verification

Each test run uses a fresh project-local temporary directory. This avoids permission failures when the IDE and PowerShell run as different Windows users. An explicit pytest `--basetemp` remains supported.

All 46 automated tests passed on Python 3.11.18. Chrome checks at 1,440 px and 390 px exercised the analysis view, a demo report, JSON download and the settings/compare navigation. The live adapter check on 13 December 2026 read 869 catalog IPOs and processed Atomberg Technologies. It returned two subscription records, a recent-mainboard sample of 23, 15% score coverage and **Insufficient data**, plus a ₹139.70 estimated gross target based on the upper price band.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
.\.venv\Scripts\python.exe -m pytest -v
```

Select **Fictional demo → IPO analysis**, choose **Demo Harbour Cables** and generate a report. Check the complete strong-fit result, the ₹143 gross target and the separate risk classification. Use **Compare IPOs** to check the moderate, high-risk and insufficient-data examples. Verify threshold and cost changes from **Settings**. More steps are in the [README](README.md).

### Integration limits

Automated GMP, index prices and peer multiples are unavailable. Market analysis uses permitted CSV closes, while recent listing statistics use the public catalog. Offer-document coverage depends on filings and provider links. PDF extraction has no OCR and requires review. A local cache cannot establish a historical value before it was published or captured. Valuation and exit estimates depend on provided inputs, price assumptions and the absence of a guaranteed fill. Community Cloud deployment remains pending.

### Files

Added `agents/ipo_analysis.py`, `config/strategy.json`, `config/strategy.py`, `data_sources/analysis_models.py`, `data_sources/analysis_provider.py`, `data_sources/rhp_provider.py`, `database/analysis_archive.py`, `services/demand.py`, `services/exit_strategy.py`, `services/fundamentals.py`, `services/market.py`, `services/risk.py`, `services/scoring.py`, `tests/test_analysis.py`, `ui/analysis.py`, `ui/analysis_demo.py`, `ui/analysis_inputs.py` and `ui/strategy_settings.py`.

Updated `.streamlit/config.toml`, `agents/data_agent.py`, `app.py`, `data_sources/models.py`, `data_sources/subscription_provider.py`, `database/repository.py`, `requirements.txt`, `tests/test_app.py`, `ui/dashboard.py`, `ui/demo.py`, `README.md` and `IMPLEMENTATION_STATUS.md`.

## Phase 3 — Conversational IPO research

- A Streamlit-independent `IPOAgent.process_query` recognizes the supported research, calculator and session strategy intents. It resolves catalog names and common spelling errors, asks about ambiguous matches, and carries IPO context into follow-up questions. The CLI supports public data and an isolated fictional mode.
- The 26-tool registry defines input and output schemas, dependencies, time budgets and errors. The executor shares duplicate requests and analysis results within a turn, uses bounded workers and preserves available results on partial failure. Provider calls keep the existing cache, rate limits and timeouts.
- Comparison and open/upcoming shortlists use the phase 2 score, risk and freshness checks. A shortlist labels partial evidence, reports how many issues were screened and applies board, demand and risk preferences. Score reports show evidence and IPO risks separately.
- The Streamlit assistant includes session chat, suggested questions, risk flags, Plotly charts, evidence links and a developer execution trace. The Dashboard, IPO analysis, and comparison views pass selected IPOs into chat. Strategy changes use the existing session settings and JSON export.
- Optional Ollama routes unfamiliar queries through a validated, read-only JSON schema. Only the current question is sent to a local loopback server. Python controls entity resolution, tools, arithmetic, settings changes and responses. Default operation needs no model.

### Verification

The Python 3.11.18 suite passed all 88 tests, including the 46 existing tests. Added checks cover intents, dates and prices, ambiguous and follow-up references, session isolation, dependency ordering, concurrency, timeouts, partial failures, input validation, optional Ollama fallback, and Streamlit chat. Desktop and 390 px Chrome checks exercised navigation, typed messages, analysis charts, a risk follow-up, and clearing chat.

The CLI profit example returned ₹15,000 investment, ₹2,250 gross profit and 15% gross return for 30 shares bought at ₹500 and hypothetically sold at ₹575. A local Ollama server was unavailable during verification. Ollama routing and fallback were tested with mocked responses.

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
.\.venv\Scripts\python.exe -m agents.cli --demo
.\.venv\Scripts\python.exe -m pytest -v
```

The [README](README.md) lists all tools, walkthrough questions, execution limits and local Ollama setup. Public analyses depend on evidence from published feeds and session inputs. An absent date or unavailable reading stays explicit. Ranking uses heuristic strategy fit. Validated probabilities and historical coverage are Phase 4 work.

### Files

Added `agents/chat_schemas.py`, `agents/cli.py`, `agents/conversation_memory.py`, `agents/entity_extractor.py`, `agents/intent_classifier.py`, `agents/ollama.py`, `agents/orchestrator.py`, `agents/query_planner.py`, `agents/response_generator.py`, `agents/tool_executor.py`, `agents/tool_registry.py`, `tests/test_agent.py`, `ui/assistant.py`, and `ui/chat_navigation.py`.

Updated `agents/data_agent.py`, `agents/ipo_analysis.py`, `app.py`, `config/strategy.py`, `config/strategy.json`, `services/exit_strategy.py`, `tests/test_app.py`, `ui/analysis.py`, `ui/dashboard.py`, `ui/strategy_settings.py`, `AGENTS.md`, `README.md`, and `IMPLEMENTATION_STATUS.md`.

### Groq and free-text chat update

Groq is the default provider for general chat, using the OpenAI-compatible endpoint and configurable `GROQ_MODEL`. Questions and recent general replies provide conversational context. IPO facts, suitability scores and subscription data use the existing tools. The assistant reports missing live prices and displays publication timestamps for available subscription data. Local Ollama remains optional.

All 102 tests passed. Streamlit tests verified an unselected GMP question, a typed follow-up, an IPO-specific score and a Groq failure with the dashboard still usable. HTTP fixtures covered missing and invalid keys, rate limits, timeouts, invalid results and redaction. A live Groq key was unavailable during verification. The README documents Windows launch, access on the same Wi-Fi and Community Cloud secrets.

## Phase 4 — Historical evidence and local prediction models

- **Data collection and validation** reuse the public catalog and optional per-IPO subscription detail. The CLI and Streamlit accept separately timestamped issue, observation and OHLCV CSVs. The dataset records sources and observation, publication and retrieval times. It validates identity, applicable exchange, units, prices, dates, conflicts and corporate-action evidence. Historical observations with unverifiable timing stay missing. The app shows coverage and missingness, exports CSV and Parquet, and accepts manually verified GMP into a private session.
- **Targets and features** use a final-bidding cutoff at 14:00 IST. Both listing targets use the listing-day opening trade and final offer price. The 30-day classifier uses the verified original-share high from listing day through day 30. A complete, certified window is required for negatives. The same feature function runs on historical and live Phase 2 reports. Current-issue post-listing prices and later subscription data remain outside the model inputs.
- **Training and inference** use bounded expanding-fold searches for logistic regression, ridge, random forests and optional XGBoost. Chronological calibration, validation and test periods are purged for label availability. The selected variant and prospective thresholds are locked before comparison with the historical prior or median on the test period. Results include reliability plots, strategy thresholds, group slices, bootstrap loss intervals, regression residual intervals and model explanations. SHAP is optional. A signed versioned registry must authenticate an eligible artifact before inference.
- **Application and assistant** expose model performance, historical evidence, issue predictions and eight typed ML tools. Groq retains its existing GPT-OSS configuration and can route prediction questions. The estimates, explanations and availability checks use local Python. A provider failure leaves local chat tools and analysis usable.

### Observed coverage and eligibility

The live catalog request on 15 December 2026 attempted January 2021 onward. It validated 869 catalog entries, skipped one invalid catalog row, and retained 209 mainboard issues. Of those, 207 had passed their simulated cutoff, ranging from 26 June 2025 to 14 December 2026. All 207 later catalog snapshots were excluded as feature evidence. No verified final prices or opening bars were present. The dated pre-cutoff structure, GMP, subscriptions, filings and peer and market series needed for training were also absent. [The IPO List data documentation](https://theipolist.in/ipo-data)

| Target | Usable observations | Test metrics | Production |
| --- | ---: | --- | --- |
| Opening premium at least 10% | 0 | Unavailable | Ineligible |
| Reaches a 10% premium within 30 calendar days | 0 | Unavailable | Ineligible |
| Listing opening return | 0 | Unavailable | Ineligible |

No automated historical exchange OHLCV source was enabled. NSE terms restrict systematic collection. BSE's commercial price-data information was available, with permitted free bulk retrieval unverified. SEBI filings can establish individual facts through dated documents. The optional ipos.markets snapshots do not establish a complete point-in-time bidding archive. Yahoo Finance data used through yfinance requires its applicable permissions. Verified user-supplied archives and original OHLCV are the path to a labelled cohort. [NSE terms](https://www.nseindia.in/static/nse-terms-of-use) · [BSE data products](https://www.bseindia.com/downloads1/Information_Products_Pricing_Sheet.pdf) · [SEBI public-issue filings](https://www.sebi.gov.in/filings/public-issues.html) · [ipos.markets schemas](https://ipos.markets/api-docs) · [yfinance usage](https://ranaroussi.github.io/yfinance/)

### Verification

The Python 3.11.18 suite passed 115 tests. Fixtures exercised leakage prevention, chronology, missing outcomes, calendar and split handling, preprocessing, calibration, both classifiers, regression, authentication, missing live features, Groq timeout fallback and Streamlit pages. Live catalog capture, CSV-template import, validation, CSV/Parquet export, EDA, training diagnostics, evaluation and the local Streamlit health endpoint were checked. Groq transport verification used fixtures because the workspace had no Groq API key.

Use the [README](README.md#historical-dataset-and-local-prediction-models) for exact Windows commands, verified import fields, the model thresholds, app walkthrough, monitoring and optional training dependencies. The collected snapshots include upcoming issues at capture and verified outcome provenance depends on the imported sources. The fixed cutoff and eligibility gates are research defaults. Compare fresh forward results when data becomes available.

### Files

Added `agents/ml_tools.py`, `ui/ml_pages.py`, `tests/test_historical_ml.py`, and `tests/test_ml_models.py`. Added `ml/` modules for configuration, schemas, historical collection, dataset building, feature engineering, target generation, preprocessing, chronological splits, training, calibration, evaluation, predictions, explanations, model persistence and monitoring, EDA and the CLI.

Updated `.gitignore`, `README.md`, `IMPLEMENTATION_STATUS.md`, `requirements.txt`, `app.py`, `agents/chat_schemas.py`, `agents/groq_chat.py`, `agents/intent_classifier.py`, `agents/orchestrator.py`, `agents/query_planner.py`, `agents/response_generator.py`, `agents/tool_registry.py`, `ui/analysis.py`, `ui/assistant.py`, `ui/dashboard.py`, `tests/test_agent.py`, and `tests/test_app.py`. Generated data and diagnostic artifacts reside locally in ignored directories.

## Remaining phases

| Phase | Status | Scope |
| --- | --- | --- |
| 5 | Pending | Use verified entry and exit evidence and prospective predictions for historical strategy simulation. Model fills, gaps and costs, compare allotment and holding policies, and report drawdowns and trade exports. |
| 6 | Pending | Private portfolio tracker, settings import and export, application-wide verification and deployment. |

## Phase 4.1 — Executed historical pipeline, 17 December 2026

The original catalog-only workflow retained dates but lacked confirmed issue prices, listing opens and post-listing bars. It excluded 207 retrospectively captured snapshots from training. The registry contained diagnostics only. The 160-row production gate also stopped smaller experiments. Real runs exposed two additional failures. XGBoost's missing-value sentinel needed conversion to JSON null, and purging overlapping 30-day outcomes emptied the original validation period. The repaired splitter keeps the same test start and repartitions earlier, already mature observations when this happens.

### Sources and reconciliation

- [IPO agent by Kredfit](https://ipoagent.kredfit.com/ipo-data) supplied 2016–2026 annual CSVs and corresponding schema and CC BY 4.0 declarations. The master normalizes names, applies aliases, retains listing dates and source URLs, and excludes SME and identified non-equity trusts. [2021 schema](https://ipoagent.kredfit.com/data/ipo-statistics-2021/datapackage.json)
- Both [The IPO List JSON](https://theipolist.in/data/ipos.json) and [CSV](https://theipolist.in/data/ipos.csv) responded. The existing JSON adapter validated 874 records and rejected one. It supplied dates, symbols and retrospective bidding terms. Two historical detail requests succeeded. The public files lacked verifiable release times for demand and terms. Present-day financials, undocumented price bands and retrospective subscription multiples were excluded from the models.
- [Yahoo Finance via yfinance](https://ranaroussi.github.io/yfinance/) worked for personal research outside the sandbox after internal DNS failures. Five series were retrieved, covering Nifty 50, Nifty 500, India VIX, Nifty Bank and Nifty IT. No verified issuer-to-sector mapping was available. Upstox had no configured token. Its fallback was tested with mocks.
- [ipos.markets](https://ipos.markets/data) responded but did not establish historic pre-bid publication times. [IPODeck](https://ipodeck.com/download/) returned HTTP 404. [GitHub verification data](https://github.com/bebhuvan/ipo-performance-verification) lacked a verified reuse license. [NSE reports](https://www.nseindia.com/all-reports) were reviewed alongside [exchange terms](https://www.nseindia.in/static/nse-terms-of-use). Automatic exchange scraping was excluded. [SEBI filings](https://www.sebi.gov.in/filings/public-issues.html) remain a manual evidence path. Official files can be imported through the verified CSV templates.

### Measured results

There were 572 master records dated 8 February 2016 through 16 December 2026, including 564 issue-price and exchange-open pairs. Missing or conflicting schedules left 201 dated decisions from 26 June 2025 through 11 December 2026. Of 188 downloaded histories, 182 contributed 3,545 accepted price bars. See the local failed_symbols.csv and data quality report for unresolved tickers, opening discrepancies and omitted sessions.

The opening targets had 196 mature rows including 83 positive openings. There were 178 observed 30-day outcomes, including 135 positive and 43 negative. Seven positive observations still awaited window maturity, leaving 171 eligible rows. A price touch establishes an outcome without proving execution. Incomplete histories can overrepresent positives. Calendar dates inferred from index sessions and retrospective schedules restrict this run to research.

| Target | Selected experimental pipeline | Train / calibration / validation / test | Validation | Final test | Test baseline |
| --- | --- | --- | --- | --- | --- |
| Opening ≥10% | Random forest, sigmoid | 100 / 24 / 25 / 32 | 64.00% accuracy, 0.2302 Brier | 43.75%, 0.3161 Brier | 71.88%, 0.2100 Brier |
| Touch ≥10% | XGBoost, raw | 54 / 13 / 24 / 37 | 83.33% accuracy, 0.1468 Brier | 81.08%, 0.1725 Brier | 81.08%, 0.1742 Brier |
| Opening return | Ridge | 100 / 24 / 25 / 32 | 19.99 pp MAE | 12.34 pp MAE | 10.03 pp MAE |

Both classifiers use 5, 10, 20 and 60-session Nifty returns, position versus 20 and 50-session averages, volatility, India VIX, recent listing median and recent success rate. Ridge also uses the historical risk classification and market score contribution. Additional demand and financial features lacked timely evidence, so equivalent experiments were deduplicated. Logistic regression, histogram gradient boosting, random forests, XGBoost, ridge and both dummy baselines ran on real data. The untouched test evaluated each locked winner against its baseline. The 30-day winner selected every test row at the validation threshold and had worse log loss and PR-AUC than its baseline. No candidate qualified for production.

The local reports directory contains the comparison CSV, metrics, coverage, summary and separate-process reload checks with artifact paths, sizes and both predictions. The earlier production pointers remain protected. Training and inference require no Groq key. The real Streamlit smoke check showed 572 master records and 201 decisions on both ML pages and returned the stored training metadata in chat. The full Python 3.11 suite passed 123 tests. Groq network behavior used mocks because no key was configured. See README.md for Windows commands and the CSV fallback.

## Model reassessment, 17 December 2026

The [ipos.markets archive](https://ipos.markets/data) supplied 315 additional schedules, bringing coverage to 516 of 572 issues. The collection downloaded 474 histories and accepted 9,358 bars from 463 histories. There were 508 mature opening outcomes and 462 mature 30-day outcomes. The historical features remain primarily market and prior-listing measures. Retrospective demand and financial figures lack verifiable publication times. The collector now saves qualifying pre-cutoff public terms and provisional demand snapshots for future joins.

The models use expanding time splits with label purging, a choice of weights on the historical rate or median, and a validation cutoff selected by balanced accuracy. Median regression joined the search. The 30-day model excluded 19 incomplete training windows, four calibration windows and two validation windows because partial observations can establish hits more easily than misses. All 88 test windows had complete coverage.

### Comparison on the same previously reviewed IPOs

Every original test identifier and label matched a row in the new test period. These figures reuse previously examined outcomes and need confirmation on future IPOs. See the local `reports/matched_comparison.json` for both signed model version IDs, matched identifiers and metrics.

| Target | N | Earlier result | Updated result |
| --- | ---: | --- | --- |
| Opening ≥10% | 32 | Brier 0.3161, accuracy 43.75%, balanced 40.58%, ROC AUC 0.449 | Brier 0.2535, accuracy 37.50%, balanced 39.61%, ROC AUC 0.367 |
| Touch ≥10% within 30 days | 37 | Brier 0.1725, accuracy 81.08%, balanced 50.00%, ROC AUC 0.260 | Brier 0.1621, accuracy 40.54%, balanced 63.33%, ROC AUC 0.540 |
| Opening return | 32 | MAE 12.34 percentage points | MAE 12.03 percentage points |

### Expanded chronological test

| Target | Model | Train / calibration / validation / test | Model loss | Historical baseline loss |
| --- | --- | --- | ---: | ---: |
| Opening ≥10% | Logistic regression | 242 / 74 / 85 / 101 | 0.2615 Brier | 0.2481 Brier |
| Touch ≥10% within 30 days | XGBoost with 25% weight | 200 / 57 / 68 / 88 | 0.1560 Brier | 0.1549 Brier |
| Opening return | Ridge with 25% weight | 242 / 74 / 85 / 101 | 15.70 pp MAE | 15.63 pp MAE |

Opening tests span 9 June through 11 December 2026. The 30-day test spans 17 March through 2 November 2026. The opening classifier flagged 56 issues with 28 hits and missed 18 hits. The 30-day model flagged 40 issues with 36 hits and missed 36 hits. All three remain experimental because of higher test loss than the baseline and reconstructed historical schedules. No production pointer changed.

Two training runs reproduced the metrics. All three pipelines passed separate-process inference checks. Python 3.11 passed 128 tests. Streamlit AppTest showed 516 dated decisions on both ML pages and 22 charts on Model Performance.
