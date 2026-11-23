"""Equibase Data Hub XML -> de-duplicated staging CSVs for the CROSSR v2 database.

Usage:
    python -I scripts/crossr2/hub_extract.py data/equibase_hub data/crossr2_stage [--limit N]

Reads index.csv, parses every past-performance card and result chart in date order (7 worker
processes), converts units, and writes one CSV per staging table into the output folder. All
values are written as text; empty = NULL. Types are applied later in db/crossr2_transform.sql.

De-duplication (a horse's history repeats on every card it is entered on):
  * races from past-performance lines, their starts, calls, fractions, top-3: first seen wins
  * workouts, scratch history: first seen wins
  * horse year summaries, track records: latest card wins (files are processed in date order)
  * horses and people: first non-empty value of each field wins
Left out: pooled-wager cards (file level), foreign simulcast races (SimulcastFlag = Y), and
every breed but Thoroughbred (KEEP_BREEDS): QH, Arabian, Paint, Appaloosa and mixed-breed races,
non-TB horses, and their history.
"""
from __future__ import annotations

import csv
import re
import sys
from multiprocessing import Pool
from pathlib import Path

from lxml import etree

POOLED = re.compile(r"^(EQ[A-Z]|BC[A-Z]|SP\d|S1\d|KDF|KAR|RAS|DUB|CCP)$")
KEEP_BREEDS = {"TB"}  # Thoroughbreds only: other breeds' races, starters, history and horses are left out

# ----------------------------------------------------------------------------- conversions


def t(el, path: str) -> str:
    """Stripped text at path ('' if missing)."""
    x = el.find(path) if path else el
    return (x.text or "").strip() if x is not None else ""


def date(v: str) -> str:
    """'2023-01-01+00:00' -> '2023-01-01'."""
    return v[:10] if v else ""


def yn(v: str) -> str:
    return {"Y": "t", "N": "f"}.get(v.strip().upper(), "") if v else ""


def present(v: str) -> str:
    """Indicator elements that are either a code letter or empty -> boolean."""
    return "t" if v else ""


def scaled(v: str, div: int, zero_null: bool = False) -> str:
    """Integer text divided by div ('4820', 100 -> '48.2'). Empty/invalid -> ''."""
    if not v:
        return ""
    try:
        n = int(v)
    except ValueError:
        return ""
    if zero_null and n == 0:
        return ""
    return str(n / div)


def race_time(v: str, unit: str) -> str:
    """Race/horse times: hundredths of a second, but thousandths for yard (Quarter Horse) races."""
    return scaled(v, 1000 if unit == "Y" else 100, zero_null=True)


