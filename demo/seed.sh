#!/usr/bin/env sh
# Fill the test Odoo with invented customers and create the two API keys.
# Run once, from the project folder, after Odoo is healthy:  sh demo/seed.sh
set -eu
docker compose -f docker-compose.yml -f docker-compose.odoo.yml exec -T odoo \
  sh -c 'odoo shell -d demo --db_host odoo-db -r odoo -w odoo --no-http --log-level=error < /demo/seed_odoo.py' \
  | grep '^ODOO_' | sed 's/^/GUARD_/'
