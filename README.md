# Sales Data Analytics Agent

A **Google ADK** agent that answers sales-data questions by running **Polars** code in a
sandbox (local subprocess or remote **Daytona**), with a **Streamlit** chat UI.

## How to run

### 1. Install dependencies

This project uses [uv](https://docs.astral.sh/uv/). Dependencies are declared in `pyproject.toml`.

```bash
uv sync
```

### 2. Set environment variables

Create a `.env` file in the project root (loaded automatically via `python-dotenv`). Three
variables cover the stack — Google ADK, Streamlit, and Daytona:

```
# Google ADK (Gemini) — required for the agent
GEMINI_API_KEY=your-gemini-api-key

# Sandbox backend: "subprocess" (local, default) or "daytona" (remote)
SANDBOX_BACKEND=subprocess

# Daytona — required only when SANDBOX_BACKEND=daytona
DAYTONA_API_KEY=your-daytona-api-key
```

See [`.env.example`](.env.example) for the full list (including `LLM_MODEL`). The Streamlit
UI reads the same `.env`, so no extra configuration is needed to run it.

### 3. Run

**CLI — single question:**

```bash
uv run python app.py "What is the total revenue by category?"
```

**CLI — interactive mode:**

```bash
uv run python app.py
```

**Streamlit UI:**

```bash
uv run streamlit run ui.py
```

## Configuration

`config.py` is the single place to switch the LLM, the execution sandbox, and the dataset. Each value can also be overridden with an environment variable.

| Setting | Env var | Default | What it does |
| --- | --- | --- | --- |
| `LLM_MODEL` | `LLM_MODEL` | `gemini-3.5-flash-lite` | Model the agent runs on. |
| `SANDBOX_BACKEND` | `SANDBOX_BACKEND` | `subprocess` | Where generated Polars code runs. |
| `DEFAULT_CSV` | — | `data/sales_data.csv` | Dataset the agent analyzes. |

### Sandbox backends

Model-generated code runs in a sandbox. Two are available, selected by `SANDBOX_BACKEND`:

- **`subprocess`** (default) — runs code locally in an isolated `python -I` subprocess with CPU, file-size, and wall-clock limits. No extra setup.
- **`daytona`** — runs code in a remote [Daytona](https://www.daytona.io/) sandbox. The sandbox is created once and reused, the CSV is uploaded to it, and the remote Polars is pinned to your local version.

To use Daytona:

```bash
uv pip install -e '.[daytona]'
```

Then add your key to `.env` and select the backend:

```
DAYTONA_API_KEY=...
SANDBOX_BACKEND=daytona
```

```bash
SANDBOX_BACKEND=daytona uv run streamlit run ui.py
```

## Data backend: Polars (default) or BigQuery

The agent can answer questions two ways, selected by `DATA_BACKEND`:

- **`polars`** (default) — the model writes Polars code that runs in the sandbox
  over `data/sales_data.csv`. No GCP needed.
- **`bigquery`** — the model writes BigQuery Standard SQL (tool `run_bigquery_sql`)
  that runs against the `sales.sales_data` table. Auth is ADC; every query sets
  `maximum_bytes_billed`. Works against a BigQuery **sandbox** (no billing
  account required).

```bash
# One-time: load the CSV into BigQuery (uses your ADC; creates the dataset)
uv run python scripts/bootstrap_bigquery.py

# Run the agent on the BigQuery backend
DATA_BACKEND=bigquery uv run python app.py "What is the total revenue by category?"
```

BigQuery settings live in `config.py` (`GOOGLE_CLOUD_PROJECT`, `BQ_DATASET`,
`BQ_TABLE`, `BQ_LOCATION`, `BQ_MAX_BYTES_BILLED`), each overridable by env var.

## Benchmark: `bench.py`

`bench.py` runs 10 fixed questions N times per backend and scores each answer
against **`analytics.py`** (Polars over the CSV) as ground truth — recording
correctness (exact numeric match), tool calls, LLM turns, tool latency, and
total latency. The agent requires an LLM credential to run (`GEMINI_API_KEY`, or
Vertex AI via ADC with billing); without one, every run is recorded as an error
so the gap is visible rather than hidden.

```bash
uv run python bench.py                      # both backends, 3 runs each
uv run python bench.py --runs 1 --backend bigquery
```

Results print a summary table and are written to `bench_results.json`.

## Project structure

| File | Purpose |
| --- | --- |
| `config.py` | Central configuration — LLM, data/sandbox backend, dataset, and BigQuery settings. |
| `app.py` | Agent factory (`create_agent`, backend-aware) and CLI entrypoint. |
| `tool.py` | The agent tools: `execute_polars_code` (Polars sandbox) and `run_bigquery_sql` (BigQuery), selected by `DATA_BACKEND`, plus data-context helpers. |
| `bq.py` | BigQuery access: read-only query runner (for the agent), `load_sales_df`, and schema context. ADC auth, `maximum_bytes_billed` on every query. |
| `sandbox.py` | Polars execution backends (`subprocess` and `daytona`) behind a common interface, selected via `config.py`. |
| `analytics.py` | Deterministic Polars helpers (KPIs, revenue-by, top products, monthly trend, rep leaderboard) that power the Report page and the benchmark ground truth — no LLM involved. |
| `bench.py` | Benchmark harness comparing the two backends against `analytics.py`. |
| `scripts/bootstrap_bigquery.py` | One-time loader: creates the dataset and loads the CSV into BigQuery. |
| `ui.py` | Streamlit entrypoint: the Chat page, backed by the agent. |
| `nav.py` | Shared sidebar navigation across pages. |
| `pages/` | Additional Streamlit pages: `Report` (prebuilt dashboard) and `Data Explorer`. |
| `data/sales_data.csv` | The sales dataset (also the BigQuery load source and benchmark ground truth). |

The **Chat** page uses the LLM agent to answer free-form questions; the **Report**
and **Data Explorer** pages use `analytics.py` directly for fast, deterministic
numbers with no model calls.
