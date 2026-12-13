# IPO Intelligence Agent

A free Streamlit dashboard for personal research on Indian IPOs. Phase 1 covers the IPO calendar, offer terms, subscription data, source timestamps and manual data entry. Mainboard is the default view and SME issues have a separate filter.

IPO prices can fall and grey-market premiums are unofficial. Verify key terms and disclosures against official filings before applying. This is a research tool. It does not provide investment advice or execute trades.

## Run locally

Install Python 3.11, then open PowerShell in the repository.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Open `http://localhost:8501`. On macOS or Linux, use `python3.11 -m venv .venv` and replace `.\.venv\Scripts\python.exe` with `./.venv/bin/python`.

## Verify the dashboard

1. Select **Fictional demo** for a deterministic check. The Mainboard filter shows one open issue, one upcoming issue and one recently listed issue. Select **SME** to see Demo Orchid Tools and its ₹144,000 one-lot estimate.
2. Choose **Public and session data** and click **Refresh public data**. Search by company or symbol, then use **View IPO details** to inspect populated fields, missing values and separate observation, publication and retrieval times. Select **Load published issue details** to request day-wise subscription and document links.
3. Choose **Session data only**. Under **Import CSV or add an IPO**, save a manual entry or download the CSV header and fill in a record. Use **All statuses** to find entries with missing dates. Open a fresh browser session to verify that your entry is absent there.
4. Narrow the browser to a phone viewport. The filters, metrics and detail controls remain available. Scroll the table horizontally to see the remaining columns.

Open and upcoming statuses use India calendar dates. The date filter does not know intraday bidding deadlines. Recently listed includes today and the preceding 30 calendar days. The one-lot estimate uses the final issue price when known, otherwise the top of the price band. Confirm the actual application amount and minimum lot requirement with the issuer, especially for SME issues.

## Sources and usage

| Source | Phase 1 use and constraints |
| --- | --- |
| [The IPO List (theipolist.in)](https://theipolist.in/ipo-data) | Default public feed. Its documented JSON catalog and per-IPO JSON are reusable with credit and a source link. The site can infer board from lot value. The catalog provides an overall subscription multiple, while the per-issue feed may provide day-wise QIB, NII, retail, overall subscription and links to prospectuses. Coverage begins in September 2024 according to its documentation. |
| [ipos.markets API](https://ipos.markets/api-docs) | Optional on-demand subscription cross-check for identified exchange symbols. The API documentation describes public use and asks for attribution. The app distinguishes exact multiples, lower bounds and bids-only records. Keep it off by default and review exchange-data rights before enabling it in a shared deployment. |
| [NSE public issues](https://www.nseindia.in/market-data/all-upcoming-issues-ipo) and [NSE terms](https://betanseapi.nseindia.com/static/nse-terms-of-use) | Reference for manual verification. The exchange terms restrict automated collection. |
| [BSE public issue directory identified by SEBI](https://www.sebi.gov.in/Curation_Links_for_Securities_Market_Data.html) | Manual reference. The direct public-issue page could not be verified during research and a permitted automated feed was unconfirmed. |
| [SEBI filings](https://www.sebi.gov.in/filings/public-issues.html) and [issuer IR example](https://www.swiggy.com/corporate/investor-relations/reports-and-publications/) | Primary documents for verification and later financial extraction. Phase 1 opens document links supplied by the catalog. |
| [yfinance](https://ranaroussi.github.io/yfinance/) | Evaluated for a later personal-use market-data adapter. Check Yahoo’s terms before use or redistribution. Phase 1 contains no automated market-price feed. |
| CSV and manual entry | Private session inputs with optional original source link and observation timestamp. Use information you have permission to use. |

The catalog does not supply live GMP, final issue prices, financials, industry, sector, registrar or all issue amounts. A missing value displays as **Unavailable**. Download the CSV header to enter optional fields. Use ISO dates, bare numbers in the named units, subscription multiples as numbers, and timezone-qualified ISO 8601 values for `observed_at`. That timestamp applies to all supplied values in the row. Use distinct rows for separately timed values and give each row consistent issue identifiers to merge them.

Rows merge when a provider identifier matches or when company name or symbol, board, and opening date match unambiguously. Later supplied nonblank fields take precedence and keep their own provenance. Use the original CSV as a record of your inputs. Removing session entries or ending the session clears app-side copies.

## Caching and deployment

Public responses are cached in SQLite at `data/public.sqlite3` by default. Manual refresh obeys a two-minute cooldown per resource. If the provider fails, the dashboard can display the last saved response with its original timestamps. An observation timestamp refers to the underlying value. A dataset snapshot timestamp refers to when the provider built the file. Retrieval refers to when this app received it. A recent snapshot does not establish that its underlying values are recent.

| Environment variable | Default | Purpose |
| --- | --- | --- |
| `IPO_ENABLE_PUBLIC_FEEDS` | `1` | Set to `0` for CSV, manual entry and demo only. |
| `IPO_ENABLE_IPOS_MARKETS` | `0` | Set to `1` to show the on-demand ipos.markets snapshot. |
| `IPO_REFRESH_MINUTES` | `60` | Public-cache lifetime in minutes, minimum 15. |
| `IPO_CACHE_PATH` | `data/public.sqlite3` | Path to a writable public-cache database. |

To deploy on [Streamlit Community Cloud](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy), put the source in your GitHub repository, select `app.py` as the entry point, and choose **Python 3.11** under **Advanced settings**. Community Cloud installs `requirements.txt`. Use string-valued root settings in [Streamlit Secrets](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/secrets-management) for environment overrides. No API key is needed. The cache is expendable and may disappear on restart. Private uploads and manual records stay in session state and are never written to the shared cache. Do not commit private data or secrets.

## Tests and next phases

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

The suite mocks transport for deterministic provider, retry and cache checks and uses Streamlit AppTest for dashboard and session checks. See [implementation status](IMPLEMENTATION_STATUS.md) for coverage. ML training and backtesting commands will be added in Phases 4 and 5 after time-stamped dataset and execution rules are available.
