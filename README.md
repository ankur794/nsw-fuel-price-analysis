# NSW Fuel Price Analysis

Tracking petrol price cycles across New South Wales with live government data, from raw API through SQL analysis to two deployed dashboards and an automated alert that runs on its own.

**Live app:** https://nsw-fuel-price-analysis.streamlit.app
**Tableau dashboard:** https://public.tableau.com/views/NSWFuelProject/Dashboard1

---

## The idea

I work at an Ampol service station. Behind the counter you start to notice that fuel prices aren't random. They climb for a week or two, hit a peak, then crash almost overnight, and the cycle repeats. I wanted to know if the data actually proved the pattern I was watching every shift, so I built a pipeline to find out.

---

## What it does

An automated collector pulls live prices from every NSW station on a schedule and builds a price history over time. From that data, the project:

- maps out the full price cycle and forecasts where prices head next
- compares fuel grades and brands
- plots every station on a live map, coloured by price
- lets anyone find the cheapest fuel near them by suburb, postcode, or their actual location
- checks the cycle every morning on its own and emails an alert when prices are near the bottom

Collection runs unattended every few hours, so the dataset keeps growing.

**Data:** NSW Government FuelCheck API, 3,284 stations, 10 fuel types, 192,479 unique price-change records and counting.

---

## What the data showed

The cycle is real, and it's market-wide. Every fuel grade moves in step, which rules out random station-level noise.

![Price cycle](e10_price_cycle.png)

Regular unleaded swings around **27 c/L** from the bottom of the cycle to the peak, diesel moves the most, and premium grades hold a steady margin above regular the whole way through.

![All fuel grades](price_by_fueltype.png)

---

## Data collection

Collection runs automatically via GitHub Actions every 3 hours (`cron: '0 */3 * * *'`), no laptop required.

**Collection window:**
- **Start:** 23 Jul 2026 (first API collection via Mac cron)
- **Last Mac run:** 11 Oct 2026 11:54 AEST (Mac cron stopped when GitHub Actions billing was fixed)
- **Gap:** 11 Oct 2026 to 14 Dec 2026 — no data collected during this period
- **GitHub Actions restart:** 14 Dec 2026 (this commit)

