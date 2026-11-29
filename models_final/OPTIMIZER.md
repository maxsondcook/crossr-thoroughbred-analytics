# Breeding planner

*2026-11-27. Licensed data only (`CROSSR_LICENSED_ONLY=1`), which since 27 November includes The Jockey
Club's Report of Mares Bred. Every number below comes from a run
of the code in this folder: `planner_backtest.py` (log: `artifacts_licensed/planner_backtest.log`,
results: `artifacts_licensed/planner_backtest.json`) and the example command shown.*

**The question it answers:** *for this mare, which stallions give the best chance her foal sells
for more than a price I choose, and how bad could it get?*

```bash
cd models_final
CROSSR_LICENSED_ONLY=1 ../.venv/bin/python breeding_planner.py "Mellonbrook" "Discreet Cat" \
    --target 100000 --max-inbreeding 1 --price-cap 150000
```

## Why a target price and not a stud-fee budget

The plan was a stud-fee budget and "the chance the foal sells for more than the fee". There is
no licensed stud-fee source:
- the fee tables in `data/` aren't from a licensed source, so licensed-only mode refuses them;
- the Equibase Data Hub delivery has no fees.

So the planner asks for one number instead, the **target price**: whatever the foal needs to
bring, such as the full cost of breeding and raising it. In place of a fee budget there is an
optional **price-level cap**: the median price of a stallion's foals born in the last three
years, taken from licensed sale results. This is a measure of his market level, not his fee.

## How it works

`breeding_planner.py`, in four steps. Planning for sale year Y uses only lots sold before Y.

1. **Candidates.** Stallions on The Jockey Club's Report of Mares Bred for the season before Y
   (taken as "at stud"), with at least ten lots sold before Y, so the price model has a family
   premium for them. For sale year 2026 (the 2025 season list) there are 284.
   - Before 27 November the rule was "at least five sold foals born in the last three years".
     That rule can keep a stallion that died or was pensioned while his last crops still sell,
     and on the uncorrected sale file it kept several (Bernardini, Arrogate, More Than Ready).
     On the corrected file it gives 266 stallions, 218 of them also on the mares-bred list.
2. **Filters.**
   - **Price-level cap** (optional). A stallion with no foals born in the last three years sold
     (31 for 2026, mostly new or returning sires) has no price level, so the cap removes him.
   - **Surface or distance** (optional): he has sired an IFHA graded winner on dirt or turf, or
     at a sprint (under 1,600 m) or route distance, before Y.
   - **Inbreeding limit.** The hypothetical foal's five-generation tree is the stallion's side
     plus the mare's side, both from the licensed pedigree build (`pedigree_build/sales_*.json`:
     hand-typed trees, Equibase Data Hub and sale-lot links). It goes to
     `pedigree_utils.compute_inbreeding`, the same function the app uses. The planner passes
     `pedigree_db={}`, so nothing is looked up in the app's database. A stallion with no known
     pedigree is left out, since his inbreeding can't be checked. The output shows how many of
     the 62 ancestors were known.
3. **Price model.** Each hypothetical foal is priced by the final price model
   (`predict.sale_price_rolling`, trained through 2025) as a yearling at Keeneland September,
   once as a colt and once as a filly.
   - **Family inputs** (the sire's, dam's, damsire's and sire × damsire premiums from earlier
     sales) are rebuilt from every lot sold before Y. On real lots this reproduces the model's
     own inputs exactly: every sold lot checked in 2012 and 2025.
   - **Black-type counts and the dam's age** come from each horse's latest row before Y.
   - **The foal's place in the sale** is set to a typical lot: middle of the catalog, an average
     consignor, Kentucky-bred, last year's sale level, no market forecast.
4. **Price summary (exact formulas).** For each sex, the foal's log price is taken as a normal
   curve around the model's middle prediction, with a different spread on each side, set so 10%
   falls below the low end of the 80% range and 10% above the high end. The foal is a colt or a
   filly, 50/50. From that shape:
   - **chance of beating the target:** one minus the chance of selling below it, averaged over
     colt and filly;
   - **expected price:** the average price over the curve, which has a closed formula;
   - **10th-percentile price** (the bad-luck case) and **median price:** the prices with a 10% and
     a 50% chance of selling below them, found by solving that equation numerically.

   An earlier version drew 10,000 random prices from the same shape. That only approximated
   these numbers and needed a fixed seed to be repeatable, so it was replaced by the exact
   calculation.

**The ranking** is by the chance of beating the target, then by expected price.

### Example (the command above)

The command plans for Mellonbrook (by Discreet Cat), sale year 2026, with a target of $100,000,
an inbreeding limit of 1% and a price-level cap of $150,000:
- 48 stallions were over the cap or had no price level, 17 were over the inbreeding limit, and 2
  had no pedigree (a stallion can fail more than one check);
