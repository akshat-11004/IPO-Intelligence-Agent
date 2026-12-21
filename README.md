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

## How the range works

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

## Sources, missing data and corrections

- [The IPO List (theipolist.in)](https://theipolist.in/ipo-data) supplies the catalog, bidding calendar, lots, bands, subscription series and prospectus links. The provider can infer board from lot value.
- [ipos.markets](https://ipos.markets/data) publishes an [issue index and per-offer summaries](https://ipos.markets/api-docs) with additional terms, dated demand, document links and available anchor totals. Undated RHP summaries appear separately from checked annual figures. The optional live cross-check uses the symbol and board.
- [IPO agent by Kredfit](https://ipoagent.kredfit.com/ipo-data) annual data under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) is filtered to exchange opening pairs and normalized for comparisons. The app computes returns and percentiles. It checks the license and schema on refresh.
- The app retrieves permitted structured disclosures and links to official filings. It does not crawl restricted exchange sites. For missing information, open **Data sources**, obtain an authorized text-based PDF and use **Add verified filings or figures**. Confirm the table, full fiscal year, units and basis. Scans and unusual labels may require manual CSV entry. For anchor PDFs verify the extracted CSV, combine entries by institution, tag domestic mutual funds and foreign institutions and reimport the full allocation. The largest investor's share uses the supplied total. Missing categories remain unknown.
- **Add or correct an IPO** includes CSV templates. Use ISO dates, numeric amounts, timezone-qualified timestamps and consistent company, board and opening date identifiers. For historical imports use actual historical issue and listing-open prices, `Mainboard`, a source and, for additional pre-bid characteristics, `published` and `decision` timestamps. Use decimal fractions for fresh share, percentage points for growth and multiples for QIB. Private fields stay in session memory. Clearing session data removes the session's records.
- Public responses use SQLite, timestamped snapshots, bounded retries and a two-minute refresh cooldown. The historical profile cache retains publicly observed sector, industry and eligible closing-day QIB readings through 14:00 IST when available. It only captures data while the app runs. Failed refreshes can reuse cached observations with original times. The displayed snapshot time need not equal the time of every underlying value.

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

The active runtime uses the root `requirements.txt`. Development dependencies also support preserved tests. The previous entry point, documentation and dependency list are under [archive](archive/README.md). The isolated `ml/` package, `agents/ml_tools.py`, `ui/ml_pages.py` and legacy services remain in their original locations. No standalone backtesting engine existed. Local artifacts in `models/`, `reports/` and `data/` remain ignored by Git.
