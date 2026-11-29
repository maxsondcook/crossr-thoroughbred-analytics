-- CROSSR v2 database: licensed data only.
--   * Equibase Data Hub 2023 (past-performance cards + result charts + code book)
--   * IFHA graded/group stakes spreadsheet
--   * Sales: Keeneland, Fasig-Tipton, OBS (incl. OBS under-tack breezes)
-- Licensed race data only.
--
-- Conventions
--   * Scaled XML integers are converted on load: times -> seconds numeric(6,2), lengths and odds
--     -> numeric, speed/pace figures -> numeric(5,1).
--   * Codes stay as Equibase codes; ref.code holds their descriptions.
--   * Registration numbers are text (leading zeros, letter prefixes).
--   * Every loaded row can be traced to ref.source_file.

CREATE SCHEMA IF NOT EXISTS ref;
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS racing;
CREATE SCHEMA IF NOT EXISTS sales;
CREATE SCHEMA IF NOT EXISTS ifha;

-- ============================================================================================
-- ref: provenance and code book
-- ============================================================================================

CREATE TABLE ref.source_file (
    source_file_id  serial PRIMARY KEY,
    source          text NOT NULL CHECK (source IN (
                        'equibase_pp', 'equibase_chart', 'equibase_codebook',
                        'keeneland', 'fasig_tipton', 'obs', 'ifha')),
    path            text NOT NULL UNIQUE,          -- path under data/
    original_name   text,                          -- name in the delivery
    md5             char(32),
    bytes           bigint,
    loaded_at       timestamptz NOT NULL DEFAULT now()
);

-- Parameters sheet: one row per (XML element, code).
CREATE TABLE ref.code (
    element         text NOT NULL,                 -- XML element name, e.g. 'Medication'
    code            text NOT NULL,                 -- '' stands for the code book's "Space"
    description     text,
    PRIMARY KEY (element, code)
);

-- Track codes + Training centers sheets. Codes repeat across countries.
CREATE TABLE ref.track (
    country             text NOT NULL,
    track_id            text NOT NULL,
    name                text NOT NULL,
    state_province      text,
    is_training_center  boolean NOT NULL DEFAULT false,
    PRIMARY KEY (country, track_id)
);

-- ============================================================================================
-- core: horses and people (keyed by Equibase / Jockey Club identifiers only)
-- ============================================================================================

-- One row per Jockey Club registration number: runners, all six ancestors, track-record
-- holders. Sale and IFHA horses are linked to this table by matching; they never create rows.
CREATE TABLE core.horse (
    horse_id             bigserial PRIMARY KEY,
    registration_number  text NOT NULL UNIQUE,
    name                 text NOT NULL,            -- as published, incl. "(GB)" suffix
    name_key             text NOT NULL,            -- upper, suffix and punctuation stripped
    country_suffix       text,                     -- 'GB', 'IRE', ... parsed from name
    year_of_birth        smallint,                 -- NULL where the XML has 0
    foaling_date         date,
    foaling_area         text,
    sex                  char(1),
    color                text,
    breed                text,                     -- TB, QH, PT, AR, AP
    breeder              text,
    triple_crown_eligible text,
    sire_id              bigint REFERENCES core.horse,
    dam_id               bigint REFERENCES core.horse,
    first_source_file_id int REFERENCES ref.source_file,
    last_source_file_id  int REFERENCES ref.source_file
);
CREATE INDEX horse_name_yob_idx ON core.horse (name_key, year_of_birth);
CREATE INDEX horse_sire_idx ON core.horse (sire_id);
CREATE INDEX horse_dam_idx ON core.horse (dam_id);

-- Trainers, jockeys, owners by Equibase ExternalPartyId.
CREATE TABLE core.person (
    party_id      bigint PRIMARY KEY,
    first_name    text,
    middle_name   text,
    last_name     text,                            -- owner businesses: the stable name
    suffix        text,
    is_trainer    boolean NOT NULL DEFAULT false,
    is_jockey     boolean NOT NULL DEFAULT false,
    is_owner      boolean NOT NULL DEFAULT false,
    type_sources  text[]                           -- TE, JE, JF, O6, OF ... as seen
);

