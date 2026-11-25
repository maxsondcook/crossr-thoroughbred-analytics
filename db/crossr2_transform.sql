-- CROSSR v2: staging (all-text tables in schema "stage", loaded by scripts/crossr2/load.py) ->
-- final tables (db/crossr2_schema.sql). Runs in one transaction. Precedence rules are in
-- docs/crossr2-schema.md.

-- ------------------------------------------------------------------ helpers
CREATE OR REPLACE FUNCTION stage.b(v text) RETURNS boolean LANGUAGE sql IMMUTABLE AS
$$ SELECT CASE v WHEN 't' THEN true WHEN 'f' THEN false END $$;
CREATE OR REPLACE FUNCTION stage.i(v text) RETURNS integer LANGUAGE sql IMMUTABLE AS
$$ SELECT CASE WHEN v ~ '^-?\d+(\.0+)?$' THEN split_part(v, '.', 1)::integer END $$;
CREATE OR REPLACE FUNCTION stage.n(v text) RETURNS numeric LANGUAGE sql IMMUTABLE AS
$$ SELECT CASE WHEN v ~ '^-?\d*\.?\d+([eE][-+]?\d+)?$' THEN v::numeric END $$;
CREATE OR REPLACE FUNCTION stage.d(v text) RETURNS date LANGUAGE sql IMMUTABLE AS
$$ SELECT CASE WHEN v ~ '^\d{4}-\d{2}-\d{2}$' THEN v::date END $$;
CREATE OR REPLACE FUNCTION stage.tm(v text) RETURNS time LANGUAGE sql IMMUTABLE AS
$$ SELECT CASE WHEN v ~ '^\d{1,2}:\d{2}$' THEN v::time END $$;
-- 0 means "not timed / none" for these
CREATE OR REPLACE FUNCTION stage.pos(v numeric) RETURNS numeric LANGUAGE sql IMMUTABLE AS
$$ SELECT CASE WHEN v > 0 THEN v END $$;

-- ------------------------------------------------------------------ ref
INSERT INTO ref.code (element, code, description)
SELECT element, coalesce(code, ''), description FROM stage.code ON CONFLICT DO NOTHING;

INSERT INTO ref.track (country, track_id, name, state_province, is_training_center)
SELECT country, track_id, name, state_province, stage.b(is_training_center) FROM stage.track
ON CONFLICT DO NOTHING;

-- source files: every card, chart and sales file
INSERT INTO ref.source_file (source, path)
SELECT DISTINCT 'equibase_pp', path FROM stage.card_race
UNION SELECT DISTINCT 'equibase_chart', path FROM stage.chart_race
UNION SELECT DISTINCT CASE WHEN source_path LIKE 'data/obs%' THEN 'obs'
                           WHEN source_path ILIKE 'sales_data/keeneland%' THEN 'keeneland'
                           ELSE 'fasig_tipton' END, source_path FROM stage.lot
UNION SELECT 'ifha', 'data/graded_stakes.csv'
UNION SELECT 'equibase_codebook', 'equibase_hub/reference/equibase_parameters.xlsx'
ON CONFLICT (path) DO NOTHING;
UPDATE ref.source_file f SET md5 = x.md5, bytes = CASE WHEN x.bytes ~ '^[0-9]+$' THEN x.bytes::bigint END, original_name = x.original
FROM stage.file_index x WHERE f.path = x.path;

-- ------------------------------------------------------------------ core.horse
INSERT INTO core.horse (registration_number, name, name_key, country_suffix, year_of_birth, foaling_date,
                        foaling_area, sex, color, breed, breeder, triple_crown_eligible,
                        first_source_file_id, last_source_file_id)
SELECT h.reg, h.name, h.name_key, nullif(h.country_suffix, ''), stage.i(h.year_of_birth),
       stage.d(h.foaling_date), h.foaling_area, h.sex, h.color, h.breed, h.breeder, h.triple_crown_eligible,
       f1.source_file_id, f2.source_file_id
FROM stage.horse h
LEFT JOIN ref.source_file f1 ON f1.path = h.first_path
LEFT JOIN ref.source_file f2 ON f2.path = h.last_path
WHERE h.reg IS NOT NULL AND h.name IS NOT NULL;

UPDATE core.horse c SET sire_id = s.horse_id
FROM stage.horse h JOIN core.horse s ON s.registration_number = h.sire_reg
WHERE c.registration_number = h.reg;
UPDATE core.horse c SET dam_id = d.horse_id
FROM stage.horse h JOIN core.horse d ON d.registration_number = h.dam_reg
WHERE c.registration_number = h.reg;

-- ------------------------------------------------------------------ core.person
-- PP party IDs, then chart jockey/trainer keys that the PPs never named.
INSERT INTO core.person (party_id, first_name, middle_name, last_name, suffix, is_trainer, is_jockey,
                         is_owner, type_sources)
