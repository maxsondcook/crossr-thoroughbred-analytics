"""The v2 loader end to end: schema, COPY into staging, db/crossr2_transform.sql, links.

Runs only against a throwaway Postgres named in CROSSR2_TEST_DATABASE_URL, whose database name
must contain "test" (the loader drops and recreates five schemas). CI provides one; locally the
test is skipped. The staging rows are synthetic; the headers in fixtures/ are the real column
names.
"""
import csv
import json
import os
import sys
from pathlib import Path

import pytest

URL = os.environ.get("CROSSR2_TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="set CROSSR2_TEST_DATABASE_URL to a throwaway Postgres")

ROOT = Path(__file__).resolve().parents[1]
HEADERS = json.loads((ROOT / "tests/fixtures/crossr2_stage_headers.json").read_text())

ROWS = {
    "horse": [
        {"reg": "R1", "name": "Big Sire", "name_key": "BIGSIRE", "year_of_birth": "2005", "sex": "H", "breed": "TB"},
        {"reg": "R2", "name": "Good Mare", "name_key": "GOODMARE", "year_of_birth": "2010", "sex": "M", "breed": "TB"},
        {"reg": "R3", "name": "Named Foal", "name_key": "NAMEDFOAL", "year_of_birth": "2020", "sex": "C",
         "breed": "TB", "sire_reg": "R1", "dam_reg": "R2"},
        {"reg": "R4", "name": "Later Name", "name_key": "LATERNAME", "year_of_birth": "2021", "sex": "F",
         "breed": "TB", "sire_reg": "R1", "dam_reg": "R2"},
    ],
    "sale": [{"house": "Keeneland", "title": "Test September Yearling Sale", "year": "2021", "category": "yearling"},
             {"house": "Keeneland", "title": "Test September Yearling Sale", "year": "2022", "category": "yearling"},
             {"house": "Keeneland", "title": "Test November Breeding Stock Sale", "year": "2023",
              "category": "breeding_stock"},
             {"house": "Fasig-Tipton", "title": "Test Saratoga Sale", "year": "2022", "category": "yearling"}],
    "lot": [
        # named yearling: links by name + year + sire + dam
        {"house": "Keeneland", "title": "Test September Yearling Sale", "year": "2021", "hip": "0001",
         "hip_number": "1", "horse_name": "Named Foal", "name_key": "NAMEDFOAL", "year_of_birth": "2020",
         "sire_name": "Big Sire", "sire_key": "BIGSIRE", "dam_name": "Good Mare", "dam_key": "GOODMARE",
         "status": "sold", "price_raw": "$100,000", "price_usd": "100000",
         "source_path": "sales_data/keeneland_test_2021.csv"},
        # unnamed yearling: links by dam + year + sire
        {"house": "Keeneland", "title": "Test September Yearling Sale", "year": "2022", "hip": "0002",
         "hip_number": "2", "year_of_birth": "2021", "sire_name": "Big Sire", "sire_key": "BIGSIRE",
         "dam_name": "Good Mare", "dam_key": "GOODMARE", "status": "rna", "price_raw": "RNA $40,000",
         "source_path": "sales_data/keeneland_test_2022.csv"},
        # nobody Equibase knows: stays unlinked
        {"house": "Keeneland", "title": "Test September Yearling Sale", "year": "2022", "hip": "0003",
         "hip_number": "3", "year_of_birth": "2021", "sire_name": "Other Sire", "sire_key": "OTHERSIRE",
         "dam_name": "Other Mare", "dam_key": "OTHERMARE", "status": "out",
         "source_path": "sales_data/keeneland_test_2022.csv"},
        # --- registered names (db/crossr2_lot_names.sql); Fasig lots carry no name ---
        *[{"house": "Keeneland", "title": "Test November Breeding Stock Sale", "year": "2023", "hip": hip,
           "hip_number": str(int(hip)), "horse_name": name, "name_key": name.upper().replace(" ", ""),
           "sex": sex, "year_of_birth": "2021", "sire_name": sire, "sire_key": sire.upper().replace(" ", ""),
           "dam_name": dam, "dam_key": dam.upper().replace(" ", ""), "status": "sold",
           "source_path": "sales_data/keeneland_test_2023.csv"}
          for hip, name, sex, sire, dam in [
              ("0010", "Resold Colt", "G", "Third Sire", "Third Mare"),   # colt resold as a gelding
              ("0011", "Name One", "F", "Twin Sire", "Twin Mare"),        # two names: no match
              ("0012", "Name Two", "F", "Twin Sire", "Twin Mare"),
              ("0013", "Wrong Sex", "F", "Sex Sire", "Sex Mare"),         # filly can't be the colt
          ]],
        *[{"house": "Fasig-Tipton", "title": "Test Saratoga Sale", "year": "2022", "hip": hip,
           "hip_number": str(int(hip)), "sex": sex, "year_of_birth": "2021", "sire_name": sire,
           "sire_key": sire.upper().replace(" ", ""), "dam_name": dam, "dam_key": dam.upper().replace(" ", ""),
           "status": "sold", "source_path": "sales_data/Fasig-Tipton_Test(2022).csv"}
          for hip, sex, sire, dam in [
              ("0101", "C", "Big Sire", "Good Mare"),     # Equibase horse R4
              ("0102", "C", "Third Sire", "Third Mare"),  # named at the later Keeneland sale
              ("0103", "F", "Twin Sire", "Twin Mare"),
              ("0104", "C", "Sex Sire", "Sex Mare"),
              ("0105", "F", "Ped Sire", "Ped Mare"),      # hand-typed pedigree (added in the test)
          ]],
    ],
    "breeze": [{"house": "Keeneland", "title": "Test September Yearling Sale", "year": "2021", "hip": "0001",
                "distance_text": "1/8", "distance_furlongs": "1", "time_s": "10.2", "is_bullet": "t"}],
    "ifha_race": [{"ifha_race_id": "1", "race_name": "Test Stakes", "country": "USA", "track": "Keeneland",
                   "race_date": "2023-04-08", "race_year": "2023", "grade": "G2"}],
    "ifha_placing": [{"ifha_race_id": "1", "place": "1", "horse_name": "Named Foal", "name_key": "NAMEDFOAL",
                      "year_foaled": "2020"}],
    "code": [{"element": "Medication", "code": "L", "description": "Lasix"}],
    "track": [{"country": "USA", "track_id": "KEE", "name": "Keeneland", "is_training_center": "f"}],
}


def write_stage(folder: Path) -> None:
    for table, cols in HEADERS.items():
        with open(folder / f"{table}.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            for r in ROWS.get(table, []):
                unknown = set(r) - set(cols)
                assert not unknown, f"{table}: {unknown} not in the staging header"
                w.writerow(r)


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    import psycopg

    sys.path.insert(0, str(ROOT / "scripts" / "crossr2"))
    import load

    folder = tmp_path_factory.mktemp("stage")
    write_stage(folder)
    with psycopg.connect(URL) as conn:
        name = conn.execute("SELECT current_database()").fetchone()[0]
        if "test" not in name:
            pytest.fail(f"refusing to rebuild schemas in database {name!r}: its name must contain 'test'")
        load.build(conn, folder, rebuild=True, keep_stage=False)
        yield conn


def one(conn, sql):
    return conn.execute(sql).fetchone()


def test_horses_and_parents(db):
    assert one(db, "SELECT count(*) FROM core.horse")[0] == 4
    sire, dam = one(db, """SELECT s.name, d.name FROM core.horse h
                           JOIN core.horse s ON s.horse_id = h.sire_id JOIN core.horse d ON d.horse_id = h.dam_id
                           WHERE h.registration_number = 'R3'""")
    assert (sire, dam) == ("Big Sire", "Good Mare")


def test_sales_and_lots(db):
    assert one(db, "SELECT count(*) FROM sales.sale")[0] == 4
    assert one(db, "SELECT count(*) FROM sales.lot")[0] == 12
    price, status = one(db, "SELECT price_usd, status FROM sales.lot WHERE hip = '0001'")
    assert float(price) == 100000 and status == "sold"
    assert one(db, "SELECT count(*) FROM sales.breeze")[0] == 1


def test_lot_links(db):
    rows = dict(db.execute("SELECT hip, match_method FROM sales.lot WHERE hip < '0010'").fetchall())
    assert rows == {"0001": "name+yob+sire+dam", "0002": "dam+yob+sire", "0003": None}
    assert one(db, "SELECT match_method FROM sales.lot WHERE hip = '0101'") == ("dam+yob+sire",)
    sire = one(db, "SELECT s.name FROM sales.lot l JOIN core.horse s ON s.horse_id = l.sire_id WHERE hip = '0002'")
    assert sire == ("Big Sire",)


def names(conn):
    return {r[0]: r[1:] for r in conn.execute(
        "SELECT hip, registered_name, registered_name_source FROM sales.lot")}


def test_registered_names(db):
    n = names(db)
    assert n["0001"] == ("Named Foal", "catalog")
    assert n["0002"] == ("Later Name", "equibase")      # unnamed Keeneland foal, Equibase horse
    assert n["0003"] == (None, None)
    assert n["0101"] == ("Later Name", "equibase")      # Fasig lot, Equibase horse
    assert n["0102"] == ("Resold Colt", "other_sale")   # colt, later sold as a gelding
    assert n["0103"] == (None, None)                    # two different names: no guess
    assert n["0104"] == (None, None)                    # only a filly of that pedigree is named
    assert n["0105"] == (None, None)                    # no pedigree yet
    src = one(db, """SELECT n.hip FROM sales.lot l JOIN sales.lot n ON n.lot_id = l.registered_name_lot_id
                     WHERE l.hip = '0102'""")
    assert src == ("0010",)


def test_registered_name_from_manual_pedigree(db):
    sys.path.insert(0, str(ROOT / "scripts" / "crossr2"))
    import name_lots

    tree = {"Horse": "Hand Typed (2021)", "Sire": {"Horse": "Ped Sire (2010)"}, "Dam": {"Horse": "Ped Mare (IRE) (2012)"}}
    db.execute("""INSERT INTO core.pedigree (pedigree_key, horse_name, name_key, year_of_birth, generations, tree)
                  VALUES ('HAND TYPED', 'Hand Typed', 'HANDTYPED', 2021, 2, %s::jsonb)""", (json.dumps(tree),))
    summary = name_lots.name_lots(db)   # runs again on the loaded database: idempotent
    n = names(db)
    assert n["0105"] == ("Hand Typed", "manual_pedigree")
    assert n["0102"] == ("Resold Colt", "other_sale")
    assert ("Fasig-Tipton", "manual_pedigree", 1) in summary
    db.rollback()


def test_source_files_and_reference(db):
    sources = dict(db.execute("SELECT path, source FROM ref.source_file").fetchall())
    assert sources["sales_data/keeneland_test_2021.csv"] == "keeneland"
    assert one(db, "SELECT count(*) FROM ref.code")[0] == 1
    assert one(db, "SELECT count(*) FROM ref.track")[0] == 1


def test_ifha_placing_linked_to_horse(db):
    assert one(db, """SELECT h.name FROM ifha.placing p JOIN core.horse h ON h.horse_id = p.horse_id""") == ("Named Foal",)


def test_staging_schema_dropped(db):
    assert one(db, "SELECT count(*) FROM information_schema.schemata WHERE schema_name = 'stage'")[0] == 0


# --- db/crossr2_app_layer.sql: the app's runtime tables built from v2 ---------------------------

@pytest.fixture(scope="module")
def app_layer(db):
    from crossr_core import railway_db, sample_db

    for table, cols in sample_db.TABLES.items():
        db.execute(f'DROP TABLE IF EXISTS "{table}"')
        for stmt in railway_db._text_table_sql(table, cols):
            db.execute(stmt)
    db.execute("CREATE TEMP TABLE app_sale_file (source_file_id int PRIMARY KEY, app_source_file text NOT NULL)")
    db.execute("INSERT INTO app_sale_file SELECT source_file_id, 'app_' || path FROM ref.source_file")
    db.execute((ROOT / "db/crossr2_app_layer.sql").read_text())
    return db


def test_app_sales_lots(app_layer):
    rows = {r[0]: r[1:] for r in app_layer.execute(
        "SELECT hip, name, source_file, is_rna, is_out, price_num FROM sales_lots")}
    # price_num is TEXT; Postgres 12+ prints 100000::float8 as "100000", older versions "100000.0"
    assert rows["0001"][:4] == ("Named Foal", "app_sales_data/keeneland_test_2021.csv", "False", "False")
    assert float(rows["0001"][4]) == 100000.0
    assert rows["0002"][0] == "Later Name" and rows["0002"][2] == "True"
    assert rows["0003"][0] == "Other Sire x Other Mare '21" and rows["0003"][3] == "True"
    assert rows["0101"][0] == "Later Name"      # Fasig lot shows the horse's name
    assert rows["0103"][0] == "Twin Sire x Twin Mare '21"


def test_app_race_horses(app_layer):
    rows = {r[0]: r[1:] for r in app_layer.execute(
        "SELECT name_key, foal_year, sire, dam, status FROM race_horses")}
    assert rows["NAMED FOAL"] == ("2020", "Big Sire", "Good Mare", "ok")
    assert len(rows) == 4


def test_app_graded_stakes(app_layer):
    row = one(app_layer, 'SELECT "Horse Name", "Place", "Grade", "Date (ISO)", "Date" FROM graded_stakes')
    assert row == ("Named Foal", "1", "G2", "2023-04-08", "8 April 2023")
