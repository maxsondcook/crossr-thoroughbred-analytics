"""Fill sales.lot.registered_name on a loaded v2 database (db/crossr2_lot_names.sql).

The loader runs the same step after its transform; this runs it on its own, e.g. after new
manual pedigrees are added, without reloading anything. Prints how many lots each source named.

    DATABASE_URL=... python scripts/crossr2/name_lots.py [--dry-run]

--dry-run computes everything in a transaction and rolls it back.
"""
from __future__ import annotations

import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[2]
SQL = ROOT / "db" / "crossr2_lot_names.sql"

SUMMARY = """
SELECT s.house, coalesce(l.registered_name_source, 'unnamed') AS source, count(*)
FROM sales.lot l JOIN sales.sale s USING (sale_id)
GROUP BY 1, 2 ORDER BY 1, 2
"""


def name_lots(conn: psycopg.Connection) -> list[tuple[str, str, int]]:
    """Run the naming step on an open connection (no commit) and return the summary."""
    conn.execute(SQL.read_text())
    return conn.execute(SUMMARY).fetchall()


def main(dry_run: bool) -> None:
    sys.path.insert(0, str(Path(__file__).parent))
    from load import connect

    with connect() as conn:
        rows = name_lots(conn)
        for house, source, n in rows:
            print(f"{house:13} {source:16} {n:>8,}")
        if dry_run:
            conn.rollback()
            print("dry run: rolled back")
        else:
            conn.commit()


if __name__ == "__main__":
    main("--dry-run" in sys.argv[1:])