SELECT stage.i(party_id), first_name, middle_name, last_name, suffix, stage.b(is_trainer),
       stage.b(is_jockey), stage.b(is_owner), type_sources::text[]
FROM stage.person WHERE stage.i(party_id) > 0;

INSERT INTO core.person (party_id, first_name, middle_name, last_name, suffix, is_jockey)
SELECT DISTINCT ON (stage.i(jockey_id)) stage.i(jockey_id), jockey_first, jockey_middle, jockey_last,
       jockey_suffix, true
FROM stage.chart_entry WHERE stage.i(jockey_id) > 0
ON CONFLICT (party_id) DO UPDATE SET is_jockey = true,
    suffix = coalesce(core.person.suffix, excluded.suffix);
INSERT INTO core.person (party_id, first_name, middle_name, last_name, suffix, is_trainer)
SELECT DISTINCT ON (stage.i(trainer_id)) stage.i(trainer_id), trainer_first, trainer_middle, trainer_last,
       trainer_suffix, true
FROM stage.chart_entry WHERE stage.i(trainer_id) > 0
ON CONFLICT (party_id) DO UPDATE SET is_trainer = true,
    suffix = coalesce(core.person.suffix, excluded.suffix);

-- ------------------------------------------------------------------ racing.race
-- Charts have no country: take it from the card for the same track and date.
CREATE TEMP TABLE chart_country AS
SELECT DISTINCT ON (track_id, race_date) track_id, race_date, country
FROM stage.card_race ORDER BY track_id, race_date, country;

CREATE TEMP TABLE chart_race_k AS
SELECT coalesce(cc.country, 'USA') AS country, c.*
FROM stage.chart_race c LEFT JOIN chart_country cc USING (track_id, race_date);

CREATE TEMP TABLE race_keys AS
SELECT country, track_id, race_date, race_number, day_evening FROM stage.card_race
UNION SELECT country, track_id, race_date, race_number, card_id FROM chart_race_k
UNION SELECT country, track_id, race_date, race_number, day_evening FROM stage.pp_race
UNION SELECT country, track_id, race_date, race_number, day_evening FROM stage.scratch_hist;
DELETE FROM race_keys WHERE stage.d(race_date) IS NULL OR stage.i(race_number) IS NULL
                         OR country IS NULL OR track_id IS NULL;

INSERT INTO racing.race (
    country, track_id, race_date, race_number, day_evening,
    breed, race_name, abbreviated_name, race_type, race_type_text, grade, grade_exception, stakes_indicator,
    division, purse_usd, available_money_usd, guaranteed_indicator, min_claim_price_usd, max_claim_price_usd,
    conditions_code, condensed_conditions, condition_text, age_restriction, age_restriction_text,
    sex_restriction, restriction_type, distance_value, distance_unit, distance_furlongs, distance_text,
    about_distance, course_type, surface, chute_start, post_time, number_of_runners, number_of_starters,
    official, wager_text, program_selections,
    track_condition, sealed, off_turf, weather, temperature_f, wind_speed, wind_direction, rail_distance_ft,
    run_up_distance_ft, timer_type, start_description, class_rating, track_variant, win_time_s, par_time_s,
    pace_call_1, pace_call_2, pace_final, wps_pool_usd, footnotes, race_comment, chart_card_id,
    chart_course_id, chart_course_desc,
    in_card, in_chart, in_pp_history, card_source_file_id, chart_source_file_id)
