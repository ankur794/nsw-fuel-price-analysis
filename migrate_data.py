"""
One-time migration: convert fuel_prices_history.csv to deduplicated monthly
compressed files in data/prices/YYYY-MM.csv.gz.

Dedup key: (stationcode, fueltype, lastupdated)
Keep the first pull_time for each unique combination.
Adds a source column ("api") for all migrated rows.

Run once: python migrate_data.py
"""

import os
import pandas as pd

SRC = "fuel_prices_history.csv"
OUT_DIR = "data/prices"


def main():
    if not os.path.exists(SRC):
        print(f"{SRC} not found — nothing to migrate.")
        return

    print(f"Reading {SRC} ...")
    df = pd.read_csv(SRC, dtype={"stationcode": int, "price": float})
    print(f"  Raw rows: {len(df):,}")

    # Parse pull_time
    df["pull_time"] = pd.to_datetime(df["pull_time"])

    # Deduplicate: keep first observation of each (stationcode, fueltype, lastupdated)
    df = df.sort_values("pull_time")
    df = df.drop_duplicates(subset=["stationcode", "fueltype", "lastupdated"], keep="first")
    print(f"  After dedup: {len(df):,} rows ({100*(1-len(df)/708180):.1f}% reduction)")

    # Add source column
    df["source"] = "api"

    # Assign month bucket from pull_time
    df["_month"] = df["pull_time"].dt.to_period("M").astype(str)

    os.makedirs(OUT_DIR, exist_ok=True)

    total_written = 0
    for month, group in df.groupby("_month"):
        out_cols = ["pull_time", "stationcode", "fueltype", "price", "lastupdated", "source"]
        chunk = group[out_cols].copy()
        # Store pull_time as ISO string for consistent parsing
        chunk["pull_time"] = chunk["pull_time"].dt.strftime("%Y-%m-%dT%H:%M:%S.%f")
        out_path = os.path.join(OUT_DIR, f"{month}.csv.gz")
        chunk.to_csv(out_path, index=False, compression="gzip")
        size_kb = os.path.getsize(out_path) / 1024
        print(f"  {out_path}: {len(chunk):,} rows, {size_kb:.1f} KB")
        total_written += len(chunk)

    print(f"\nMigration complete. Total rows written: {total_written:,}")
    print(f"Files in {OUT_DIR}/:")
    for f in sorted(os.listdir(OUT_DIR)):
        p = os.path.join(OUT_DIR, f)
        print(f"  {f}  {os.path.getsize(p)/1024:.1f} KB")


if __name__ == "__main__":
    main()
