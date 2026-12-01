import os
from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

LLM_MODEL = "gemini-3.5-flash-lite"

# Data backend for the agent: "polars" (default — generated Polars code runs in
# the local/Daytona sandbox over the CSV) or "bigquery" (generated Standard SQL
# runs against the BigQuery table). The Streamlit report/explorer and the bench
# ground truth always use Polars-over-CSV regardless of this setting.
DATA_BACKEND = os.getenv("DATA_BACKEND", "polars")

SANDBOX_BACKEND = os.getenv("SANDBOX_BACKEND", "subprocess")

CPU_SECONDS = 15
FSIZE_BYTES = 64 * 1024 * 1024
WALL_TIMEOUT = 20

DAYTONA_REMOTE_DIR = "/home/daytona"

DATA_DIR = Path(__file__).parent / "data"
DEFAULT_CSV = DATA_DIR / "sales_data.csv"

# ── BigQuery backend ─────────────────────────────────────────────────────────
# Auth is ADC (gcloud auth application-default login locally; runtime SA on
# Cloud Run). The project runs a BigQuery *sandbox* (no billing): queries use
# the free tier, so maximum_bytes_billed below still applies as a guardrail.
GOOGLE_CLOUD_PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "evals-513200")
BQ_DATASET = os.getenv("BQ_DATASET", "sales")
BQ_TABLE = os.getenv("BQ_TABLE", "sales_data")
BQ_LOCATION = os.getenv("BQ_LOCATION", "asia-south1")
BQ_TABLE_FQN = f"{GOOGLE_CLOUD_PROJECT}.{BQ_DATASET}.{BQ_TABLE}"

# Cap on bytes scanned per query. Set on every job so a bad query can't run away
# (1 GiB; the sales table is tiny, so this is pure safety headroom).
BQ_MAX_BYTES_BILLED = int(os.getenv("BQ_MAX_BYTES_BILLED", str(1024 * 1024 * 1024)))
BQ_MAX_ROWS = 1000

# Optional service account to impersonate for all BigQuery access. When set, the
# client mints short-lived tokens for this SA via ADC (the caller needs
# roles/iam.serviceAccountTokenCreator on it). Leave empty to use ADC directly.
# The read-only analytics SA created by infra/main.tf is:
#   analytics-agent@evals-513200.iam.gserviceaccount.com
BQ_IMPERSONATE_SA = os.getenv("BQ_IMPERSONATE_SA", "")
