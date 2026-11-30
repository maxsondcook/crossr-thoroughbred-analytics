# Portfolio demonstration

The demonstration is the same Next.js application and the same API routes, run locally without
the private data. On a locked site (`CROSSR_LOCK=1`), anyone who isn't the owner also gets it: the
routes read `crossr_core/demo_catalog.py` instead of Postgres. The public site runs unlocked and
serves the licensed database to every visitor.

Every horse, race and sale in that module was invented for the demo. The API sets
`synthetic: true`, `data_scope: "synthetic_portfolio"` and a `disclosure` string on the payloads,
and the site shows a banner on demo sessions. The records aren't facts about real Thoroughbreds,
and they aren't a mask over a real horse's row.

## What you can walk through

| Workflow | Synthetic subject |
| --- | --- |
| Stallion profile, pedigree, progeny | Harbor Mischief (2014) |
| Entity resolution (same name, different horse) | Double Ledger (2002) and Double Ledger (2023) |
| Race mare and pedigree | Zenith Star (2009) |
| Broodmare, inbreeding, mating rank, hypofoal | Key of Virginia (2016) |
| A standing son as an alternative | Iron Lantern, son of Harbor Mischief |
| Breeding-stock sale | Northwind November Breeding Stock Sale (2026): hip 1 Lantern Key, hip 2 Northwind Colt |
| Pre-sale model estimate on a past lot | The synthetic 2025 sale |

Inbreeding on Key of Virginia is `pedigree_utils.compute_inbreeding` on her tree (Lumen Code on
both sides). The mating list drops stallions already in that tree and ranks Harbor Mischief first
because of a synthetic graded cross.

## Run it locally without a database

```bash
export CROSSR_PORTFOLIO_DEMO=1 CROSSR_DEMO_PASSWORD="choose-a-local-password"
./scripts/run_api.sh                                  # leave DATABASE_URL unset
cd web && API_INTERNAL=http://127.0.0.1:8000 CROSSR_PORTFOLIO_DEMO=1 \
  CROSSR_DEMO_PASSWORD="choose-a-local-password" npm run dev
```

Then open `http://localhost:3000/demo-open`: it signs the browser in and redirects home. The
password stays on the server. The session lasts 24 hours. With the demo flag unset, the route
answers 404. Don't set the demo flag on a deployed service.

## Subjects that aren't in the demo

Real horses (Into Mischief, Zenyatta and so on) and real sale catalogs aren't in the synthetic
catalog; searching for them returns nothing.