**Gap handling:** No historical data was fabricated. The NSW Open Data portal publishes monthly historical fuel price files (https://data.nsw.gov.au/data/dataset/fuel-check), but its CKAN API was unreachable when this was written. `backfill.py` will automatically download and merge those files if they become accessible — run `python backfill.py` to retry.

**Storage design:** Data is stored as deduplicated monthly compressed files in `data/prices/YYYY-MM.csv.gz`. Each file contains only price-*change* events — a row is written the first time a station reports a new (stationcode, fueltype, lastupdated) combination. Unchanged prices are not re-saved on every collection run.

| File | Rows | Size |
|------|------|------|
| data/prices/2026-07.csv.gz | 52,063 | 312 KB |
| data/prices/2026-08.csv.gz | 81,937 | 500 KB |
| data/prices/2026-09.csv.gz | 43,828 | 283 KB |
| data/prices/2026-10.csv.gz | 14,651 | 100 KB |

The original `fuel_prices_history.csv` contained 708,180 rows; 72.8% were exact duplicates of an earlier snapshot. After deduplication, the same information compresses to ~1.2 MB total.

Each row has a `source` column (`"api"` for live-collected data, `"historical"` for any data backfilled from the open data portal).

`fuel.db` is not committed to the repository. Build it locally with `python build_db.py` before running `analysis.sql`, `backtest.py`, or `alert.py`.

**Note on GitHub Actions scheduling:** GitHub disables scheduled workflows on public repositories after 60 days of repository inactivity. Because the data collection workflow commits new files on every successful run, those commits count as repository activity and keep the workflow alive automatically.

---

## Forecasting, backtested honestly

Spotting the cycle was only half of it. I wanted a model that actually adds value, not just a chart that looks right, so every result here is measured against a naive baseline: assume tomorrow's price equals today's. Anything that can't beat that consistently isn't worth using.

The first version of this project tested one model against one held-out window and reported a 16% improvement over baseline. That result was real, but it only proved the model worked on one slice of data. So I went back and backtested it properly, sliding a window through every day in the full dataset, refitting the model fresh each time, and checking each forecast against what actually happened next.

| Test | Result |
|------|--------|
| Original single-window test | Linear trend beat baseline by 16% |
| Full backtest, 13 folds across the entire dataset | Naive baseline beat linear trend in 12 of 13 folds |

The honest answer is the second one. A straight-line model can't see a sharp crash coming, so it consistently lags a step behind every sudden turn in the cycle, while a naive "tomorrow equals today" guess barely gets hurt by a single sharp move because it never tries to predict one. Tested properly across the whole window, short-term fuel prices behave more like a random walk with occasional sharp breaks than something a simple trend line can reliably predict.

I'm reporting this instead of the flattering first result because it's the true one, and because the failure itself is the more interesting finding. It says something specific about why naive persistence models are hard to beat in this kind of data, not just that one model happened to score well once.

---

## SQL

The full analysis also lives as SQL, run directly against a SQLite database of the same records, so the findings aren't locked to one language or one notebook.

- Brand-level pricing built with JOINs and GROUP BY across prices and stations
- Cycle turning points detected automatically with a LAG() window function, comparing each day's movement to the day before to flag real peaks and crashes without any manual chart-reading
- A clean export view feeding the Tableau dashboard, with suburb, state, and postcode parsed out as separate fields

`analysis.sql` has the full set of queries, runnable directly against `fuel.db`.

---

## Two dashboards, two purposes

**Streamlit** is the interactive one. Filter by fuel type, explore the live map, and find the cheapest station near you by suburb, postcode, or GPS location. It reads from the live dataset, so it stays current as collection continues.

**Tableau** is the SQL-backed one, built to be readable at a glance: the price cycle, a ranked brand comparison, and a map of every station coloured by price. It runs off a database export rather than a live feed, so it's a periodic snapshot rather than real time.

The Streamlit app is organised into four tabs:

- **Price Cycle**, the cycle, the 7-day forecast, and the honest model comparison
- **By Brand**, which brands run cheapest and priciest, and the gap between them
- **Live Map**, every station on a dark interactive map, coloured by price, with brand, address, price and last-updated time on each point
- **Find Fuel**, cheapest fuel near you by suburb, postcode, or GPS location, sorted by price and distance

A "should I fill up now?" indicator sits up top, reading where the current price sits in the cycle and giving a straight verdict.

---

## Automated alerts

`alert.py` runs daily on a schedule and does the one thing a dashboard can't: it comes to you. It reads the last three weeks of collected prices, works out where the current price sits between the recent low and the recent high, and if it's within 15% of the bottom of the cycle, it sends an email flagging that it's a good time to fill up. If prices are anywhere else in the cycle, it stays quiet.

Thresholds and lookback window are configurable at the top of the script. Credentials live in a local `.env` file that's excluded from version control.

---

## How it works

`collect_prices.py` authenticates with the FuelCheck OAuth endpoint, pulls current prices and station details for every station, writes only new price-change events to `data/prices/YYYY-MM.csv.gz`, and runs automatically via GitHub Actions every 3 hours. The notebook cleans the data, builds the charts, and fits the forecasts. `backtest.py` runs the walk-forward backtest behind the forecasting results above. `build_db.py` rebuilds `fuel.db` from the monthly files; `analysis.sql` then runs against that database. `alert.py` handles the daily trough check and email notification. The dashboard reads directly from `data/prices/` and serves it interactively. `backfill.py` can download historical files from the NSW Open Data portal to fill any collection gaps. API keys and email credentials are kept out of the code in a local `.env` file.

**Built with:** Python, pandas, NumPy, matplotlib, Prophet, Streamlit, Plotly, SQL (SQLite), Tableau, GitHub Actions

---

## Run it yourself

1. Get a free FuelCheck API key at the [NSW API portal](https://api.nsw.gov.au).
2. Add your credentials to a `.env` file:
   ```
   API_KEY=your_key
   API_SECRET=your_secret
   ALERT_EMAIL_FROM=your_email
   ALERT_EMAIL_TO=your_email
   ALERT_EMAIL_APP_PASSWORD=your_app_password
   ```
3. Install dependencies:
   ```
   pip install requests pandas numpy matplotlib prophet streamlit plotly python-dotenv
   ```
4. `python collect_prices.py` to collect data (runs automatically via GitHub Actions, but you can run it manually too).
5. `python build_db.py` to build `fuel.db` locally (needed for `analysis.sql`, `backtest.py`, and `alert.py`).
6. `streamlit run dashboard.py` to launch the app (reads from `data/prices/` directly — no DB needed).
7. `python backtest.py` to reproduce the backtest results.
8. `sqlite3 fuel.db < analysis.sql` to run the SQL analysis directly.
9. `python alert.py` to check the cycle manually, or schedule it daily.
10. `python backfill.py` to attempt downloading historical data for any collection gaps.

---

## Next steps

Making the Streamlit app pull live from the FuelCheck API on load so the data stays current with no manual refresh, then testing whether a model built specifically to detect the crash point, rather than a general trend line, can do what both the linear and seasonal models failed to.

---

*Built by Ankur Bajaj, Computer Science (Data Science) student at Deakin University, and someone who's watched these prices from behind the counter.*
