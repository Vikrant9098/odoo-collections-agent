# Fill the test Odoo with invented customers and create the two API keys.
# Run once, from the project folder, after Odoo is healthy:
#   powershell -ExecutionPolicy Bypass -File demo\seed.ps1
$inside = 'odoo shell -d demo --db_host odoo-db -r odoo -w odoo --no-http --log-level=error < /demo/seed_odoo.py'
docker compose -f docker-compose.yml -f docker-compose.odoo.yml exec -T odoo sh -c $inside |
  Select-String '^ODOO_' | ForEach-Object { "GUARD_$_" }
