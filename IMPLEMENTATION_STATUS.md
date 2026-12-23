# IPO Explorer implementation status

Updated 23 December 2026. This replaces the previous roadmap for the active app. [Previous implementation history](archive/IMPLEMENTATION_STATUS.md) and [previous setup](archive/README.md) remain available.

## 23 December 2026 loss detection study

The [loss study](README.md#testing-loss-detection) matched 508 public schedules. Of 51 issue disclosures checked, 36 contained dated bidding data and 34 matched labelled outcomes. All 34 were in the final period. None contributed to model selection or training. The frozen model used recent IPO statistics, bid duration and closing weekday. Earlier verified financial, peer, anchor and news histories were insufficient. The app now captures available public features prospectively.

The chronological groups had 194 training, 65 calibration, 59 selection and 187 test observations after boundary exclusions. Logistic regression, random forest, XGBoost, LightGBM and CatBoost ran. LightGBM won selection by Brier score. From 1 August 2025 through 11 December 2026 it detected 7 of 41 losses and produced 37 false alarms. Recall was 17.1%, precision 15.9%, accuracy 62.0% and balanced accuracy 45.9%. The Brier score of 0.17246 was worse than the constant baseline of 0.17197. The separate quantile study had 14.64 percentage points of mean absolute error and 50.8% interval coverage.

No model was promoted. The probability gate remains closed. The existing estimates are unchanged. Files remain local. Python 3.11 passed 183 tests. Streamlit AppTest verified the study and the unavailable probability state. The stored audit reproduced the loss and false alarm counts.

## 23 December 2026 market model and backtest

The optional market model is available in the existing dashboard, details, lot calculation and chat. The default remains the issuer-specific comparison. See [market data setup and reproducible training](README.md#market-conditions-and-model-results).

- The current local dataset contains 516 records. 508 have eligible dated labels and 489 have complete training features. The estimated target is the percentage return at the opening trade relative to the final issue price. The current offer may use its labelled upper band before pricing.
- The 187 walk-forward tests span 1 August 2025 to 11 December 2026. Mean absolute error was 14.72 percentage points for Nifty + VIX, 14.74 for Recent IPOs and 15.17 for an unfiltered trailing median. The comparison is against that baseline only. Both ML ranges covered 61.5% of outcomes.
- Both medians predicted gains for every test IPO. They had 68.4% directional accuracy, identical to the benchmark, and detected zero of 41 losses. The UI warns about this. No improvement in loss detection was demonstrated. The results come from reconstructed public-event histories and do not establish future performance.
- The fresh-index model includes Nifty 50, volatility, India VIX and recent IPO features. The fit retained the 20-session trend in the median and gave VIX zero weight. VIX also contributes to a separate volatility warning and intraday sentiment. A recent IPO model can run without index credentials. Intraday and headline sentiment contribute risk warnings only because corresponding historical snapshots were unavailable.
- The optional [Upstox](https://upstox.com/developer/api-documentation/api-usage-policy/) adapter is for private use. [GDELT](https://www.gdeltproject.org/) supplies public market headlines. Index and headline CSVs stay session-only. No live authenticated broker call was made. GDELT timed out and returned a rate limit on retry. Deterministic tests verified the broker schema, timestamp rejection, sentiment parsing, private fallback and error handling.
- Python 3.11 ran 179 tests successfully. Streamlit AppTest verified four live catalog cards using the fitted Recent IPOs model, switching to details with the toggle retained, and retrieving walk-forward metrics in chat. Local fitted coefficients and audit rows remain under the ignored models directory. No deployment was performed.

## 23 December 2026 gross outcome range

Dashboard cards now show the estimated total gross profit or loss at the listing open for one allotted lot by default. IPO Details recalculates the range and median for the selected number of allotted lots. The calculation reuses the existing historical opening quartiles and position arithmetic. It assumes sale of all allotted shares at the opening price before fees and taxes. Missing prices, lot sizes or comparable listings leave the range unavailable.

The Python 3.11 suite passed 169 tests. Streamlit AppTest checked four dashboard cards and confirmed that switching from one lot to two doubled the share count and monetary outcomes on the selected IPO. Added tests cover gains, losses, mixed outcomes, break-even, missing lot size and insufficient history.

## 23 December 2026 public filing checks

The dashboard checks both public catalogs before filtering SME offers. Disputed boards stay hidden pending confirmation. Refresh retries disputed issues against SEBI. The [Eco Fuel Systems (India) RHP cover](https://www.sebi.gov.in/sebi_data/attachdocs/dec-2026/1797586397375.pdf#page=1) identifies NSE Emerge. A dated exclusion keeps this issue off the mainboard list even during catalog outages. Conflicting lots and price fields are withheld.

Opening a public company in Details or asking a company question triggers a cached [SEBI RHP lookup](https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=3&smid=11&ssid=15). The public adapter checks addresses, robots rules, file type and size. The parser matches issuer, bid dates and listing venue. For supported text tables it checks the annual period, statement basis, monetary unit and two accounting identities. It reads adjacent balance sheets and cash flows and accepts dated listed-peer P/E disclosures. The app links to the underlying pages. A missing, ambiguous or unsupported filing leaves the affected fields unavailable. Annual figures are extracted locally. The optional Groq explanation and private review flows remain separate.

Public profiles can retain earnings sign, revenue growth and P/E captured by the pre-close cutoff. No historical data was backfilled using later filings. The opening range formula, demand sources and three-page navigation remain unchanged.

Python 3.11 ran 165 tests including 13 new filing tests. Ruff checked the changed Python files. Streamlit AppTest opened the live dashboard, Sagar's company and financial sections, and a financial chat question with the external chat provider disabled. Public checks recovered three annual periods for Sagar Defence Engineering, Krishna Buildspace, Supreet Chemicals and Anjali LabTech across the 22 and 23 December checks. The latest check withheld Transline Technologies financials because no unique recent SEBI match was available. Krishna's separate peer tables were excluded. The first PDF download can take over a minute. No cloud deployment or live Groq call was performed.

## Current scope

- `app.py`, `ui/opening.py` and `ui/opening_inputs.py` provide IPO Dashboard, IPO Details and AI Assistant. Dashboard scenarios use one allotted lot. Details supports multiple lots and a hypothetical price even when the range is unavailable.
- `agents/opening_agent.py` joins the public mainboard catalog, fallback terms, disclosures and daily demand. `data_sources/opening_provider.py` uses the [ipos.markets index and issue files](https://ipos.markets/data), [The IPO List (theipolist.in)](https://theipolist.in/ipo-data) through the existing data agent, and normalized [IPO agent by Kredfit](https://ipoagent.kredfit.com/ipo-data) annual rows under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The shared annual adapter checks the schema, license and opening price definition. Public refreshes are cached and timestamped in SQLite.
- `services/opening.py` computes interpolated historical quartiles and gross outcomes with Decimal arithmetic. Only earlier listings qualify. The default comparison uses 24 months and at least eight prior issues. The [method and assumptions](README.md#how-the-range-works) explain matching, exclusions and the broad price comparison.
- Existing financial, valuation and demand services supply verified statement figures, peer multiples and subscription growth. `data_sources/filing_inputs.py` supports reviewed PDF tables and private CSV evidence. Aggregate anchor disclosures are separate from the checked investor breakdown.
- `agents/groq_client.py` shares the existing OpenAI-compatible transport with the older router. `agents/opening_chat.py` routes company questions to typed local tools. Groq handles definitions and can choose a constrained explanation or filing excerpt. Prices, investment and profit or loss always come from Python.

## Preservation

The former Streamlit entry point and dependency list are in `archive/app.py` and `archive/requirements.txt`. Existing UI regression tests target that entry point. The isolated `ml/` module, `agents/ml_tools.py`, `ui/ml_pages.py`, previous strategy, scoring, monitoring and historical services remain available outside the active app. There was no separate implemented backtesting engine. No trained artifact, signing key, historical dataset or prior report was removed or promoted. No training or backtest ran on the real data during this refactor.

The active app excludes prediction probabilities, legacy ML pages, training controls, strategy settings, suitability scores and GMP. Its requirements omit scikit-learn, joblib, yfinance, Plotly and explicit PyArrow installation. Full regression testing uses `requirements-dev.txt` with the archived dependencies.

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
