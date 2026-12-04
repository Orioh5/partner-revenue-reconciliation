# Partner Revenue Reconciliation

Daily revenue reconciliation pipeline comparing ProgrammaticX's internal revenue (`data/server_revenue.csv`) against partner-reported revenue from the local partner reporting API (`mock_api/server.py`), built on the Python starter kit with no third-party dependencies.

## How to Run

Requires **Python 3.10+**. No external packages are needed.

### 1. Start the mock partner API

In Terminal 1, from the project root:

```bash
python3 mock_api/server.py
```

By default, it listens on `http://127.0.0.1:8000` (you can override with `PORT=8080 python3 mock_api/server.py`).

### 2. Run the reconciliation script

In Terminal 2, from the project root:

```bash
python3 reconcile.py
```

If you changed the API port, pass `API_BASE`:

```bash
API_BASE=http://127.0.0.1:8080 python3 reconcile.py
```

The script will:
1. Pull the partner API for every date in `data/server_revenue.csv` plus the day before the first date (`2026-10-17` through `2026-10-31`) and save each raw JSON response unchanged under `raw/`.
2. Clean both datasets and load them into SQLite (`reconcile.db`).
3. Run a SQL query to calculate daily per-partner revenue gaps (amount and percentage) while keeping missing partners distinct from `0`.
4. Print the full daily table and the alerts for the most recent day in the data (`2026-10-31`).

### 3. Run the tests

```bash
python3 -m unittest -v
```

---

## How I Made Sure the Numbers Are Correct

Before trusting the output, I inspected both `data/server_revenue.csv` and the raw API responses (`mock_api/reports.json` / `raw/`) and cross-checked the reconciled results:

1. **Partner name normalization (`Magnite`):**
   - `server_revenue.csv` consistently uses `Magnite` (28 rows).
   - The partner API reports the same partner under three aliases: `Magnite` (9 rows), `magnite inc.` (10 rows), and `MGNI` (9 rows) — totaling 28 rows.
   - Without normalization, `JOIN` on partner name dropped the alias rows, creating false gaps and false `MISSING` alerts (including on `2026-10-31`). Mapping these aliases to `Magnite` fixed all of them.
2. **Currency unit normalization (`PubMatic`):**
   - `PubMatic` values in the partner API are integers ~100x larger than our dollar figures (reported in **cents** instead of dollars, e.g., `10545` vs. `105.45`).
   - Dividing `PubMatic` partner revenue by `100.0` brought every day's gap from ~`+9,800%` down to within `±1.5%`.
3. **Timezone and Daylight Saving Time (`Asia/Jerusalem`):**
   - Partner timestamps are in UTC, while our daily CSV uses Israel local time (`Asia/Jerusalem`).
   - Pulling one day earlier (`2026-10-17`) captures late-UTC records that fall on `2026-10-18` in Israel, and `ZoneInfo("Asia/Jerusalem")` correctly handles the DST transition on `2026-10-25` (where `report_2026-10-24.json` is empty and `report_2026-10-25.json` holds both days' UTC records).
4. **Sanity checks across all 14 days:**
   - **Row counts:** 154 rows in `server_revenue.csv` vs. 152 rows in the partner API — the exact 2-row difference is `OpenX` missing its 2 bundles on `2026-10-31`.
   - **Baseline accuracy:** After cleaning, all 5 partners across `2026-10-18` through `2026-10-30` match within `±1.8%`.
   - **Expected alerts on `2026-10-31` ("yesterday"):**
     - `[MISSING] OpenX`: no partner data (`our revenue: 579.86`).
     - `[GAP > 10%] Sovrn`: `-16.78%` (`-70.00`; ours: `417.08`, partner: `347.08`).

---

## Decisions Made

- **Kept Python + SQLite with standard library only:** Matches the starter kit, requires zero setup, and keeps the project fast and easy to run anywhere.
- **Preserved raw API payloads unchanged:** `fetch_report()` writes the exact response bytes to `raw/report_<date>.json` before any parsing or cleaning, so the pipeline can always be re-run or audited against the original partner responses.
- **Treated missing partners as `NULL` (not `0`) in SQL:** Removed `COALESCE(..., 0)` from the gap query so that when `p.partner IS NULL`, `partner_revenue`, `gap`, and `gap_pct` remain `NULL` (displayed as `N/A`) with `partner_missing = 1`. A partner that explicitly reports `0.00` revenue is still flagged as a `-100%` gap (`ALERT`), not `MISSING`.
- **Aligned table status with alert thresholds:** Extracted `classify_gap()` so both the full daily table and the yesterday alert section use the exact same rules (`MISSING`, `ALERT` when `abs(gap_pct) > 10%`, otherwise `OK`).
- **Sorted dates from CSV & configurable `API_BASE`:** `load_server_dates()` sorts dates instead of assuming the CSV is pre-sorted, and `API_BASE` can be overridden via environment variable.
- **Focused scope:** Kept the implementation strictly aligned with the brief without adding unnecessary CLI flags or extra dependencies.

---

## Part 2 : Feature Proposal: Bundle Level Drill Down on Alerts

- **What I would build:** Whenever a partner triggers a daily alert (`MISSING` or `GAP > 10%`), automatically include a compact per `bundle` breakdown right beneath that partner's alert line showing our revenue, partner revenue, and gap for each app/website.
- **Why it would help:** A partner-level alert tells the team *who* has a discrepancy, not *where* it is happening. Showing the bundle breakdown immediately distinguishes a single broken app integration (e.g., one bundle dropping 40% while others are normal) from a partner-wide reporting issue (like `Sovrn` on `2026-10-31`, where both `com.fashion.shop` at `-15.2%` and `com.sports.live` at `-17.9%` dropped together), saving manual SQL investigation every morning.
- **Roughly how I would do it:** Add a second SQL query grouped by `(date, partner, bundle)` filtered to `yesterday` and only the flagged partners, then render those rows indented under each alert in `build_alerts()`. Since `bundle` is already stored in both `server_revenue` and `partner_revenue`, no schema or API changes are needed.

---

## Where I Used AI and How I Checked Its Output

- **Where AI was used:** I used an AI coding assistant step-by-step to break down the task requirements, explore `server_revenue.csv` and `reports.json` for data quality issues, refactor the cleaning/SQL/alert logic in `reconcile.py`, write unit tests in `test_reconcile.py`, and draft this README.
- **How I checked the output:**
  - Reviewed each change to `reconcile.py` and `test_reconcile.py` to understand how the date range, timezone conversion, cleaning rules, SQL `LEFT JOIN` / `CASE` logic, and alert thresholds work.
  - Ran `mock_api/server.py` and `reconcile.py` end-to-end and verified the printed table across all 14 days (`2026-10-18`–`2026-10-31`) and the final alerts for `2026-10-31`.
  - Checked the saved files in `raw/` and cross-checked `OpenX` (`2026-10-31`) directly against `data/server_revenue.csv` and `raw/report_2026-10-30.json`.
  - Ran `python3 -m unittest -v` and confirmed all 6 unit tests pass.