def furlongs(value: str, unit: str) -> str:
    """DistanceId -> furlongs. F: furlongs x100; Y: yards; M: metres."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return ""
    if unit == "F":
        return str(round(n / 100, 3))
    if unit == "Y":
        return str(round(n / 220, 3))
    if unit == "M":
        return str(round(n / 201.168, 3))
    return ""


def nz(v: str) -> str:
    """'0' -> '' for fields where 0 means unknown."""
    return "" if v in ("0", "0.00", "-1") else v


SUFFIX = re.compile(r"\s*\(([A-Z]{2,4})\)\s*$")


def name_key(name: str) -> str:
    """'Accessories (GB)' -> 'ACCESSORIES'; punctuation and spaces dropped."""
    return re.sub(r"[^A-Z0-9]", "", SUFFIX.sub("", name.upper())) if name else ""


def suffix(name: str) -> str:
    m = SUFFIX.search(name.upper()) if name else None
    return m.group(1) if m else ""


def ml_decimal(odds: str) -> str:
    """Morning line '20/1' -> '20.0', '9/5' -> '1.8'."""
    m = re.fullmatch(r"(\d+)\s*/\s*(\d+)", odds or "")
    return str(round(int(m.group(1)) / int(m.group(2)), 2)) if m and int(m.group(2)) else ""


def post_time(v: str) -> str:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})\s*([AP]M)?", (v or "").strip(), re.I)
    if not m:
        return ""
    h, mi, ap = int(m.group(1)), m.group(2), (m.group(3) or "").upper()
    if ap == "PM" and h < 12:
        h += 12
    if ap == "AM" and h == 12:
        h = 0
    return f"{h:02d}:{mi}" if h < 24 else ""


# ----------------------------------------------------------------------------- tables

COLS = {
    "card_race": "country track_id race_date race_number day_evening breed race_name race_type grade "
                 "purse_usd guaranteed_indicator min_claim max_claim conditions_code condition_text "
                 "age_restriction sex_restriction restriction_type distance_value distance_unit "
                 "distance_furlongs distance_text about_distance course_type surface chute_start "
                 "post_time number_of_runners division wager_text program_selections path",
    "purse_enh": "country track_id race_date race_number day_evening seq enhancement_type include_or_plus amount_usd",
    "wager_offered": "country track_id race_date race_number day_evening sequence wager_text",
    "entry": "country track_id race_date race_number day_evening reg horse_name name_key program_number "
             "post_position coupled_type eligibility weight_lb equipment medication apprentice_type "
             "apprentice_allowance scratch_indicator claimed_price_usd morning_line_odds morning_line_decimal "
             "trainer_id jockey_id owner_id owner_name owner_silks saddle_cloth_color todays_class_rating",
    "horse": "reg name name_key country_suffix year_of_birth foaling_date foaling_area sex color breed "
             "breeder triple_crown_eligible sire_reg dam_reg first_path last_path",
    "person": "party_id first_name middle_name last_name suffix is_trainer is_jockey is_owner type_sources",
    "pp_race": "country track_id race_date race_number day_evening breed official race_type race_name "
               "abbreviated_name race_text grade grade_exception stakes_indicator conditions_code "
               "condensed_conditions age_restriction sex_restriction restriction_type max_claim purse_usd "
               "available_money distance_value distance_unit distance_furlongs distance_text about_distance "
               "course_type surface chute_start track_condition sealed off_turf weather temperature "
               "wind_speed wind_direction rail_distance run_up_distance timer_type number_of_starters "
               "race_comment division",
    "pp_fraction": "country track_id race_date race_number day_evening fraction time_s printed",
    "pp_top3": "country track_id race_date race_number day_evening official_position horse_name "
               "position_at_finish lengths_ahead weight_lb",
    "pp_start": "country track_id race_date race_number day_evening reg horse_name official_finish dq placed "
                "dead_heat earnings_usd earnings_local post_position program_number weight_lb medication "
                "equipment apprentice_type apprentice_allowance odds favorite nonbetting coupled claim_price_usd "
                "claimed speed_figure speed_index pace_figure_1 pace_figure_2 pace_figure_3 class_rating "
                "foreign_rating finish_time_s short_comment long_comment jockey_id trainer_id owner_id owner_name",
    "pp_call": "country track_id race_date race_number day_evening reg point_of_call position "
               "lengths_ahead lengths_behind printed",
    "year_summary": "reg year surface country breed starts wins seconds thirds earnings_usd earnings_local "
                    "currency as_of_date",
    "workout": "reg work_date country track_id distance_value distance_unit distance_furlongs distance_text "
               "course_type surface track_condition time_s workout_type from_gate dogs_up rider_type rank "
               "rank_group_size comment",
    "scratch_hist": "country track_id race_date race_number day_evening reg horse_name track_name race_type "
                    "race_text condensed_conditions purse_usd distance_value distance_unit distance_furlongs "
                    "distance_text about_distance course_type surface track_condition scratched reason_code",
    "track_record": "country track_id distance_value distance_unit course_type surface record_type reg "
                    "horse_age record_date weight_lb time_s as_of_date",
    "chart_race": "track_id race_date race_number card_id track_name breed race_type_text purse_usd race_text "
                  "age_restriction_text distance_value distance_unit distance_furlongs about_distance course_id "
                  "course_desc surface class_rating track_condition sealed weather wind_direction wind_speed "
                  "start_description post_time track_variant win_time_s par_time_s pace_call_1 pace_call_2 "
                  "pace_final rail_distance run_up_distance wps_pool footnotes f1 f2 f3 f4 f5 path",
    "chart_split": "track_id race_date race_number card_id position amount_usd",
    "chart_exotic": "track_id race_date race_number card_id wager_number wager_type winners payoff num_tickets pool_total",
    "chart_claim": "track_id race_date race_number card_id voided claim_number horse_name name_key new_owner "
                   "new_trainer_first new_trainer_middle new_trainer_last new_trainer_suffix price_usd void_reason",
    "chart_scratch": "track_id race_date race_number card_id horse_name name_key breed reason_text last_track_id "
                     "last_race_date last_race_number last_finish",
    "chart_entry": "track_id race_date race_number card_id horse_name name_key axcis_key breed age sex weight_lb "
                   "medication equipment post_position program_number start_position official_finish dh_dq "
                   "finish_time_s speed_rating odds claim_price_usd win_payoff place_payoff show_payoff "
                   "show_payoff_2 chart_comment owner_name jockey_id jockey_first jockey_middle jockey_last "
                   "jockey_suffix trainer_id trainer_first trainer_middle trainer_last trainer_suffix",
    "chart_call": "track_id race_date race_number card_id name_key point_of_call position lengths_behind",
}
COLS = {k: v.split() for k, v in COLS.items()}

# ----------------------------------------------------------------------------- past performances


def horse_row(h, sire_reg="", dam_reg="", path=""):
    name = t(h, "HorseName")
    return (t(h, "RegistrationNumber"), name, name_key(name), suffix(name), nz(t(h, "YearOfBirth")),
            date(t(h, "FoalingDate")), t(h, "FoalingArea"), t(h, "Sex/Value"), t(h, "Color/Value"),
            t(h, "BreedType/Value"), t(h, "BreederName"), t(h, "EligibilityType/Value"), sire_reg, dam_reg,
            path, path)


def person(el, role, out):
    if el is None:
        return ""
    pid = nz(t(el, "ExternalPartyId"))
    if pid:
        out.append((pid, t(el, "FirstName"), t(el, "MiddleName"), t(el, "LastName"), "", role,
                    t(el, "TypeSource")))
    return pid


def distance(d, unit_path="DistanceUnit/Value"):
    v, u = t(d, "DistanceId"), t(d, unit_path)
    return v, u, furlongs(v, u), t(d, "PublishedValue"), present(t(d, "AboutDistanceIndicator"))


def parse_pp(path: str) -> dict:
    out = {k: [] for k in ("card_race", "purse_enh", "wager_offered", "entry", "horse", "people", "pp_race",
                           "pp_fraction", "pp_top3", "pp_start", "pp_call", "year_summary", "workout",
                           "scratch_hist", "track_record")}
    root = etree.parse(path, etree.XMLParser(huge_tree=True)).getroot()
    country, track, rdate = t(root, "Track/Country"), t(root, "Track/TrackID"), date(t(root, "RaceDate"))
    people = out["people"]
    for race in root.iterfind("Race"):
        if t(race, "SimulcastFlag") == "Y" or t(race, "BreedType/Value") not in KEEP_BREEDS:
            continue
        key = (country, track, rdate, t(race, "RaceNumber"), t(race, "DayEvening") or "D")
        dv, du, df, dt, da = distance(race.find("Distance"))
        out["card_race"].append((*key, t(race, "BreedType/Value"), t(race, "RaceName"), t(race, "RaceType/RaceType"),
                                 t(race, "Grade"), t(race, "PurseUSA"), t(race, "GuaranteedIndicator/Value"),
                                 nz(t(race, "MinimumClaimPrice")), nz(t(race, "MaximumClaimPrice")),
                                 t(race, "ConditionsOfRace"), t(race, "ConditionText"), t(race, "AgeRestriction/Value"),
                                 t(race, "SexRestriction/Value"), t(race, "RestrictionType/Value"), dv, du, df, dt, da,
                                 t(race, "Course/CourseType/Value"), t(race, "Course/Surface/Value"),
                                 yn(t(race, "ChuteStart")), post_time(t(race, "PostTime")), t(race, "NumberOfRunners"),
                                 t(race, "Division"), t(race, "WagerText"), t(race, "ProgramSelections"), path))
        for i, pe in enumerate(race.iterfind("PurseEnhancement"), 1):
            out["purse_enh"].append((*key, i, t(pe, "EnhancementType/Value"), t(pe, "IncludePlusIndicator/Value"),
                                     t(pe, "PurseAmount")))
        for w in race.iterfind("ParsedWagerText"):
            if t(w, "Sequence"):
                out["wager_offered"].append((*key, t(w, "Sequence"), t(w, "Wagers")))
        for tr in race.iterfind("TrackRecord"):
            h = tr.find("Horse")
            if h is not None and t(h, "BreedType/Value") not in KEEP_BREEDS:
                continue
            if h is not None and t(h, "RegistrationNumber"):
                out["horse"].append(horse_row(h, path=path))
            unit = du
            out["track_record"].append((country, track, dv, du, t(tr, "Course/CourseType/Value"),
                                        t(tr, "Course/Surface/Value"), t(tr, "TrackRecord"),
                                        t(h, "RegistrationNumber") if h is not None else "", t(tr, "HorseAge"),
                                        date(t(tr, "RaceDate")), nz(t(tr, "WeightCarried")),
                                        race_time(t(tr, "WinningTime"), unit), rdate))
        for s in race.iterfind("Starters"):
            h = s.find("Horse")
            reg = t(h, "RegistrationNumber")
            if not reg or t(h, "BreedType/Value") not in KEEP_BREEDS:
                continue
            # the horse and its six ancestors
            sire, dam = h.find("Sire"), h.find("Dam")
            sreg, dreg = (t(sire, "RegistrationNumber") if sire is not None else "",
                          t(dam, "RegistrationNumber") if dam is not None else "")
            out["horse"].append(horse_row(h, sreg, dreg, path))
            for anc in (sire, dam):
                if anc is None or not t(anc, "RegistrationNumber") or t(anc, "BreedType/Value") not in KEEP_BREEDS:
                    continue
                ss, dd = anc.find("Sire"), anc.find("Dam")
                out["horse"].append(horse_row(anc, t(ss, "RegistrationNumber") if ss is not None else "",
                                              t(dd, "RegistrationNumber") if dd is not None else "", path))
                for g in (ss, dd):
                    if g is not None and t(g, "RegistrationNumber") and t(g, "BreedType/Value") in KEEP_BREEDS:
                        out["horse"].append(horse_row(g, path=path))
            name = t(h, "HorseName")
            tid = person(s.find("Trainer"), "T", people)
            jid = person(s.find("Jockey"), "J", people)
            oid = person(s.find("Owner"), "O", people)
            ml = t(s, "Odds")
            out["entry"].append((*key, reg, name, name_key(name), t(s, "ProgramNumber"), t(s, "PostPosition"),
                                 t(s, "CoupleType") or t(s, "CoupledIndicator"), t(s, "EligibilityText"),
                                 nz(t(s, "WeightCarried")), t(s, "Equipment/Value"), t(s, "Medication/Value"),
                                 t(s, "ApprenticeType/Value"), t(s, "ApprenticeWeightAllowance"),
                                 t(s, "ScratchIndicator/Value"), nz(t(s, "ClaimedPriceUSA")), ml, ml_decimal(ml),
                                 tid, jid, oid, t(s, "OwnerName"), t(s, "RacingOwnerSilks"), t(s, "SaddleClothColor"),
                                 t(s, "TodaysHorseClassRating")))
            for rs in s.iterfind("RaceSummary"):
                if t(rs, "BreedType/Value") not in KEEP_BREEDS:
                    continue
                out["year_summary"].append((reg, t(rs, "Year"), t(rs, "Surface/Value"), t(rs, "Country"),
                                            t(rs, "BreedType/Value"), t(rs, "NumberOfStarts"), t(rs, "NumberOfWins"),
                                            t(rs, "NumberOfSeconds"), t(rs, "NumberOfThirds"), t(rs, "EarningsUSA"),
                                            t(rs, "EarningsForeign"), t(rs, "CurrencyType"), rdate))
            for w in s.iterfind("Workout"):
                wv, wu, wf, wt, _ = distance(w.find("Distance"))
                out["workout"].append((reg, date(t(w, "Date")), t(w, "Track/Country"), t(w, "Track/TrackID"), wv, wu,
                                       wf, wt, t(w, "CourseType/CourseType/Value"), t(w, "CourseType/Surface/Value"),
                                       t(w, "TrackCondition/Value"), scaled(t(w, "Timing"), 100, True),
                                       t(w, "TypeOfWorkout/Value"), present(t(w, "GateIndicator")),
                                       present(t(w, "DogIndicator")), t(w, "TypeOfRider/Value"), t(w, "Ranking"),
                                       t(w, "NumberInRankingGroup"), t(w, "Comment")))
            for sd in s.iterfind("ScratchDetail"):
                skey = (t(sd, "Track/Country"), t(sd, "Track/TrackID"), date(t(sd, "RaceDate")),
                        t(sd, "RaceNumber"), "D")
                sv, su, sf, st, sa = distance(sd.find("Distance"))
                out["scratch_hist"].append((*skey, reg, name, t(sd, "Track/TrackName"), t(sd, "RaceType/RaceType"),
                                            t(sd, "RaceText"), t(sd, "CondensedConditionsOfRace"), t(sd, "PurseUSA"),
                                            sv, su, sf, st, sa, t(sd, "Course/CourseType/Value"),
                                            t(sd, "Course/Surface/Value"), t(sd, "TrackCondition/Value"),
                                            yn(t(sd, "ScratchIndicator/Value")), t(sd, "ScratchReason/Value")))
            for pp in s.iterfind("PastPerformance"):
                if t(pp, "BreedType") not in KEEP_BREEDS:
                    continue
                pkey = (t(pp, "Track/Country"), t(pp, "Track/TrackID"), date(t(pp, "RaceDate")),
                        t(pp, "RaceNumber"), t(pp, "DayEvening") or "D")
                pv, pu, pf, pt, pa = distance(pp.find("Distance"))
                out["pp_race"].append((*pkey, t(pp, "BreedType"), yn(t(pp, "OfficialIndicator")),
                                       t(pp, "RaceType/RaceType"), t(pp, "RaceName"), t(pp, "AbbreviatedName"),
                                       t(pp, "RaceText"), t(pp, "Grade"), t(pp, "GradeException"),
                                       t(pp, "StakesIndicator"), t(pp, "ConditionsOfRace"),
                                       t(pp, "CondensedConditionsOfRace"), t(pp, "AgeRestriction"),
                                       t(pp, "SexRestriction"), t(pp, "RaceRestrictions/RestrictionType"),
                                       nz(t(pp, "MaximumClaimingPrice")), t(pp, "PurseUSA"), t(pp, "AvailableMoney"),
                                       pv, pu, pf, pt, pa, t(pp, "Course/CourseType/Value"),
                                       t(pp, "Course/Surface/Value"), yn(t(pp, "ChuteStart")),
                                       t(pp, "TrackCondition/Value"), yn(t(pp, "TrackSealedIndicator")),
                                       yn(t(pp, "OffTurfIndicator")), t(pp, "Weather"), t(pp, "Temperature"),
                                       t(pp, "WindSpeed"), t(pp, "WindDirection"), nz(t(pp, "TemporaryRailDistance")),
                                       nz(t(pp, "RunUpDistance")), t(pp, "TimerType"), nz(t(pp, "NumberOfStarters")),
                                       t(pp, "RaceComment"), t(pp, "Division")))
                for f in pp.iterfind("Fractions"):
                    out["pp_fraction"].append((*pkey, t(f, "Fraction"), race_time(t(f, "Time"), pu),
                                               yn(t(f, "FractionPrint"))))
                for c in pp.iterfind("CompanyLine"):
                    out["pp_top3"].append((*pkey, t(c, "OfficialPosition"), t(c, "HorseName"),
                                           t(c, "PositionAtFinish"), scaled(t(c, "LengthsAheadAtFinish"), 100),
                                           nz(t(c, "WeightCarried"))))
                st_ = pp.find("Start")
                if st_ is None:
                    continue
                pj = person(st_.find("Jockey"), "J", people)
                pt_ = person(st_.find("Trainer"), "T", people)
                po = person(st_.find("Owner"), "O", people)
                ow = st_.find("Owner")
                oname = " ".join(x for x in (t(ow, "FirstName"), t(ow, "MiddleName"), t(ow, "LastName")) if x) \
                    if ow is not None else ""
                out["pp_start"].append((*pkey, reg, name, nz(t(st_, "OfficialFinish")), yn(t(st_, "DQIndicator")),
                                        yn(t(st_, "PlacedIndicator")), yn(t(st_, "DeadHeatFlag")),
                                        t(st_, "EarningsUSA"), t(st_, "EarningsForeign"), nz(t(st_, "PostPosition")),
                                        t(st_, "ProgramNumber"), nz(t(st_, "WeightCarried")),
                                        t(st_, "Medication/Value"), t(st_, "Equipment/Value"),
                                        t(st_, "ApprenticeType/Value"), t(st_, "ApprenticeWeightAllowance"),
                                        scaled(t(st_, "Odds"), 100, True), t(st_, "Favorite"),
                                        yn(t(st_, "NonbettingIndicator")), t(st_, "CoupledIndicator"),
                                        nz(t(st_, "ClaimPriceUSA")), yn(t(st_, "ClaimedFlag")),
                                        scaled(t(st_, "SpeedFigure"), 10, True), nz(t(st_, "SpeedIndex")),
                                        scaled(t(st_, "PaceFigure1"), 10, True), scaled(t(st_, "PaceFigure2"), 10, True),
                                        scaled(t(st_, "PaceFigure3"), 10, True), nz(t(st_, "ClassRating")),
                                        nz(t(st_, "ForeignRating")), race_time(t(st_, "TimeOfHorse"), pu),
                                        t(st_, "ShortComment"), t(st_, "LongComment"), pj, pt_, po, oname))
                for c in st_.iterfind("PointOfCall"):
                    out["pp_call"].append((*pkey, reg, t(c, "PointOfCall"), nz(t(c, "Position")),
                                           scaled(t(c, "LengthsAhead"), 100), scaled(t(c, "LengthsBehind"), 100),
                                           yn(t(c, "PointOfCallPrint"))))
    return out


# ----------------------------------------------------------------------------- result charts


def parse_chart(path: str) -> dict:
    out = {k: [] for k in ("chart_race", "chart_split", "chart_exotic", "chart_claim", "chart_scratch",
                           "chart_entry", "chart_call")}
    root = etree.parse(path, etree.XMLParser(huge_tree=True)).getroot()
    track, tname, rdate = t(root, "TRACK/CODE"), t(root, "TRACK/NAME"), date(root.get("RACE_DATE", ""))
    for race in root.iterfind("RACE"):
        if t(race, "BREED") not in KEEP_BREEDS:
            continue
        key = (track, rdate, race.get("NUMBER", ""), t(race, "CARD_ID") or "D")
        dv, du = t(race, "DISTANCE"), t(race, "DIST_UNIT")
        fr = [nz(t(race, f"FRACTION_{i}")) for i in range(1, 6)]
        out["chart_race"].append((*key, tname, t(race, "BREED"), t(race, "TYPE"), t(race, "PURSE"),
                                  t(race, "RACE_TEXT"), t(race, "AGE_RESTRICTIONS"), dv, du, furlongs(dv, du),
                                  present(t(race, "ABOUT_DIST_FLAG")), t(race, "COURSE_ID"), t(race, "COURSE_DESC"),
                                  t(race, "SURFACE"), t(race, "CLASS_RATING"), t(race, "TRK_COND"),
                                  yn(t(race, "SEALED")), t(race, "WEATHER"), t(race, "WIND_DIRECTION"),
                                  t(race, "WIND_SPEED"), t(race, "STRT_DESC"), t(race, "POST_TIME"), t(race, "DTV"),
                                  nz(t(race, "WIN_TIME")), nz(t(race, "PAR_TIME")), nz(t(race, "PACE_CALL1")),
                                  nz(t(race, "PACE_CALL2")), nz(t(race, "PACE_FINAL")), nz(t(race, "RAILDIST")),
                                  nz(t(race, "RUNUPDIST")), t(race, "WPS_POOL"), t(race, "FOOTNOTES"), *fr, path))
        sp = race.find("EARNING_SPLITS")
        if sp is not None:
            for i in range(1, 11):
                v = t(sp, f"SPLIT_{i}")
                if v and v != "0":
                    out["chart_split"].append((*key, i, v))
        for w in race.iterfind("EXOTIC_WAGERS/WAGER"):
            out["chart_exotic"].append((*key, w.get("NUMBER", ""), t(w, "WAGER_TYPE"), t(w, "WINNERS"),
                                        t(w, "PAYOFF"), t(w, "NUM_TICKETS"), t(w, "POOL_TOTAL")))
        for c in race.iterfind("CLAIMED/CLAIM"):
            out["chart_claim"].append((*key, "f", c.get("NUMBER", ""), t(c, "HORSE"), name_key(t(c, "HORSE")),
                                       t(c, "OWNER"), t(c, "TRAINER/FIRST_NAME"), t(c, "TRAINER/MIDDLE_NAME"),
                                       t(c, "TRAINER/LAST_NAME"), t(c, "TRAINER/SUFFIX"), t(c, "PRICE"), ""))
        for c in race.iterfind("VOIDED_CLAIMS/VOIDED_CLAIM"):
            out["chart_claim"].append((*key, "t", c.get("NUMBER", ""), t(c, "HORSE"), name_key(t(c, "HORSE")),
                                       "", "", "", "", "", "", t(c, "REASON")))
        for s in race.iterfind("SCRATCH"):
            if t(s, "BREED") not in KEEP_BREEDS:
                continue
            out["chart_scratch"].append((*key, t(s, "NAME"), name_key(t(s, "NAME")), t(s, "BREED"), t(s, "REASON"),
                                         t(s, "LAST_PP/TRACK/CODE"), date(t(s, "LAST_PP/RACE_DATE")),
                                         nz(t(s, "LAST_PP/RACE_NUMBER")), nz(t(s, "LAST_PP/OFL_FINISH"))))
        for e in race.iterfind("ENTRY"):
            if t(e, "BREED") not in KEEP_BREEDS:
                continue
            nm = t(e, "NAME")
            nk = name_key(nm)
            out["chart_entry"].append((*key, nm, nk, t(e, "AXCISKEY"), t(e, "BREED"), t(e, "AGE"), t(e, "SEX/CODE"),
                                       nz(t(e, "WEIGHT")), t(e, "MEDS"), t(e, "EQUIP"), nz(t(e, "POST_POS")),
                                       t(e, "PROGRAM_NUM"), nz(t(e, "START_POSITION")), nz(t(e, "OFFICIAL_FIN")),
                                       t(e, "DH_DQ_FLAGS"), nz(t(e, "FINISH_TIME")), nz(t(e, "SPEED_RATING")),
                                       nz(t(e, "DOLLAR_ODDS")), nz(t(e, "CLAIM_PRICE")), nz(t(e, "WIN_PAYOFF")),
                                       nz(t(e, "PLACE_PAYOFF")), nz(t(e, "SHOW_PAYOFF")), nz(t(e, "SHOW_PAYOFF2")),
                                       t(e, "COMMENT"), t(e, "OWNER"), nz(t(e, "JOCKEY/KEY")),
                                       t(e, "JOCKEY/FIRST_NAME"), t(e, "JOCKEY/MIDDLE_NAME"), t(e, "JOCKEY/LAST_NAME"),
                                       t(e, "JOCKEY/SUFFIX"), nz(t(e, "TRAINER/KEY")), t(e, "TRAINER/FIRST_NAME"),
                                       t(e, "TRAINER/MIDDLE_NAME"), t(e, "TRAINER/LAST_NAME"), t(e, "TRAINER/SUFFIX")))
            for c in e.iterfind("POINT_OF_CALL"):
                w = c.get("WHICH", "")
                out["chart_call"].append((*key, nk, "F" if w == "FINAL" else w, nz(t(c, "POSITION")),
                                          t(c, "LENGTHS")))
    return out


# ----------------------------------------------------------------------------- driver


def job(args):
    kind, path = args
    try:
        return kind, path, (parse_pp if kind == "past_performance" else parse_chart)(path), None
    except Exception as e:  # noqa: BLE001 - report and keep going
        return kind, path, None, f"{type(e).__name__}: {e}"


def merge_fill(old: list, new: tuple, skip: tuple = ()) -> None:
    for i, v in enumerate(new):
        if v and not old[i] and i not in skip:
            old[i] = v


def main(hub: str, out_dir: str, limit: int | None = None) -> None:
    hub, out = Path(hub), Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    idx = [r for r in csv.DictReader(open(hub / "index.csv")) if not r["note"]]
    idx = [r for r in idx if not (r["kind"] == "past_performance" and POOLED.match(r["track_code"]))]
    idx.sort(key=lambda r: (r["date"], r["kind"], r["path"]))
    if limit:
        idx = idx[:limit]
    jobs = [(r["kind"], str(hub / r["path"])) for r in idx]
    rel = {str(hub / r["path"]): "equibase_hub/" + r["path"] for r in idx}

    files = {k: open(out / f"{k}.csv", "w", newline="") for k in COLS if k not in
             ("horse", "person", "year_summary", "track_record")}
    writers = {k: csv.writer(f) for k, f in files.items()}
    for k, w in writers.items():
        w.writerow(COLS[k])
    seen = {k: set() for k in ("pp_race", "pp_start", "workout", "scratch_hist")}
    horses, persons, summaries, records = {}, {}, {}, {}
    errors = []
    nkey = 5  # race key width

    with Pool(7) as pool:
        for i, (kind, path, r, err) in enumerate(pool.imap(job, jobs, chunksize=4), 1):
            if i % 500 == 0:
                print(f"{i}/{len(jobs)}", flush=True)
            if err:
                errors.append((path, err))
                continue
            p = rel[path]
            if kind == "result_chart":
                for k, rows in r.items():
                    if k == "chart_race":
                        rows = [(*x[:-1], p) for x in rows]
                    writers[k].writerows(rows)
                continue
            for k in ("card_race", "purse_enh", "wager_offered", "entry"):
                rows = r[k] if k != "card_race" else [(*x[:-1], p) for x in r[k]]
                writers[k].writerows(rows)
            # races from past-performance lines: first seen wins, with their fractions and top 3
            new_races = set()
            for row in r["pp_race"]:
                k = row[:nkey]
                if k not in seen["pp_race"]:
                    seen["pp_race"].add(k)
                    new_races.add(k)
                    writers["pp_race"].writerow(row)
            for k in ("pp_fraction", "pp_top3"):
                writers[k].writerows(x for x in r[k] if x[:nkey] in new_races)
            new_starts = set()
            for row in r["pp_start"]:
                k = row[:nkey + 1]
                if k not in seen["pp_start"]:
                    seen["pp_start"].add(k)
                    new_starts.add(k)
                    writers["pp_start"].writerow(row)
            writers["pp_call"].writerows(x for x in r["pp_call"] if x[:nkey + 1] in new_starts)
            for k, width in (("workout", 5), ("scratch_hist", nkey + 1)):
                for row in r[k]:
                    kk = row[:width]
                    if kk not in seen[k]:
                        seen[k].add(kk)
                        writers[k].writerow(row)
            for row in r["year_summary"]:
                summaries[row[:5]] = row
            for row in r["track_record"]:
                records[row[:7]] = row
            for row in r["horse"]:
                row = (*row[:-2], p, p)
                h = horses.get(row[0])
                if h is None:
                    horses[row[0]] = list(row)
                else:
                    merge_fill(h, row)
                    h[-1] = p
            for pid, first, middle, last, suf, role, src in r["people"]:
                pr = persons.setdefault(pid, [pid, first, middle, last, suf, set(), set()])
                merge_fill(pr, (pid, first, middle, last, suf, None, None))
                pr[5].add(role)
                if src:
                    pr[6].add(src)

    for f in files.values():
        f.close()

    def dump(name, rows):
        with open(out / f"{name}.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(COLS[name])
            w.writerows(rows)

    dump("horse", horses.values())
    dump("person", ([p[0], p[1], p[2], p[3], p[4], "t" if "T" in p[5] else "f", "t" if "J" in p[5] else "f",
                     "t" if "O" in p[5] else "f", "{" + ",".join(sorted(p[6])) + "}"] for p in persons.values()))
    dump("year_summary", summaries.values())
    dump("track_record", records.values())
    print(f"files {len(jobs)}, errors {len(errors)}, horses {len(horses)}, people {len(persons)}, "
          f"pp races {len(seen['pp_race'])}, pp starts {len(seen['pp_start'])}, "
          f"workouts {len(seen['workout'])}, summaries {len(summaries)}", flush=True)
    for e in errors[:20]:
        print("ERROR", *e)
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    a = sys.argv[1:]
    lim = int(a[a.index("--limit") + 1]) if "--limit" in a else None
    main(a[0], a[1], lim)
