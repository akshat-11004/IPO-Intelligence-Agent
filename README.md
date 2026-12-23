# IPO Explorer

Estimate the opening price of an Indian mainboard IPO and see how much an allotted lot could gain or lose before charges and taxes. The estimates describe historical scenarios. A listing can open outside the displayed range and the full investment is at risk.

## Start on Windows

Use Python 3.11 and PowerShell in the project directory. For a fresh checkout, create the environment once.

```powershell
cd 'D:\IPO Intelligence Agent'
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

With the repository's environment installed, launch the app.

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

With the virtual environment activated, `streamlit run app.py` runs the same entry point. Open [localhost](http://localhost:8501).

1. **IPO Dashboard** shows open and upcoming mainboard offers. Filter by Open or Upcoming. The cards summarize past outcomes in words and explain missing inputs. Turn on **Show opening prices and lot outcomes** for exact rupee scenarios. A break-even lower quartile can still hide losses among the remaining listings.
2. **IPO Details** lets you change the allotted lots and enter a hypothetical opening price. Expand the sections for the evidence and calculations.
3. **AI Assistant** accepts questions such as “Why this range?” and “What if I receive two lots?” Select a second IPO for a comparison. General questions can be asked without choosing a company.

For a phone on the same trusted private Wi-Fi, run `.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 0.0.0.0 --server.port 8501`. Find the PC's Wi-Fi IPv4 address with `ipconfig` and open `http://<PC-IPv4>:8501` on the phone. Allow access on private networks only. Anyone who can reach the app can use its public features and consume configured API quota.

## Groq and deployment

Local calculations work without a key. For general chat, set the key in the PowerShell session before launch.

```powershell
$secret = Read-Host 'Groq API key' -AsSecureString
$env:GROQ_API_KEY = [System.Net.NetworkCredential]::new('', $secret).Password
Remove-Variable secret
$env:GROQ_MODEL = 'openai/gpt-oss-20b'
```

Alternatively put these settings in the ignored local file `.streamlit/secrets.toml` or the Streamlit Cloud secrets editor.

```toml
GROQ_API_KEY = "replace-with-your-private-key"
GROQ_MODEL = "openai/gpt-oss-20b"
```

