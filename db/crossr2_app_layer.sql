-- The app's runtime tables, rebuilt inside the v2 database from licensed v2 data.
--
-- The API (crossr_core) reads flat TEXT tables (crossr_core.sample_db.TABLES). This file
-- fills them from the v2 schemas so the app runs on licensed data without a rewrite:
--   sales_lots     <- sales.lot + sales.sale (Keeneland, Fasig-Tipton, OBS catalogs)
--   race_horses    <- core.horse (Equibase Data Hub)
--   race_seasons   <- racing.horse_year_summary, one row per horse and year plus a Career row
--   race_starts    <- racing.race_start + racing.race + ref.track
--   graded_stakes  <- ifha.race + ifha.placing
--   stallion_rankings  stays empty (no licensed source)
--   breeding_seasons  is emptied here, then build_app_layer.py loads data/breeding_seasons.csv
--                     (Jockey Club mares-bred report; load_breeding_seasons.py)
--
-- Run by scripts/crossr2/build_app_layer.py, which first creates the tables
-- (crossr_core.railway_db.ensure_schema) and pg_temp.app_sale_file (sale file -> the catalog
-- file name the price predictions are keyed by). Everything here is TEXT, like the old tables.

-- the app's name key (crossr_core.sample_db.name_key): drop "(...)", . ' , and curly ', upper-case
CREATE OR REPLACE FUNCTION pg_temp.app_key(n text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT upper(btrim(regexp_replace(
        regexp_replace(regexp_replace(coalesce(n, ''), '\(.*?\)', '', 'g'), '[.'',’]', '', 'g'),
        '\s+', ' ', 'g')))
$$;

-- ---------------------------------------------------------------------------------------------
TRUNCATE sales_lots, race_horses, race_seasons, race_starts, graded_stakes,
         breeding_seasons, stallion_rankings RESTART IDENTITY;

-- ---------------------------------------------------------------------------------------------
-- sales_lots: a lot shows the horse's registered name where one is known (catalog, Equibase,
-- another sale or a hand-typed pedigree: db/crossr2_lot_names.sql), else "SIRE x DAM 'YY"
INSERT INTO sales_lots (catalog_year, catalog_title, source_file, hip, name, name_key, sex,
                        sex_letter, sire, sire_key, dam, dam_key, damsire, damsire_key, color,
                        consignor, purchaser, barn, foaled_location, birth_year, price_raw,
                        price_num, is_rna, is_out, is_fasig)
SELECT s.year::text, s.title, f.app_source_file, l.hip, x.name, lower(x.name), l.sex, l.sex,
       l.sire_name, lower(l.sire_name), l.dam_name, lower(l.dam_name),
       l.damsire_name, lower(l.damsire_name), l.color, l.consignor, l.purchaser, l.barn,
       l.foaling_area, l.year_of_birth::text, l.price_raw,
       CASE WHEN l.price_usd IS NOT NULL THEN l.price_usd::float8::text END,
       CASE WHEN l.status = 'rna' THEN 'True' ELSE 'False' END,
       CASE WHEN l.status = 'out' THEN 'True' ELSE 'False' END,
       CASE WHEN s.house = 'Fasig-Tipton' THEN 'True' ELSE 'False' END
FROM sales.lot l
JOIN sales.sale s USING (sale_id)
JOIN pg_temp.app_sale_file f USING (source_file_id)
CROSS JOIN LATERAL (SELECT coalesce(nullif(btrim(l.registered_name), ''), nullif(btrim(l.horse_name), ''),
        l.sire_name || ' x ' || l.dam_name
        || CASE WHEN l.year_of_birth IS NOT NULL
                THEN ' ''' || lpad((l.year_of_birth % 100)::text, 2, '0') ELSE '' END) AS name) x
ORDER BY s.year, s.title, l.hip_number NULLS LAST, l.hip;

-- ---------------------------------------------------------------------------------------------
-- race_horses: one row per Data Hub horse. pedigree_key matches the pedigrees table
-- ("NAME", or "NAME (YYYY)" when two horses share a name).
CREATE TEMP TABLE app_horse AS
SELECT h.horse_id, h.name, pg_temp.app_key(h.name) AS k, h.year_of_birth, h.foaling_area,
       h.breed, h.color, h.sex, h.foaling_date, h.breeder, h.registration_number,
       h.sire_id, h.dam_id
FROM core.horse h;
CREATE INDEX ON app_horse (horse_id);

INSERT INTO race_horses (id, pedigree_key, name_key, foal_year, display_name, foaled_in, breed,
                         color, sex, foaled, sire, sire_refno, dam, dam_refno, damsire,
                         damsire_refno, breeder, equibase_refno, registry, status)