SELECT DISTINCT ON (k.country, k.track_id, k.race_date, k.race_number, k.day_evening)
    k.country, k.track_id, k.race_date::date, stage.i(k.race_number), coalesce(k.day_evening, 'D'),
    coalesce(c.breed, p.breed, ch.breed),
    coalesce(c.race_name, p.race_name),
    p.abbreviated_name,
    coalesce(c.race_type, p.race_type, s.race_type),
    ch.race_type_text,
    stage.i(coalesce(c.grade, p.grade)),
    p.grade_exception, p.stakes_indicator,
    stage.i(coalesce(c.division, p.division)),
    coalesce(stage.n(c.purse_usd), stage.n(p.purse_usd), stage.n(ch.purse_usd), stage.n(s.purse_usd)),
    stage.n(p.available_money),
    c.guaranteed_indicator,
    stage.n(c.min_claim),
    coalesce(stage.n(c.max_claim), stage.n(p.max_claim)),
    coalesce(c.conditions_code, p.conditions_code),
    coalesce(p.condensed_conditions, s.condensed_conditions),
    coalesce(c.condition_text, ch.race_text, p.race_text, s.race_text),
    coalesce(c.age_restriction, p.age_restriction),
    ch.age_restriction_text,
    coalesce(c.sex_restriction, p.sex_restriction),
    coalesce(c.restriction_type, p.restriction_type),
    stage.i(coalesce(c.distance_value, p.distance_value, ch.distance_value, s.distance_value)),
    coalesce(c.distance_unit, p.distance_unit, ch.distance_unit, s.distance_unit),
    stage.n(coalesce(c.distance_furlongs, p.distance_furlongs, ch.distance_furlongs, s.distance_furlongs)),
    coalesce(c.distance_text, p.distance_text, s.distance_text),
    stage.b(coalesce(c.about_distance, p.about_distance, ch.about_distance, s.about_distance)),
    coalesce(c.course_type, p.course_type, ch.course_id, s.course_type),
    coalesce(c.surface, ch.surface, p.surface, s.surface),
    stage.b(coalesce(c.chute_start, p.chute_start)),
    stage.tm(c.post_time),
    stage.i(c.number_of_runners),
    stage.i(p.number_of_starters),
    stage.b(p.official),
    c.wager_text, c.program_selections,
    coalesce(ch.track_condition, p.track_condition, s.track_condition),
    stage.b(coalesce(ch.sealed, p.sealed)),
    stage.b(p.off_turf),
    coalesce(ch.weather, p.weather),
    CASE WHEN stage.i(p.temperature) BETWEEN -40 AND 130 THEN stage.i(p.temperature) END,  -- 8026 etc. are typos
    stage.i(coalesce(ch.wind_speed, p.wind_speed)),
    coalesce(ch.wind_direction, p.wind_direction),
    stage.i(coalesce(ch.rail_distance, p.rail_distance)),
    stage.i(coalesce(ch.run_up_distance, p.run_up_distance)),
    p.timer_type,
    ch.start_description,
    stage.i(ch.class_rating),
    stage.i(ch.track_variant),
    stage.pos(stage.n(ch.win_time_s)),
    stage.pos(stage.n(ch.par_time_s)),
    stage.i(ch.pace_call_1), stage.i(ch.pace_call_2), stage.i(ch.pace_final),
    stage.n(ch.wps_pool),
    ch.footnotes,
    p.race_comment,
    ch.card_id, ch.course_id, ch.course_desc,
    c.race_number IS NOT NULL, ch.race_number IS NOT NULL, p.race_number IS NOT NULL,
    fc.source_file_id, fh.source_file_id
FROM race_keys k
LEFT JOIN stage.card_race c USING (country, track_id, race_date, race_number, day_evening)
LEFT JOIN chart_race_k ch ON (ch.country, ch.track_id, ch.race_date, ch.race_number, ch.card_id)
                           = (k.country, k.track_id, k.race_date, k.race_number, k.day_evening)
LEFT JOIN stage.pp_race p ON (p.country, p.track_id, p.race_date, p.race_number, p.day_evening)
                           = (k.country, k.track_id, k.race_date, k.race_number, k.day_evening)
LEFT JOIN LATERAL (SELECT * FROM stage.scratch_hist x
                   WHERE (x.country, x.track_id, x.race_date, x.race_number, x.day_evening)
                       = (k.country, k.track_id, k.race_date, k.race_number, k.day_evening) LIMIT 1) s ON true
LEFT JOIN ref.source_file fc ON fc.path = c.path
LEFT JOIN ref.source_file fh ON fh.path = ch.path
ORDER BY k.country, k.track_id, k.race_date, k.race_number, k.day_evening;

-- handy lookup from the staging key to race_id
CREATE TEMP TABLE rk AS
SELECT race_id, country, track_id, race_date::text AS race_date, race_number::text AS race_number, day_evening
FROM racing.race;
CREATE INDEX ON rk (country, track_id, race_date, race_number, day_evening);
CREATE TEMP TABLE rkc AS  -- chart key (no country)
SELECT r.race_id, ch.track_id, ch.race_date, ch.race_number, ch.card_id
FROM chart_race_k ch JOIN rk r ON (r.country, r.track_id, r.race_date, r.race_number, r.day_evening)
                               = (ch.country, ch.track_id, ch.race_date, ch.race_number, ch.card_id);
CREATE INDEX ON rkc (track_id, race_date, race_number, card_id);

-- ------------------------------------------------------------------ race children
-- fractions: chart where the race has one (1-5 + W from WIN_TIME), else the PP line
INSERT INTO racing.race_fraction (race_id, fraction, time_s, printed)
SELECT r.race_id, f.fraction, stage.n(f.v), true
FROM chart_race_k ch
JOIN rkc r ON (r.track_id, r.race_date, r.race_number, r.card_id) = (ch.track_id, ch.race_date, ch.race_number, ch.card_id)
CROSS JOIN LATERAL (VALUES ('1', ch.f1), ('2', ch.f2), ('3', ch.f3), ('4', ch.f4), ('5', ch.f5),
                           ('W', ch.win_time_s)) f(fraction, v)
