# IPO Intelligence Agent

A free Streamlit dashboard for personal research on Indian IPOs. It combines the IPO watchlist with suitability analysis, an independent risk assessment, an exit calculator and a five-IPO comparison. Mainboard is the default watchlist filter and SME issues have a separate filter.

IPO prices can fall and grey-market premiums are unofficial. Verify key terms and disclosures against official filings before applying. This is a research tool. It does not provide investment advice or execute trades.

## Run locally

Install Python 3.11, then open PowerShell in the repository.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Open `http://localhost:8501`. On macOS or Linux, use `python3.11 -m venv .venv` and replace `.\.venv\Scripts\python.exe` with `./.venv/bin/python`.

## Ask the IPO Assistant

Choose **AI Assistant** in Streamlit, or open it from **Ask Agent** on the Dashboard. Issue details offer **Analyse this IPO**. The analysis and comparison views pass their selected issues through **Explain this score**, **Summarise risks**, and **Explain comparison**. The Dashboard can show the latest shortlist from your current chat session.

Type a question directly into chat. For example, ask “What is GMP?” and follow with “How is it calculated?” The **IPO context** selector is optional for general questions. Select an issue or name it in your message to ask about its score, subscription or offer terms.

### Configure Groq on Windows

Groq is the default provider for general chat. It uses the OpenAI-compatible endpoint and defaults to `openai/gpt-oss-20b`. `GROQ_MODEL` is optional. For IPO-specific answers, the assistant uses the existing calculations and data providers. The dashboard, IPO tools and basic definitions remain available if Groq fails or its key is missing. [Groq OpenAI compatibility](https://console.groq.com/docs/openai) · [Default model](https://console.groq.com/docs/model/openai/gpt-oss-20b)

Open PowerShell and set the key for this terminal session. Enter it at the masked prompt.

```powershell
cd 'D:\IPO Intelligence Agent'
$groqSecret = Read-Host 'Groq API key' -AsSecureString
$env:GROQ_API_KEY = [System.Net.NetworkCredential]::new('', $groqSecret).Password
Remove-Variable groqSecret
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1 --server.port 8504
```

Open `http://127.0.0.1:8504`. To choose a different model, set `$env:GROQ_MODEL = 'your-model-id'` before launching. The assistant shows distinct errors for missing keys, rejected credentials, rate limits and timeouts.

You can also use the ignored `.streamlit/secrets.toml` file. On Streamlit Community Cloud, use **Advanced settings → Secrets** during deployment, or **Manage app → Settings → Secrets** for an existing app. Add these top-level keys and replace the placeholder on the server. [Streamlit secrets management](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/secrets-management)

```toml
GROQ_API_KEY = "replace-with-your-key"
GROQ_MODEL = "openai/gpt-oss-20b"
```

### Open the app from a phone on the same Wi-Fi

Connect both devices to the same trusted Wi-Fi network. Start Streamlit with the command below and use `ipconfig` to find your PC’s Wi-Fi IPv4 address. Open `http://<PC-Wi-Fi-IPv4>:8504` on the phone. If Windows asks for firewall access, allow the app on **Private networks**. Devices that can reach this port can use the app and its configured Groq quota. [Streamlit server configuration](https://docs.streamlit.io/develop/api-reference/configuration/config.toml)

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 0.0.0.0 --server.port 8504
```

The Groq request includes the current question and recent general chat turns so follow-ups have context. Imported evidence, analyses and provider credentials stay outside the prompt. The assistant shows publication times for subscription figures where the source supplies them. The app’s sources provide offering terms and subscription data. Live traded share prices are unavailable.

### Try the fictional demo

Select **Fictional demo** to try a repeatable conversation.

1. Ask “Which IPOs are currently open?” and “Which upcoming IPO best matches my strategy?”
2. Ask “Analyse Demo Harbour Cables.” Follow with “Why did it receive that score?” and “Compare it with Demo Cedar Logistics.”
3. Ask “What are their main risks?” or “What are the risks of the first one?” Expand **Activity and sources** to see the tools and their evidence.
4. Ask “What if my profit target is 15%?” to calculate a temporary scenario. Ask “Change my profit target to 15%” to change the shared session settings. **Clear chat** clears this mode’s conversation while settings remain available in **Settings**.
5. Ask “My issue price is ₹500 and I received 30 shares. Calculate my profit if I sell at ₹575.” Expect ₹15,000 invested, ₹2,250 gross profit and 15% gross return. Estimated net profit uses your configured fees and tax.
6. Ask “What is the probability of earning 10% within 30 days?” The assistant explains that validated predictions are pending.

The same assistant can run in PowerShell without Streamlit. Leave off the question for a conversation, use `/clear` to clear it and `/quit` to exit.

```powershell
.\.venv\Scripts\python.exe -m agents.cli --demo "Which IPOs are currently open?"
.\.venv\Scripts\python.exe -m agents.cli --demo
```

### How the assistant works

Python rules match intents and parameters. Company tokens, symbols and close spelling matches are resolved against the current catalog. If several names match, the assistant asks for clarification. References such as “it,” “both,” or “the first one” use the current conversation. Rules convert the resolved question into a bounded tool plan. The executor checks arguments and results, shares the same analysis between steps, runs independent work concurrently and returns available results when a tool fails. The agent builds its text, tables and charts from tool results and displays source and observation times when available.

Default limits are 750 characters per question, up to five comparison issues, eight shortlist candidates, 22 tool steps, three simultaneous tools per query, and an 18-second tool-execution budget. The shortlist reports its actual screened count and labels incomplete assessments separately. The app keeps the last 12 turns per data mode and keeps uploaded evidence inside the browser session. A tool timeout stops the assistant waiting while existing provider transport timeouts govern any request already in flight.

### Registered tools

| Scope | Tools |
| --- | --- |
| IPO catalog | `get_open_ipos`, `get_upcoming_ipos`, `get_recently_listed_ipos`, `search_ipo`, `get_ipo_details`, `refresh_ipo_data` |
| Demand | `get_gmp_history`, `analyse_gmp`, `get_subscription_data`, `analyse_subscription` |
| Analysis | `analyse_financials`, `analyse_valuation`, `analyse_market`, `assess_risk`, `calculate_suitability_score`, `analyse_ipo` |
| Comparison | `compare_ipos`, `rank_ipos`, `explain_suitability_score` |
| Calculators | `calculate_target_price`, `calculate_profit`, `calculate_net_return`, `calculate_break_even_price`, `calculate_holding_deadline` |
| Strategy | `get_strategy_config`, `update_strategy_config` |

### Optional local Ollama

Start Ollama with `ollama serve` if its server is stopped, then use `ollama list` to see which models you already have. Enable the local control before starting Streamlit:

```powershell
$env:IPO_ENABLE_LOCAL_OLLAMA = '1'
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Open **AI Assistant**, select **Use local Ollama** in the sidebar and enter an installed model name. The default address is `http://127.0.0.1:11434`. The sidebar also lets you set the request timeout, temperature and token limit. The equivalent CLI flags are `--ollama-model MODEL` and optionally `--ollama-url URL`. Only HTTP loopback addresses are accepted. This feature requires a server on the same machine as the app, so leave it disabled on Community Cloud.

Ollama receives unfamiliar user questions and can suggest approved read-only tool names in structured JSON. The app validates the selection, resolves entities and supplies arguments in Python. Private uploads, past chat turns and source documents are outside the model request. Financial responses still come from the tools. If the server is unavailable or the result fails validation, the assistant uses the rule-based response. [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs)

## Verify the dashboard

1. Select **Fictional demo** for a deterministic check. The Mainboard filter shows one open issue, one upcoming issue and one recently listed issue. Select **SME** to see Demo Orchid Tools and its ₹144,000 one-lot estimate.
2. Choose **Public and session data** and click **Refresh public data**. Search by company or symbol, then use **View IPO details** to inspect populated fields, missing values and separate observation, publication and retrieval times. Select **Load published issue details** to request day-wise subscription and document links.
3. Choose **Session data only**. Under **Import CSV or add an IPO**, save a manual entry or download the CSV header and fill in a record. Use **All statuses** to find entries with missing dates. Open a fresh browser session to verify that your entry is absent there.
4. Narrow the browser to a phone viewport. The filters, metrics and detail controls remain available. Scroll the table horizontally to see the remaining columns.

Open and upcoming statuses use India calendar dates. The date filter does not know intraday bidding deadlines. Recently listed includes today and the preceding 30 calendar days. The one-lot estimate uses the final issue price when known, otherwise the top of the price band. Confirm the actual application amount and minimum lot requirement with the issuer, especially for SME issues.

## Analyse and compare IPOs

1. Select **Fictional demo**, then **IPO analysis**. Select **Demo Harbour Cables** and click **Generate analysis**. The default scenario shows strong fit and a ₹143.00 gross target using the ₹130 upper price band. Demo Cedar Logistics has moderate fit, Demo Vertex Components has high risk, and Demo Orchid Tools has insufficient score evidence.
2. Use **Scores and risks** to see why each factor earned points or was excluded. Open **Report** to download Markdown or JSON. The exit calculator works independently of suitability and accepts hypothetical prices and allotted lots.
3. Select **Compare IPOs** to compare up to five issues. Suitability sorting places complete assessments before incomplete ones. Use **Settings** to change the strategy, exit assumptions, factor weights, thresholds and freshness limits. Download the settings JSON before leaving the session if you want to restore it later.
4. For a real issue, switch to **Public and session data**, then select an IPO and generate its report. Provider failures and missing fields can leave the result at **Insufficient data** even while the exit scenario remains available.

### Add financial, demand and market evidence

Under **IPO analysis → Add evidence for this analysis**, use **Data CSV** to download schema headers for GMP, subscription, verified annual statements, peer multiples or market closes. Use **Manual entry** to add individual observations, post-issue capital or reviewed disclosures. Enter publication times as timezone-qualified ISO 8601 values such as `2026-12-10T17:30:00+05:30`. A date or source link is optional only where the form or CSV schema permits it. Without a publication time, GMP or subscription can be displayed as undated but cannot score. Source timestamps for peer multiples are required for comparison.

For financial rows, enter one unit per annual statement (`INR`, `INR lakh`, `INR million` or `INR crore`). EPS is always ₹ per share. Each annual row has an accounting basis, and figures must be explicitly verified (`verified=true` for financial CSV). Post-issue share counts use crore shares and balance sheet equity uses ₹ crore. Financial periods and share data should use a consistent reporting basis. Missing ratios stay unavailable.

In **Review RHP PDF**, upload a permitted text-based PDF (up to 35 MB) and click **Extract PDF candidates**. The parser identifies relevant passages and candidate tables, with physical PDF page numbers. Select a table and data column, confirm or correct its values and save one verified annual statement at a time. Review prompts retain the original page references. Scanned and irregularly formatted RHPs can require manual entry, and the parser does not run OCR or infer accounting units or reporting basis. Click **Mark extraction reviewed** once you have verified the document evidence used.

For market momentum, upload a permitted end-of-day close file. The app accepts its own market template and the official historical report's `Date` and `Close` columns. Upload one native index file at a time and identify its series. For sector results, assign the exact uploaded sector index name to the selected IPO. Market observations are reused within the browser session. The latest market regime needs 21 Nifty closes and 60-session returns need 61 closes. Missing sessions are not interpolated. [NSE Indices historical reports](https://www.niftyindices.com/reports/historical-data)

### How reports are calculated

The analysis service projects issue data to the analysis cutoff, adds known subscription snapshots and private evidence, then evaluates GMP, demand, financials, valuation and market conditions. It produces weighted points and bounds, evaluates risk separately, and derives an exit scenario. The service is independent of Streamlit. An explicit historical cutoff reads eligible archive snapshots and rejects values published or retrieved later.

- **GMP.** The final issue price takes precedence. Otherwise the report labels the upper band as an assumption. Averages, extrema and volatility use the latest dated reading on each observed day in the stated calendar window, including analysis day. The trend fits the last seven days with at least three dated observations. The default GMP percentage boundaries are `<0`, `[0,5)`, `[5,10)`, `[10,15)`, `[15,20]` and `>20`.
- **Subscription.** Weak ongoing or unconfirmed readings do not reduce the score. A figure is final only when the source or verified input supports that status. Same-day differences and acceleration refer to successive observed bidding days. Growth from a zero base is unavailable.
- **Financials and valuation.** Financial amounts are converted to ₹ crore. Ratios need valid positive denominators, CAGR needs a positive starting value and a non-negative ending value, and ROE and ROCE use consecutive-year average balances. P/E uses disclosed post-issue diluted EPS or verified PAT divided by post-issue diluted shares. P/B uses post-issue equity. EV/EBITDA uses reported debt and cash without assuming adjustments for issue proceeds. The P/E or P/B comparison uses dated peer medians. Debt limits are configurable heuristic references and should be checked against the sector.
- **Market.** The regime uses the 20-session Nifty return, supplemented by 5- and 60-session returns, rolling averages, annualised 20-session volatility, a selected sector, available India VIX and recent mainboard listing gains. Listing-gain statistics use the provider's reported listing-day gain. They do not establish a trade price or fill. [The IPO List methodology](https://theipolist.in/methodology)
- **Score and risk.** The defaults assess eight factors with a 70% coverage gate. Missing, stale or conflicted inputs leave unfilled score weight. An incomplete financial factor contributes only its assessed fraction. The lower bound is earned points and the upper bound adds unassessed weight. A normalised score is shown above the coverage gate and remains labelled incomplete where applicable. Fit is a heuristic, not a probability or a recommendation. Risk follows its own evidence and conservative severity rules.
- **Exit.** The target is a 10% gross return and the default deadline is 30 calendar days after listing. A stop-loss is disabled by default. The scenario deducts fixed round-trip costs and a percentage of sale proceeds, then applies the entered flat tax assumption to positive post-fee profit. Default charges and taxes are zero until you enter estimates. Gross target, desired net price and break-even are rounded upward to the nearest paise. Tick sizes, fills, gaps and actual tax obligations can differ.

## Sources and usage

| Source | Phase 1 use and constraints |
| --- | --- |
| [The IPO List (theipolist.in)](https://theipolist.in/ipo-data) | Default public feed. Its documented JSON catalog and per-IPO JSON are reusable with credit and a source link. The site can infer board from lot value. The catalog provides an overall subscription multiple, while the per-issue feed may provide day-wise QIB, NII, retail, overall subscription and links to prospectuses. Coverage begins in September 2024 according to its documentation. |
| [ipos.markets API](https://ipos.markets/api-docs) | Optional on-demand subscription cross-check for identified exchange symbols. The API documentation describes public use and asks for attribution. The app distinguishes exact multiples, lower bounds and bids-only records. Keep it off by default and review exchange-data rights before enabling it in a shared deployment. |
| [NSE public issues](https://www.nseindia.in/market-data/all-upcoming-issues-ipo) and [NSE terms](https://betanseapi.nseindia.com/static/nse-terms-of-use) | Reference for manual verification. The exchange terms restrict automated collection. |
| [BSE public issue directory identified by SEBI](https://www.sebi.gov.in/Curation_Links_for_Securities_Market_Data.html) | Manual reference. The direct public-issue page could not be verified during research and a permitted automated feed was unconfirmed. |
| [SEBI filings](https://www.sebi.gov.in/filings/public-issues.html) and [issuer IR example](https://www.swiggy.com/corporate/investor-relations/reports-and-publications/) | Primary disclosures for verification. Open catalog document links and upload a permitted copy for review with PyMuPDF. |
| [NSE Indices historical reports](https://www.niftyindices.com/reports/historical-data) and [yfinance](https://ranaroussi.github.io/yfinance/) | Market indices are supported via permitted CSV uploads. Automated NSE/BSE and Yahoo Finance index retrieval are unavailable. |
| CSV and manual entry | Private session inputs with optional original source link and observation timestamp. Use information you have permission to use. |

The catalog does not supply live GMP, final issue prices, financials, industry, sector, registrar or all issue amounts. A missing value displays as **Unavailable**. Download the CSV header to enter optional fields. Use ISO dates, bare numbers in the named units, subscription multiples as numbers, and timezone-qualified ISO 8601 values for `observed_at`. That timestamp applies to all supplied values in the row. Use distinct rows for separately timed values and give each row consistent issue identifiers to merge them.

Rows merge when a provider identifier matches or when company name or symbol, board, and opening date match unambiguously. Later supplied nonblank fields take precedence and keep their own provenance. Use the original CSV as a record of your inputs. Removing session entries or ending the session clears app-side copies.

## Caching and deployment

Public responses are cached in SQLite at `data/public.sqlite3` by default. Successful refreshes append timestamped snapshots alongside the latest cache, so local archive size grows with use. Manual refresh obeys a two-minute cooldown per resource. If the provider fails, the dashboard can display the last saved response with its original timestamps. An observation timestamp refers to the underlying value. A dataset snapshot timestamp refers to when the provider built the file. Retrieval refers to when this app received it. A recent snapshot does not establish that its underlying values are recent.

Private evidence, market imports, analysis reports, risks and versioned strategy settings use a separate in-memory SQLite archive per browser session. Export reports and settings before ending a session and keep the source CSVs for re-import. Private records never enter the shared public cache.

| Environment variable | Default | Purpose |
| --- | --- | --- |
| `IPO_ENABLE_PUBLIC_FEEDS` | `1` | Set to `0` for CSV, manual entry and demo only. |
| `IPO_ENABLE_IPOS_MARKETS` | `0` | Set to `1` to show the on-demand ipos.markets snapshot. |
| `IPO_REFRESH_MINUTES` | `60` | Public-cache lifetime in minutes, minimum 15. |
| `IPO_CACHE_PATH` | `data/public.sqlite3` | Path to a writable public-cache database. |

To deploy on [Streamlit Community Cloud](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy), put the source in your GitHub repository, select `app.py` as the entry point, and choose **Python 3.11** under **Advanced settings**. Community Cloud installs `requirements.txt`. Use string-valued root settings in [Streamlit Secrets](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/secrets-management) for environment overrides. No API key is needed. The cache is expendable and may disappear on restart. Private uploads and manual records stay in session state and are never written to the shared cache. Do not commit private data or secrets.

## Historical dataset and local prediction models

Phase 4 models three gross outcomes for Indian mainboard IPOs. They estimate the probability of opening at least 10% above the final issue price, the probability of reaching that price within 30 calendar days, and the listing-day opening return in percent. **Model Performance** shows research and production status, sample sizes, baseline comparisons, test curves and model explanations when available. **Historical Dataset** shows coverage, missing values and provenance, and exports CSV and Parquet. The **IPO analysis** view retains its Phase 2 suitability score and adds a separate ML section. The dashboard lets you show, sort and filter by available estimates.

### Collect, validate and train on Windows

Use Python 3.11 from the repository root. XGBoost is optional for training and required to deserialize an XGBoost winner. The original run used 3.2.0.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip install xgboost==3.2.0
.\.venv\Scripts\python.exe -m ml.run_pipeline --all
.\.venv\Scripts\python.exe -m streamlit run app.py
```

The full run collects historical IPOs, checkpoints price histories, validates features and targets, trains each feasible model, writes evaluation reports and replays a signed example in a separate Python process. Use the following flags with the same module for independent stages.

| Flag | Action |
| --- | --- |
| `--collect` | Refresh catalog and current-year data. Completed years and downloaded price ranges use local checkpoints. |
| `--prepare` | Build from the consolidated master and Parquet files offline. |
| `--train` | Train on the processed dataset and run evaluation and verification. |
| `--evaluate` | Rebuild reports from the latest signed manifests. |
| `--verify` | Compare in-memory and reloaded predictions without training. |
| `--resume` | Reuse the catalog checkpoint, resume downloads and rerun downstream stages. |
| `--all --input data/historical/import` | Use your verified CSV folder offline. Keep this local workspace private as the CLI writes the app's default dataset. |

The annual listing archive is [IPO agent by Kredfit](https://ipoagent.kredfit.com/ipo-data), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The master filters its annual files, joins [The IPO List](https://theipolist.in/ipo-data) by listing date and normalized company name with explicit aliases, and preserves annual links on each row. For verified identifier corrections, supply `data/historical/symbols.csv` with `ipo_id,nse_symbol,isin,bse_symbol`. Automated stock requests use NSE symbols. Price histories use [yfinance](https://ranaroussi.github.io/yfinance/) for permitted personal research. Optional [Upstox V3](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/) needs a verified ISIN and server-side `UPSTOX_ACCESS_TOKEN`. Store data and models locally. Review redistribution rights before sharing results.

Inspect `data/historical/ipo_master.csv`, `stock_prices.parquet`, `market_history.parquet`, `failed_symbols.csv` and `eda.html`. Processed rows live in `data/processed/ml_dataset.csv` and its Parquet equivalent. The older `ml.cli collect` and `raw.json` cover the catalog alone. See `reports/training_summary.md`, `model_comparison.csv`, the classification and regression metrics JSON files, `data_quality_report.json` and `reload_checks.json` for the actual run. The registry stores signed manifests and pipelines under `models/<target>/<version>/`. Experimental versions are blocked from promotion.

The [ipos.markets issue index](https://ipos.markets/data) supplies missing schedules and symbols using a unique mainboard listing date and normalized issuer name match. Conflicting issue prices block a match. The price is used for reconciliation only. Reconstructed schedules and inferred session calendars restrict these runs to research. See the [ipos.markets API documentation](https://ipos.markets/api-docs) for source details.

Running `--collect` or `--all` during bidding preserves eligible public catalog terms and demand readings under `data/historical/checkpoints/prebid/`. These snapshots require retrieval by 14:00 IST on the closing date. Later runs reuse them when the catalog identifier, name and closing date match. Capture depends on running the command while evidence is available. There is no background collection. A later download cannot recover an earlier reading.

### Add verified historical evidence

```powershell
.\.venv\Scripts\python.exe -m ml.cli template --output data/historical/import
.\.venv\Scripts\python.exe -m ml.cli import-csv --input data/historical/import --output data/historical/verified.json
.\.venv\Scripts\python.exe -m ml.cli build --input data/historical/verified.json --export-dir data/historical/export
```

Fill the templates with data you have permission to use before running the import. `issues.csv` is required. The **Historical Dataset** page also accepts those files in a private session and supports adding GMP from dated evidence. Keep the files for local training or rebuilding.

| File | Required evidence |
| --- | --- |
| `issues.csv` | Stable `ipo_id`, company, board and closing date. Include symbol, exchange and ISIN if known and verify the listing date and final price against published records. For a verified complete price window, provide `expected_sessions` as a quoted JSON array of ISO dates, the exchange calendar URL and timezone-aware `calendar_certified_at` after the end of day 30. |
| `observations.csv` | Use matching `ipo_id`, a `kind` and quoted JSON in `data`. Use `ipo` for a timestamped schedule or price band and `gmp` with `value_inr`. `subscription` accepts `day`, `status` and numeric multiples for `qib`, `nii`, `retail` and `overall`. Other types are `financial`, `capital`, `peer`, `market` and `recent_listing`. Shared market and prior-listing observations can use `*` as the identifier. The evidence fields reuse the schemas in `data_sources/analysis_models.py`. |
| `bars.csv` | One unadjusted daily OHLCV bar per session from the issue's designated exchange. Include the issue ID, symbol as of that session, exchange and original-share split factor. Use factor 1 for a verified unchanged share basis, 2 after a verified 2-for-1 split, and leave unverifiable bars out. Set `actions_verified` only after checking corporate actions. Reuse the issue ID through symbol changes or renames. |

Leave unknown fields empty. Use ISO dates, timezone-aware ISO timestamps and the units indicated by each field. Supply `source_name`, `source_observed_at` and `source_retrieved_at` for every row. These records use retrieval as the time of availability by default. Use `source_availability=archived_publication` with `source_url` and `source_published_at` only when that immutable publication proves the exact value and its release timestamp. For example, a GMP observation in the CSV `data` column is escaped as `"{""value_inr"":8}"`. Opening and final price labels need their own evidence even when the issue otherwise has strong coverage.

### Prediction method and limits

- The application decision is 14:00 IST on the closing date, subject to having a verified schedule at that time. Captures and disclosures after the cutoff, final subscriptions, and the issue's post-listing prices are excluded from training features. The Phase 2 calculations supply eligible features through the same code in training and inference.
- Targets use the final issue price and unadjusted listing-open data. The high on each eligible day is expressed on the original-share basis. Listing day is day 1, with day 30 ending 29 calendar days later. An observed touch can establish a positive outcome from an incomplete window. A negative needs certified coverage of all sessions. Training requires the 30-day window to have matured even for positive examples. A price touch cannot establish a fill.
- Models compare prior/median baselines against logistic regression, ridge and random forests, plus XGBoost when installed. The feature experiments compare GMP, subscriptions, fundamentals and market data, combined inputs, exclusions and the existing heuristic. Optional XGBoost or SHAP can be installed locally. Set `"shap": true` in a training config passed with `--config` to enable the SHAP summary for a supported tree model.
- Recent-listing features count the prior 90 days of mainboard IPOs and measure the median, median absolute deviation and 10% hit rate over the last ten, including ties. They require dated evidence and exclude today's listings. On reconstructed data the 30-day model uses complete windows for training, calibration and validation. The test includes every mature known label in its period.
- Preprocessing is fitted inside each expanding fold. Candidates include median regression. Earlier folds choose how much weight (25%, 50% or 100%) to give the fitted model, with the remainder going to the training prior or median. Selection uses mean fold and validation loss. Probability calibration compares raw, sigmoid and, on larger samples, isotonic predictions.
- Validation chooses the classification cutoff by balanced accuracy over fixed thresholds and validation quantiles, requiring support for both predictions. The fallback is 50%. A classifier must exceed 50% balanced accuracy on validation and test to qualify. Check the confusion matrix alongside accuracy, especially when most IPOs reached the target. Test Brier score measures probability error and mean absolute error measures return error in percentage points. Lower values are better. Regression intervals use earlier residuals and can lose coverage when market conditions change.
- Default production gates require 160 usable IPOs, 30 observations in each class, and 60 training, 20 calibration, 20 validation and 25 test rows after purging. Classification partitions need at least five observations of each class. Candidates must beat their baseline on validation and test loss, and classifiers must meet final-test log loss and PR-AUC gates. Support and coverage can still be limited at this sample size.
- Models also need explicit local promotion. Run `.\.venv\Scripts\python.exe -m ml.cli promote --target listing_classifier` only for a trained eligible run. Repeat for each eligible target. The registry authenticates local artifacts before loading. Keep the model directory and signing key private. `IPO_MODEL_DIR` selects the directory and `IPO_MODEL_SIGNING_KEY` can supply a secret of at least 32 bytes. Deploy inference only with a separately provisioned trusted artifact and key. The app works when a cloud instance has no persistent artifacts.
- Inference serves verified current mainboard closings after 14:00 IST, using the frozen cutoff, an older eligible model, sufficient input coverage and drift checks. Groq helps route and explain a request. All displayed numerical estimates come from the local model tools. When available, individual feature effects compare the issue to typical training inputs. Coefficients, test permutation importance, partial dependence and optional SHAP describe associations. Use the prediction download with `ml.cli monitor --journal <path> --target <target>` after verified outcomes are added to check performance and feature drift.

### Verified dataset and manual checks

The December 2026 run recovered 572 historical mainboard entries and 201 dated bidding decisions. Annual exchange opening prices support listing outcomes independently of complete candles. Dated public market events use 23:59 IST as an end-of-day availability bound with retrieval recorded separately. The schedule uses the historical bidding opening day as its availability bound. Retrospective price bands, lot sizes, demand, GMP and financials without verified publication timing stay outside the features. These reconstructed records are restricted to research.

A downloaded window must match the recorded opening within ₹0.011. Split events and ambiguous price bases require manual verification. For negative outcomes the automated research dataset requires a mature window matching the union of available index sessions with at least 17 sessions and no internal gap longer than five days. This is an inferred calendar. Missing windows can still supply positive labels, so the measured success rate may be biased upward. Original price files retain reported corporate actions. Verified CSV calendars and explicit original-share factors remain supported.

1. Open **Historical Dataset** and inspect coverage, incomplete outcomes, sources and downloads.
2. Open **Model Performance** and compare each experimental model with its baseline. Only promoted models serve current predictions.
3. Ask **AI Assistant** “Which model is being used?” and “How many IPOs was the model trained on?” Confirm the displayed model version and sample size.
4. Check **IPO analysis** and **Dashboard** for the separate suitability assessment and ML availability.

## Tests and next phases

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

Each test run creates a fresh, ignored `.pytest-run-*` directory in the checkout and removes it when pytest exits normally. Pass `--basetemp` to pytest to use another writable location. The suite uses deterministic fixtures and mocks provider responses. Phase 5 will use verified OHLCV, prospective predictions, fill assumptions, costs and allotment scenarios to evaluate historical strategies, drawdowns and trade exports. See [implementation status](IMPLEMENTATION_STATUS.md) for verification and limitations.