SELECT h.horse_id::text,
       CASE WHEN count(*) OVER (PARTITION BY h.k) > 1 AND h.year_of_birth IS NOT NULL
            THEN h.k || ' (' || h.year_of_birth || ')' ELSE h.k END,
       h.k, h.year_of_birth::text, h.name, h.foaling_area, h.breed, h.color, h.sex,
       h.foaling_date::text, s.name, s.registration_number, d.name, d.registration_number,
       ds.name, ds.registration_number, h.breeder, h.registration_number, 'T', 'ok'
FROM app_horse h
LEFT JOIN app_horse s ON s.horse_id = h.sire_id
LEFT JOIN app_horse d ON d.horse_id = h.dam_id
LEFT JOIN app_horse ds ON ds.horse_id = d.sire_id
WHERE h.k <> ''
ORDER BY h.horse_id;

-- ---------------------------------------------------------------------------------------------
-- race_seasons: surface codes D, T, E, J are the full dirt / turf / all-weather / jump totals;
-- O, F, K (off dirt, off turf, off jump) are subsets of them, so they are left out of the sums.
CREATE TEMP TABLE app_season AS
SELECT horse_id, year, sum(starts) AS starts, sum(wins) AS wins, sum(seconds) AS seconds,
       sum(thirds) AS thirds, sum(earnings_usd) AS earnings
FROM racing.horse_year_summary
WHERE surface IN ('D', 'T', 'E', 'J')
GROUP BY horse_id, year;

INSERT INTO race_seasons (id, horse_id, year, starts, firsts, seconds, thirds, earnings,
                          earnings_per_start)
SELECT row_number() OVER (ORDER BY horse_id, ord, year)::text, horse_id::text, label,
       starts::text, wins::text, seconds::text, thirds::text, round(earnings)::text,
       CASE WHEN starts > 0 THEN round(earnings / starts)::text END
FROM (
    SELECT horse_id, 0 AS ord, year, year::text AS label, starts, wins, seconds, thirds, earnings
    FROM app_season
    UNION ALL
    SELECT horse_id, 1, NULL, 'Career', sum(starts), sum(wins), sum(seconds), sum(thirds),
           sum(earnings)
    FROM app_season GROUP BY horse_id
) x;

-- ---------------------------------------------------------------------------------------------
-- race_starts: every start linked to a Data Hub horse (2023 charts + PP history lines)
INSERT INTO race_starts (id, horse_id, race_date, track, track_code, country, race_number,
                         race_name, grade, breed, place, esf)
SELECT s.start_id::text, s.horse_id::text, r.race_date::text, initcap(coalesce(t.name, r.track_id)),
       r.track_id, r.country, r.race_number::text, r.race_name, r.grade::text, r.breed,
       s.official_finish::text, s.speed_figure::text
FROM racing.race_start s
JOIN racing.race r USING (race_id)
LEFT JOIN ref.track t ON (t.country, t.track_id) = (r.country, r.track_id)
WHERE s.horse_id IS NOT NULL
ORDER BY s.horse_id, r.race_date, r.race_number;

UPDATE race_seasons rs SET highest_esf = m.esf
FROM (SELECT horse_id::text AS horse_id, extract(year FROM r.race_date)::int::text AS year,
             max(s.speed_figure)::text AS esf
      FROM racing.race_start s JOIN racing.race r USING (race_id)
      WHERE s.horse_id IS NOT NULL AND s.speed_figure IS NOT NULL
      GROUP BY 1, 2) m
WHERE rs.horse_id = m.horse_id AND rs.year = m.year;

-- ---------------------------------------------------------------------------------------------
-- graded_stakes: the IFHA sheet, in its original column names
INSERT INTO graded_stakes ("Race Name", "Horse Name", "Year Foaled", "Sex", "Place", "Country",
                           "Track", "Date", "Distance", "Age", "Purse", "Group",
                           "Race Conditions", "Date (ISO)", "Purse Source", "Purse (Local)",
                           "Purse Currency", "Distance (Metres)", "Colour", "Jockey",
                           "Horse Country Suffix", "Foaling Year", race_id, "Race Year", "Grade")
SELECT r.race_name, p.horse_name, p.year_foaled::text, p.sex, p.place::text, r.country, r.track,
       to_char(r.race_date, 'FMDD FMMonth YYYY'), r.distance_text, r.age,
       CASE WHEN r.purse_usd IS NOT NULL THEN '$' || to_char(r.purse_usd, 'FM999,999,999,999') END,
       r.grade, r.conditions, r.race_date::text, r.purse_source,
       to_char(r.purse_local, 'FM999,999,999,999'), r.purse_currency,
       to_char(r.distance_m, 'FM999,999'), p.colour, p.jockey,
       coalesce(p.country_suffix, 'N/A'), p.year_foaled::text, r.ifha_race_id::text,
       r.race_year::text, r.grade
FROM ifha.placing p
JOIN ifha.race r USING (ifha_race_id)
ORDER BY r.race_date, r.ifha_race_id, p.place NULLS LAST;
