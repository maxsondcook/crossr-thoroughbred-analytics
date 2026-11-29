-- Names for lots catalogued without one.
--
-- Fasig-Tipton catalogs never carry a horse's later registered name (every lot is just its
-- pedigree), and unnamed foals at Keeneland and OBS are the same. This fills
-- sales.lot.registered_name from licensed sources only, in order of trust:
--
--   catalog          the lot's own catalog name
--   equibase         the Equibase Data Hub horse the lot is linked to (sales.lot.horse_id)
--   other_sale       another catalog lot with the same sire, dam and year of birth, a compatible
--                    sex and exactly one distinct name (registered_name_lot_id says which)
--   manual_pedigree  a hand-typed pedigree (core.pedigree, source 'manual') with the same sire,
--                    dam and year of birth and exactly one distinct name
--
-- Where the candidates disagree, the lot stays unnamed rather than guess. The IFHA sheet has
-- no sire or dam, so it cannot link a lot to a name and is not used here.
--
-- Idempotent: safe to run again on a loaded database (python scripts/crossr2/name_lots.py).

ALTER TABLE sales.lot
    ADD COLUMN IF NOT EXISTS registered_name        text,
    ADD COLUMN IF NOT EXISTS registered_name_key    text,
    ADD COLUMN IF NOT EXISTS registered_name_source text,
    ADD COLUMN IF NOT EXISTS registered_name_lot_id bigint;

UPDATE sales.lot SET registered_name = NULL, registered_name_key = NULL,
                     registered_name_source = NULL, registered_name_lot_id = NULL
WHERE registered_name_source IS NOT NULL;

-- the v2 name key (scripts/crossr2/hub_extract.py name_key): drop a trailing "(GB)", then
-- everything but letters and digits, upper-cased. "(YOB)" from pedigree nodes is dropped too.
CREATE OR REPLACE FUNCTION pg_temp.lot_name_key(n text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT nullif(regexp_replace(upper(regexp_replace(coalesce(n, ''), '(\s*\([^)]*\))+\s*$', '')),
                                 '[^A-Z0-9]', '', 'g'), '')
$$;

-- sexes that can be the same horse at two ages (a colt can be a horse or gelding later)
CREATE OR REPLACE FUNCTION pg_temp.lot_sex_group(s text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN s IN ('F', 'M') THEN 'F' WHEN s IN ('C', 'H', 'G', 'R') THEN 'M' END
$$;

-- 1. catalog names (a "SIRE x DAM 'YY" placeholder is not a name)
UPDATE sales.lot
SET registered_name = btrim(horse_name),
    registered_name_key = coalesce(nullif(name_key, ''), pg_temp.lot_name_key(horse_name)),
    registered_name_source = 'catalog'
WHERE nullif(btrim(horse_name), '') IS NOT NULL
  AND horse_name NOT ILIKE coalesce(sire_name, '') || ' x ' || coalesce(dam_name, '') || '%';

-- 2. the linked Equibase horse
UPDATE sales.lot l
SET registered_name = h.name, registered_name_key = h.name_key, registered_name_source = 'equibase'
FROM core.horse h
WHERE h.horse_id = l.horse_id AND l.registered_name IS NULL;

-- 3. the same horse named in another catalog
WITH named AS (
    SELECT lot_id, registered_name, registered_name_key, sire_key, dam_key, year_of_birth,
           pg_temp.lot_sex_group(sex) AS sg
    FROM sales.lot
    WHERE registered_name_source = 'catalog'
      AND sire_key <> '' AND dam_key <> '' AND year_of_birth IS NOT NULL
), cand AS (
    SELECT l.lot_id, count(DISTINCT n.registered_name_key) AS n_names,
           min(n.lot_id) AS from_lot
    FROM sales.lot l
    JOIN named n ON n.sire_key = l.sire_key AND n.dam_key = l.dam_key
                AND n.year_of_birth = l.year_of_birth
                AND (n.sg IS NULL OR pg_temp.lot_sex_group(l.sex) IS NULL
                     OR n.sg = pg_temp.lot_sex_group(l.sex))
    WHERE l.registered_name IS NULL
    GROUP BY l.lot_id
)
UPDATE sales.lot l
SET registered_name = n.registered_name, registered_name_key = n.registered_name_key,
    registered_name_source = 'other_sale', registered_name_lot_id = n.lot_id
FROM cand c JOIN sales.lot n ON n.lot_id = c.from_lot
WHERE c.lot_id = l.lot_id AND c.n_names = 1;

-- 4. hand-typed pedigrees
WITH ped AS (
    SELECT horse_name, name_key, year_of_birth,
           pg_temp.lot_name_key(tree -> 'Sire' ->> 'Horse') AS sire_key,
           pg_temp.lot_name_key(tree -> 'Dam' ->> 'Horse') AS dam_key
    FROM core.pedigree
    WHERE source = 'manual' AND year_of_birth IS NOT NULL
), cand AS (
    SELECT l.lot_id, count(DISTINCT p.name_key) AS n_names, min(p.horse_name) AS name,
           min(p.name_key) AS name_key
    FROM sales.lot l
    JOIN ped p ON p.sire_key = l.sire_key AND p.dam_key = l.dam_key AND p.year_of_birth = l.year_of_birth
    WHERE l.registered_name IS NULL
    GROUP BY l.lot_id
)
UPDATE sales.lot l
SET registered_name = c.name, registered_name_key = c.name_key, registered_name_source = 'manual_pedigree'
FROM cand c
WHERE c.lot_id = l.lot_id AND c.n_names = 1;
