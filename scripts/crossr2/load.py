"""Load the staging CSVs into the CROSSR v2 Postgres and build the final tables.

Usage:
    python -I scripts/crossr2/load.py data/crossr2_stage [--rebuild] [--keep-stage]

Connection: $CROSSR2_DATABASE_URL, or (if unset) read from the Railway CLI for service
Postgres via its public TCP proxy. Credentials are never printed.

Steps:
  1. --rebuild: drop and recreate the five schemas from db/crossr2_schema.sql (all data lost).
  2. stage: one all-text UNLOGGED table per CSV in schema "stage", filled with COPY.
  3. transform: db/crossr2_transform.sql in one transaction.
  4. checks: row counts and match rates; drop schema "stage" unless --keep-stage.
"""
from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[2]
RAILWAY = Path.home() / ".local/railway-cli/node_modules/.bin/railway"
SERVICE = "Postgres"
SCHEMAS = ("ifha", "sales", "racing", "core", "ref")


def connect() -> psycopg.Connection:
    url = os.environ.get("CROSSR2_DATABASE_URL")
    if url:
        return psycopg.connect(url, connect_timeout=30)
    run = lambda *a: subprocess.run([str(RAILWAY), *a], cwd=ROOT, capture_output=True, text=True,
                                    check=True).stdout
    v = json.loads(run("variables", "-s", SERVICE, "--json"))
    proxy = next(line.split()[0] for line in run("tcp-proxy", "list", "-s", SERVICE).splitlines()
                 if ".proxy.rlwy.net:" in line)
    host, port = proxy.rsplit(":", 1)
    return psycopg.connect(host=host, port=int(port), user=v["PGUSER"], password=v["PGPASSWORD"],
                           dbname=v["PGDATABASE"], connect_timeout=30)


def stage(conn: psycopg.Connection, folder: Path) -> None:
    conn.execute("DROP SCHEMA IF EXISTS stage CASCADE; CREATE SCHEMA stage")
    files = sorted(p for p in folder.glob("*.csv") if p.name != "file_index.csv")
    # the Data Hub file index; a test folder can bring its own as file_index.csv
    index = folder / "file_index.csv" if (folder / "file_index.csv").exists() else ROOT / "data/equibase_hub/index.csv"
    for p in [*files, index]:
        name = "file_index" if p == index else p.stem
        with open(p, newline="") as f:
            header = next(csv.reader(f))
        cols = ", ".join(f'"{c}" text' for c in header)
        conn.execute(f'CREATE UNLOGGED TABLE stage."{name}" ({cols})')
        t0 = time.time()
        with conn.cursor() as cur, open(p, "rb") as f:
            with cur.copy(f'COPY stage."{name}" FROM STDIN WITH (FORMAT csv, HEADER true)') as cp:
                while chunk := f.read(1 << 20):
                    cp.write(chunk)
        if name == "file_index":
            conn.execute("UPDATE stage.file_index SET path = 'equibase_hub/' || path")
        n = conn.execute(f'SELECT count(*) FROM stage."{name}"').fetchone()[0]
        print(f"  stage.{name}: {n:,} rows ({time.time() - t0:.0f}s)", flush=True)
        conn.commit()
    # indexes for the transform's joins
    for tbl, cols in (("card_race", "country, track_id, race_date, race_number, day_evening"),
                      ("pp_race", "country, track_id, race_date, race_number, day_evening"),
                      ("scratch_hist", "country, track_id, race_date, race_number, day_evening"),
                      ("chart_race", "track_id, race_date, race_number, card_id"),
                      ("horse", "reg"), ("lot", "house, title, year")):
        conn.execute(f"CREATE INDEX ON stage.{tbl} ({cols})")
    conn.execute("ANALYZE")
    conn.commit()


CHECKS = {
    "races": "SELECT count(*) FROM racing.race",
    "  with a 2023 card / chart / PP history":
        "SELECT count(*) FILTER (WHERE in_card) || ' / ' || count(*) FILTER (WHERE in_chart) || ' / ' || "
        "count(*) FILTER (WHERE in_pp_history) FROM racing.race",
    "  charts with no card (country guessed USA)":
        "SELECT count(*) FROM racing.race WHERE in_chart AND NOT in_card",
    "entries": "SELECT count(*) FROM racing.race_entry",
    "starts": "SELECT count(*) FROM racing.race_start",
    "  chart starters with no horse_id": "SELECT count(*) FROM racing.race_start WHERE horse_id IS NULL",
    "  starts from both chart and PP": "SELECT count(*) FROM racing.race_start WHERE from_chart AND from_pp",
    "points of call": "SELECT count(*) FROM racing.race_start_call",
    "fractions": "SELECT count(*) FROM racing.race_fraction",
    "horses": "SELECT count(*) FROM core.horse",
    "  with sire / dam linked": "SELECT count(sire_id) || ' / ' || count(dam_id) FROM core.horse",
    "people": "SELECT count(*) FROM core.person",
    "year summaries": "SELECT count(*) FROM racing.horse_year_summary",
    "workouts": "SELECT count(*) FROM racing.workout",
    "scratches": "SELECT count(*) FROM racing.race_scratch",
    "claims": "SELECT count(*) FROM racing.race_claim",
    "exotic payoffs": "SELECT count(*) FROM racing.race_exotic_payoff",
    "track records": "SELECT count(*) FROM racing.track_record",
    "sales": "SELECT count(*) FROM sales.sale",
    "lots": "SELECT count(*) FROM sales.lot",
    "  lots linked to an Equibase horse": "SELECT count(horse_id) FROM sales.lot",
    "breezes": "SELECT count(*) FROM sales.breeze",
    "IFHA races / linked to Equibase race": "SELECT count(*) || ' / ' || count(race_id) FROM ifha.race",
    "IFHA placings / linked to horse": "SELECT count(*) || ' / ' || count(horse_id) FROM ifha.placing",
    "codes / tracks": "SELECT (SELECT count(*) FROM ref.code) || ' / ' || (SELECT count(*) FROM ref.track)",
    "database size": "SELECT pg_size_pretty(pg_database_size(current_database()))",
}


def build(conn: psycopg.Connection, folder: Path, rebuild: bool, keep_stage: bool) -> None:
    """Rebuild (optionally), stage, transform and check, on an open connection."""
    if rebuild:
        print("rebuilding schemas", flush=True)
        conn.execute("DROP SCHEMA IF EXISTS " + ", ".join(SCHEMAS) + " CASCADE")
        conn.execute((ROOT / "db/crossr2_schema.sql").read_text())
        conn.commit()
    else:
        n = conn.execute("SELECT count(*) FROM racing.race").fetchone()[0]
        if n:
            sys.exit(f"racing.race already has {n:,} rows; use --rebuild to start over")
    print("staging", flush=True)
    stage(conn, folder)
    print("transforming", flush=True)
    t0 = time.time()
    conn.execute((ROOT / "db/crossr2_transform.sql").read_text())
    conn.commit()
    print(f"  done ({time.time() - t0:.0f}s)", flush=True)
    if not keep_stage:
        conn.execute("DROP SCHEMA stage CASCADE")
        conn.commit()
    conn.execute("ANALYZE")
    conn.commit()
    for label, sql in CHECKS.items():
        print(f"{label}: {conn.execute(sql).fetchone()[0]}", flush=True)


def main(folder: str, rebuild: bool, keep_stage: bool) -> None:
    with connect() as conn:
        build(conn, Path(folder), rebuild, keep_stage)


if __name__ == "__main__":
    a = sys.argv[1:]
    main(a[0], "--rebuild" in a, "--keep-stage" in a)