- the top four were close: Yaupon (53% chance of beating $100,000, expected $128,528,
  10th percentile $27,909), Vekoma (53%), Practical Joke (53%) and Ghostzapper (50%);
- fifth was Friesan Fire (46%, expected $158,194), although his recent foals' median price is
  $9,000. See "Family premiums are relative to each sale" under the limits.

Across all 282 stallions that pass with no limits for this mare, the 10th-percentile price is
13% to 22% of the expected price (median 16%). The model's 80% ranges are wide, and the planner
shows that honestly.

## Backtest: did the top-ranked stallions sire yearlings that sold for more?

**Setup** (`planner_backtest.py`):
- **Test years:** 2021–2025, the price model's test years.
- **Model:** for each year Y, the price model is retrained on years before Y with the saved
  model's settings. Its predictions match `rolling_price.py`'s saved out-of-time predictions
  (correlation 1.0000 in every year).
- **Three rankings** of the candidates for each mare, all using information from before Y:
  - **Planner:** the model's middle prediction for the hypothetical foal (colt and filly
    averaged).
  - **Cross score:** `hypomating_engine.suggest_matings`' scoring rule:
    - +10,000 if the stallion already sired a graded winner out of this mare;
    - plus points (G1W 400, MGSW 300, G2W 250, G3W 200, ...) for each graded winner he sired out
      of a mare from her sire line.

    Graded winners come from IFHA and count only from races before Y. The engine's fee and
    ranking filters are left out: there's no licensed source for fees or rankings. So this is **the engine's scoring rule, not the whole engine.**
  - **Sire record:** the stallion's earlier-yearling premium alone. It's a yardstick, to show
    whether the model adds anything beyond "pick the sire whose yearlings sell well".
- **Test:** for every yearling sold in Y by a candidate stallion, where did each method rank its
  actual sire among all candidates for its dam? (0 = bottom, 1 = top, ties share a rank.) That
  rank is compared with how the yearling sold relative to its sale's average.
- **Candidates:** each year's candidates come from the mares-bred list for the season before Y,
  as in the planner.
- **Sample:** 9,649 yearlings out of 7,341 mares, with 281–296 candidate stallions a year. Only
  yearlings whose catalog lot names the dam's sire can be used, because a mare is identified by
  name and sire. Keeneland September lots from 2023 on don't name it, so they are missing.

**Results** (Spearman correlation between a method's rank of the actual sire and the yearling's
price relative to its sale; 95% intervals from resampling mares 1,000 times):

| Method | 2021–2025 | 95% interval | 2021 | 2022 | 2023 | 2024 | 2025 |
|---|---|---|---|---|---|---|---|
| Planner | **0.442** | 0.424 to 0.459 | 0.427 | 0.462 | 0.448 | 0.427 | 0.446 |
| Sire record | 0.435 | 0.418 to 0.454 | 0.418 | 0.427 | 0.442 | 0.448 | 0.438 |
| Cross score (engine rule) | −0.003 | −0.025 to 0.020 | −0.006 | −0.007 | −0.029 | −0.007 | 0.022 |

- **The planner clearly beats the engine's cross score.** The difference is +0.44 (95%
  interval 0.42 to 0.47).
  - The cross score fires for only 4.7% of yearlings (450): most stallions have no graded
    winners from the mare's sire line, so most score 0 and tie.
  - When it does fire, those yearlings sold for 2.2× the rest. But their sires were already near
    the top of the planner's ranking (average rank 0.92), so the cross score mostly points at the
    same leading sires.
