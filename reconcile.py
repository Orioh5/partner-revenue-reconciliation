#!/usr/bin/env python3
"""Pull partner reports, load them next to the server CSV, and print daily gaps.

Requires the mock API to be running (see README).
"""

from __future__ import annotations

import csv
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

API_BASE = os.environ.get("API_BASE", "http://127.0.0.1:8000")
ROOT = Path(__file__).resolve().parent
SERVER_CSV = ROOT / "data" / "server_revenue.csv"
RAW_DIR = ROOT / "raw"
DB_PATH = ROOT / "reconcile.db"
THRESHOLD = 0.10

# Canonical partner names for known partner API aliases (matched case-insensitively).
PARTNER_ALIASES = {
    "magnite": "Magnite",
    "magnite inc.": "Magnite",
    "mgni": "Magnite",
}

# Partners that report revenue in cents instead of dollars.
CENTS_PARTNERS = {"PubMatic"}


def date_from_timestamp(timestamp: str) -> str:
    dt = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    local = dt.astimezone(ZoneInfo("Asia/Jerusalem"))
    return local.date().isoformat()


def normalize_partner(name: str) -> str:
    cleaned = name.strip()
    return PARTNER_ALIASES.get(cleaned.lower(), cleaned)


def normalize_revenue(partner: str, revenue: float | int | str) -> float:
    amount = float(revenue)
    if partner in CENTS_PARTNERS:
        amount /= 100.0
    return amount


def clean_server_row(row: dict) -> dict:
    return {
        "date": row["date"].strip(),
        "partner": normalize_partner(row["partner"]),
        "bundle": row["bundle"].strip(),
        "revenue": float(row["revenue"]),
    }


def clean_partner_row(row: dict) -> dict:
    partner = normalize_partner(row["partner"])
    return {
        "date": date_from_timestamp(row["timestamp"]),
        "partner": partner,
        "bundle": row["bundle"].strip(),
        "revenue": normalize_revenue(partner, row["revenue"]),
    }


def each_date(start: str, end: str) -> list[str]:
    days = []
    current = date.fromisoformat(start)
    last = date.fromisoformat(end)
    while current <= last:
        days.append(current.isoformat())
        current += timedelta(days=1)
    return days


def fetch_report(day: str) -> dict:
    url = f"{API_BASE}/report?date={day}"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            body = resp.read()
    except urllib.error.URLError as exc:
        sys.exit(
            f"Could not reach the mock API at {API_BASE}. "
            f"Start it first with: python mock_api/server.py\n({exc})"
        )
    RAW_DIR.mkdir(exist_ok=True)
    (RAW_DIR / f"report_{day}.json").write_bytes(body)
    return json.loads(body.decode("utf-8"))


def load_server_dates() -> list[str]:
    days = set()
    with SERVER_CSV.open() as f:
        for row in csv.DictReader(f):
            days.add(row["date"].strip())
    return sorted(days)


