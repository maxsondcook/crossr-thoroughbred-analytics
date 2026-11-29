# Pricing Thoroughbreds at Auction with Calibrated Uncertainty

*Technical report, CROSSR project. Maxson Cook, New York University. November 2026.*
*CROSSR is a non-commercial academic project. All numbers come from licensed or permitted data
only (`CROSSR_LICENSED_ONLY=1`), used for non-commercial research, and are reproduced by the
scripts named in each section.*

## Abstract

Thoroughbred auction prices span four orders of magnitude, most horses never resell, and about
one horse in ten offered at these sales doesn't sell at all. I built a time-respecting pipeline that
predicts a horse's log hammer price before it enters the ring, with an 80% prediction range.
A censored gradient-boosted model (LightGBM) is retrained every year on earlier years only,
corrected during the sale from lots already sold, and calibrated per price tier and age
with split conformal widening. On 32,758 held-out lots from 2021–2025 it explains 60.7% of
log-price variation (typical miss ×1.79), and its 80% ranges hold 80.2% of prices. A
variance decomposition shows pedigree alone explains 38%, catalog placement 49%, and at least
42% is left to physical inspection and luck. A follow-up experiment is reported with its
negative part: adaptive conformal updating fixes under-coverage in the most expensive sales
but doesn't steady coverage from sale to sale.

## 1. Problem and data

**Task.** For a lot in a weanling, yearling or 2-year-old sale, predict log price and an 80%
range using only information public before the sale.

**Data** (licensed or permitted sources only; any other source is refused in code):

| Source | Content | Size used |
|---|---|---|
| Keeneland, Fasig-Tipton sale results | Every lot: pedigree, consignor, hip, price or RNA | 1999–2025 |
| OBS sale results | 2-year-old sales with breeze times | 2023–2026 |
| IFHA | Graded-stakes winners | 2003–2026 |
| Equibase Data Hub (licensed) | 2023 race results and past performances | 2023 |
| The Jockey Club | Mares bred per stallion | Season lists |

`models_final/tests/test_licensed_only.py` makes any read of an unlicensed file raise an error, and fails
if a model reads `data/` without going through that check. The data itself stays private
and isn't republished in this repository.

**Data problems found and fixed.** A parser guessed birth years for broodmares, so 8,789
mares looked 0–2 years old. The sale file was rebuilt from the same 416 raw files and every
model refitted (63 such mares remain). Hip numbers were ranked as text, and black-type
matching failed when the damsire was blank. All reported numbers come after these fixes.

## 2. Method

### 2.1 Target and censoring
The target is log hammer price. A horse that fails to reach its reserve (RNA) shows only
that the price was *below* the last bid, so it's treated as right-censored, not dropped. The
LightGBM model is fitted iteratively: each unsold horse's target is replaced by
E[y | y < last bid] under a normal error around the current fit, then the model is
refitted (3 rounds). A Tobit model
(censored linear regression) is the linear baseline.

### 2.2 Inputs (all known before the sale)
- **Market:** last year's average price at this sale, and a forecast of this year's move
  built from earlier sales the same year.
- **Placement:** hip position within the catalog, and consignor.
- **Family premiums:** the sire's, dam's, damsire's and cross's earlier foals' prices
  relative to their sale's average, each shrunk toward zero with a fixed number of
  pseudo-lots, plus each family's most recent year on its own.
- **Black type** from IFHA: the sire's graded winners, and the dam's produce record and own
  race class.
- **The horse:** sex, age, foaling date and state, and its own earlier sale price if it
  resold.

### 2.3 Time-respecting training
For each test year Y the model is retrained on all years before Y, with year t weighted
0.5^((Y−1−t)/h). The half-life h = 8 years was chosen on 2019–2020. 2021–2025 is never
used to fit or tune anything. `models_final/tests/test_leakage.py` scrambles every price from the same
sale or later and checks that no prediction moves. It also catches deliberately injected
leaks.

### 2.4 Corrections during the sale (each learned from earlier data only)
1. **Bias shift:** the average out-of-time miss over the previous three years.
2. **Within-sale update:** once earlier sessions of a sale have sold, later lots move by
   those sessions' average miss, shrunk by n/(n+k).
3. **Sire update:** a sire whose foals sold above or below the model earlier this year
   moves his later foals the same way, also shrunk.

### 2.5 Calibrated 80% ranges
Quantile models give a raw 10%–90% range. Its two ends are then widened separately for each
of 9 groups (3 price tiers × 3 ages). The amount is chosen so the previous five years'
out-of-time ranges would have held 80%. That's split conformal calibration, per group and
per side, using the (1 + 1/n) finite-sample correction on the quantile level. Groups with fewer than 300
earlier lots fall back to their tier.