- **The planner does not measurably beat the sire's own record.** The difference is +0.007, and
  the 95% interval (−0.004 to +0.017) includes zero.
  - The two rankings agree closely (rank correlation 0.84).
  - Where they disagree, a sire the planner ranked higher did slightly *worse*: rank correlation
    −0.09 between the disagreement and the price.
  - For choosing a stallion, the full price model adds little beyond the stallion's sale record.
    A likely reason, not tested here: its extra inputs (the mare's record, black type, her age)
    shift every stallion's foal by the same amount for a given mare, and only the sire's own
    inputs and the nick re-order stallions.
- **Top fifth vs bottom fifth.** Yearlings whose actual sire the planner put in its top fifth
  sold for 5.1× those it put in its bottom fifth, relative to their sales (4,577 vs 257
  yearlings). For the sire record the figure is 4.1× (4,495 vs 484). The groups are lopsided
  because breeders already choose highly ranked sires.

**By planner rank of the actual sire** (average price relative to the sale, log scale):

| Planner rank | 0–0.2 | 0.2–0.4 | 0.4–0.6 | 0.6–0.8 | 0.8–1 |
|---|---|---|---|---|---|
| Yearlings | 257 | 603 | 1,503 | 2,755 | 4,531 |
| Price vs sale average | −1.10 | −0.79 | −0.45 | −0.22 | +0.54 |

**Rerun on the corrected sale file (27 November).** These are the numbers after the sale-file
fix described under the limits. Before it, the planner scored 0.445, the sire record 0.436 and
the cross score −0.017 (fired for 2.7%). The cross score fires more often now (4.7%), likely
because Fasig-Tipton lots now carry real names, so more graded winners link to their sale
pedigrees. That is a likely reason, not checked here.

## Limits, stated plainly

- **A hypothetical foal is a projection, not an observed sale.** No foal of most of these
  pairings exists. The backtest can only check stallions breeders actually chose, and they
  choose non-randomly (owners of better mares can afford better sires).
- **The price summary trusts the model's 80% ranges.**
  - On 2021–2025 they held 80.2% of prices; on 2026 sales so far, 79% (see the [technical report](../docs/TECHNICAL_REPORT.md)).
  - The curve's shape between and beyond the range ends is an assumption, not something the
    data checked.
  - The chance of the foal going unsold is not modelled.
- **Not a stud-fee budget.** There is no licensed fee source. The cap is on a stallion's market
  level (the median price of his recent foals).
- **"At stud" means on last season's North American list.**
  - Stallions standing in Europe or elsewhere (No Nay Never, Caravaggio) aren't on it, even when
    their foals sell in Kentucky.
  - A stallion that skipped last season is left out.
  - One that died or was pensioned since last season is still in.
- **The foal's sale is fixed:** a typical lot at Keeneland September, last year's market level,
  no market forecast. A real foal's catalog page, consignor and conformation move its price a
  lot. Placement explains more of the price than pedigree does (`decompose_price.py`).
- **Pedigree coverage.** The inbreeding coefficient is computed on the known part of the
  five-generation tree, so a gap can only hide inbreeding, never add it. The "ancestors known"
  column says how much was known.
- **Black-type counts** for the stallion and the mare are as of their latest sale before Y, so
  they can be a year or more out of date. That is safe (no leakage) but slightly stale.
- **Family premiums are relative to each sale.** A sire's premium is how his foals sold against
  the average at their own sales. A sire whose foals beat the average at cheap regional sales
  gets a high premium, and the planner then prices his foal at Keeneland September, where he
  has never sold. Example: Friesan Fire ranks fifth for Mellonbrook with an expected $158,194,
  while his recent foals' median price is $9,000. The price-level cap is the way to screen such
  sires out; the planner doesn't do it automatically.
- **A data problem found and fixed on the way (27 November): mares recorded as young horses.**
  - `data/sales_lots.csv` had 8,789 lots marked as mares with a birth year that made them 0–2
    years old. Example: Compelling (IRE), a 2008 mare by Kingmambo, appeared as a 2024-born lot
    at the 2025 Keeneland breeding-stock sale.
  - The cause: an older `sales_history.py` guessed a birth year (one year before the sale) when
    the raw file gave none. The code was fixed on 25 October, but the file was built on 24
    October. Separately, every Fasig-Tipton lot was named "SIRE x DAM 'yy" even when the file
    gave a real name (hip 261 at the 2005 Adena Springs sale is the mare Naughty N Haughty).
  - The fix: the parser keeps real names, the file was rebuilt from the same raw files (63 such
    mares left), and every model, this backtest included, was refitted. All numbers above are
    after the fix.

## Tests

`tests/test_breeding_planner.py` has 22 tests, which run on a small hand-made data set (no data
files needed):
- **Limits:** every recommended stallion is under the price-level cap and the inbreeding limit.
  The inbreeding check is `pedigree_utils.compute_inbreeding`, called with an empty database. A stallion
  with no known pedigree is left out.
- **Price summary:** with colt = filly, the chance of selling below the low end of the 80% range
  is 10%, above the high end 10%, and the median is the middle prediction. The colt/filly chance
  is the average of the two, the expected-price formula matches numerical integration, and the
  same inputs give the same plan.
- **Candidates:** only stallions on the season-before mares-bred list are considered; a stallion
  with no recent foals is removed by the price cap.
- **No leakage:** every price, unsold flag, black-type count, graded win and mares-bred entry from
  the scored year on is changed, and a new stallion is added; the plan doesn't change, with or without each
  filter. Changing one earlier result does change it, so the check isn't vacuous. The
  backtest's model is trained on earlier years only, and the cross score ignores later
  winners. Each of these was confirmed by injecting a leak and watching the test fail.
- **Licensed only:** the planner and the backtest refuse to run without
  `CROSSR_LICENSED_ONLY=1`. The existing `test_licensed_only.py` also scans the new files for
  direct or unlicensed reads, and it passes.