1. Push the source, root `requirements.txt`, `config/strategy.json` and `.streamlit/config.toml` to a GitHub repository you control. Leave local data, reports, models, private documents and credentials out of Git.
2. In [Streamlit Community Cloud](https://share.streamlit.io/) select **Create app**, choose the GitHub repository and branch, and enter `app.py` as the main file.
3. In **Advanced settings**, choose Python 3.11 and paste the optional secrets above. Select **Deploy**. See [deployment instructions](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy) and [secrets management](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/secrets-management).
4. Verify that the three pages load and that a manual scenario works. The SQLite cache is expendable and may reset after redeployment. Review source permissions before sharing a deployment.

The [Groq](https://console.groq.com/docs/openai) client reads environment variables first. General questions and up to four recent general exchanges go to Groq. Avoid putting private details in general chat. For company questions Python supplies all figures. Groq can select an applicable explanation from approved wording using the topic and range availability. If enabled explicitly for a filing, Groq may see short excerpts and column headings. It selects passages or columns while Python reads the figures and the user checks each annual statement. The full PDF stays in the session.

## Market conditions and model results

Open **Market conditions and model results** to see the dates, data sources, risks and historical test results. The default range uses comparable IPOs. Enable **Use market ML for listing estimates** to use the fitted market model in the cards, allotted-lot calculations and chat. It estimates a common return range across eligible offers. Each offer's price and share count convert that range to rupees. The ML model does not know which issuer will outperform.

- **Recent IPOs** uses the number of openings in 90 days, the latest ten including same-day ties, their median return, share gaining at least 10% and median absolute deviation. At least three openings are needed. This model works without broker credentials.
- **Nifty + VIX** adds 5- and 20-session Nifty returns, annualized volatility and India VIX from matching completed sessions. Stale or incomplete inputs fall back to Recent IPOs. The regression can shrink coefficients to zero. In the December fit, Nifty's 20-session trend affected the median and VIX had zero fitted weight. A separate rule flags high VIX.
- **Live sentiment** uses a snapshot at refresh time. Nifty up with VIX flat or down is positive. Nifty down with VIX flat or up is negative. Other moves, including Nifty changes under 0.05%, are mixed. Two quotes within five minutes during regular session hours are required. This is a heuristic and can miss exchange holidays.
- **News sentiment** uses [The GDELT Project](https://www.gdeltproject.org/) and its [DOC API](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/). Up to 75 English headlines mentioning Nifty or Sensex in the past 48 hours are scored locally by directional keywords. Questions, conflicting language and uncertain statements are inconclusive. The normalized balance must exceed 0.2 in magnitude, with at least three directional items from two domains. News refreshes every 30 minutes while in use. A snapshot over two hours old is excluded. This measures market headlines, not sentiment about a particular company.
- Intraday quotes and news inform risk warnings. They are excluded from return training because there are no corresponding historical snapshots. A missing reading is unavailable, never a neutral vote.

### Set up market data

For personal use on a private machine, add these settings to the ignored local file `.streamlit/secrets.toml` and restart Streamlit. Keep the app on localhost. The [Upstox API usage policy](https://upstox.com/developer/api-documentation/api-usage-policy/) restricts showing its data to other users. Leave the integration disabled on shared deployments.

```toml
IPO_PRIVATE_UPSTOX = "1"
UPSTOX_ACCESS_TOKEN = "replace-with-your-private-market-data-token"
```

The app reads [daily candles](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/) and [market quotes](https://upstox.com/developer/api-documentation/get-full-market-quote/) on reruns. It never places orders. Broker responses stay in session memory. Select **Refresh public data** to request an updated market snapshot. Refresh is manual, without background streaming.

For a session-only alternative, use **Add private market data**. Supply a CSV with Date and Close columns per index, at least 21 consecutive Nifty 50 sessions and the matching latest India VIX close. Uploading closes replaces the broker's daily history for this session. To substitute a licensed English news feed, supply a CSV with title, url and published_at columns, HTTPS links and timezone-qualified ISO timestamps. Uploaded news replaces the GDELT lookup for this session.

### Reproduce the backtest

Use Python 3.11 with the development requirements and the existing point-in-time dataset at data/historical/dataset.json. To prepare this dataset from verified local CSVs, use the existing import pipeline with the prepare and input flags described in the [archive](archive/README.md).

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m ml.backtest_opening
```

The command trains three regularized quantile regressions per variant, for the 25th, 50th and 75th percentiles. Starting at the last 30% of unique decision dates, each quarterly fit uses only outcomes known before the first test decision in that quarter. The benchmark is the unfiltered median of dated outcomes over the previous 730 days. It differs from the app's price-filtered comparable IPO calculation. The test measures opening return errors in percentage points, direction, actual loss detection and range coverage. Predictions before the 14:00 IST closing-day decision are early scenarios. The ML option falls back to historical comparisons past the cutoff.

The audit rows are in models/opening_market.audit.json. The app loads only fitted coefficients and aggregate metrics from models/opening_market.json. Both are local and ignored by Git. A fresh deployment needs its own permitted model file in IPO_MODEL_DIR or defaults to comparable IPOs. The fitted model expires 120 days after the latest known training outcome. No training runs during Streamlit requests.

## Testing loss detection

Open **Market conditions and model results** to see the selection table and final loss test. **IPO Details** includes **Loss risk and data coverage**. An available indicator count describes evidence coverage. It does not measure certainty about profit.

To reproduce locally, install requirements-dev.txt and use the existing point-in-time dataset, ipo_master.csv and ipos-markets.json schedule checkpoint under data/historical. The collector reuses [ipos.markets](https://ipos.markets/data) and checks mainboard issues closing from September 2026 onward in that checkpoint. Update the schedule checkpoint and dataset before adding later listings.

    .\.venv\Scripts\python.exe -m ml.collect_demand
    .\.venv\Scripts\python.exe -m ml.loss_study

The collector retains the latest dated snapshot per bidding day at or before 14:00 IST on the final day. These are reconstructed public events using provider observation times. The original retrieval timestamp is retained. Final summaries and undated financials are excluded. Opening the app during bidding also saves public company indicators when available. Session corrections, private news and broker quotes stay outside this archive.

The study targets strictly negative opening returns. It splits unique decision dates at 45%, 58% and 70%, removing outcomes unavailable at each boundary. It fits on the first group, calibrates on the next group, selects by lowest Brier score on the third and reports performance on the last group. Lower Brier scores indicate better probability estimates. Each alert threshold maximizes validation balanced accuracy. Separate quantile regressions test lower, median and upper opening returns. The last dates overlap earlier market research, so prospective validation remains important.

Training requires at least 40 observed values and 25% coverage for a feature. The loss probability gate also requires an issuer or news feature, at least ten losses in each evaluation period, loss recall of 60%, balanced accuracy of 55%, calibration error at most eight percentage points and a better Brier score than the training loss rate on both periods. An eligible model requires the training dependencies locally, current inputs and a verified signed artifact. The default comparable IPO calculation remains independent.

Local outputs under models include loss_results.json, loss_audit.json, issuer_evidence.json and the signed opening_loss study. Keep these local. The current loss study failed the release criteria.

## How the range works

The dashboard shows the estimated gross profit or loss at the listing open for one allotted lot. In **IPO Details**, change **Allotted lots** to see the combined result across all those shares. The lower and upper estimates are the 25th and 75th percentiles of historical opening scenarios. The median is the middle outcome. These amounts assume sale at the opening price before fees and taxes. Actual sale prices can differ.

The reference pool uses previous mainboard listings in the last 24 calendar months, excluding the decision date, the selected issuer, duplicate rows and conflicting price pairs. Each exchange opening trade must have positive issue and opening prices. The app checks historical gain consistency where published. It never uses the current company's listing outcome or a score multiplier.

- The starting group covers historic issue prices between half and twice the selected price. Price proximity is a broad screen and can group unrelated businesses.
- Where both sides have the information, offer size must be between half and double, and the fresh share of the issue must be within 25 percentage points. Completed offers supply these historical structure facts.
- Sector, industry, profitability, growth, P/E and QIB evidence on the historical side requires publication by that IPO's pre-listing decision. Match known sector and industry names and profit signs. Accept revenue growth within 10 percentage points, P/E ratios within a factor of 0.75 to 1.25, and the same institutional demand band split at 1×, 5× and 20×.
- Prefer the group with at least one additional known match if there are eight such peers. Otherwise include price-only matches and flag the broader comparison. Known mismatches stay excluded. With fewer than eight eligible issues the app shows **Insufficient comparable IPO data.** Try a hypothetical price instead.
- Each opening return is `(open − issue) / issue`. Sort the returns and interpolate at ranks `(n − 1) × q` for q of 0.25, 0.50 and 0.75. Multiply the selected price by one plus each return. Use the final issue price when known, otherwise the labelled upper band assumption. Round to paise before calculating gross proceeds.
- Investment equals price × shares per lot × allotted lots. Gross outcome equals (scenario opening price − issue price) × shares per lot × allotted lots. A negative figure means a loss. The lower quartile is not a loss limit.

These are initial comparison assumptions. No model fitting, post-listing stock histories or backtesting are required.

## Financial and demand rules

The calculation reuses the financial service and its fixed defaults. Prefer verified consolidated accounts when available for the latest year. Compare up to three full years on one basis. Growth needs consecutive years and a positive prior amount. Net margin uses profit after tax divided by revenue. ROE uses average positive equity, debt/equity uses closing equity, and P/E uses positive annual EPS. The peer median uses unique, dated industry peer inputs no more than 90 days old.

- **Insufficient information** means three consecutive comparable years with profit and calculable revenue growth are missing, or the latest year is older than 550 days.
- **Weak** means the latest profit is nonpositive or both revenue and profit declined.
- **Strong** requires three positive profits, revenue growth each year, latest profit at least equal to the preceding year, positive operating cash flow and no identified assessment flags.
- **Moderate** covers the remaining sufficiently documented cases. Unknown peer data cannot rule out a premium or high leverage.

Flags cover declining revenue or profit, profit growth of at least 100%, negative operating cash flow, losses, debt/equity above 1.5 times the peer median and P/E more than 25% above the peer median. Financial assessment does not multiply the range.

QIB is institutional bidding, NII is non-institutional bidding and retail is individual bidding. QIB demand below 1× is weak, below 5× is moderate, through 20× is strong and above 20× is very strong. Early counts may change. Changes compare the latest reading with the first available daily multiple. Zero starting demand leaves percentage growth undefined. Unconfirmed observations older than 48 hours are stale. The app distinguishes closing-day observations from confirmed final figures. A well-known anchor investor cannot guarantee a gain.

## Checking company details

Open **IPO Details** or ask a question about a public IPO in **AI Assistant**. The first check may take a minute. The dashboard uses saved results and avoids downloading every prospectus. Public feeds must be enabled. Groq is optional for these checks.

- **About the company** shows the corporate identification number and links to the business, management, use of proceeds and risk sections when those headings are found.
- **Financial performance** uses up to three full March years. The app checks revenue plus other income against total income and verifies profit after tax against pre-tax profit less tax. It ignores interim periods. Borrowings use an explicit total or a complete current and non-current pair. Read the linked balance sheet, income and cash flow pages to check the amounts.
- **Valuation** compares the offer price divided by annual EPS with available dated listed-peer P/E ratios. The app keeps separate historical opening comparisons. More complete accounts cannot guarantee a listing price.
- The app checks the issuer and bidding dates on the [SEBI red herring prospectus](https://www.sebi.gov.in/sebiweb/home/HomeAction.do?doListing=yes&sid=3&smid=11&ssid=15) cover. It withholds disputed board classifications and conflicting price or lot fields. Use **Refresh public data** to retry the board check, or refresh while viewing a company for an updated filing.
- Only allowlisted SEBI document addresses are downloaded. The app observes robots rules, limits PDFs to 35 MiB and keeps extracted facts and page references in the public cache. The normal refresh intervals are three hours for the directory and seven days for parsed filings. It stores no PDF bytes. See [SEBI website policy](https://www.sebi.gov.in/website-policy.html) before reusing source material.
- A missing or ambiguous match, an unsupported layout, an inaccessible document or totals that do not reconcile can leave gaps. The app still supports reviewed private figures. Public filing contents stay out of Groq. Existing private excerpt review requires opt-in.

## Sources, missing data and corrections

- [The IPO List (theipolist.in)](https://theipolist.in/ipo-data) supplies the catalog, bidding calendar, lots, bands, subscription series and prospectus links. The provider can infer board from lot value.
- [ipos.markets](https://ipos.markets/data) publishes an [issue index and per-offer summaries](https://ipos.markets/api-docs) with additional terms, dated demand, document links and available anchor totals. Undated RHP summaries appear separately from checked annual figures. The optional live cross-check uses the symbol and board.
- [IPO agent by Kredfit](https://ipoagent.kredfit.com/ipo-data) annual data under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) is filtered to exchange opening pairs and normalized for comparisons. The app computes returns and percentiles. It checks the license and schema on refresh.
- The app retrieves permitted structured disclosures and links to official filings. It does not crawl restricted exchange sites. For missing information, open **Data sources**, obtain an authorized text-based PDF and use **Add verified filings or figures**. Confirm the table, full fiscal year, units and basis. Scans and unusual labels may require manual CSV entry. For anchor PDFs verify the extracted CSV, combine entries by institution, tag domestic mutual funds and foreign institutions and reimport the full allocation. The largest investor's share uses the supplied total. Missing categories remain unknown.
- **Add or correct an IPO** includes CSV templates. Use ISO dates, numeric amounts, timezone-qualified timestamps and consistent company, board and opening date identifiers. For historical imports use actual historical issue and listing-open prices, `Mainboard`, a source and, for additional pre-bid characteristics, `published` and `decision` timestamps. Use decimal fractions for fresh share, percentage points for growth and multiples for QIB. Private fields stay in session memory. Clearing session data removes the session's records.
- Public responses use SQLite, timestamped snapshots, bounded retries and a two-minute refresh cooldown. The historical profile cache retains publicly observed sector, industry, profit sign, revenue growth, P/E and eligible closing-day QIB readings through 14:00 IST when available. It only captures data while the app runs. Failed refreshes can reuse cached observations with original times. The displayed snapshot time need not equal the time of every underlying value.

| Environment setting | Default | Purpose |
|---|---|---|
| IPO_LOOKBACK_MONTHS | 24 | Historical window, 1–60 months |
| IPO_MIN_COMPARABLES | 8 | Minimum group size, 2–100 |
| IPO_ENABLE_PUBLIC_FEEDS | 1 | Set to 0 for manual and CSV only |
| IPO_ENABLE_IPOS_MARKETS | 0 | Set to 1 for the additional live subscription endpoint |
| IPO_REFRESH_MINUTES | 60 | Public cache lifetime, minimum 15 minutes |
| IPO_CACHE_PATH | data/public.sqlite3 | Writable public cache path |

## Verification and archive

Run the complete suite in a development environment with Python 3.11.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -v
```

The active runtime uses the root `requirements.txt`. Development dependencies also support preserved tests. The previous entry point, documentation and dependency list are under [archive](archive/README.md). The older ML tools, `agents/ml_tools.py`, `ui/ml_pages.py` and legacy services remain in their original locations. The market backtest runs independently of the older training workflow. Local artifacts in `models/`, `reports/` and `data/` remain ignored by Git.
