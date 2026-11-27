"""The final sale-price model's predictions for catalogued lots.

models_final/score_lots.py scores every lot from 2008 on with a model trained only on earlier
sale years (licensed data only), and writes lot_predictions.csv.gz plus a meta.json beside it.
This module serves those rows by catalog file + hip. Nothing is fitted or scored at request
time, so the API needs no model libraries.

The file location is CROSSR_PREDICTIONS (default: models_final/artifacts_licensed/). The file is
gitignored, so a deployed API has no copy: there it reads the same two files from the
``lot_predictions_files`` table, filled by upload() (``python -m crossr_core.price_predictions
--upload``). If neither is there or the format is unsupported, every lookup returns None and
status() says why.
"""
from __future__ import annotations

import csv
import gzip
import json
import os
import re
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "models_final" / "artifacts_licensed" / "lot_predictions.csv.gz"
SUPPORTED_FORMATS = {1}

_lock = threading.Lock()
_state: dict = {}


def path() -> Path:
    return Path(os.environ.get("CROSSR_PREDICTIONS") or DEFAULT_PATH)


def hip_key(hip) -> str:
    """'0201' -> '201', ' 12a ' -> '12A'; the same hip however a file printed it."""
    s = re.sub(r"\s+", "", str(hip or "")).upper()
    return s.lstrip("0") or s


def file_key(source_file) -> str:
    """Catalog file name without folders, compared case-insensitively."""
    return Path(str(source_file or "")).name.lower()


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None  # NaN -> None


TABLE = "lot_predictions_files"
TABLE_SQL = (f"CREATE TABLE IF NOT EXISTS {TABLE} (name text PRIMARY KEY, data bytea NOT NULL, "
             "meta jsonb NOT NULL, uploaded_at timestamptz NOT NULL DEFAULT now())")


def _meta_path(p: Path) -> Path:
    return p.with_name(p.name.replace(".csv.gz", ".meta.json"))


def _from_database() -> tuple[bytes, dict] | None:
    """(csv.gz bytes, meta) stored by upload(), or None without a database or a row."""
    try:
        from crossr_core import railway_db
        if not railway_db.enabled():
            return None
        with railway_db.connect() as conn:
            if conn.execute("SELECT to_regclass(%s)", (TABLE,)).fetchone()[0] is None:
                return None
            row = conn.execute(f"SELECT data, meta FROM {TABLE} WHERE name = 'lot_predictions'").fetchone()
    except Exception:  # an unreachable database must not take the API down
        return None
    return (bytes(row[0]), row[1]) if row else None


# Per lot only what for_lot() returns: (sold, price, pred_price, low_80, high_80, trained_through).
# 134k full CSV dicts cost ~200 MB; these tuples are a small fraction of that.
def _parse(data: bytes) -> dict:
    import io
    rows = {}
    with gzip.open(io.BytesIO(data), "rt", newline="") as f:
        for r in csv.DictReader(f):
            tt = r.get("trained_through")
            rows[(file_key(r["source_file"]), hip_key(r["hip"]))] = (
                r.get("sold") == "1", _num(r.get("price")), _num(r.get("pred_price")),
                _num(r.get("low_80")), _num(r.get("high_80")), int(float(tt)) if tt else None)
    return rows


def _load() -> dict:
    with _lock:
        p = path()
        if _state.get("path") == p:
            return _state
        _state.clear()
        _state.update(path=p, rows={}, meta=None, error=None, source=None)
        if p.exists() and _meta_path(p).exists():
            data, meta, source = p.read_bytes(), json.loads(_meta_path(p).read_text()), "file"
        else:
            stored = _from_database()
            if stored is None:
                _state["error"] = f"no predictions file at {p.name} and none in the database"
                return _state
            (data, meta), source = stored, "database"
        if meta.get("format_version") not in SUPPORTED_FORMATS:
            _state["error"] = f"unsupported predictions format {meta.get('format_version')}"
            return _state
        _state.update(rows=_parse(data), meta=meta, source=source)
        return _state


def upload(p: Path | None = None) -> int:
    """Store the predictions file and its meta in the database named by DATABASE_URL."""
    from psycopg.types.json import Jsonb
    from crossr_core import railway_db

    p = Path(p or path())
    meta = json.loads(_meta_path(p).read_text())
    if meta.get("format_version") not in SUPPORTED_FORMATS:
        raise ValueError(f"unsupported predictions format {meta.get('format_version')}")
    data = p.read_bytes()
    n = len(_parse(data))
    with railway_db.connect() as conn:
        conn.execute(TABLE_SQL)
        conn.execute(f"INSERT INTO {TABLE} (name, data, meta) VALUES ('lot_predictions', %s, %s) "
                     "ON CONFLICT (name) DO UPDATE SET data = EXCLUDED.data, meta = EXCLUDED.meta, "
                     "uploaded_at = now()", (data, Jsonb(meta)))
    return n


def reset() -> None:
    """Forget the loaded file (tests, or after replacing it)."""
    with _lock:
        _state.clear()


def status() -> dict:
    st = _load()
    meta = st["meta"] or {}
    return {"available": st["error"] is None, "error": st["error"], "lots": len(st["rows"]),
            "source": st.get("source"),
            "model": meta.get("model"), "created": meta.get("created"), "years": meta.get("years"),
            "scores": meta.get("scores")}


def for_lot(source_file, hip) -> dict | None:
    """The model's pre-sale prediction for one lot, or None if it wasn't scored."""
    st = _load()
    r = st["rows"].get((file_key(source_file), hip_key(hip)))
    if r is None:
        return None
    sold, actual, price, low, high, trained_through = r
    if price is None:
        return None
    return {
        "price": price,
        "low_80": low,
        "high_80": high,
        "actual_price": actual if sold else None,
        "sold": sold,
        "trained_through": trained_through,
        "model": (st["meta"] or {}).get("model"),
        "note": "Predicted before the sale by a model trained only on earlier sale years.",
    }


def attach(lots: list[dict], source_file) -> list[dict]:
    """Add `model_price` to each lot dict of one catalog (in place)."""
    for lot in lots:
        lot["model_price"] = for_lot(lot.get("source_file") or source_file, lot.get("hip"))
    return lots


if __name__ == "__main__":
    import sys
    if sys.argv[1:] != ["--upload"]:
        sys.exit("usage: DATABASE_URL=... python -m crossr_core.price_predictions --upload")
    print(f"uploaded {upload()} lot predictions from {path()}")
