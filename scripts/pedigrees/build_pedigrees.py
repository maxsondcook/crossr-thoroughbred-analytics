"""Build 6-generation pedigrees (63 horses each) from licensed data, for review before loading.

Usage:
    python -I scripts/pedigrees/build_pedigrees.py

Inputs (licensed / hand-typed only):
  data/pedigrees_manual.json       the 1,218 hand-typed pedigrees (the base for autofill)
  data/crossr2_stage/horse.csv     Equibase Data Hub horses, with sire/dam registration numbers
  data/crossr2_stage/lot.csv       Keeneland / Fasig-Tipton / OBS lots: horse, sire, dam, dam's sire
Not used: IFHA (no pedigrees) and data/pedigrees_not_manual.json (collected / generated).

How it works:
  1. Every horse becomes one node: name, year of birth, sire, dam. Nodes come from the hand-typed
     trees first, then Equibase (by registration number), then sales lots.
  2. A parent named in a sale (no year) is matched to an existing node with the same name whose
     year of birth fits (2-30 years older than the foal), sex and country suffix match, and - for a
     dam - whose own sire agrees with the lot's dam's sire. So a sale foal by Into Mischief picks up
     Into Mischief's whole tree (autofill), but two different mares called "Silver Beauty" stay apart.
     Same name + year but a different sire AND dam -> a different horse (same_name_split.json).
     "X or Y" sires are left blank (either_or_sires.json). Unnamed foals of the same dam and year
     with different sires are kept apart and flagged (same_dam_same_year.json).
  3. Parents that still disagree: spelling variants of one horse (ARTIC/ARCTIC TERN) are listed in
     spelling_variants.json; real disagreements keep the higher-priority source (hand-typed >
     Equibase > sale) and are listed in conflicts.json.
  4. Each pedigree is expanded 6 generations into 63 named fields (horse, sire, dam, sire_sire,
     ..., dam_dam_dam_dam_dam). `sources` is a 63-letter string, one per field in the same order:
     M hand-typed, E Equibase, S sale, R the owner's ruling (decisions.json), - unknown.

Outputs:
  pedigree_build/manual.json, equibase.json, sales_<year>.json   the pedigrees
  pedigree_build/summary.json, conflicts.json
  pedigree_power_ranking/ranking.json   horses that most often appear with their own parents missing
"""
from __future__ import annotations

import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "crossr2"))
from hub_extract import name_key, suffix  # noqa: E402
from difflib import SequenceMatcher  # noqa: E402

GENS = 6
PRIORITY = {"R": 4, "M": 3, "E": 2, "S": 1}  # R = the owner's ruling in decisions.json
DECISIONS_PATH = Path(__file__).with_name("decisions.json")
# The owner's rulings. Empty until set_rulings() runs (main() loads decisions.json), so importing
# this module reads no files and tests can pass in their own rulings.
DECISIONS: dict = {"renames": {}, "unresolved": [], "wrong_name_lots": [], "parents": []}
RENAME: dict[str, str] = {}
UNRESOLVED: set[tuple] = set()
WRONG_NAME: set[tuple] = set()
UNKNOWN = re.compile(r"^(UNKNOWN|NOT\s*FOUND|N/?A|NONE|UNNAMED|UNK)\b", re.I)
YEAR_IN = re.compile(r"\s*\((\d{4})\)\s*$")


def set_rulings(decisions: dict) -> None:
    """Install the owner's rulings: typo renames, unresolved same-name horses, lots catalogued
    under the wrong name, and forced parents."""
    global DECISIONS, RENAME, UNRESOLVED, WRONG_NAME
    DECISIONS = {"renames": {}, "unresolved": [], "wrong_name_lots": [], "parents": [], **decisions}
    RENAME = {name_key(k): v for k, v in DECISIONS["renames"].items() if not k.startswith("_")}
    UNRESOLVED = {(name_key(u["horse"]), u["year"]) for u in DECISIONS["unresolved"]}
    WRONG_NAME = {(w["house"], w["sale_year"], w["hip"]) for w in DECISIONS["wrong_name_lots"] if "hip" in w}