## 3. Results (test years 2021–2025, 32,758 Keeneland and Fasig-Tipton lots)

| Model (each row adds to the one above) | R² | Typical miss | 80% range holds |
|---|---|---|---|
| No model (training mean) | −0.12 | ×3.13 | — |
| Censored linear (Tobit) | 0.459 | ×2.08 | — |
| LightGBM, trained once on 2005–2020 | 0.550 | ×1.97 | 80% |
| + yearly retraining, bias shift, raw-file fields | 0.583 | ×1.84 | 81% |
| + within-sale update | 0.593 | ×1.82 | 81% |
| **+ sire update (final)** | **0.607** | **×1.79** | **80.2%** |

- **Stable across years:** R² 0.571, 0.606, 0.608, 0.612, 0.619. Mean log error −0.008.
- **By age:** weanlings 0.598, yearlings 0.620, 2-year-olds 0.369. Adding breeze times
  raises timed OBS 2-year-olds to 0.576.
- **In dollars:** median error $22,007 on a median $45,000 horse. 48% of horses land within
  ±50% of the prediction.
- **A fresh year, 2026 so far** (trained through 2025): R² 0.525, 80% range 79%. This
  isn't comparable with 2021–2025: 62% of 2026 lots so far are 2-year-olds. Yearlings score
  0.68.

**What pedigree explains** (`decompose_price.py`, refitting with subsets of inputs):

| Share of log-price variation | |
|---|---|
| Pedigree only | 9% |
| Shared by pedigree and placement | 29% |
| Placement only | 20% |
| Unexplained (physical, vet, bidding, luck) | 42% |

Hip position is the single strongest input (shuffling it drops R² by 0.26). Catalog order
is public before the sale, so using it isn't leakage. But sales companies inspect horses
before placing them, so placement also carries their view of the horse.

## 4. An experiment on uncertainty

### Adaptive conformal ranges (`models_final/adaptive_ranges.py`)
The static widening is fixed before a year's first sale. If the market moves during the
year, the range runs too narrow or too wide until the next January. I applied adaptive
conformal inference, with one learner per price tier and side. After
each sale closes:

δ ← δ + γ · n/(n+30) · (side miss rate − 0.10)

The learner resets each year. γ was picked on 2016–2020 by how close each sale's coverage
stays to 80%.

| 2021–2025 | Coverage | Top-priced tier | Range width |
|---|---|---|---|
| Static | 80.2% | 78.9% | ×3.27 |
| Adaptive (γ = 1) | 80.9% | **80.5%** | ×3.31 |

The top tier is fixed for 1% more width. Sale-to-sale variation in coverage doesn't change
(SD 0.054 → 0.053). One sale's coverage error predicts the next one's only weakly (r =
+0.25), so there is little persistent drift for an online method to track. The remaining
variation is specific to each sale.

## 5. Application: breeding planner

For a given mare, the planner ranks each stallion at stud by the model's predicted price for
the hypothetical foal. The chance of beating a target price comes in closed form from the
calibrated range, which replaced an earlier Monte Carlo step. A backtest over 9,649
yearlings sold 2021–2025 scores each ranking by Spearman correlation with actual prices:

| Ranking | Spearman |
|---|---|
| Planner | 0.442 |
| Sire's sale record alone | 0.435 |
| Older pedigree "cross score" rule | −0.003 |

The planner matches a strong baseline, and the difference is not significant. It is far
better than the older rule. Breeders choose stallions non-randomly, so this is an
association, not a causal effect of the mating.

## 6. Limits

- **Single horses are hard to price.** Within one sale session, R² is only 0.10–0.33. What
  separates neighbouring horses (conformation, vet reports) isn't in any catalog column.
- **There's no licensed stud-fee source.** Earlier foals' prices stand in for market
  standing.
- **The 2-year-old model is weak** without breeze times (R² 0.37).
- **The raw sale data stays private.** The repository publishes code and summary scores
  only.

## 7. Reproducing

```bash
CROSSR_LICENSED_ONLY=1 .venv/bin/python -m pytest models_final/tests -q        # 56 tests
cd models_final
CROSSR_LICENSED_ONLY=1 ../.venv/bin/python rolling_price.py --hl 8              # §2–3
CROSSR_LICENSED_ONLY=1 ../.venv/bin/python decompose_price.py                   # §3 decomposition
CROSSR_LICENSED_ONLY=1 ../.venv/bin/python adaptive_ranges.py                   # §4
CROSSR_LICENSED_ONLY=1 ../.venv/bin/python planner_backtest.py                  # §5
```