WHERE stage.n(f.v) > 0
ON CONFLICT DO NOTHING;
INSERT INTO racing.race_fraction (race_id, fraction, time_s, printed)
SELECT r.race_id, f.fraction, stage.n(f.time_s), stage.b(f.printed)
FROM stage.pp_fraction f JOIN rk r USING (country, track_id, race_date, race_number, day_evening)
WHERE NOT EXISTS (SELECT 1 FROM racing.race x WHERE x.race_id = r.race_id AND x.in_chart)
  AND stage.n(f.time_s) > 0
ON CONFLICT DO NOTHING;

INSERT INTO racing.race_purse_enhancement (race_id, seq, enhancement_type, include_or_plus, amount_usd)
SELECT r.race_id, stage.i(seq), enhancement_type, include_or_plus, stage.n(amount_usd)
FROM stage.purse_enh JOIN rk r USING (country, track_id, race_date, race_number, day_evening)
ON CONFLICT DO NOTHING;

INSERT INTO racing.race_wager_offered (race_id, sequence, wager_text)
SELECT r.race_id, stage.i(sequence), wager_text
FROM stage.wager_offered JOIN rk r USING (country, track_id, race_date, race_number, day_evening)
WHERE wager_text IS NOT NULL
ON CONFLICT DO NOTHING;

INSERT INTO racing.race_exotic_payoff (race_id, wager_number, wager_type, winners, payoff, num_tickets, pool_total)
SELECT r.race_id, stage.i(wager_number), coalesce(wager_type, ''), winners, stage.n(payoff),
       stage.n(num_tickets), stage.n(pool_total)
FROM stage.chart_exotic e JOIN rkc r USING (track_id, race_date, race_number, card_id)
ON CONFLICT DO NOTHING;

INSERT INTO racing.race_earning_split (race_id, position, amount_usd)
SELECT r.race_id, stage.i(position), stage.n(amount_usd)
FROM stage.chart_split JOIN rkc r USING (track_id, race_date, race_number, card_id)
ON CONFLICT DO NOTHING;

INSERT INTO racing.race_top3 (race_id, official_position, horse_name, position_at_finish, lengths_ahead, weight_lb)
SELECT r.race_id, stage.i(official_position), horse_name, stage.i(position_at_finish), stage.n(lengths_ahead),
       stage.i(weight_lb)
FROM stage.pp_top3 JOIN rk r USING (country, track_id, race_date, race_number, day_evening)
WHERE horse_name IS NOT NULL
ON CONFLICT DO NOTHING;

-- names on the card for each race, to give chart rows a registration number
CREATE TEMP TABLE card_names AS
SELECT r.race_id, e.name_key, min(h.horse_id) AS horse_id
FROM stage.entry e
JOIN rk r USING (country, track_id, race_date, race_number, day_evening)
JOIN core.horse h ON h.registration_number = e.reg
GROUP BY 1, 2;
CREATE UNIQUE INDEX ON card_names (race_id, name_key);

INSERT INTO racing.race_claim (race_id, voided, claim_number, horse_name, horse_id, new_owner, new_trainer_first,
                               new_trainer_middle, new_trainer_last, new_trainer_suffix, price_usd, void_reason)
SELECT r.race_id, stage.b(c.voided), stage.i(c.claim_number), c.horse_name, cn.horse_id, c.new_owner,
       c.new_trainer_first, c.new_trainer_middle, c.new_trainer_last, c.new_trainer_suffix,
       stage.n(c.price_usd), c.void_reason
FROM stage.chart_claim c JOIN rkc r USING (track_id, race_date, race_number, card_id)
LEFT JOIN card_names cn ON (cn.race_id, cn.name_key) = (r.race_id, c.name_key)
WHERE c.horse_name IS NOT NULL
ON CONFLICT DO NOTHING;

-- scratches: chart first, then the horses' scratch history
INSERT INTO racing.race_scratch (race_id, horse_name, horse_id, breed, reason_text, last_track_id, last_race_date,
                                 last_race_number, last_finish, from_chart)
SELECT r.race_id, s.horse_name, cn.horse_id, s.breed, s.reason_text, s.last_track_id, stage.d(s.last_race_date),
       stage.i(s.last_race_number), stage.i(s.last_finish), true