def positions() -> list[str]:
    """'' (the horse), 'S', 'D', 'SS', 'SD', ... down to 5 letters: 63 paths, generation order."""
    out, level = [""], [""]
    for _ in range(GENS - 1):
        level = [p + c for p in level for c in "SD"]
        out += level
    return out


POS = positions()
PARENT = {k: POS.index(p[:-1]) for k, p in enumerate(POS) if p}
FIELD = {p: "horse" if not p else "_".join("sire" if c == "S" else "dam" for c in p) for p in POS}


def split_label(label: str) -> tuple[str, int | None]:
    """'INTO MISCHIEF (2005)' -> ('INTO MISCHIEF', 2005)."""
    label = (label or "").strip()
    m = YEAR_IN.search(label)
    year = int(m.group(1)) if m else None
    return YEAR_IN.sub("", label).strip(), year


def to_int(v) -> int | None:
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return None
    return n if 1700 < n < 2100 else None


def sfx(name: str) -> str:
    """Country suffix that tells same-name horses apart: 'Iolani (GB)' -> 'GB'. USA counts as none."""
    x = suffix(name)
    return "" if x in ("USA", "US") else x


def clean(name: str) -> str:
    """Sale-file glitches ('Tale of the Cat/You and I' -> 'Tale of the Cat') and known typos."""
    name = re.split(r"\s*/\s*", (name or "").strip())[0].strip()
    return RENAME.get(name_key(name), name) if name else name


def similar(a: str, b: str) -> bool:
    """Same horse spelled two ways: ARCTIC TERN / ARTIC TERN, THE AXE / THE AXE II."""
    if not a or not b:
        return False
    if a == b:
        return True
    if (a.startswith(b) or b.startswith(a)) and abs(len(a) - len(b)) <= 3 and min(len(a), len(b)) >= 4:
        return True
    return len(a) >= 5 and SequenceMatcher(None, a, b).ratio() >= 0.88


