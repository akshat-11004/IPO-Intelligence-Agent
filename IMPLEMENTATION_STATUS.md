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

The public catalog has no GMP feed and does not establish the exact observation time for its overall subscription figure. Direct NSE/BSE collection is unavailable in the app. Filing links are available where the source provides them. Market prices and RHP extraction are pending.

Run and test from the repository root after installing the development requirements.

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
.\.venv\Scripts\python.exe -m pytest -q
```

For manual verification, select **Fictional demo** and toggle Mainboard and SME. Then select **Public and session data** and open the details of an issue. The [README](README.md) covers CSV, provenance, local setup and Community Cloud configuration.

## Remaining phases

| Phase | Status | Scope |
| --- | --- | --- |
| 2 | Pending | Financial ratios, human-verified RHP extraction, subscription and unofficial GMP trends, market conditions, configurable suitability scoring and risk explanations. |
| 3 | Pending | Typed tools, deterministic conversational routing and optional local Ollama. |
| 4 | Pending | Historical point-in-time dataset, leakage controls, validated and calibrated predictions when coverage supports them. |
| 5 | Pending | OHLC-based historical backtesting, costs, allotment assumptions, drawdowns, strategy comparison and CSV export. |
| 6 | Pending | Private portfolio tracker, settings import and export, application-wide verification and deployment. |