FROM stage.chart_scratch s JOIN rkc r USING (track_id, race_date, race_number, card_id)
LEFT JOIN card_names cn ON (cn.race_id, cn.name_key) = (r.race_id, s.name_key)
WHERE s.horse_name IS NOT NULL
ON CONFLICT DO NOTHING;
INSERT INTO racing.race_scratch (race_id, horse_name, horse_id, reason_code, from_history)
SELECT r.race_id, s.horse_name, h.horse_id, s.reason_code, true
FROM stage.scratch_hist s JOIN rk r USING (country, track_id, race_date, race_number, day_evening)
JOIN core.horse h ON h.registration_number = s.reg
WHERE s.horse_name IS NOT NULL
ON CONFLICT (race_id, horse_name) DO UPDATE
    SET horse_id = coalesce(racing.race_scratch.horse_id, excluded.horse_id),
        reason_code = excluded.reason_code, from_history = true;

INSERT INTO racing.track_record (country, track_id, distance_value, distance_unit, course_type, surface,
                                 record_type, horse_id, horse_age, record_date, weight_lb, time_s, as_of_date)
SELECT t.country, t.track_id, stage.i(t.distance_value), t.distance_unit, coalesce(t.course_type, ''),
       coalesce(t.surface, ''), t.record_type, h.horse_id, stage.i(t.horse_age), stage.d(t.record_date),
       stage.i(t.weight_lb), stage.n(t.time_s), stage.d(t.as_of_date)
FROM stage.track_record t LEFT JOIN core.horse h ON h.registration_number = t.reg
WHERE stage.i(t.distance_value) IS NOT NULL AND t.record_type IS NOT NULL
ON CONFLICT DO NOTHING;

-- ------------------------------------------------------------------ entries and starts
INSERT INTO racing.race_entry (race_id, horse_id, program_number, post_position, coupled_type, eligibility,
    weight_lb, equipment, medication, apprentice_type, apprentice_allowance, scratch_indicator,
    claimed_price_usd, morning_line_odds, morning_line_decimal, trainer_id, jockey_id, owner_id, owner_name,
    owner_silks, saddle_cloth_color, todays_class_rating)
SELECT r.race_id, h.horse_id, e.program_number, stage.i(e.post_position), e.coupled_type, e.eligibility,
       stage.i(e.weight_lb), e.equipment, e.medication, e.apprentice_type, stage.i(e.apprentice_allowance),
       e.scratch_indicator, stage.n(e.claimed_price_usd), e.morning_line_odds, stage.n(e.morning_line_decimal),
       p1.party_id, p2.party_id, p3.party_id, e.owner_name, e.owner_silks, e.saddle_cloth_color,
       stage.i(e.todays_class_rating)
FROM stage.entry e
JOIN rk r USING (country, track_id, race_date, race_number, day_evening)
JOIN core.horse h ON h.registration_number = e.reg
LEFT JOIN core.person p1 ON p1.party_id = stage.i(e.trainer_id)
LEFT JOIN core.person p2 ON p2.party_id = stage.i(e.jockey_id)
LEFT JOIN core.person p3 ON p3.party_id = stage.i(e.owner_id)
ON CONFLICT DO NOTHING;

-- starts from past-performance lines
INSERT INTO racing.race_start (race_id, horse_name, horse_id, post_position, program_number, weight_lb,
    medication, equipment, apprentice_type, apprentice_allowance, official_finish, dq, placed, dead_heat, odds,
    favorite, nonbetting, coupled, claim_price_usd, claimed, earnings_usd, earnings_local, speed_figure,
    speed_index, pace_figure_1, pace_figure_2, pace_figure_3, class_rating, foreign_rating, finish_time_s,
    short_comment, long_comment, jockey_id, trainer_id, owner_id, owner_name, from_pp)
SELECT r.race_id, s.horse_name, h.horse_id, stage.i(s.post_position), s.program_number, stage.i(s.weight_lb),
       s.medication, s.equipment, s.apprentice_type, stage.i(s.apprentice_allowance), stage.i(s.official_finish),
       stage.b(s.dq), stage.b(s.placed), stage.b(s.dead_heat), stage.n(s.odds), s.favorite, stage.b(s.nonbetting),
       s.coupled, stage.n(s.claim_price_usd), stage.b(s.claimed), stage.n(s.earnings_usd),
       stage.n(s.earnings_local), stage.n(s.speed_figure), stage.i(s.speed_index), stage.n(s.pace_figure_1),
       stage.n(s.pace_figure_2), stage.n(s.pace_figure_3), stage.i(s.class_rating), stage.i(s.foreign_rating),
       stage.n(s.finish_time_s), s.short_comment, s.long_comment,
       pj.party_id, pt.party_id, po.party_id, s.owner_name, true
FROM stage.pp_start s
JOIN rk r USING (country, track_id, race_date, race_number, day_evening)
JOIN core.horse h ON h.registration_number = s.reg
LEFT JOIN core.person pj ON pj.party_id = stage.i(s.jockey_id)
LEFT JOIN core.person pt ON pt.party_id = stage.i(s.trainer_id)
LEFT JOIN core.person po ON po.party_id = stage.i(s.owner_id)
WHERE s.horse_name IS NOT NULL
ON CONFLICT (race_id, horse_name) DO NOTHING;

