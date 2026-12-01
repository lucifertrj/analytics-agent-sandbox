"""BigQuery data access for the sales analytics app.

This module is the single place the app talks to BigQuery. It serves two
consumers:

- the agent, via :func:`run_query` — the LLM writes Standard SQL, BigQuery does
  the compute, and the result comes back as text (see ``tool.py``);
- the Streamlit report/explorer, via :func:`load_sales_df` — the sales table is
  read into a Polars DataFrame so the existing ``analytics.py`` aggregations are
  unchanged.

Auth is Application Default Credentials (ADC): locally via
``gcloud auth application-default login``, and on Cloud Run via the attached
runtime service account. No API key, no key file.

Safety: :func:`run_query` enforces a read-only (SELECT/WITH) check and a
``maximum_bytes_billed`` cap. The string check is only a guardrail — the real
protection is IAM: grant the runtime SA just ``roles/bigquery.dataViewer`` +
``roles/bigquery.jobUser`` so DDL/DML cannot do damage even if the check is
bypassed.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Optional

import polars as pl

import config


# Documented schema of the sales table, used as a fallback for the agent's
# schema context when live table metadata can't be read (e.g. the table hasn't
# been loaded yet, or billing is disabled). Keep in sync with the CSV and the
# bootstrap loader.
_STATIC_SCHEMA: list[tuple[str, str, str]] = [
    ("date", "DATE", "Order date"),
    ("product", "STRING", "Product name"),
    ("category", "STRING", "Product category"),
    ("region", "STRING", "Sales region"),
    ("quantity", "INT64", "Units sold in the order"),
    ("unit_price", "FLOAT64", "Price per unit"),
    ("total_revenue", "FLOAT64", "quantity * unit_price for the order"),
    ("customer_id", "STRING", "Customer identifier (e.g. C001)"),
    ("sales_rep", "STRING", "Sales representative name"),
]


@lru_cache(maxsize=1)
def client():
    """Return a cached BigQuery client bound to the configured project/location.

    Imported lazily so the module (and ``config``) import cleanly even when
    ``google-cloud-bigquery`` isn't installed.

    If ``config.BQ_IMPERSONATE_SA`` is set, the client acts as that service
    account via short-lived impersonated credentials (the caller's ADC identity
    needs ``roles/iam.serviceAccountTokenCreator`` on it). Otherwise it uses ADC
    directly.
    """
    from google.cloud import bigquery

    credentials = None
    if config.BQ_IMPERSONATE_SA:
        from google.auth import default, impersonated_credentials

        source_credentials, _ = default()
        credentials = impersonated_credentials.Credentials(
            source_credentials=source_credentials,
            target_principal=config.BQ_IMPERSONATE_SA,
            target_scopes=["https://www.googleapis.com/auth/cloud-platform"],
        )

    return bigquery.Client(
        project=config.GOOGLE_CLOUD_PROJECT,
        location=config.BQ_LOCATION,
        credentials=credentials,
    )


def _execute(sql: str):
    """Run ``sql`` and return the result as a pyarrow Table.

    Pins the job ``location`` to the dataset's region and caps billed bytes.
    """
    from google.cloud import bigquery

    job_config = bigquery.QueryJobConfig(
        use_query_cache=True,
        maximum_bytes_billed=config.BQ_MAX_BYTES_BILLED,
        labels={"app": "analytics-agent"},
    )
    job = client().query(sql, job_config=job_config, location=config.BQ_LOCATION)
    return job.result().to_arrow()


def _to_polars(sql: str) -> pl.DataFrame:
    table = _execute(sql)
    df = pl.from_arrow(table)
    # pl.from_arrow returns a Series for a single-column result; normalize.
    return df if isinstance(df, pl.DataFrame) else df.to_frame()


def _is_read_only(sql: str) -> tuple[bool, str]:
    """A lightweight guard: single SELECT/WITH statement only.

    This is defense-in-depth, not the primary control (that's IAM — see the
    module docstring).
    """
    s = sql.strip().rstrip(";").strip()
    if not s:
        return False, "empty query"
    if ";" in s:
        return False, "multiple statements are not allowed; send a single query"
    head = s.split(None, 1)[0].upper()
    if head not in ("SELECT", "WITH"):
        return False, f"only read-only SELECT/WITH queries are allowed (got '{head}')"
    return True, ""


def run_query(sql: str) -> str:
    """Execute a read-only BigQuery SQL query and return its result as text.

    Used by the agent tool. Returns an error string (rather than raising) so the
    model can read the failure, fix the SQL, and retry.
    """
    ok, reason = _is_read_only(sql)
    if not ok:
        return f"Query rejected: {reason}."

    try:
        df = _to_polars(sql)
    except Exception as e:  # surface the BigQuery error back to the model
        return f"Error executing query:\n{type(e).__name__}: {e}"

    if df.height == 0:
        return "Query executed successfully (0 rows returned)."

    truncated = df.height > config.BQ_MAX_ROWS
    shown = df.head(config.BQ_MAX_ROWS)
    out = str(shown)
    if truncated:
        out += (
            f"\n\n... ({df.height:,} rows total; showing the first "
            f"{config.BQ_MAX_ROWS}. Add LIMIT or aggregate to narrow the result.)"
        )
    return out


def load_sales_df() -> pl.DataFrame:
    """Read the full sales table into a Polars DataFrame (for the report/explorer)."""
    df = _to_polars(f"SELECT * FROM `{config.BQ_TABLE_FQN}`")
    # BigQuery DATE columns arrive already typed; guard in case the column is
    # stored as STRING.
    if "date" in df.columns and df.schema["date"] == pl.String:
        df = df.with_columns(pl.col("date").str.to_date(strict=False).alias("date"))
    return df


def schema_context() -> str:
    """Human-readable schema of the sales table for the agent / UI preview.

    Tries live table metadata first (a free, unbilled ``get_table`` call); falls
    back to the documented schema if the table/metadata can't be read.
    """
    lines = [
        f"Table: `{config.BQ_TABLE_FQN}`",
        f"(BigQuery, location: {config.BQ_LOCATION})",
        "",
        "Columns:",
    ]
    try:
        table = client().get_table(config.BQ_TABLE_FQN)
        for field in table.schema:
            desc = f" — {field.description}" if field.description else ""
            lines.append(f"  - {field.name}: {field.field_type}{desc}")
        lines.append("")
        lines.append(f"Rows: {table.num_rows:,}")
    except Exception as e:
        for name, typ, desc in _STATIC_SCHEMA:
            lines.append(f"  - {name}: {typ} — {desc}")
        lines.append("")
        lines.append(
            f"(Live table metadata unavailable — {type(e).__name__}. "
            "Schema above is the documented/expected schema.)"
        )
    return "\n".join(lines)
