# CROSSR

[![tests](https://github.com/maxsondcook/crossr-thoroughbred-analytics/actions/workflows/tests.yml/badge.svg)](https://github.com/maxsondcook/crossr-thoroughbred-analytics/actions/workflows/tests.yml)

**Predicts what a Thoroughbred will sell for at auction, before it enters the ring, with an 80%
range that holds 80% of the time.** Trained on two decades of Keeneland, Fasig-Tipton and OBS sale
results using licensed data only, and tested on five years it never saw.

**[Try the live demo →](https://web-production-cbb1f5.up.railway.app)** (every horse in it is
invented; the real data stays private) · **[Technical report](docs/TECHNICAL_REPORT.md)**

![The app: mating suggestions, a hypothetical foal, and a sale lot with the model's pre-sale estimate](docs/images/demo.gif)

## Results

Tested on 2021–2025: 32,758 sold lots that were never used to fit or tune anything.

| | R² (log price) | Typical miss | 80% range holds | Median $ error |
|---|---|---|---|---|
| No model (training average) | −0.12 | ×3.13 | — | — |
| Censored linear regression | 0.459 | ×2.08 | — | — |
| LightGBM with catalog inputs | 0.550 | ×1.97 | 80% | — |
| **Final: retrained yearly, with in-sale updates** | **0.607** | **×1.79** | **80.2%** | **$22,007 on a $45k median** |

<p>
  <img src="docs/images/predicted_vs_actual.png" width="49%" alt="Median actual price tracks the prediction across 20 bins from $5k to $500k">
  <img src="docs/images/range_coverage.png" width="49%" alt="80% range coverage by sale price tier and age, between 77% and 91%">
</p>

- **By age:** weanlings 0.598, yearlings 0.620, 2-year-olds 0.369.
- **By year:** between 0.571 and 0.619 in every test year, and the average miss is about zero.
- **Ranges are calibrated** across cheap, middle and top sales (left: the model's median tracks
  actual prices; right: coverage by tier and age).

Every number comes from a run with licensed data only (`CROSSR_LICENSED_ONLY=1`). The method,
full results and limits are in the [technical report](docs/TECHNICAL_REPORT.md).

## How it was tested

- **Split by time, never at random.** For each test year Y, the model is retrained on years
  before Y only, the way it would be used for next season's sales.
- **No peeking, enforced by tests.** Every input is built from what was known before the horse
  sold. [`test_leakage.py`](models_final/tests/test_leakage.py) scrambles the prices of every horse
  sold at the same time or later and checks that no prediction moves, and it catches leaks
  injected on purpose.
- **Unsold horses count.** A horse that didn't reach its reserve shows its value was below the
  last bid, so it's treated as an upper bound (a censored target), not dropped.
- **Calibrated ranges.** Quantile models give a raw range; each end is widened separately for 9
  groups (price tier × age) so the previous five years' coverage is 80%.
- **Licensed data, enforced in code.** In licensed-only mode, reading any file from outside the
  licensed sources raises an error, and
  [`test_licensed_only.py`](models_final/tests/test_licensed_only.py) fails if a model reads data
  any other way.

## What drives the price

<img src="docs/images/pedigree_vs_placement.png" width="70%" alt="Pedigree alone explains 38% of log-price variation, catalog placement 49%, both 58%">

**Is a horse's place in the catalog cheating?** No, but it needs care. The catalog order is
published weeks before the sale, so it's known in advance. But the sales companies inspect horses
before choosing their book and session, so placement carries their view of the horse as well as
its pedigree. [`decompose_price.py`](models_final/decompose_price.py) refits the model with
pedigree inputs only, placement only, and both: within a single session, pedigree explains only
15%. The rest comes from what buyers judge in person (conformation, vet reports, how a horse walks), which isn't in the data.

## The app

<p>
  <img src="docs/images/hypomating.png" width="49%" alt="Hypomating: suggested stallions for a broodmare, with her pedigree and inbreeding">
  <img src="docs/images/sale_lot.png" width="49%" alt="A sale lot with the model's pre-sale estimate, 80% range and actual price">
</p>

- **Breeding planner** ([`breeding_planner.py`](models_final/breeding_planner.py)): for one mare,
  ranks stallions by the chance her foal sells above a target price, pricing each hypothetical
  foal with the final model. A 2021–2025 backtest on 9,649 yearlings shows it ranks sires about as
  well as each sire's own sale record (0.442 vs 0.435), and the details are in
  [OPTIMIZER.md](models_final/OPTIMIZER.md).
- **Hypomating:** suggests stallions for a mare from proven graded-stakes crosses, excluding
  close inbreeding ([`hypomating_engine.py`](hypomating_engine.py)), and builds the hypothetical
  foal's pedigree and report. Every hypofoal you create is saved on the page.
- **Sales:** every catalogued lot from 2008 on shows the model's estimate made before that sale by
  a model trained only on earlier years, next to what it actually brought
  ([`score_lots.py`](models_final/score_lots.py),
  [`price_predictions.py`](crossr_core/price_predictions.py)).
- **Identity resolution:** horses are keyed `NAME (YYYY)`, and records join only when sex,
  foaling year and sire agree, so two horses with the same name stay apart
  ([`identity.py`](crossr_core/identity.py)).
- **Pedigree builder** ([`build_pedigrees.py`](scripts/pedigrees/build_pedigrees.py)):
  6-generation, 63-field pedigrees from hand-typed trees, the Equibase Data Hub and sale catalogs,
  with every field's source recorded.

```
Next.js (web/)  →  FastAPI (crossr_api/)  →  Postgres (licensed v2 schema, db/)
                                          ↘  invented demo catalog for visitors without access
```

The licensed database ([`db/crossr2_schema.sql`](db/crossr2_schema.sql), 26 tables) is loaded by
staging the Data Hub XML and sale files into CSVs, loading them with `COPY`, and transforming them
in SQL ([`db/crossr2_transform.sql`](db/crossr2_transform.sql)).

## Data

The licensed Equibase Data Hub (2023), IFHA graded-stakes results, Keeneland / Fasig-Tipton / OBS
sale results, hand-typed pedigrees, and The Jockey Club's Report of Mares Bred. The data itself
isn't in this repository and isn't republished.

## Run it

Python 3.11+ and Node 20+. The tests need no data:

```bash
python3 -m pip install -r requirements.txt -r requirements-model.txt
python3 -m pytest tests -q              # end-to-end tests skip without a test database
python3 -m pytest models_final/tests -q
```

The demo, with no database ([docs/demo.md](docs/demo.md)):

```bash
export CROSSR_PORTFOLIO_DEMO=1 CROSSR_DEMO_PASSWORD="choose-a-password"
./scripts/run_api.sh
cd web && npm install && API_INTERNAL=http://127.0.0.1:8000 npm run dev
# then open http://localhost:3000/demo-open
```

The models need the private data; the
[technical report](docs/TECHNICAL_REPORT.md#7-reproducing) lists the run order.

## Limits and next steps

- **A single horse is hard to price.** Within one sale session R² is only 0.10–0.33; what
  separates neighbouring horses isn't in the catalog.
- **2-year-olds without breeze times are weak** (R² 0.37).
- **No licensed stud-fee source**, so earlier foals' prices stand in for a sire's market level.
- **Breeding values are a draft under review** and aren't in this release.
- **Code from the first build is uneven.** The final-model code is tested closely, but some app
  modules are large (`crossr_core/horses.py`, `web/app/sales/page.js`) and lightly tested. Splitting
  them up and adding a linter are next.

## How it was built

I designed CROSSR, chose the questions and the tests, and built it between July and November 2026
over about 355 commits in a private repository. This is a cleaned public copy of that history,
with the data and a few private files removed. I wrote it with AI coding assistants (Claude), and
every result here is checked by the tests in this repository and written up in the
[technical report](docs/TECHNICAL_REPORT.md).

## Layout

```
models_final/        Final price models, the breeding planner, experiments and tests
model_walkthrough/   Shared data loaders and the licensed-only guard
scripts/crossr2/     Licensed database: extract, load, transform
scripts/pedigrees/   Pedigree builder and its rulings
crossr_api/          FastAPI
crossr_core/         Identity, sales, auth, demo catalog
web/                 Next.js 15
db/                  Postgres schemas
docs/                Technical report, demo notes, README images
tests/               Unit and end-to-end tests
pedigree_utils.py    Name cleaning, pedigree lookup, inbreeding
```

## Author

**Maxson Cook**, New York University · GitHub: [@maxsondcook](https://github.com/maxsondcook)

## License

Copyright © 2026 Maxson Cook. All rights reserved. The code is published so it can be read and
reviewed; see [LICENSE](LICENSE). The data isn't included and isn't licensed for reuse.
