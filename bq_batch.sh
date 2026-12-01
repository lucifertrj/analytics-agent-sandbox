#!/usr/bin/env bash
set -u
P=evals-513200
T="\`$P.sales.sales_data\`"
q() { bq query --project_id=$P --use_legacy_sql=false --format=none "$1" || echo "FAILED: $1"; }

# 1. Load data (skip if already loaded)
bq mk --dataset --location=asia-south1 $P:sales 2>/dev/null
bq load --replace --autodetect --source_format=CSV $P:sales.sales_data data/sales_data.csv

# 2. Agent-style queries, each run 3x so cache hits show up
for i in 1 2 3; do
  q "SELECT category, SUM(total_revenue) rev FROM $T GROUP BY category ORDER BY rev DESC"
  q "SELECT product, SUM(total_revenue) rev FROM $T GROUP BY product ORDER BY rev DESC LIMIT 5"
  q "SELECT FORMAT_DATE('%Y-%m', date) m, SUM(total_revenue) rev FROM $T GROUP BY m ORDER BY m"
  q "SELECT sales_rep, SUM(total_revenue) rev FROM $T GROUP BY sales_rep ORDER BY rev DESC"
  q "SELECT region, AVG(quantity) q FROM $T GROUP BY region"
done

# 3. Wasteful patterns on purpose
q "SELECT * FROM $T"
q "SELECT * FROM $T WHERE category = 'Electronics'"
q "SELECT COUNT(*) FROM (SELECT * FROM $T)"

# 4. Failures on purpose (simulating LLM mistakes)
q "SELECT category, SUM(total_sales) FROM $T GROUP BY category"
q "SELECT * FROM \`$P.sales.sales\`"
q "SELECT region, SUM(total_revenue FROM $T GROUP BY region"

echo "Done. Jobs:"
bq ls -j -n 30 --project_id=$P