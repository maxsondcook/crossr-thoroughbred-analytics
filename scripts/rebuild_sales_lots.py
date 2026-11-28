"""Rebuild data/sales_lots.csv from the raw sale result files in sales_data/.

    .venv/bin/python scripts/rebuild_sales_lots.py --same-files    # only sales already in the file
    .venv/bin/python scripts/rebuild_sales_lots.py                 # every file in sales_data/

Each raw file is parsed by sales_history.load_and_process_csv (through scripts/pipeline/run.py's
sales_rows), the same parser the pipeline uses. The old file is replaced; back it up first.

--same-files keeps the set of sales the models were fitted on, so a rebuild only corrects how
those lots were read (birth years, names) and adds no new sales. Files whose name changed only in
upper/lower case keep their old name.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "pipeline")]
import run  # noqa: E402

OUT = ROOT / "data" / "sales_lots.csv"
FLAGS = ["is_rna", "is_out", "is_fasig"]


def parse_all(folder: Path) -> pd.DataFrame:
    rows = []
    for path in sorted(folder.glob("*.csv")):
        rows += run.sales_rows(path)
    lots = pd.DataFrame(rows)
    lots[FLAGS] = lots[FLAGS].astype(int)
    return lots


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--same-files", action="store_true", help="keep only sales already in data/sales_lots.csv")
    a = ap.parse_args(argv)
    lots = parse_all(ROOT / "sales_data")
    if a.same_files:
        old = pd.read_csv(OUT, usecols=["source_file"])["source_file"].unique()
        by_lower = {f.lower(): f for f in old}
        lots["source_file"] = lots["source_file"].map(lambda f: by_lower.get(f.lower(), f))
        lots = lots[lots["source_file"].isin(set(old))]
    lots.to_csv(OUT, index=False)
    print(f"{len(lots):,} lots from {lots['source_file'].nunique()} files -> {OUT}")


if __name__ == "__main__":
    main()