-- chart starters: match to the card (or an existing PP start) by name; chart values win on the day
CREATE TEMP TABLE chart_start AS
SELECT r.race_id, e.*, coalesce(cn.horse_id, ps.horse_id) AS horse_id_m, ps.start_id AS pp_start_id
FROM stage.chart_entry e
JOIN rkc r USING (track_id, race_date, race_number, card_id)
LEFT JOIN card_names cn ON (cn.race_id, cn.name_key) = (r.race_id, e.name_key)
LEFT JOIN LATERAL (SELECT x.start_id, x.horse_id FROM racing.race_start x JOIN core.horse hh USING (horse_id)
                   WHERE x.race_id = r.race_id AND hh.name_key = e.name_key LIMIT 1) ps ON true
WHERE e.horse_name IS NOT NULL;

UPDATE racing.race_start s SET
    axcis_key = c.axcis_key, age = stage.i(c.age), sex = c.sex,
    post_position = coalesce(stage.i(c.post_position), s.post_position),
    program_number = coalesce(c.program_number, s.program_number),
    start_position = stage.i(c.start_position),
    weight_lb = coalesce(stage.i(c.weight_lb), s.weight_lb),
    medication = coalesce(c.medication, s.medication), equipment = coalesce(c.equipment, s.equipment),
    official_finish = coalesce(stage.i(c.official_finish), s.official_finish),
    dq = coalesce(c.dh_dq LIKE '%dq%', s.dq), dead_heat = coalesce(c.dh_dq LIKE 'dh%', s.dead_heat),
    odds = coalesce(stage.n(c.odds), s.odds),
    claim_price_usd = coalesce(stage.n(c.claim_price_usd), s.claim_price_usd),
    finish_time_s = coalesce(stage.pos(stage.n(c.finish_time_s)), s.finish_time_s),
    speed_rating = stage.i(c.speed_rating),
    win_payoff = stage.n(c.win_payoff), place_payoff = stage.n(c.place_payoff),
    show_payoff = stage.n(c.show_payoff), show_payoff_2 = stage.n(c.show_payoff_2),
    chart_comment = c.chart_comment,
    jockey_id = coalesce(s.jockey_id, stage.i(c.jockey_id)), trainer_id = coalesce(s.trainer_id, stage.i(c.trainer_id)),
    owner_name = coalesce(s.owner_name, c.owner_name), from_chart = true
FROM chart_start c WHERE s.start_id = c.pp_start_id;

INSERT INTO racing.race_start (race_id, horse_name, horse_id, axcis_key, age, sex, post_position, program_number,
    start_position, weight_lb, medication, equipment, official_finish, dq, dead_heat, odds, claim_price_usd,
    finish_time_s, speed_rating, win_payoff, place_payoff, show_payoff, show_payoff_2, chart_comment,
    jockey_id, trainer_id, owner_name, from_chart)
SELECT c.race_id, c.horse_name, c.horse_id_m, c.axcis_key, stage.i(c.age), c.sex, stage.i(c.post_position),
       c.program_number, stage.i(c.start_position), stage.i(c.weight_lb), c.medication, c.equipment,
       stage.i(c.official_finish), c.dh_dq LIKE '%dq%', c.dh_dq LIKE 'dh%', stage.n(c.odds),
       stage.n(c.claim_price_usd), stage.pos(stage.n(c.finish_time_s)), stage.i(c.speed_rating),
       stage.n(c.win_payoff), stage.n(c.place_payoff), stage.n(c.show_payoff), stage.n(c.show_payoff_2),
       c.chart_comment, (SELECT party_id FROM core.person WHERE party_id = stage.i(c.jockey_id)),
       (SELECT party_id FROM core.person WHERE party_id = stage.i(c.trainer_id)), c.owner_name, true
FROM chart_start c WHERE c.pp_start_id IS NULL
ON CONFLICT (race_id, horse_name) DO NOTHING;

-- points of call: chart for chart starters, PP lines for the rest
CREATE TEMP TABLE chart_map AS
SELECT DISTINCT ON (cs.race_id, cs.name_key) cs.race_id, cs.name_key,
       coalesce(cs.pp_start_id, x.start_id) AS start_id