class Graph:
    def __init__(self):
        self.name: list[str] = []
        self.year: list[int | None] = []
        self.sex: list[str] = []          # 'M' male / 'F' female / ''
        self.sire: list[int | None] = []
        self.dam: list[int | None] = []
        self.psrc: list[str] = []          # source of the parents: M/E/S
        self.nsrc: list[str] = []          # source of the node itself
        self.reg: dict[str, int] = {}
        # identity: (name key, year, country suffix, tag). tag separates same-name horses that
        # the data shows are different (e.g. two mares 'Silver Beauty' by different sires).
        self.by_key: dict[tuple, int] = {}
        self.by_name: dict[str, list[int]] = defaultdict(list)
        self.conflicts: list[dict] = []
        self.aliases: list[dict] = []
        self.split: list[dict] = []
        self.dual: list[dict] = []
        self.same_dam_year: list[dict] = []
        self.kids: dict[int, list[int]] = defaultdict(list)

    def label(self, i: int) -> str:
        y = self.year[i]
        return f"{self.name[i]} ({y})" if y else self.name[i]

    def nk(self, i: int) -> str:
        return name_key(self.name[i])

    def find(self, name: str, year: int | None, tag: str = "") -> int | None:
        return self.by_key.get((name_key(name), year, sfx(name), tag))

    def add(self, name: str, year: int | None, src: str, sex: str = "", tag: str = "") -> int:
        k = (name_key(name), year, sfx(name), tag)
        i = self.by_key.get(k)
        if i is not None:
            if sex and not self.sex[i]:
                self.sex[i] = sex
            return i
        i = len(self.name)
        for lst, v in ((self.name, name), (self.year, year), (self.sex, sex), (self.sire, None),
                       (self.dam, None), (self.psrc, ""), (self.nsrc, src)):
            lst.append(v)
        self.by_key[k] = i
        self.by_name[k[0]].append(i)
        return i

    def set_parents(self, i: int, sire: int | None, dam: int | None, src: str) -> None:
        for attr, p in (("sire", sire), ("dam", dam)):
            if p is None or p == i:
                continue
            cur = getattr(self, attr)[i]
            if cur is None:
                getattr(self, attr)[i] = p
                if attr == "dam":
                    self.kids[p].append(i)
                if not self.psrc[i] or PRIORITY[src] > PRIORITY[self.psrc[i]]:
                    self.psrc[i] = src
                continue
            if cur == p or self.nk(cur) == self.nk(p):
                continue
            years_ok = not self.year[cur] or not self.year[p] or self.year[cur] == self.year[p]
            if years_ok and similar(self.nk(cur), self.nk(p)):
                self.aliases.append({"horse": self.label(i), "parent": attr, "kept": self.label(cur),
                                     "variant": self.label(p), "variant_source": src})
                continue
            kept_src = self.psrc[i] or "?"
            if PRIORITY.get(src, 0) > PRIORITY.get(kept_src, 0):
                getattr(self, attr)[i] = p
                self.psrc[i] = src
                kept, dropped, ks, ds = p, cur, src, kept_src
            else:
                kept, dropped, ks, ds = cur, p, kept_src, src
            self.conflicts.append({"horse": self.label(i), "parent": attr, "kept": self.label(kept),
                                   "kept_source": ks, "other": self.label(dropped), "other_source": ds})

    def sire_fits(self, i: int, hint: str) -> bool:
        s = self.sire[i]
        return s is None or not hint or similar(self.nk(s), hint)

    def resolve(self, raw: str, child_year: int | None, sex: str, src: str, sire_hint: str = "") -> int | None:
        """A parent known only by name: reuse a node whose year, sex, country suffix and (for a
        dam) own sire fit; otherwise make a new one."""
        name = clean(raw)
        if not name or UNKNOWN.match(name):
            return None
        k, sx = name_key(name), sfx(name)
        if not k:
            return None
        # "Theatrical (IRE) or Nureyev": the catalog didn't know which stallion -> unknown parent
        parts = re.split(r"(?:\s+|(?<=\)))or(?:\s+|(?=[A-Z]))", name)
        if len(parts) == 2 and k not in self.by_name and all(name_key(x) in self.by_name for x in parts):
            self.dual.append({"name": name, "child_year": child_year})
            return None
        cands = [i for i in self.by_name.get(k, [])
                 if not (self.sex[i] and sex and self.sex[i] != sex) and sfx(self.name[i]) == sx
                 and self.sire_fits(i, sire_hint)]
        if child_year:
            fit = [i for i in cands if self.year[i] and 2 <= child_year - self.year[i] <= 30]
        else:
            fit = [i for i in cands if self.year[i]]
        if fit:
            return max(fit, key=lambda i: (bool(sire_hint) and self.sire[i] is not None,
                                           (self.sire[i] is not None) + (self.dam[i] is not None)))
        noyear = [i for i in cands if not self.year[i]]
        if noyear:
            return noyear[0]
        others = [i for i in self.by_name.get(k, []) if sfx(self.name[i]) == sx]
        tag = f"by:{sire_hint}" if sire_hint and others else ""
        if tag:
            self.split.append({"name": name, "told_apart_by": "own sire", "sire": sire_hint,
                               "other": [self.label(i) for i in others[:3]]})
        return self.add(name, None, src, sex, tag)


# ----------------------------------------------------------------------------- sources


def load_manual(g: Graph, path: Path = ROOT / "data/pedigrees_manual.json") -> list[int]:
    data = json.loads(Path(path).read_text())["pedigrees"]
    subjects = []

    def walk(node: dict, sex: str = "") -> int | None:
        if not isinstance(node, dict):
            return None
        name, year = split_label(node.get("Horse", ""))
        name = clean(name)
        if not name or UNKNOWN.match(name):
            return None
        i = g.add(name, year, "M", sex)
        s, d = walk(node.get("Sire"), "M"), walk(node.get("Dam"), "F")
        g.set_parents(i, s, d, "M")
        return i

    for tree in data.values():
        i = walk(tree)
        if i is not None:
            subjects.append(i)
    return subjects


SEX_OF = {"C": "M", "H": "M", "G": "M", "R": "M", "F": "F", "M": "F"}


