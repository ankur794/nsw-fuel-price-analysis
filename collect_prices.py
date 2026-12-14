import requests
import base64
import csv
import os
import glob
import gzip
import io
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()
API_KEY = os.getenv("API_KEY")
API_SECRET = os.getenv("API_SECRET")

DATA_DIR = "data/prices"


def get_access_token():
    auth_url = "https://api.onegov.nsw.gov.au/oauth/client_credential/accesstoken?grant_type=client_credentials"
    credentials = f"{API_KEY}:{API_SECRET}"
    encoded = base64.b64encode(credentials.encode()).decode()
    r = requests.get(auth_url, headers={"Authorization": f"Basic {encoded}"})
    return r.json()["access_token"]


def fetch_prices(token):
    url = "https://api.onegov.nsw.gov.au/FuelPriceCheck/v2/fuel/prices"
    now = datetime.now().strftime("%d/%m/%Y %I:%M:%S %p")
    headers = {
        "Authorization": f"Bearer {token}",
        "apikey": API_KEY,
        "transactionid": "collect001",
        "requesttimestamp": now,
    }
    return requests.get(url, headers=headers).json()


def load_known_keys():
    """Return set of (stationcode, fueltype, lastupdated) already stored."""
    keys = set()
    for f in sorted(glob.glob(os.path.join(DATA_DIR, "*.csv.gz"))):
        with gzip.open(f, "rt", newline="") as gz:
            reader = csv.DictReader(gz)
            for row in reader:
                keys.add((int(row["stationcode"]), row["fueltype"], row["lastupdated"]))
    return keys


def save_prices(data, known_keys):
    """
    Save only price records whose (stationcode, fueltype, lastupdated) hasn't
    been stored before. Appends to data/prices/YYYY-MM.csv.gz for the current month.
    Returns count of new rows written.
    """
    pull_time = datetime.now().strftime("%Y-%m-%dT%H:%M:%S.%f")
    month = datetime.now().strftime("%Y-%m")

    os.makedirs(DATA_DIR, exist_ok=True)
    out_path = os.path.join(DATA_DIR, f"{month}.csv.gz")

    new_rows = []
    for e in data.get("prices", []):
        stationcode = e.get("stationcode")
        fueltype = e.get("fueltype")
        price = e.get("price")
        lastupdated = e.get("lastupdated")  # "dd/mm/yyyy HH:MM:SS"

        if not (stationcode and fueltype and lastupdated):
            continue

        # Normalise lastupdated to datetime string for consistent storage
        try:
            lu_dt = datetime.strptime(lastupdated, "%d/%m/%Y %H:%M:%S")
            lu_str = lu_dt.strftime("%d/%m/%Y %H:%M:%S")
        except ValueError:
            lu_str = lastupdated

        key = (int(stationcode), fueltype, lu_str)
        if key not in known_keys:
            new_rows.append([pull_time, stationcode, fueltype, price, lu_str, "api"])
            known_keys.add(key)

    if not new_rows:
        print("No new price changes — nothing written.")
        return 0

    # Check if file already exists to decide whether to write header
    file_exists = os.path.exists(out_path)
    if file_exists:
        # Read existing content, append new rows, rewrite
        existing = []
        with gzip.open(out_path, "rt", newline="") as gz:
            reader = csv.reader(gz)
            existing = list(reader)
        with gzip.open(out_path, "wt", newline="") as gz:
            w = csv.writer(gz)
            for row in existing:
                w.writerow(row)
            for row in new_rows:
                w.writerow(row)
    else:
        with gzip.open(out_path, "wt", newline="") as gz:
            w = csv.writer(gz)
            w.writerow(["pull_time", "stationcode", "fueltype", "price", "lastupdated", "source"])
            for row in new_rows:
                w.writerow(row)

    print(f"Wrote {len(new_rows)} new price changes to {out_path}")
    return len(new_rows)


def save_stations(data):
    """Station names + coordinates. Overwrite each time (station list rarely changes)."""
    filename = "stations.csv"
    with open(filename, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["stationcode", "name", "address", "latitude", "longitude", "brand"])
        for s in data.get("stations", []):
            loc = s.get("location", {})
            w.writerow([s.get("code"), s.get("name"), s.get("address"),
                        loc.get("latitude"), loc.get("longitude"), s.get("brand")])
    print(f"Saved {len(data.get('stations', []))} stations")


if __name__ == "__main__":
    token = get_access_token()
    data = fetch_prices(token)
    known_keys = load_known_keys()
    print(f"Known keys loaded: {len(known_keys):,}")
    save_prices(data, known_keys)
    save_stations(data)
