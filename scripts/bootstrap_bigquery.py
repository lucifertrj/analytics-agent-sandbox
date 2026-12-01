"""One-time bootstrap: create the sales dataset and load the CSV into BigQuery.

Works against a BigQuery **sandbox** (no billing account needed): load jobs are
free, and sandbox tables get a 60-day default expiration. Auth is ADC
(`gcloud auth application-default login`).

Run:

    uv run python scripts/bootstrap_bigquery.py

Idempotent: re-running recreates the dataset if missing and truncates+reloads
the table.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Allow running as `python scripts/bootstrap_bigquery.py` from the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from google.cloud import bigquery

import config

SCHEMA = [
    bigquery.SchemaField("date", "DATE"),
    bigquery.SchemaField("product", "STRING"),
    bigquery.SchemaField("category", "STRING"),
    bigquery.SchemaField("region", "STRING"),
    bigquery.SchemaField("quantity", "INT64"),
    bigquery.SchemaField("unit_price", "FLOAT64"),
    bigquery.SchemaField("total_revenue", "FLOAT64"),
    bigquery.SchemaField("customer_id", "STRING"),
    bigquery.SchemaField("sales_rep", "STRING"),
]


def main() -> None:
    client = bigquery.Client(
        project=config.GOOGLE_CLOUD_PROJECT, location=config.BQ_LOCATION
    )

    dataset_id = f"{config.GOOGLE_CLOUD_PROJECT}.{config.BQ_DATASET}"
    dataset = bigquery.Dataset(dataset_id)
    dataset.location = config.BQ_LOCATION
    dataset = client.create_dataset(dataset, exists_ok=True)
    print(f"Dataset ready: {dataset_id} (location={dataset.location})")

    job_config = bigquery.LoadJobConfig(
        source_format=bigquery.SourceFormat.CSV,
        skip_leading_rows=1,
        schema=SCHEMA,
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
    )

    csv_path = Path(config.DEFAULT_CSV)
    with csv_path.open("rb") as f:
        load_job = client.load_table_from_file(
            f, config.BQ_TABLE_FQN, job_config=job_config, location=config.BQ_LOCATION
        )
    load_job.result()  # wait

    table = client.get_table(config.BQ_TABLE_FQN)
    print(f"Loaded {table.num_rows} rows into {config.BQ_TABLE_FQN}")
    exp = table.expires
    print(f"Table expiration: {exp.isoformat() if exp else 'none (sandbox default ~60 days)'}")


if __name__ == "__main__":
    main()