def load_equibase(g: Graph, path: Path = ROOT / "data/crossr2_stage/horse.csv") -> list[int]:
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        year = to_int(r["year_of_birth"])
        i = g.find(r["name"], year)
        if i is None:
            i = g.add(r["name"], year, "E", SEX_OF.get(r["sex"], ""))
        elif not g.sex[i]:
            g.sex[i] = SEX_OF.get(r["sex"], "")
        g.reg[r["reg"]] = i
    for r in rows:
        i = g.reg[r["reg"]]
        g.set_parents(i, g.reg.get(r["sire_reg"]), g.reg.get(r["dam_reg"]), "E")
    return list(dict.fromkeys(g.reg.values()))


def load_sales(g: Graph, path: Path = ROOT / "data/crossr2_stage/lot.csv") -> dict[int, list[str]]:
    subjects: dict[int, list[str]] = defaultdict(list)
    with open(path, newline="") as f:
        lots = sorted(csv.DictReader(f), key=lambda r: r["year"])
    for r in lots:
        year = to_int(r["year_of_birth"])
        dsire_name = clean(r["damsire_name"])
        hint = name_key(dsire_name) if dsire_name and not UNKNOWN.match(dsire_name) else ""
        sire = g.resolve(r["sire_name"], year, "M", "S")
        dam = g.resolve(r["dam_name"], year, "F", "S", sire_hint=hint)
        if dam is not None and hint:
            dsire = g.resolve(dsire_name, g.year[dam] or (year - 8 if year else None), "M", "S")
            g.set_parents(dam, dsire, None, "S")
        name = clean(r["horse_name"])
        if (r["house"], to_int(r["year"]), int(r["hip_number"] or 0)) in WRONG_NAME:
            name = ""  # the owner ruled the catalog name belongs to a different foal
        sex = SEX_OF.get(r["sex"], "")
        i = None
        if name:
            i = g.find(name, year)
            unresolved = (name_key(name), year) in UNRESOLVED and i is not None and (
                (sire is not None and g.sire[i] is not None and not similar(g.nk(g.sire[i]), g.nk(sire)))
                or (dam is not None and g.dam[i] is not None and not similar(g.nk(g.dam[i]), g.nk(dam))))
            if unresolved:  # owner hasn't ruled: keep each version as its own horse
                i = g.add(name, year, "S", sex, tag=f"lot:{g.nk(sire) if sire is not None else ''}|"
                                                    f"{g.nk(dam) if dam is not None else ''}")
            elif i is not None and g.sire[i] is not None and g.dam[i] is not None and sire is not None \
                    and dam is not None and not similar(g.nk(g.sire[i]), g.nk(sire)) \
                    and not similar(g.nk(g.dam[i]), g.nk(dam)):
                # same name and year, but a different sire AND dam: a different horse
                g.split.append({"name": name, "year": year, "told_apart_by": "sire and dam",
                                "this": f"{g.label(sire)} x {g.label(dam)}",
                                "other": f"{g.label(g.sire[i])} x {g.label(g.dam[i])}"})
                i = g.add(name, year, "S", sex, tag=f"dam:{g.nk(dam)}")
            elif i is None:
                i = g.add(name, year, "S", sex)
        elif dam is not None and year:
            # unnamed foal: the same dam's foal of that year, if Equibase or another sale knows it
            # (a mare has one foal a year, but only trust the match if the sire agrees too)
            sibs = [c for c in g.kids.get(dam, []) if g.year[c] == year and
                    (sire is None or g.sire[c] is None or similar(g.nk(g.sire[c]), g.nk(sire)))]
            if len(sibs) == 1:
                i = sibs[0]
            else:
                skey = g.nk(sire) if sire is not None else ""
                other = [c for c in g.kids.get(dam, []) if g.year[c] == year]
                if other:  # the dam already has a foal that year by another sire: keep both, flag it
                    g.same_dam_year.append({"dam": g.label(dam), "year": year,
                                            "sires": sorted({g.label(g.sire[c]) for c in other if g.sire[c] is not None}
                                                            | ({g.label(sire)} if sire is not None else set())),
                                            "lot": f"{r['house']} {r['title']} {r['year']} hip {r['hip']}"})
                i = g.add(f"{g.name[dam]} {year} foal", year, "S", sex, tag=f"dam#{dam}|{skey}")
        if i is None:
            continue
        g.set_parents(i, sire, dam, "S")
        subjects[i].append(f"{r['house']} {r['title']} {r['year']} hip {r['hip']}")
    return subjects


