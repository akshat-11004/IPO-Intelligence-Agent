# IPO Explorer implementation status

Updated 22 December 2026. This replaces the previous roadmap for the active app. [Previous implementation history](archive/IMPLEMENTATION_STATUS.md) and [previous setup](archive/README.md) remain available.

## Current scope

- `app.py`, `ui/opening.py` and `ui/opening_inputs.py` provide IPO Dashboard, IPO Details and AI Assistant. Dashboard scenarios use one allotted lot. Details supports multiple lots and a hypothetical price even when the range is unavailable.
- `agents/opening_agent.py` joins the public mainboard catalog, fallback terms, disclosures and daily demand. `data_sources/opening_provider.py` uses the [ipos.markets index and issue files](https://ipos.markets/data), [The IPO List (theipolist.in)](https://theipolist.in/ipo-data) through the existing data agent, and normalized [IPO agent by Kredfit](https://ipoagent.kredfit.com/ipo-data) annual rows under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The shared annual adapter checks the schema, license and opening price definition. Public refreshes are cached and timestamped in SQLite.
- `services/opening.py` computes interpolated historical quartiles and gross outcomes with Decimal arithmetic. Only earlier listings qualify. The default comparison uses 24 months and at least eight prior issues. The [method and assumptions](README.md#how-the-range-works) explain matching, exclusions and the broad price comparison.
- Existing financial, valuation and demand services supply verified statement figures, peer multiples and subscription growth. `data_sources/filing_inputs.py` supports reviewed PDF tables and private CSV evidence. Aggregate anchor disclosures are separate from the checked investor breakdown.
- `agents/groq_client.py` shares the existing OpenAI-compatible transport with the older router. `agents/opening_chat.py` routes company questions to typed local tools. Groq handles definitions and can choose a constrained explanation or filing excerpt. Prices, investment and profit or loss always come from Python.

## Preservation

The former Streamlit entry point and dependency list are in `archive/app.py` and `archive/requirements.txt`. Existing UI regression tests target that entry point. The isolated `ml/` module, `agents/ml_tools.py`, `ui/ml_pages.py`, previous strategy, scoring, monitoring and historical services remain available outside the active app. There was no separate implemented backtesting engine. No trained artifact, signing key, historical dataset or prior report was removed or promoted. No training or backtest ran on the real data during this refactor.

The active app excludes prediction probabilities, ML pages, performance and comparison tables, training controls, strategy settings, suitability scores and GMP. Its requirements omit scikit-learn, joblib, yfinance, Plotly and explicit PyArrow installation. Full regression testing uses `requirements-dev.txt` with the archived dependencies.

## Verification

- Python 3.11.18 ran `python -m pytest -v` with 150 passing tests including 22 new checks. Coverage includes cutoff dates, duplicates, conflicting openings, quartiles, negative outcomes, missing values, financial assessment, stale observations, fallback feeds, archived pre-close observations, anchor concentration, filing proposals, Groq failures, all ten example questions and the private calculator workflow.
- A live check on 19 December 2026 returned nine open or upcoming mainboard records from the combined catalogs. Three annual files yielded 309 accepted mainboard opening pairs before the lookback and per-company filters. Seven current records had prices and supported ranges. Two lacked prices and received no range. Counts change with the providers.
- Streamlit AppTest exercised the live dashboard, details, two-lot calculation and assistant. The active run did not load the ML package. Headless Chrome checked the dashboard and details at 390 × 844, details and chat at 1280 × 900, and horizontal overflow. No physical phone or public deployment was used.
- Groq integration was verified with controlled responses and errors. A live authenticated completion and Community Cloud deployment remain unverified.

## Limits

Verified historical pre-bid demand and financial disclosures remain sparse. Similar issue price alone provides limited evidence about businesses. The app explicitly flags broad comparisons. Earlier price pairs can be enriched by dated profiles or checked CSVs. No fabricated demand, financial values or anchor categories are substituted.

The app fetches public structured filing summaries and links automatically. It does not download arbitrary issuer PDFs or scrape restricted exchange archives. For three complete years or a detailed anchor list, users may need to supply and verify permitted PDFs or CSVs. Scans, incomplete statements, missing lot sizes and absent publication dates limit what can be shown. The public cache can reset on Community Cloud. Private uploads and corrections are session-only. See the [README](README.md) for the Windows launch command and Cloud deployment instructions.


## 22 December 2026 interface update

The dashboard uses two columns on wide screens and stacked cards on mobile. Plain-language summaries are the default. The optional figures view and IPO Details show lower, middle and upper opening prices with signed outcomes labelled gain, loss or break-even. Missing pricing, missing lot sizes, small reference groups, stale accounts and partial financial histories have separate explanations. The price calculation and provider selection are unchanged.

The Python 3.11 suite passed 152 tests. Chrome checks at 390 by 844 and 1280 by 900 covered the dashboard, scenario toggle, navigation, details, chat and horizontal fit. The phone check used an emulated viewport. No physical device test or deployment was performed.
