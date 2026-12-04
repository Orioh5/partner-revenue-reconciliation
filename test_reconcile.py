#!/usr/bin/env python3
"""Unit tests for data cleaning, SQL gap calculation, and alert flag logic."""

from __future__ import annotations

import sqlite3
import unittest

from reconcile import (
    build_alerts,
    classify_gap,
    clean_partner_row,
    date_from_timestamp,
    normalize_partner,
    normalize_revenue,
    query_daily_gaps,
)


class TestCleaning(unittest.TestCase):
    def test_normalize_partner_aliases(self) -> None:
        self.assertEqual(normalize_partner("magnite inc."), "Magnite")
        self.assertEqual(normalize_partner("MGNI"), "Magnite")
        self.assertEqual(normalize_partner("  Magnite  "), "Magnite")
        self.assertEqual(normalize_partner("PubMatic"), "PubMatic")

    def test_normalize_revenue_pubmatic_cents(self) -> None:
        self.assertAlmostEqual(normalize_revenue("PubMatic", 10545), 105.45)
        self.assertAlmostEqual(normalize_revenue("OpenX", 292.74), 292.74)

    def test_date_from_timestamp_israel_timezone_and_dst(self) -> None:
        # Before DST ends (UTC+3): 21:34 UTC on Oct 17 is 00:34 on Oct 18 in Israel.
        self.assertEqual(date_from_timestamp("2026-10-17T21:34:18Z"), "2026-10-18")
        # After DST ends (UTC+2): 22:15 UTC on Oct 25 is 00:15 on Oct 26 in Israel.
        self.assertEqual(date_from_timestamp("2026-10-25T22:15:00Z"), "2026-10-26")

    def test_clean_partner_row_combines_rules(self) -> None:
        raw_row = {
            "partner": "magnite inc.",
            "bundle": " com.games.arcade ",
            "revenue": 190.65,
            "timestamp": "2026-10-17T21:38:26Z",
        }
        self.assertEqual(
            clean_partner_row(raw_row),
            {
                "date": "2026-10-18",
                "partner": "Magnite",
                "bundle": "com.games.arcade",
                "revenue": 190.65,
            },
        )


class TestFlagLogic(unittest.TestCase):
    def test_classify_gap_statuses(self) -> None:
        self.assertEqual(
            classify_gap({"partner_missing": 1, "gap_pct": None}),
            "MISSING",
        )
        # Partner explicitly reported 0 revenue -> gap alert, not missing.
        self.assertEqual(
            classify_gap({"partner_missing": 0, "gap_pct": -100.0}),
            "ALERT",
        )
        # Over 10% gap (positive or negative) -> ALERT.
        self.assertEqual(
            classify_gap({"partner_missing": 0, "gap_pct": -16.78}),
            "ALERT",
        )
        self.assertEqual(
            classify_gap({"partner_missing": 0, "gap_pct": 10.01}),
            "ALERT",
        )
        # At or within 10% threshold -> OK.
        self.assertEqual(
            classify_gap({"partner_missing": 0, "gap_pct": 10.0}),
            "OK",
        )
        self.assertEqual(
            classify_gap({"partner_missing": 0, "gap_pct": -1.05}),
            "OK",
        )

    def test_sql_treats_missing_partner_as_null_not_zero(self) -> None:
        conn = sqlite3.connect(":memory:")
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
            INSERT INTO server_revenue VALUES
                ('2026-10-31', 'OpenX', 'com.news.daily', 100.0),
                ('2026-10-31', 'Sovrn', 'com.sports.live', 200.0),
                ('2026-10-31', 'ZeroPartner', 'com.weather.app', 50.0);
            INSERT INTO partner_revenue VALUES
                ('2026-10-31', 'Sovrn', 'com.sports.live', 170.0),
                ('2026-10-31', 'ZeroPartner', 'com.weather.app', 0.0);
            """
        )

        gaps = {row["partner"]: row for row in query_daily_gaps(conn)}

        # Missing partner has NULL figures and partner_missing = 1.
        self.assertEqual(gaps["OpenX"]["partner_missing"], 1)
        self.assertIsNone(gaps["OpenX"]["partner_revenue"])
        self.assertIsNone(gaps["OpenX"]["gap"])
        self.assertIsNone(gaps["OpenX"]["gap_pct"])

        # Partner that sent 0.0 is NOT marked missing.
        self.assertEqual(gaps["ZeroPartner"]["partner_missing"], 0)
        self.assertEqual(gaps["ZeroPartner"]["partner_revenue"], 0.0)
        self.assertEqual(gaps["ZeroPartner"]["gap_pct"], -100.0)

        # Alerts distinguish MISSING from GAP > 10%.
        alerts = build_alerts(list(gaps.values()), "2026-10-31")
        self.assertEqual(len(alerts), 3)
        self.assertTrue(any("[MISSING] OpenX" in a for a in alerts))
        self.assertTrue(any("[GAP > 10%] Sovrn" in a for a in alerts))
        self.assertTrue(any("[GAP > 10%] ZeroPartner" in a for a in alerts))


if __name__ == "__main__":
    unittest.main()
