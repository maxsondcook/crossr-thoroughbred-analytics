"""Load The Jockey Club's mares-bred report (data/breeding_seasons.csv) into the app's
breeding_seasons table on the v2 database.

The app's stallion list is every horse that bred mares this season or last, so this table is
what Hypomating suggests from. Licensed source (owner, 2026-11-27); build_app_layer.py runs this
too, so a rebuild never leaves the table empty.

    python scripts/crossr2/load_breeding_seasons.py [--dry-run]

--dry-run loads inside a transaction, prints the counts and rolls back.
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "data" / "breeding_seasons.csv"
COLUMNS = ("breeding_year", "stallion", "mares_bred", "reports_received",
           "live_foals", "live_foal_pct", "state", "source")


def read_rows(path: Path = CSV) -> list[tuple[str, ...]]:
    """CSV rows in COLUMNS order, skipping rows with no stallion or season."""
    with path.open(newline="") as fh:
        rows = []
        for r in csv.DictReader(fh):
            if not (r.get("stallion") or "").strip() or not (r.get("breeding_year") or "").strip():
                continue
            rows.append(tuple((r.get(c) or "").strip() for c in COLUMNS))
    return rows


def load_breeding_seasons(conn, rows) -> int:
    """Replace the table's rows on an open connection (no commit). Returns the row count."""
    conn.execute("TRUNCATE breeding_seasons RESTART IDENTITY")
    cols = ", ".join(COLUMNS)
    with conn.cursor().copy(f"COPY breeding_seasons ({cols}) FROM STDIN") as cp:
        for row in rows:
            cp.write_row(row)
    return conn.execute("SELECT count(*) FROM breeding_seasons").fetchone()[0]


def main(dry_run: bool) -> None:
    import os

    sys.path.insert(0, str(Path(__file__).parent))
    sys.path.insert(0, str(ROOT))
    import load

    os.environ["DATABASE_URL"] = load.url()
    from crossr_core import railway_db

    railway_db.ensure_schema()
    rows = read_rows()
    with load.connect() as conn:
        n = load_breeding_seasons(conn, rows)
        recent = conn.execute(
            "SELECT breeding_year, count(*) FROM breeding_seasons "
            "WHERE breeding_year ~ '^[0-9]{4}$' GROUP BY 1 ORDER BY 1 DESC LIMIT 3"
        ).fetchall()
        print(f"breeding_seasons: {n:,} rows; latest seasons {recent}")
        if dry_run:
            conn.rollback()
            print("dry run: rolled back")
            return
        conn.commit()
    with railway_db.connect() as c2:
        railway_db._bump(c2, "breeding_seasons", n)
    print("table version bumped (the API rebuilds its stallion list)")


if __name__ == "__main__":
    main("--dry-run" in sys.argv[1:])