def apply_rulings(g: Graph) -> int:
    """decisions.json 'parents': force the owner's chosen sire/dam and drop those conflicts."""
    reg_nodes = set(g.reg.values())  # horses with an Equibase registration come first

    def pick(name: str, child_year: int | None) -> int | None:
        k, sx = name_key(name), sfx(name)
        c = [i for i in g.by_name.get(k, []) if sfx(g.name[i]) == sx]
        c.sort(key=lambda i: (i not in reg_nodes, not g.year[i] or not child_year
                              or not 2 <= child_year - g.year[i] <= 30))
        return c[0] if c else None

    done = set()
    n = 0
    for d in DECISIONS["parents"]:
        horses = [i for i in g.by_name.get(name_key(d["horse"]), []) if g.year[i] == d["year"]]
        for attr in ("sire", "dam"):
            if attr not in d:
                continue
            p = pick(d[attr], d["year"])
            if p is None:
                print("ruling: no horse called", d[attr], flush=True)
                continue
            for i in horses:
                old = getattr(g, attr)[i]
                getattr(g, attr)[i] = p
                g.psrc[i] = "R"
                if attr == "dam" and i not in g.kids[p]:
                    g.kids[p].append(i)
                n += old != p
            done.add((name_key(d["horse"]), d["year"], attr))
    g.conflicts = [c for c in g.conflicts
                   if (name_key(split_label(c["horse"])[0]), split_label(c["horse"])[1], c["parent"]) not in done]
    return n


# ----------------------------------------------------------------------------- expansion


def expand(g: Graph, i: int) -> tuple[list[int | None], str]:
    nodes: list[int | None] = [None] * len(POS)
    src = ["-"] * len(POS)
    nodes[0], src[0] = i, g.nsrc[i]
    for k, p in enumerate(POS):
        if not p:
            continue
        parent = nodes[PARENT[k]]
        if parent is None:
            continue
        nodes[k] = g.sire[parent] if p[-1] == "S" else g.dam[parent]
        if nodes[k] is not None:
            src[k] = g.psrc[parent] or "?"
    return nodes, "".join(src)


