"""
Attempt to backfill the Oct 2026 – Dec 2026 gap from NSW Open Data monthly files.

The NSW Government publishes monthly historical fuel price CSVs at:
  https://data.nsw.gov.au/data/dataset/fuel-check

This script queries the CKAN resource list for that dataset, finds any files
covering the gap period, downloads them, converts them to our schema, and
merges them into the data/prices/ monthly files.

Backfilled rows are marked with source="historical" so they can be distinguished
from rows collected via the live API.

If the files are not available (e.g. not yet published), the script says so and
exits without writing anything. No data is fabricated.

Usage: python backfill.py
"""

import os
import io
import gzip
import csv
import requests
import pandas as pd
from datetime import datetime

DATA_DIR = "data/prices"
CKAN_API = "https://data.nsw.gov.au/api/3/action/package_show?id=fuel-check"
# Gap: last day we collected via API was 2026-10-11; today is 2026-12-14.
GAP_START = "2026-10"  # already have Oct data up to the 11th, but partial
GAP_MONTHS = ["2026-10", "2026-11", "2026-12"]


def load_known_keys():
    """Return set of (stationcode, fueltype, lastupdated) already stored."""
    keys = set()
    for fname in sorted(os.listdir(DATA_DIR)):
        if not fname.endswith(".csv.gz"):
            continue
        fpath = os.path.join(DATA_DIR, fname)
        with gzip.open(fpath, "rt", newline="") as gz:
            reader = csv.DictReader(gz)
            for row in reader:
                keys.add((int(row["stationcode"]), row["fueltype"], row["lastupdated"]))
    return keys


def get_historical_resource_urls():
    """
    Query the NSW Open Data CKAN API and return a dict of {YYYY-MM: url}
    for any monthly historical files covering our gap period.
    """
    print(f"Querying NSW Open Data API: {CKAN_API}")
    try:
        resp = requests.get(CKAN_API, timeout=15)
        resp.raise_for_status()
    except Exception as e:
        print(f"  Could not reach NSW Open Data API: {e}")
        return {}

    data = resp.json()
    if not data.get("success"):
        print("  API returned success=false")
        return {}

    resources = data.get("result", {}).get("resources", [])
    print(f"  Found {len(resources)} resources in the dataset")

    urls = {}
    for r in resources:
        name = r.get("name", "")
        url = r.get("url", "")
        # Match names like "Service Station Price History October 2026" or "2026-10"
        for month in GAP_MONTHS:
            year, mo = month.split("-")
            # Various name patterns used by the publisher
            month_names = {
                "01": "january", "02": "february", "03": "march",
                "04": "april", "05": "may", "06": "june",
                "07": "july", "08": "august", "09": "september",
                "10": "october", "11": "november", "12": "december",
            }
            month_name = month_names[mo]
            name_lower = name.lower()
            if (month in name_lower or
                    (month_name in name_lower and year in name_lower)):
                urls[month] = url
                print(f"  Found resource for {month}: {name} -> {url[:80]}")

    return urls


def convert_historical_csv(raw_df, month):
    """
    Convert a historical CSV (ServiceStationName, Address, Suburb, Postcode,
    Brand, FuelCode, PriceUpdatedDate, Price) to our schema.

    Returns a DataFrame with columns:
      pull_time, stationcode, fueltype, price, lastupdated, source
    """
    # Normalise column names
    raw_df.columns = [c.strip().lower().replace(" ", "_") for c in raw_df.columns]

    # Historical files don't have stationcode — we need to match by name+address.
    # Load our stations.csv to get the lookup.
    if not os.path.exists("stations.csv"):
        print("  stations.csv not found — cannot map station names to codes. Skipping.")
        return None

    stations = pd.read_csv("stations.csv")
    # Normalise for matching
    stations["_key"] = (stations["name"].str.strip().str.lower() + "|" +
                        stations["address"].str.strip().str.lower())
    code_map = dict(zip(stations["_key"], stations["stationcode"]))

    # Build key column in historical data
    name_col = next((c for c in raw_df.columns if "name" in c or "station" in c), None)
    addr_col = next((c for c in raw_df.columns if "address" in c or "addr" in c), None)
    fuel_col = next((c for c in raw_df.columns if "fuel" in c or "code" in c), None)
    date_col = next((c for c in raw_df.columns if "date" in c or "updated" in c), None)
    price_col = next((c for c in raw_df.columns if "price" in c), None)

    if not all([name_col, addr_col, fuel_col, date_col, price_col]):
        print(f"  Could not identify required columns. Columns found: {list(raw_df.columns)}")
        return None

    raw_df["_key"] = (raw_df[name_col].str.strip().str.lower() + "|" +
                      raw_df[addr_col].str.strip().str.lower())
    raw_df["stationcode"] = raw_df["_key"].map(code_map)

    # Drop rows where stationcode wasn't matched
    unmatched = raw_df["stationcode"].isna().sum()
    if unmatched > 0:
        print(f"  {unmatched:,} rows could not be matched to a station code and will be skipped")
    raw_df = raw_df[raw_df["stationcode"].notna()].copy()
    raw_df["stationcode"] = raw_df["stationcode"].astype(int)

    # Parse lastupdated — expected format "dd/mm/yyyy HH:MM:SS"
    raw_df["lastupdated"] = pd.to_datetime(
        raw_df[date_col], dayfirst=True, errors="coerce"
    ).dt.strftime("%d/%m/%Y %H:%M:%S")

    raw_df["fueltype"] = raw_df[fuel_col].str.strip()
    raw_df["price"] = pd.to_numeric(raw_df[price_col], errors="coerce")

    # pull_time for backfilled rows = download timestamp
    pull_time = datetime.now().strftime("%Y-%m-%dT%H:%M:%S.%f")
    raw_df["pull_time"] = pull_time
    raw_df["source"] = "historical"

    return raw_df[["pull_time", "stationcode", "fueltype", "price", "lastupdated", "source"]].dropna(
        subset=["stationcode", "fueltype", "lastupdated", "price"]
    )