FROM chart_start cs
LEFT JOIN racing.race_start x ON x.race_id = cs.race_id AND x.horse_name = cs.horse_name
ORDER BY cs.race_id, cs.name_key;
CREATE INDEX ON chart_map (race_id, name_key);
INSERT INTO racing.race_start_call (start_id, point_of_call, position, lengths_behind, printed)
SELECT m.start_id, c.point_of_call, stage.i(c.position), stage.n(c.lengths_behind), true
FROM stage.chart_call c
JOIN rkc r USING (track_id, race_date, race_number, card_id)
JOIN chart_map m ON m.race_id = r.race_id AND m.name_key = c.name_key
WHERE c.point_of_call IS NOT NULL AND m.start_id IS NOT NULL
ON CONFLICT DO NOTHING;
INSERT INTO racing.race_start_call (start_id, point_of_call, position, lengths_ahead, lengths_behind, printed)
SELECT s.start_id, c.point_of_call, stage.i(c.position), stage.n(c.lengths_ahead), stage.n(c.lengths_behind),
       stage.b(c.printed)
FROM stage.pp_call c
JOIN rk r USING (country, track_id, race_date, race_number, day_evening)
JOIN core.horse h ON h.registration_number = c.reg
JOIN racing.race_start s ON s.race_id = r.race_id AND s.horse_id = h.horse_id AND NOT s.from_chart
WHERE c.point_of_call IS NOT NULL
ON CONFLICT DO NOTHING;

-- ------------------------------------------------------------------ per-horse tables
INSERT INTO racing.horse_year_summary (horse_id, year, surface, country, breed, starts, wins, seconds, thirds,
                                       earnings_usd, earnings_local, currency, as_of_date)
SELECT h.horse_id, stage.i(y.year), coalesce(y.surface, ''), coalesce(y.country, ''), coalesce(y.breed, ''),
       stage.i(y.starts), stage.i(y.wins), stage.i(y.seconds), stage.i(y.thirds), stage.n(y.earnings_usd),
       stage.n(y.earnings_local), y.currency, stage.d(y.as_of_date)
FROM stage.year_summary y JOIN core.horse h ON h.registration_number = y.reg
WHERE stage.i(y.year) IS NOT NULL
ON CONFLICT DO NOTHING;

INSERT INTO racing.workout (horse_id, work_date, country, track_id, distance_value, distance_unit,
    distance_furlongs, distance_text, course_type, surface, track_condition, time_s, workout_type, from_gate,
    dogs_up, rider_type, rank, rank_group_size, comment)
SELECT h.horse_id, stage.d(w.work_date), coalesce(w.country, ''), coalesce(w.track_id, ''),
       stage.i(w.distance_value), w.distance_unit, stage.n(w.distance_furlongs), w.distance_text, w.course_type,
       w.surface, w.track_condition, stage.n(w.time_s), w.workout_type, coalesce(stage.b(w.from_gate), false),
       coalesce(stage.b(w.dogs_up), false), w.rider_type, stage.i(w.rank), stage.i(w.rank_group_size), w.comment
FROM stage.workout w JOIN core.horse h ON h.registration_number = w.reg
WHERE stage.d(w.work_date) IS NOT NULL AND stage.i(w.distance_value) IS NOT NULL
ON CONFLICT DO NOTHING;

-- ------------------------------------------------------------------ sales
INSERT INTO sales.sale (house, title, year, category, start_date, house_sale_code)
SELECT house, title, stage.i(year), category, stage.d(start_date), house_sale_code FROM stage.sale
ON CONFLICT DO NOTHING;

INSERT INTO sales.lot (sale_id, hip, hip_number, session, horse_name, name_key, sex, color, year_of_birth,
    foaling_date, foaling_area, sire_name, sire_key, sire_yob, dam_name, dam_key, dam_yob, damsire_name,
    damsire_key, bc_nominated, first_foal, second_foal, covering_sire, cover_date, pregnancy_status, sold_as_code,
    sold_as_description, property_line, consignor, purchaser, barn, status, post_sale, price_raw, price_usd,
    virtual_inspection, source_file_id)
SELECT s.sale_id, l.hip, stage.i(l.hip_number), stage.i(l.session), l.horse_name, l.name_key, nullif(l.sex, ''),
       l.color, stage.i(l.year_of_birth), stage.d(l.foaling_date), l.foaling_area, l.sire_name, l.sire_key,
       stage.i(l.sire_yob), l.dam_name, l.dam_key, stage.i(l.dam_yob), l.damsire_name, l.damsire_key,
       stage.b(l.bc_nominated), stage.b(l.first_foal), stage.b(l.second_foal), l.covering_sire,
       stage.d(l.cover_date), l.pregnancy_status, l.sold_as_code, l.sold_as_description, l.property_line,
       l.consignor, l.purchaser, l.barn, l.status, stage.b(l.post_sale), l.price_raw, stage.n(l.price_usd),
       l.virtual_inspection, f.source_file_id
FROM stage.lot l
JOIN sales.sale s ON (s.house, s.title, s.year) = (l.house, l.title, stage.i(l.year))
LEFT JOIN ref.source_file f ON f.path = l.source_path
ON CONFLICT DO NOTHING;