def main() -> None:
    set_rulings(json.loads(DECISIONS_PATH.read_text()))
    g = Graph()
    manual = load_manual(g)
    print(f"hand-typed: {len(manual):,} pedigrees, {len(g.name):,} horses in them", flush=True)
    eq = load_equibase(g)
    print(f"equibase: {len(eq):,} horses; graph now {len(g.name):,}", flush=True)
    sales = load_sales(g)
    print(f"owner's rulings changed {apply_rulings(g)} parent links", flush=True)
    print(f"sales: {len(sales):,} horses; graph now {len(g.name):,}", flush=True)

    out = ROOT / "pedigree_build"
    out.mkdir(exist_ok=True)
    rank_dir = ROOT / "pedigree_power_ranking"
    rank_dir.mkdir(exist_ok=True)

    groups: dict[str, list[int]] = defaultdict(list)
    seen = set()
    for i in manual:
        if i not in seen:
            seen.add(i)
            groups["manual"].append(i)
    for i in eq:
        if i not in seen:
            seen.add(i)
            groups["equibase"].append(i)
    # the same horse can end up as two nodes (e.g. after a ruling): same name, year, sire and dam -> one
    ident = {}
    for grp in ("manual", "equibase"):
        for i in groups[grp]:
            ident.setdefault((g.nk(i), g.year[i], g.sire[i], g.dam[i]), i)
    for i, lots in list(sales.items()):
        twin = ident.get((g.nk(i), g.year[i], g.sire[i], g.dam[i]))
        if twin is not None and twin != i and i not in seen and g.sire[i] is not None:
            sales[twin] = sales.get(twin, []) + lots
            seen.add(i)
    for i, lots in sales.items():
        if i not in seen:
            seen.add(i)
            groups[f"sales_{lots[0].split(' hip ')[0].rsplit(' ', 1)[-1]}"].append(i)

    reverse_reg = {v: k for k, v in g.reg.items()}
    gap = defaultdict(lambda: {"pedigrees": 0, "missing_positions": 0})
    filled_hist = Counter()
    autofilled_total = complete = 0
    for grp, ids in sorted(groups.items()):
        recs = []
        for i in ids:
            nodes, src = expand(g, i)
            filled = sum(n is not None for n in nodes)
            filled_hist[filled // 8 * 8] += 1
            complete += filled == len(POS)
            # positions supplied by a different source than the horse's own record = autofill
            own = g.nsrc[i]
            autofilled = sum(1 for c in src[1:] if c not in ("-", own))
            autofilled_total += autofilled
            recs.append({
                "name": g.name[i], "year": g.year[i], "registration_number": reverse_reg.get(i),
                "sale_lots": sales.get(i, []), "filled": filled, "missing": len(POS) - filled,
                "autofilled": autofilled, "sources": src,
                "fields": {FIELD[p]: (g.label(n) if n is not None else None) for p, n in zip(POS, nodes)},
            })
            # gaps: a known horse in generations 1-5 whose own sire or dam is missing
            for k, p in enumerate(POS):
                n = nodes[k]
                if n is None or len(p) >= GENS - 1:
                    continue
                miss = (g.sire[n] is None) + (g.dam[n] is None)
                if miss:
                    below = 2 ** (GENS - 1 - len(p)) - 1  # positions under one missing parent
                    gap[n]["pedigrees"] += 1
                    gap[n]["missing_positions"] += miss * below
        with open(out / f"{grp}.json", "w") as f:
            json.dump({"count": len(recs), "field_order": [FIELD[p] for p in POS], "pedigrees": recs}, f)
        print(f"  {grp}: {len(recs):,}", flush=True)

    ranking = sorted(({"horse": g.label(n), "registration_number": reverse_reg.get(n),
                       "missing": ("sire " if g.sire[n] is None else "") + ("dam" if g.dam[n] is None else ""),
                       **v} for n, v in gap.items()),
                     key=lambda r: (-r["pedigrees"], -r["missing_positions"]))
    for k, r in enumerate(ranking, 1):
        r["rank"] = k
        r["missing"] = r["missing"].strip()
    json.dump({"note": "Horses that appear in pedigrees with their own sire and/or dam unknown. "
                       "pedigrees = how many pedigrees they appear in that way; missing_positions = how "
                       "many empty fields filling this horse's parents would complete, summed over those "
                       "pedigrees. Fill from the top.", "count": len(ranking), "ranking": ranking},
              open(rank_dir / "ranking.json", "w"), indent=1)

    total = sum(len(v) for v in groups.values())
    summary = {
        "pedigrees": total, "by_file": {k: len(v) for k, v in sorted(groups.items())},
        "horses_in_graph": len(g.name), "autofilled_fields": autofilled_total,
        "pedigrees_by_filled_fields": {f"{k}-{k + 7}": v for k, v in sorted(filled_hist.items())},
        "complete_63": complete,
        "parent_conflicts": len(g.conflicts), "spelling_variants": len(g.aliases),
        "same_name_horses_split": len(g.split), "either_or_parents_left_blank": len(g.dual),
        "same_dam_same_year_different_sire": len(g.same_dam_year), "gap_horses_ranked": len(ranking),
    }
    json.dump(summary, open(out / "summary.json", "w"), indent=1)
    json.dump(g.conflicts, open(out / "conflicts.json", "w"), indent=1)
    json.dump(g.aliases, open(out / "spelling_variants.json", "w"), indent=1)
    json.dump(g.split, open(out / "same_name_split.json", "w"), indent=1)
    json.dump(g.dual, open(out / "either_or_sires.json", "w"), indent=1)
    json.dump(g.same_dam_year, open(out / "same_dam_same_year.json", "w"), indent=1)
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