def append_to_monthly_file(month, new_rows_df):
    """Append new_rows_df to data/prices/{month}.csv.gz, skipping known keys."""
    os.makedirs(DATA_DIR, exist_ok=True)
    out_path = os.path.join(DATA_DIR, f"{month}.csv.gz")

    file_exists = os.path.exists(out_path)
    existing = []
    if file_exists:
        with gzip.open(out_path, "rt", newline="") as gz:
            existing = list(csv.reader(gz))

    rows_to_write = [r for r in new_rows_df.itertuples(index=False)]

    with gzip.open(out_path, "wt", newline="") as gz:
        w = csv.writer(gz)
        if existing:
            for row in existing:
                w.writerow(row)
        else:
            w.writerow(["pull_time", "stationcode", "fueltype", "price", "lastupdated", "source"])
        for r in rows_to_write:
            w.writerow(list(r))

    return len(rows_to_write)


def main():
    if not os.path.isdir(DATA_DIR):
        print(f"data/prices/ directory not found. Run migrate_data.py first.")
        return

    known_keys = load_known_keys()
    print(f"Known keys already stored: {len(known_keys):,}")

    resource_urls = get_historical_resource_urls()

    if not resource_urls:
        print(
            "\nNo historical files found for the gap period (2026-10 to 2026-12).\n"
            "The NSW Open Data portal either has not published them yet, or the\n"
            "dataset URL structure has changed.\n"
            "\nThe gap from 2026-10-11 to the next API collection run is documented\n"
            "in the README. No data has been fabricated."
        )
        return

    total_new = 0
    for month, url in sorted(resource_urls.items()):
        print(f"\nDownloading {month} from {url[:80]} ...")
        try:
            resp = requests.get(url, timeout=60)
            resp.raise_for_status()
        except Exception as e:
            print(f"  Download failed: {e}")
            continue

        try:
            raw_df = pd.read_csv(io.StringIO(resp.text))
        except Exception as e:
            print(f"  Could not parse CSV: {e}")
            continue

        print(f"  Downloaded {len(raw_df):,} rows")

        converted = convert_historical_csv(raw_df, month)
        if converted is None or len(converted) == 0:
            print(f"  No usable rows after conversion")
            continue

        # Filter out already-known keys
        before = len(converted)
        converted = converted[
            ~converted.apply(
                lambda r: (int(r["stationcode"]), r["fueltype"], r["lastupdated"]) in known_keys,
                axis=1,
            )
        ]
        skipped = before - len(converted)
        print(f"  {skipped:,} already known, {len(converted):,} new")

        if len(converted) == 0:
            continue

        written = append_to_monthly_file(month, converted)
        # Update known_keys
        for _, r in converted.iterrows():
            known_keys.add((int(r["stationcode"]), r["fueltype"], r["lastupdated"]))
        total_new += written
        print(f"  Wrote {written:,} rows to data/prices/{month}.csv.gz")

    print(f"\nBackfill complete. Total new rows written: {total_new:,}")


if __name__ == "__main__":
    main()
