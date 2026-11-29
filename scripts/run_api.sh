#!/bin/sh
# Local API. All data comes from Postgres: point DATABASE_URL at the crossr_dev
# database (or a copy) first; scripts/crossr2/ builds one from licensed data.
set -e
cd "$(dirname "$0")/.."
if [ -z "$DATABASE_URL" ]; then
  if [ "$CROSSR_PORTFOLIO_DEMO" != "1" ]; then
    echo "DATABASE_URL is not set. For the synthetic demo, set CROSSR_PORTFOLIO_DEMO=1 (docs/demo.md)." >&2
    exit 1
  fi
  echo "Starting the synthetic portfolio demo without DATABASE_URL." >&2
fi
uvicorn crossr_api.app:app --reload --port 8000
