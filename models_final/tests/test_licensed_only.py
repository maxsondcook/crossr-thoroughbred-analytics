"""Licensed-only mode (CROSSR_LICENSED_ONLY=1): no model may read a file from outside the licensed sources.

No data files are needed: the guard raises before anything is opened.
"""
import re
from pathlib import Path

import pandas as pd
import pytest

import features as F
from features import c

ROOT = Path(__file__).resolve().parents[2]
MODEL_DIRS = [ROOT / "models_final", ROOT / "model_walkthrough"]


@pytest.fixture
def licensed(monkeypatch):
    monkeypatch.setenv("CROSSR_LICENSED_ONLY", "1")


@pytest.mark.parametrize("name", sorted(c.UNLICENSED))
def test_every_unlicensed_file_is_refused(licensed, name):
    with pytest.raises(c.UnlicensedData):
        c.read_csv(name)


def test_licensed_files_still_read(licensed, monkeypatch):
    monkeypatch.setattr(pd, "read_csv", lambda path, **kw: pd.DataFrame({"path": [str(path)]}))
    for name in ("sales_lots.csv", "graded_stakes.csv"):
        assert c.read_csv(name)["path"].iloc[0].endswith(name)


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("CROSSR_LICENSED_ONLY", raising=False)
    monkeypatch.setattr(pd, "read_csv", lambda path, **kw: pd.DataFrame())
    c.read_csv("stud_fees.csv")  # no UnlicensedData


def test_unlicensed_inputs_are_empty(licensed):
    assert c.stud_fees().empty
    assert F.sire_graded_winners_by_year().empty


def test_no_model_reads_data_directly():
    """Every read of data/ must go through common.read_csv, or the guard could be bypassed."""
    direct = re.compile(r"read_(csv|json|pickle|parquet)\(\s*(c\.)?DATA\b|open\(\s*(c\.)?DATA\b|(c\.)?DATA\s*/\s*\"")
    hits = []
    for d in MODEL_DIRS:
        for f in d.rglob("*.py"):
            if "tests" in f.parts:
                continue
            for i, line in enumerate(f.read_text().splitlines(), 1):
                guard = f.name == "common.py" and line.strip() == "return pd.read_csv(DATA / name, **kw)"
                if direct.search(line) and not guard:
                    hits.append(f"{f.relative_to(ROOT)}:{i}: {line.strip()}")
    assert not hits, "direct data reads:\n" + "\n".join(hits)


def test_no_unlicensed_file_named_outside_the_guard():
    """An unlicensed file's name may only appear in a c.read_csv call (or the guard's own list)."""
    hits = []
    for d in MODEL_DIRS:
        for f in d.rglob("*.py"):
            if "tests" in f.parts or f.name == "common.py":
                continue
            for i, line in enumerate(f.read_text().splitlines(), 1):
                for name in c.UNLICENSED:
                    if name in line and "read_csv(" not in line:
                        hits.append(f"{f.relative_to(ROOT)}:{i}: {line.strip()}")
    assert not hits, "\n".join(hits)
