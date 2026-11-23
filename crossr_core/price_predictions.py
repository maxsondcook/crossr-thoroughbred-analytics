"""The final sale-price model's predictions for catalogued lots.

models_final/score_lots.py scores every lot from 2008 on with a model trained only on earlier
sale years (licensed data only), and writes lot_predictions.csv.gz plus a meta.json beside it.
This module serves those rows by catalog file + hip. Nothing is fitted or scored at request
time, so the API needs no model libraries.

The file location is CROSSR_PREDICTIONS (default: models_final/artifacts_licensed/). If the file
is missing or has an unsupported format, every lookup returns None and status() says why.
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


def _load() -> dict:
    with _lock:
        p = path()
        if _state.get("path") == p:
            return _state
        _state.clear()
        _state.update(path=p, rows={}, meta=None, error=None)
        meta_path = p.with_name(p.name.replace(".csv.gz", ".meta.json"))
        if not p.exists() or not meta_path.exists():
            _state["error"] = f"no predictions file at {p.name}"
            return _state
        meta = json.loads(meta_path.read_text())
        if meta.get("format_version") not in SUPPORTED_FORMATS:
            _state["error"] = f"unsupported predictions format {meta.get('format_version')}"
            return _state
        rows = {}
        with gzip.open(p, "rt", newline="") as f:
            for r in csv.DictReader(f):
                rows[(file_key(r["source_file"]), hip_key(r["hip"]))] = r
        _state.update(rows=rows, meta=meta)
        return _state


def reset() -> None:
    """Forget the loaded file (tests, or after replacing it)."""
    with _lock:
        _state.clear()


def status() -> dict:
    st = _load()
    meta = st["meta"] or {}
    return {"available": st["error"] is None, "error": st["error"], "lots": len(st["rows"]),
            "model": meta.get("model"), "created": meta.get("created"), "years": meta.get("years"),
            "scores": meta.get("scores")}


def for_lot(source_file, hip) -> dict | None:
    """The model's pre-sale prediction for one lot, or None if it wasn't scored."""
    st = _load()
    r = st["rows"].get((file_key(source_file), hip_key(hip)))
    if r is None:
        return None
    sold = r.get("sold") == "1"
    price = _num(r.get("pred_price"))
    if price is None:
        return None
    return {
        "price": price,
        "low_80": _num(r.get("low_80")),
        "high_80": _num(r.get("high_80")),
        "actual_price": _num(r.get("price")) if sold else None,
        "sold": sold,
        "trained_through": int(r["trained_through"]) if r.get("trained_through") else None,
        "model": (st["meta"] or {}).get("model"),
        "note": "Predicted before the sale by a model trained only on earlier sale years.",
    }


def attach(lots: list[dict], source_file) -> list[dict]:
    """Add `model_price` to each lot dict of one catalog (in place)."""
    for lot in lots:
        lot["model_price"] = for_lot(lot.get("source_file") or source_file, lot.get("hip"))
    return lots
