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

## Remaining phases

| Phase | Status | Scope |
| --- | --- | --- |
| 4 | Pending | Collect a historical point-in-time dataset, check outcome coverage, validate chronologically without leakage, and expose calibrated predictions only if evidence supports them. |
| 5 | Pending | OHLC-based historical backtesting, costs, allotment assumptions, drawdowns, strategy comparison and CSV export. |
| 6 | Pending | Private portfolio tracker, settings import and export, application-wide verification and deployment. |