def build_db(server_rows: list[dict], partner_rows: list[dict]) -> sqlite3.Connection:
    if DB_PATH.exists():
        DB_PATH.unlink()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE server_revenue (
            date TEXT NOT NULL,
            partner TEXT NOT NULL,
            bundle TEXT NOT NULL,
            revenue REAL NOT NULL
        );
        CREATE TABLE partner_revenue (
            date TEXT NOT NULL,
            partner TEXT NOT NULL,
            bundle TEXT NOT NULL,
            revenue REAL NOT NULL
        );
        """
    )
    conn.executemany(
        "INSERT INTO server_revenue VALUES (:date, :partner, :bundle, :revenue)",
        server_rows,
    )
    conn.executemany(
        "INSERT INTO partner_revenue VALUES (:date, :partner, :bundle, :revenue)",
        partner_rows,
    )
    conn.commit()
    return conn


def query_daily_gaps(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """
        WITH server_tot AS (
            SELECT date, partner, SUM(revenue) AS server_revenue
            FROM server_revenue
            GROUP BY date, partner
        ),
        partner_tot AS (
            SELECT date, partner, SUM(revenue) AS partner_revenue
            FROM partner_revenue
            GROUP BY date, partner
        )
        SELECT
            s.date,
            s.partner,
            ROUND(s.server_revenue, 2) AS server_revenue,
            CASE
                WHEN p.partner IS NULL THEN NULL
                ELSE ROUND(p.partner_revenue, 2)
            END AS partner_revenue,
            CASE
                WHEN p.partner IS NULL THEN NULL
                ELSE ROUND(p.partner_revenue - s.server_revenue, 2)
            END AS gap,
            CASE
                WHEN p.partner IS NULL OR s.server_revenue = 0 THEN NULL
                ELSE ROUND(
                    (p.partner_revenue - s.server_revenue)
                    * 100.0 / s.server_revenue,
                    2
                )
            END AS gap_pct,
            CASE WHEN p.partner IS NULL THEN 1 ELSE 0 END AS partner_missing
        FROM server_tot s
        LEFT JOIN partner_tot p
          ON s.date = p.date AND s.partner = p.partner
        ORDER BY s.date, s.partner
        """
    ).fetchall()


def classify_gap(row: dict | sqlite3.Row, threshold: float = THRESHOLD) -> str:
    if row["partner_missing"]:
        return "MISSING"
    gap_pct = row["gap_pct"]
    if gap_pct is not None and abs(gap_pct) / 100.0 > threshold:
        return "ALERT"
    return "OK"


def build_alerts(
    gaps: list[dict | sqlite3.Row],
    target_date: str,
    threshold: float = THRESHOLD,
) -> list[str]:
    alerts = []
    for row in gaps:
        if row["date"] != target_date:
            continue
        status = classify_gap(row, threshold=threshold)
        if status == "MISSING":
            alerts.append(
                f"  - [MISSING] {row['partner']}: no partner data "
                f"(our revenue: {row['server_revenue']:.2f})"
            )
        elif status == "ALERT":
            alerts.append(
                f"  - [GAP > {threshold:.0%}] {row['partner']}: "
                f"gap {row['gap_pct']:+.2f}% ({row['gap']:+.2f}; "
                f"ours: {row['server_revenue']:.2f}, partner: {row['partner_revenue']:.2f})"
            )
    return alerts


def main() -> None:
    with SERVER_CSV.open() as f:
        server_rows = [clean_server_row(row) for row in csv.DictReader(f)]

    days = load_server_dates()
    fetch_days = each_date(
        (date.fromisoformat(days[0]) - timedelta(days=1)).isoformat(),
        days[-1],
    )
    partner_rows = []
    for day in fetch_days:
        report = fetch_report(day)
        for row in report.get("rows", []):
            partner_rows.append(clean_partner_row(row))

    conn = build_db(server_rows, partner_rows)
    gaps = query_daily_gaps(conn)

    print(
        f"{'date':<12} {'partner':<18} {'server':>10} {'partner':>10} "
        f"{'gap':>10} {'gap %':>8}  status"
    )
    print("-" * 84)
    for row in gaps:
        status = classify_gap(row)
        partner_txt = "N/A" if row["partner_revenue"] is None else f"{row['partner_revenue']:.2f}"
        gap_txt = "N/A" if row["gap"] is None else f"{row['gap']:+.2f}"
        gap_pct_txt = "N/A" if row["gap_pct"] is None else f"{row['gap_pct']:+.2f}%"
        print(
            f"{row['date']:<12} {row['partner']:<18} {row['server_revenue']:>10.2f} "
            f"{partner_txt:>10} {gap_txt:>10} {gap_pct_txt:>8}  {status}"
        )

    yesterday = days[-1]
    print()
    print(f"Alerts for {yesterday} (threshold {THRESHOLD:.0%}):")
    alerts = build_alerts(gaps, yesterday)
    if alerts:
        for line in alerts:
            print(line)
    else:
        print("  (none)")

    print()
    print(f"Raw responses saved under {RAW_DIR}/")
    print(f"Database written to {DB_PATH}")


if __name__ == "__main__":
    main()
