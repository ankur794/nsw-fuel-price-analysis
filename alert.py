"""
Checks whether E10 prices are currently near the bottom of the price cycle,
and sends an email alert if they are. Meant to run on a schedule (cron),
alongside the existing collector.

Setup:
1. pip install python-dotenv  (if not already installed)
2. Add to your .env file:
     ALERT_EMAIL_FROM=your_gmail_address@gmail.com
     ALERT_EMAIL_TO=where_you_want_the_alert_sent@gmail.com
     ALERT_EMAIL_APP_PASSWORD=your_gmail_app_password
   (Gmail requires an "app password", not your normal password.
    Generate one at myaccount.google.com/apppasswords)
3. Test it once manually: python3 alert.py
4. Once it works, add a cron line to run it daily, e.g. at 9am:
     0 9 * * * cd /Users/ankurbajaj/Desktop/fuel-price-project && python3 alert.py
"""

import sqlite3
import smtplib
from email.mime.text import MIMEText
import os
from dotenv import load_dotenv

load_dotenv()

DB_PATH = "fuel.db"
FUEL_TYPE = "E10"
TROUGH_THRESHOLD_PCT = 15  # alert when within this % of the recent low

EMAIL_FROM = os.getenv("ALERT_EMAIL_FROM")
EMAIL_TO = os.getenv("ALERT_EMAIL_TO")
EMAIL_APP_PASSWORD = os.getenv("ALERT_EMAIL_APP_PASSWORD")


def get_recent_prices(days: int = 21):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute(
        """
        SELECT DATE(pull_time) AS day, AVG(CAST(price AS REAL)) AS avg_price
        FROM prices
        WHERE fueltype = ?
          AND price IS NOT NULL
          AND CAST(price AS REAL) > 0
          AND DATE(pull_time) >= DATE('now', ?)
        GROUP BY DATE(pull_time)
        ORDER BY day
        """,
        (FUEL_TYPE, f"-{days} days"),
    )
    rows = cur.fetchall()
    con.close()
    return rows


def check_trough(rows):
    if len(rows) < 5:
        print("Not enough recent data to check the cycle yet.")
        return None

    prices = [r[1] for r in rows]
    latest_price = prices[-1]
    latest_day = rows[-1][0]
    recent_low = min(prices)
    recent_high = max(prices)

    cycle_range = recent_high - recent_low
    if cycle_range == 0:
        return None

    position_in_cycle = (latest_price - recent_low) / cycle_range * 100

    print(f"Latest ({latest_day}): {latest_price:.1f} c/L")
    print(f"Recent low: {recent_low:.1f} c/L, recent high: {recent_high:.1f} c/L")
    print(f"Currently {position_in_cycle:.0f}% of the way up from the recent low.")

    if position_in_cycle <= TROUGH_THRESHOLD_PCT:
        return {
            "latest_price": latest_price,
            "latest_day": latest_day,
            "recent_low": recent_low,
            "position_pct": position_in_cycle,
        }
    return None


def send_alert(info: dict):
    if not (EMAIL_FROM and EMAIL_TO and EMAIL_APP_PASSWORD):
        print("Email not configured (missing .env values), skipping send.")
        print(f"Would have alerted: price near trough, {info['latest_price']:.1f} c/L")
        return

    body = (
        f"E10 fuel prices look close to the bottom of the cycle.\n\n"
        f"Latest price ({info['latest_day']}): {info['latest_price']:.1f} c/L\n"
        f"Recent cycle low: {info['recent_low']:.1f} c/L\n"
        f"Currently {info['position_pct']:.0f}% up from that low.\n\n"
        f"Might be a good time to fill up.\n\n"
        f"— NSW Fuel Price Analysis (automated alert)"
    )
    msg = MIMEText(body)
    msg["Subject"] = "Fuel price alert: near cycle low"
    msg["From"] = EMAIL_FROM
    msg["To"] = EMAIL_TO

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(EMAIL_FROM, EMAIL_APP_PASSWORD)
        server.send_message(msg)

    print("Alert email sent.")


def main():
    rows = get_recent_prices()
    trough_info = check_trough(rows)
    if trough_info:
        send_alert(trough_info)
    else:
        print("Not near a trough right now. No alert sent.")


if __name__ == "__main__":
    main()