INSERT INTO sales.breeze (lot_id, distance_text, distance_furlongs, time_s, actual_date, expected_date,
                          set_number, group_number, is_bullet)
SELECT l.lot_id, b.distance_text, stage.n(b.distance_furlongs), stage.n(b.time_s), stage.d(b.actual_date),
       stage.d(b.expected_date), stage.i(b.set_number), stage.i(b.group_number), stage.b(b.is_bullet)
FROM stage.breeze b
JOIN sales.sale s ON (s.house, s.title, s.year) = (b.house, b.title, stage.i(b.year))
JOIN sales.lot l ON (l.sale_id, l.hip) = (s.sale_id, b.hip)
ON CONFLICT DO NOTHING;

-- link lots to Equibase horses: name + year of birth + sire + dam, then dam + year + sire for
-- unnamed foals (one candidate only)
WITH m AS (
    SELECT l.lot_id, min(h.horse_id) AS horse_id, count(*) AS n
    FROM sales.lot l
    JOIN core.horse h ON h.name_key = l.name_key AND h.year_of_birth = l.year_of_birth
    JOIN core.horse s ON s.horse_id = h.sire_id AND s.name_key = l.sire_key
    JOIN core.horse d ON d.horse_id = h.dam_id AND d.name_key = l.dam_key
    WHERE l.name_key IS NOT NULL GROUP BY 1)
UPDATE sales.lot l SET horse_id = m.horse_id, match_method = 'name+yob+sire+dam'
FROM m WHERE m.lot_id = l.lot_id AND m.n = 1;
WITH m AS (
    SELECT l.lot_id, min(h.horse_id) AS horse_id, count(*) AS n
    FROM sales.lot l
    JOIN core.horse d ON d.name_key = l.dam_key
    JOIN core.horse h ON h.dam_id = d.horse_id AND h.year_of_birth = l.year_of_birth
    JOIN core.horse s ON s.horse_id = h.sire_id AND s.name_key = l.sire_key
    WHERE l.horse_id IS NULL GROUP BY 1)
UPDATE sales.lot l SET horse_id = m.horse_id, match_method = 'dam+yob+sire'
FROM m WHERE m.lot_id = l.lot_id AND m.n = 1;
UPDATE sales.lot l SET sire_id = h.sire_id, dam_id = h.dam_id
FROM core.horse h WHERE h.horse_id = l.horse_id;

-- ------------------------------------------------------------------ IFHA
INSERT INTO ifha.race (ifha_race_id, race_name, country, track, race_date, race_year, grade, distance_text,
                       distance_m, age, conditions, purse_usd, purse_local, purse_currency, purse_source)
SELECT stage.i(ifha_race_id), race_name, country, track, stage.d(race_date), stage.i(race_year), grade,
       distance_text, stage.i(distance_m), age, conditions, stage.n(purse_usd), stage.n(purse_local),
       purse_currency, purse_source
FROM stage.ifha_race WHERE stage.d(race_date) IS NOT NULL
ON CONFLICT DO NOTHING;

INSERT INTO ifha.placing (ifha_race_id, place, horse_name, name_key, country_suffix, year_foaled, sex, colour, jockey)
SELECT stage.i(p.ifha_race_id), stage.i(p.place), p.horse_name, coalesce(p.name_key, ''), p.country_suffix,
       stage.i(p.year_foaled), nullif(p.sex, ''), p.colour, p.jockey
FROM stage.ifha_placing p JOIN ifha.race r ON r.ifha_race_id = stage.i(p.ifha_race_id)
WHERE p.horse_name IS NOT NULL
ON CONFLICT DO NOTHING;

-- link IFHA placings to horses (name + year foaled, one candidate) and US races to Equibase races
WITH m AS (
    SELECT p.ctid AS c, min(h.horse_id) AS horse_id, count(*) AS n
    FROM ifha.placing p JOIN core.horse h ON h.name_key = p.name_key AND h.year_of_birth = p.year_foaled
    GROUP BY 1)
UPDATE ifha.placing p SET horse_id = m.horse_id, match_method = 'name+yob'
FROM m WHERE p.ctid = m.c AND m.n = 1;

WITH m AS (
    SELECT r.ifha_race_id, min(x.race_id) AS race_id, count(DISTINCT x.race_id) AS n
    FROM ifha.race r
    JOIN ifha.placing p ON p.ifha_race_id = r.ifha_race_id AND p.place = 1 AND p.horse_id IS NOT NULL
    JOIN racing.race_start s ON s.horse_id = p.horse_id AND s.official_finish = 1
    JOIN racing.race x ON x.race_id = s.race_id AND x.race_date = r.race_date
    GROUP BY 1)
UPDATE ifha.race r SET race_id = m.race_id FROM m WHERE m.ifha_race_id = r.ifha_race_id AND m.n = 1;
