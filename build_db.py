"""
Rebuild fuel.db from the data/prices/*.csv.gz files and stations.csv.

Run after a fresh clone or whenever you need the SQLite database locally
(e.g. for analysis.sql queries, backtest.py, alert.py).

fuel.db is in .gitignore — it is never committed.

Usage: python build_db.py
"""

import glob
import os
import sqlite3
import pandas as pd

DATA_DIR = "data/prices"
DB_PATH = "fuel.db"


def load_all_prices(data_dir=DATA_DIR):
    files = sorted(glob.glob(os.path.join(data_dir, "*.csv.gz")))
    if not files:
        raise FileNotFoundError(f"No price files found in {data_dir}/")
    dfs = []
    for f in files:
        dfs.append(pd.read_csv(f, compression="gzip"))
    return pd.concat(dfs, ignore_index=True)


def main():
    print("Loading price files ...")
    prices = load_all_prices()
    print(f"  {len(prices):,} price rows")

    if os.path.exists("stations.csv"):
        stations = pd.read_csv("stations.csv")
        print(f"  {len(stations):,} station rows")
    else:
        stations = None
        print("  stations.csv not found — stations table will be empty")

    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
        print(f"Removed old {DB_PATH}")

    con = sqlite3.connect(DB_PATH)

    # Prices table
    prices.to_sql("prices", con, if_exists="replace", index=False)
    con.execute("CREATE INDEX IF NOT EXISTS idx_prices_fueltype ON prices(fueltype)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_prices_pull_time ON prices(pull_time)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_prices_stationcode ON prices(stationcode)")

    # Stations table
    if stations is not None:
        stations.to_sql("stations", con, if_exists="replace", index=False)
        con.execute("CREATE INDEX IF NOT EXISTS idx_stations_code ON stations(stationcode)")

    con.commit()
    con.close()

    size_mb = os.path.getsize(DB_PATH) / 1024 / 1024
    print(f"\nBuilt {DB_PATH} ({size_mb:.1f} MB)")
    print("Run analysis.sql queries against it with: sqlite3 fuel.db < analysis.sql")


if __name__ == "__main__":
    main()