-- Hand-written pedigree trees (the app's pedigree map: {key: tree}). A tree is nested JSON:
-- {"Horse": "NAME (YOB)", "Sire": {...}, "Dam": {...}}. Linked to core.horse by matching.
CREATE TABLE core.pedigree (
    pedigree_key    text PRIMARY KEY,              -- the app's lookup key, e.g. 'A BILLION STARS'
    horse_name      text NOT NULL,                 -- top node's name without "(YOB)"
    name_key        text NOT NULL,
    year_of_birth   smallint,
    generations     smallint,                      -- depth of the tree
    tree            jsonb NOT NULL,
    source          text NOT NULL DEFAULT 'manual',
    horse_id        bigint REFERENCES core.horse,
    match_method    text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX pedigree_name_yob_idx ON core.pedigree (name_key, year_of_birth);
CREATE INDEX pedigree_horse_idx ON core.pedigree (horse_id);

-- ============================================================================================
-- racing: Equibase Data Hub
-- ============================================================================================

-- One row per race, whether it came from a 2023 card, a 2023 chart, a past-performance line
-- (2011-2023 history) or a scratch-history line. Card and chart for the same race merge here.
CREATE TABLE racing.race (
    race_id               bigserial PRIMARY KEY,
    country               text NOT NULL,
    track_id              text NOT NULL,
    race_date             date NOT NULL,
    race_number           integer NOT NULL,        -- foreign PP lines carry race IDs here (up to 1.3M)
    day_evening           char(1) NOT NULL DEFAULT 'D',
    UNIQUE (country, track_id, race_date, race_number, day_evening),

    -- conditions
    breed                 text,
    race_name             text,
    abbreviated_name      text,
    race_type             text,                    -- code: CLM, ALW, AOC, MSW, STK ...
    race_type_text        text,                    -- chart TYPE, spelled out
    grade                 smallint CHECK (grade BETWEEN 1 AND 3),
    grade_exception       text,                    -- L = listed, NL
    stakes_indicator      text,
    division              smallint,
    purse_usd             numeric(12,2),
    available_money_usd   numeric(12,2),
    guaranteed_indicator  text,                    -- A added / G guaranteed
    min_claim_price_usd   numeric(12,2),
    max_claim_price_usd   numeric(12,2),
    conditions_code       text,                    -- e.g. 'NW1$ X'
    condensed_conditions  text,
    condition_text        text,                    -- full conditions / RACE_TEXT
    age_restriction       text,
    age_restriction_text  text,                    -- chart AGE_RESTRICTIONS
    sex_restriction       text,
    restriction_type      text,                    -- A auction / R restricted / S state-bred
    distance_value        integer,                 -- as delivered (furlongs x100 when unit F)
    distance_unit         text,                    -- F, Y, M
    distance_furlongs     numeric(6,3),            -- normalised on load
    distance_text         text,                    -- '1 1/16M'
    about_distance        boolean,
    course_type           text,
    surface               char(1),                 -- D / T
    chute_start           boolean,
    post_time             time,
    number_of_runners     smallint,                -- entered (card)
    number_of_starters    smallint,                -- ran
    official              boolean,
    wager_text            text,
    program_selections    text,

    -- conditions on the day and result (chart, or past-performance line)
    track_condition       text,                    -- FT, GD, MY, SY, FM, YL ...
    sealed                boolean,
    off_turf              boolean,
    weather               text,
    temperature_f         smallint,
    wind_speed            smallint,
    wind_direction        text,
    rail_distance_ft      integer,
    run_up_distance_ft    integer,
    timer_type            char(1),                 -- E electronic / H hand
    start_description     text,
    class_rating          integer,
    track_variant         integer,                 -- chart DTV
    win_time_s            numeric(7,3),
    par_time_s            numeric(7,3),
    pace_call_1           integer,
    pace_call_2           integer,
    pace_final            integer,
    wps_pool_usd          numeric(14,2),
    footnotes             text,
    race_comment          text,
    chart_card_id         text,
    chart_course_id       text,
    chart_course_desc     text,

    -- where this race was seen
    in_card               boolean NOT NULL DEFAULT false,
    in_chart              boolean NOT NULL DEFAULT false,
    in_pp_history         boolean NOT NULL DEFAULT false,
    card_source_file_id   int REFERENCES ref.source_file,
    chart_source_file_id  int REFERENCES ref.source_file
);
CREATE INDEX race_date_idx ON racing.race (race_date);
CREATE INDEX race_graded_idx ON racing.race (grade) WHERE grade IS NOT NULL;

CREATE TABLE racing.race_fraction (
    race_id   bigint NOT NULL REFERENCES racing.race ON DELETE CASCADE,
    fraction  text NOT NULL,                       -- 1-5, W (win)
    time_s    numeric(7,3),
    printed   boolean,
    PRIMARY KEY (race_id, fraction)
);

CREATE TABLE racing.race_purse_enhancement (
    race_id           bigint NOT NULL REFERENCES racing.race ON DELETE CASCADE,
    seq               smallint NOT NULL,
    enhancement_type  text NOT NULL,               -- state-bred fund, breeder award, NTRA ...
    include_or_plus   char(1),                     -- I included / P plus
    amount_usd        numeric(12,2),
    PRIMARY KEY (race_id, seq)
);

CREATE TABLE racing.race_wager_offered (
    race_id     bigint NOT NULL REFERENCES racing.race ON DELETE CASCADE,
    sequence    smallint NOT NULL,
    wager_text  text NOT NULL,
    PRIMARY KEY (race_id, sequence)
);

CREATE TABLE racing.race_exotic_payoff (
    race_id       bigint NOT NULL REFERENCES racing.race ON DELETE CASCADE,
    wager_number  smallint NOT NULL,
    wager_type    text NOT NULL,
    winners       text,                            -- '1-3-5'
    payoff        numeric(12,2),
    num_tickets   numeric(14,2),
    pool_total    numeric(14,2),
    PRIMARY KEY (race_id, wager_number)
);

CREATE TABLE racing.race_earning_split (
    race_id     bigint NOT NULL REFERENCES racing.race ON DELETE CASCADE,
    position    smallint NOT NULL CHECK (position BETWEEN 1 AND 10),
    amount_usd  numeric(12,2) NOT NULL,
    PRIMARY KEY (race_id, position)
);

-- The first three finishers of a past race ("company line"), kept because for 2021-2022 races
-- we often only have the one horse that later ran in 2023.
CREATE TABLE racing.race_top3 (
    race_id            bigint NOT NULL REFERENCES racing.race ON DELETE CASCADE,
    official_position  smallint NOT NULL,
    horse_name         text NOT NULL,
    position_at_finish smallint,
    lengths_ahead      numeric(6,2),
    weight_lb          smallint,
    PRIMARY KEY (race_id, official_position, horse_name)
);

CREATE TABLE racing.race_claim (
    race_id            bigint NOT NULL REFERENCES racing.race ON DELETE CASCADE,
    voided             boolean NOT NULL DEFAULT false,
    claim_number       smallint NOT NULL,
    horse_name         text NOT NULL,
    horse_id           bigint REFERENCES core.horse,
    new_owner          text,
    new_trainer_first  text,
    new_trainer_middle text,
    new_trainer_last   text,
    new_trainer_suffix text,
    price_usd          numeric(12,2),
    void_reason        text,
    PRIMARY KEY (race_id, voided, claim_number)
);

-- Scratches: chart SCRATCH (2023) and the horses' ScratchDetail history, merged.
CREATE TABLE racing.race_scratch (
    race_id           bigint NOT NULL REFERENCES racing.race ON DELETE CASCADE,
    horse_name        text NOT NULL,
    horse_id          bigint REFERENCES core.horse,
    breed             text,
    reason_code       text,                        -- ScratchReason (PP history)
    reason_text       text,                        -- chart REASON
    last_track_id     text,
    last_race_date    date,
    last_race_number  integer,
    last_finish       smallint,
    from_chart        boolean NOT NULL DEFAULT false,
    from_history      boolean NOT NULL DEFAULT false,
    PRIMARY KEY (race_id, horse_name)
);
CREATE INDEX race_scratch_horse_idx ON racing.race_scratch (horse_id);

-- Current track record per track x distance x surface (latest card wins).
CREATE TABLE racing.track_record (
    country         text NOT NULL,
    track_id        text NOT NULL,
    distance_value  integer NOT NULL,
    distance_unit   text NOT NULL,
    course_type     text NOT NULL,
    surface         char(1) NOT NULL,
    record_type     text NOT NULL,                 -- CER, CNR, ETR ...
    horse_id        bigint REFERENCES core.horse,
    horse_age       smallint,
    record_date     date,
    weight_lb       smallint,
    time_s          numeric(7,3),
    as_of_date      date NOT NULL,                 -- card date it was read from
    PRIMARY KEY (country, track_id, distance_value, distance_unit, course_type, surface, record_type)
);

-- Pre-race entry on a 2023 card (includes horses later scratched).
CREATE TABLE racing.race_entry (
    race_id               bigint NOT NULL REFERENCES racing.race ON DELETE CASCADE,
    horse_id              bigint NOT NULL REFERENCES core.horse,
    program_number        text,
    post_position         smallint,
    coupled_type          text,
    eligibility           text,
    weight_lb             smallint,
    equipment             text,
    medication            text,
    apprentice_type       text,
    apprentice_allowance  smallint,
    scratch_indicator     text,                    -- A also-eligible, M main-track-only, S scratched
    claimed_price_usd     numeric(12,2),
    morning_line_odds     text,                    -- '20/1'
    morning_line_decimal  numeric(7,2),            -- 20.00
    trainer_id            bigint REFERENCES core.person,
    jockey_id             bigint REFERENCES core.person,
    owner_id              bigint REFERENCES core.person,
    owner_name            text,
    owner_silks           text,
    saddle_cloth_color    text,
    todays_class_rating   integer,
    PRIMARY KEY (race_id, horse_id)
);
CREATE INDEX race_entry_horse_idx ON racing.race_entry (horse_id);

-- One row per horse that ran: 2023 chart entries + all past-performance lines.
-- Chart rows get horse_id via the same day's card (track/date/race/name).
CREATE TABLE racing.race_start (
    start_id              bigserial PRIMARY KEY,
    race_id               bigint NOT NULL REFERENCES racing.race ON DELETE CASCADE,
    horse_name            text NOT NULL,
    horse_id              bigint REFERENCES core.horse,  -- NULL only if a chart name failed to match
    UNIQUE (race_id, horse_name),
    axcis_key             text,
    age                   smallint,
    sex                   char(1),
    post_position         smallint,
    program_number        text,
    start_position        smallint,
    weight_lb             smallint,
    medication            text,
    equipment             text,
    apprentice_type       text,
    apprentice_allowance  smallint,
    official_finish       smallint,
    dq                    boolean,
    placed                boolean,
    dead_heat             boolean,
    odds                  numeric(7,2),            -- final odds-to-1
    favorite              text,
    nonbetting            boolean,
    coupled               text,
    claim_price_usd       numeric(12,2),
    claimed               boolean,
    earnings_usd          numeric(12,2),
    earnings_local        numeric(14,2),
    earnings_currency     text,
    speed_figure          numeric(5,1),
    speed_index           integer,
    speed_rating          integer,                 -- chart SPEED_RATING
    pace_figure_1         numeric(5,1),
    pace_figure_2         numeric(5,1),
    pace_figure_3         numeric(5,1),
    class_rating          integer,
    foreign_rating        integer,
    finish_time_s         numeric(7,3),            -- NULL when not timed (XML 0)
    win_payoff            numeric(8,2),
    place_payoff          numeric(8,2),
    show_payoff           numeric(8,2),
    show_payoff_2         numeric(8,2),
    short_comment         text,
    long_comment          text,
    chart_comment         text,
    jockey_id             bigint REFERENCES core.person,
    trainer_id            bigint REFERENCES core.person,
    owner_id              bigint REFERENCES core.person,
    owner_name            text,
    from_pp               boolean NOT NULL DEFAULT false,
    from_chart            boolean NOT NULL DEFAULT false
);
CREATE INDEX race_start_horse_idx ON racing.race_start (horse_id);

-- Position and margin at each call. Chart wins over the past-performance line for 2023 races.
CREATE TABLE racing.race_start_call (
    start_id        bigint NOT NULL REFERENCES racing.race_start ON DELETE CASCADE,
    point_of_call   text NOT NULL,                 -- S, 1-5, F
    position        smallint,
    lengths_ahead   numeric(6,2),
    lengths_behind  numeric(6,2),
    printed         boolean,
    PRIMARY KEY (start_id, point_of_call)
);

-- Starts/wins/earnings per horse x year x surface x country (latest card's figures win).
CREATE TABLE racing.horse_year_summary (
    horse_id        bigint NOT NULL REFERENCES core.horse,
    year            smallint NOT NULL,
    surface         text NOT NULL,
    country         text NOT NULL,
    breed           text NOT NULL,
    starts          smallint NOT NULL,
    wins            smallint NOT NULL,
    seconds         smallint NOT NULL,
    thirds          smallint NOT NULL,
    earnings_usd    numeric(14,2),
    earnings_local  numeric(14,2),
    currency        text,
    as_of_date      date NOT NULL,
    PRIMARY KEY (horse_id, year, surface, country, breed)
);

CREATE TABLE racing.workout (
    horse_id         bigint NOT NULL REFERENCES core.horse,
    work_date        date NOT NULL,
    country          text NOT NULL,
    track_id         text NOT NULL,                -- track or training center
    distance_value   integer NOT NULL,
    distance_unit    text,
    distance_furlongs numeric(6,3),
    distance_text    text,
    course_type      text,
    surface          char(1),
    track_condition  text,
    time_s           numeric(7,3),
    workout_type     text,                         -- B breezing, H handily, D driving
    from_gate        boolean,
    dogs_up          boolean,
    rider_type       text,
    rank             smallint,
    rank_group_size  smallint,
    comment          text,
    PRIMARY KEY (horse_id, work_date, country, track_id, distance_value)
);

-- ============================================================================================
-- sales: Keeneland, Fasig-Tipton, OBS
-- ============================================================================================

CREATE TABLE sales.sale (
    sale_id         serial PRIMARY KEY,
    house           text NOT NULL CHECK (house IN ('Keeneland', 'Fasig-Tipton', 'OBS')),
    title           text NOT NULL,                 -- cleaned catalog title
    year            smallint NOT NULL,
    category        text CHECK (category IN (
                        'yearling', 'two_year_old', 'breeding_stock', 'mixed',
                        'horses_of_racing_age', 'dispersal', 'other')),
    start_date      date,
    house_sale_code text,                          -- OBS sale_id
    UNIQUE (house, title, year)
);

CREATE TABLE sales.lot (
    lot_id               bigserial PRIMARY KEY,
    sale_id              int NOT NULL REFERENCES sales.sale,
    hip                  text NOT NULL,            -- as printed, e.g. '0201', '12A'
    hip_number           integer,
    session              smallint,
    UNIQUE (sale_id, hip),

    -- the horse as catalogued
    horse_name           text,                     -- NULL for unnamed foals
    name_key             text,
    sex                  char(1),
    color                text,
    year_of_birth        smallint,
    foaling_date         date,
    foaling_area         text,
    sire_name            text,
    sire_key             text,
    sire_yob             smallint,
    dam_name             text,
    dam_key              text,
    dam_yob              smallint,
    damsire_name         text,
    damsire_key          text,
    bc_nominated         boolean,
    first_foal           boolean,
    second_foal          boolean,

    -- breeding-stock lots
    covering_sire        text,
    cover_date           date,
    pregnancy_status     text,
    sold_as_code         text,
    sold_as_description  text,

    -- the sale
    property_line        text,                     -- raw consignor line
    consignor            text,
    purchaser            text,
    barn                 text,
    status               text NOT NULL CHECK (status IN ('sold', 'rna', 'out', 'private', 'unknown')),
    post_sale            boolean,
    price_raw            text,
    price_usd            numeric(12,2),            -- hammer price (sold) or final bid (RNA)
    virtual_inspection   text,

    -- links to Equibase horses (by name + year of birth + sire + dam)
    horse_id             bigint REFERENCES core.horse,
    sire_id              bigint REFERENCES core.horse,
    dam_id               bigint REFERENCES core.horse,
    match_method         text,                     -- 'name+yob+sire+dam', 'dam+yob+sire', ...

    -- the horse's name where the catalog has none (db/crossr2_lot_names.sql)
    registered_name        text,
    registered_name_key    text,
    registered_name_source text CHECK (registered_name_source IN
                               ('catalog', 'equibase', 'other_sale', 'manual_pedigree')),
    registered_name_lot_id bigint,                 -- the lot that gave the name ('other_sale')

    source_file_id       int REFERENCES ref.source_file
);
CREATE INDEX lot_horse_idx ON sales.lot (horse_id);
CREATE INDEX lot_dam_idx ON sales.lot (dam_key, year_of_birth);
CREATE INDEX lot_sire_idx ON sales.lot (sire_key);

-- OBS under-tack breeze shows (2-year-olds in training).
CREATE TABLE sales.breeze (
    lot_id         bigint PRIMARY KEY REFERENCES sales.lot ON DELETE CASCADE,
    distance_text  text,                           -- '1/8', '1/4', 'G' (gallop)
    distance_furlongs numeric(4,2),
    time_s         numeric(7,3),
    actual_date    date,
    expected_date  date,
    set_number     smallint,
    group_number   smallint,
    is_bullet      boolean                         -- OBS is_bt
);

-- ============================================================================================
-- ifha: graded / group stakes, worldwide, 2003-2026
-- ============================================================================================

CREATE TABLE ifha.race (
    ifha_race_id      integer PRIMARY KEY,         -- spreadsheet race_id
    race_name         text NOT NULL,
    country           text NOT NULL,
    track             text,
    race_date         date NOT NULL,
    race_year         smallint NOT NULL,
    grade             text NOT NULL CHECK (grade IN ('G1', 'G2', 'G3')),
    distance_text     text,
    distance_m        integer,
    age               text,
    conditions        text,
    purse_usd         numeric(14,2),
    purse_local       numeric(14,2),
    purse_currency    text,
    purse_source      text,
    race_id           bigint REFERENCES racing.race  -- the Equibase race, where it is one
);
CREATE INDEX ifha_race_date_idx ON ifha.race (race_date);

CREATE TABLE ifha.placing (
    ifha_race_id    integer NOT NULL REFERENCES ifha.race ON DELETE CASCADE,
    place           smallint,                      -- NULL where the sheet says N/A
    horse_name      text NOT NULL,
    name_key        text NOT NULL,
    country_suffix  text,
    year_foaled     smallint,
    sex             char(1),
    colour          text,
    jockey          text,
    horse_id        bigint REFERENCES core.horse,
    match_method    text
);
CREATE UNIQUE INDEX ifha_placing_uq ON ifha.placing (ifha_race_id, coalesce(place, 0), horse_name);
CREATE INDEX ifha_placing_horse_idx ON ifha.placing (horse_id);
