"""Honest benchmark of the two agent data backends (Polars vs BigQuery).

For each of 10 fixed questions, run the agent N times per backend and record:
  - correct       : do all ground-truth numbers appear in the answer?
  - tool_calls    : number of tool invocations the model made
  - llm_turns     : number of model responses (LLM round-trips)
  - tool_latency  : wall time spent inside the tool (sandbox exec / BigQuery)
  - total_latency : wall time for the whole question

Ground truth comes from analytics.py (Polars over the CSV) — the same code the
static Report page trusts — so "correct" means the agent reproduced the oracle's
numbers, independent of which backend produced them.

Run:
    uv run python bench.py                 # both backends, 3 runs each
    uv run python bench.py --runs 1 --backend bigquery

Requires an LLM credential (GEMINI_API_KEY, or Vertex AI via ADC with billing).
Without one, every run is recorded as an error and the correctness column is 0 —
the harness still reports cleanly so the failure is visible, not hidden.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
import time
from dataclasses import dataclass, field

import polars as pl

import analytics
import bq
import config
import tool as tool_mod

# ── Ground truth (Polars over the CSV, via analytics.py) ─────────────────────

def _ground_truth_df() -> pl.DataFrame:
    """Load the CSV with the same parsing analytics.load_df uses (no Streamlit)."""
    df = pl.read_csv(config.DEFAULT_CSV)
    if "date" in df.columns and df.schema["date"] == pl.String:
        df = df.with_columns(pl.col("date").str.to_date(strict=False).alias("date"))
    return df


@dataclass
class Question:
    id: str
    text: str
    expected: list[float]           # numbers that must appear in the answer
    names: list[str] = field(default_factory=list)  # substrings that must appear


def build_questions(df: pl.DataFrame) -> list[Question]:
    k = analytics.kpis(df)
    cat = analytics.revenue_by(df, "category")
    reg = analytics.revenue_by(df, "region")
    tp = analytics.top_products(df, 5)
    reps = analytics.rep_leaderboard(df)
    trend = analytics.monthly_trend(df)

    top_product = tp.row(0, named=True)
    top_rep = reps.row(0, named=True)

    return [
        Question("total_revenue", "What is the total revenue across all sales?",
                 [round(k["total_revenue"], 2)]),
        Question("revenue_by_category", "What is the total revenue by category?",
                 [round(v, 2) for v in cat["revenue"].to_list()]),
        Question("revenue_by_region", "Compare total revenue across regions.",
                 [round(v, 2) for v in reg["revenue"].to_list()]),
        Question("top_product", "Which single product has the highest total revenue, and how much?",
                 [round(top_product["revenue"], 2)], names=[top_product["product"]]),
        Question("top_5_products", "What are the top 5 products by revenue?",
                 [round(v, 2) for v in tp["revenue"].to_list()]),
        Question("best_sales_rep", "Which sales rep has the highest total revenue, and how much?",
                 [round(top_rep["revenue"], 2)], names=[top_rep["sales_rep"]]),
        Question("units_sold", "How many units were sold in total?",
                 [k["units_sold"]]),
        Question("avg_order_value", "What is the average order value?",
                 [round(k["avg_order_value"], 2)]),
        Question("unique_customers", "How many unique customers are there?",
                 [k["unique_customers"]]),
        Question("monthly_trend", "What is the monthly revenue trend? List revenue per month.",
                 [round(v, 2) for v in trend["revenue"].to_list()]),
    ]


# ── Answer checking (exact numeric match, with rounding tolerance) ───────────

_NUM_RE = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def _numbers_in(text: str) -> list[float]:
    out = []
    for m in _NUM_RE.findall(text):
        try:
            out.append(float(m.replace(",", "")))
        except ValueError:
            pass
    return out


def _matches(expected: float, found: list[float]) -> bool:
    # Allow for cent-rounding and small relative drift in how the model prints.
    tol = max(0.5, abs(expected) * 0.005)
    return any(abs(expected - f) <= tol for f in found)


def is_correct(answer: str, q: Question) -> bool:
    found = _numbers_in(answer)
    nums_ok = all(_matches(e, found) for e in q.expected)
    names_ok = all(n.lower() in answer.lower() for n in q.names)
    return nums_ok and names_ok


# ── Tool instrumentation (monkeypatch the executors to time themselves) ──────

_tool_times: list[float] = []


def _install_timers() -> None:
    orig_bq = bq.run_query
    orig_poly = tool_mod.run_python_code

    def timed_bq(sql: str) -> str:
        t = time.perf_counter()
        try:
            return orig_bq(sql)
        finally:
            _tool_times.append(time.perf_counter() - t)

    def timed_poly(code: str, csv_path=None) -> str:
        t = time.perf_counter()
        try:
            return orig_poly(code, csv_path)
        finally:
            _tool_times.append(time.perf_counter() - t)

    # The ADK tool closures look these up by attribute at call time, so patching
    # the module attributes instruments the real execution path.
    bq.run_query = timed_bq
    tool_mod.run_python_code = timed_poly


# ── Agent run (one question), collecting metrics ─────────────────────────────

@dataclass
class RunResult:
    correct: bool
    tool_calls: int
    llm_turns: int
    tool_latency: float
    total_latency: float
    error: str = ""


async def _run_once(agent, question: str) -> RunResult:
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    from google.genai import types

    import app as agent_app

    _tool_times.clear()
    tool_calls = 0
    llm_turns = 0
    answer_parts: list[str] = []

    session_service = InMemorySessionService()
    runner = Runner(agent=agent, app_name=agent_app.APP_NAME, session_service=session_service)
    session = await session_service.create_session(
        app_name=agent_app.APP_NAME, user_id=agent_app.USER_ID
    )
    content = types.Content(role="user", parts=[types.Part(text=question)])

    t0 = time.perf_counter()
    async for event in runner.run_async(
        user_id=agent_app.USER_ID, session_id=session.id, new_message=content
    ):
        # Count only finalized model turns; streamed partial events repeat the
        # same turn and would otherwise inflate the count.
        if (event.content and event.content.role == "model"
                and not getattr(event, "partial", False)):
            llm_turns += 1
        for part in event.content.parts if event.content else []:
            if part.function_call:
                tool_calls += 1
            elif part.text and event.is_final_response():
                answer_parts.append(part.text)
    total = time.perf_counter() - t0

    return RunResult(
        correct=is_correct("\n".join(answer_parts), _CURRENT_Q),
        tool_calls=tool_calls,
        llm_turns=llm_turns,
        tool_latency=sum(_tool_times),
        total_latency=total,
    )


_CURRENT_Q: Question = None  # type: ignore
_LOOP = None


def _loop():
    # Reuse one event loop for the whole process. ADK caches the genai client
    # per event loop, so a fresh loop per run (asyncio.run) would rebuild it
    # every time and inflate total_latency. One loop keeps that cost one-time.
    global _LOOP
    if _LOOP is None:
        _LOOP = asyncio.new_event_loop()
    return _LOOP


def run_once(agent, q: Question) -> RunResult:
    global _CURRENT_Q
    _CURRENT_Q = q
    try:
        return _loop().run_until_complete(_run_once(agent, q.text))
    except Exception as e:  # no LLM creds, quota, etc. — record, don't hide
        return RunResult(False, 0, 0, 0.0, 0.0, error=f"{type(e).__name__}: {e}")


# ── Orchestration ────────────────────────────────────────────────────────────

def _mean(xs: list[float]) -> float:
    return statistics.mean(xs) if xs else 0.0


def bench_backend(backend: str, questions: list[Question], runs: int) -> dict:
    config.DATA_BACKEND = backend
    import app as agent_app

    agent = agent_app.create_agent()  # reads config.DATA_BACKEND for tools + prompt

    rows = []
    for q in questions:
        for i in range(runs):
            r = run_once(agent, q)
            rows.append({
                "backend": backend, "question": q.id, "run": i + 1,
                "correct": r.correct, "tool_calls": r.tool_calls,
                "llm_turns": r.llm_turns,
                "tool_latency_s": round(r.tool_latency, 3),
                "total_latency_s": round(r.total_latency, 3),
                "error": r.error,
            })
            flag = "ok " if r.correct else ("ERR" if r.error else "miss")
            print(f"  [{backend:8}] {q.id:20} run {i+1}/{runs}  {flag}  "
                  f"tools={r.tool_calls} turns={r.llm_turns} "
                  f"tool={r.tool_latency:.2f}s total={r.total_latency:.2f}s"
                  + (f"  {r.error}" if r.error else ""))

    ok = [r for r in rows if not r["error"]]
    summary = {
        "backend": backend,
        "runs": len(rows),
        "errors": sum(1 for r in rows if r["error"]),
        "correct_rate": round(_mean([1.0 if r["correct"] else 0.0 for r in rows]), 3),
        "avg_tool_calls": round(_mean([r["tool_calls"] for r in ok]), 2),
        "avg_llm_turns": round(_mean([r["llm_turns"] for r in ok]), 2),
        "avg_tool_latency_s": round(_mean([r["tool_latency_s"] for r in ok]), 3),
        "avg_total_latency_s": round(_mean([r["total_latency_s"] for r in ok]), 3),
    }
    return {"rows": rows, "summary": summary}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--backend", choices=["polars", "bigquery", "both"], default="both")
    ap.add_argument("--out", default="bench_results.json")
    args = ap.parse_args()

    _install_timers()
    df = _ground_truth_df()
    questions = build_questions(df)
    backends = ["polars", "bigquery"] if args.backend == "both" else [args.backend]

    print(f"Benchmark: {len(questions)} questions × {args.runs} runs × {len(backends)} backend(s)")
    print(f"Ground truth: analytics.py over {config.DEFAULT_CSV} ({df.height} rows)\n")

    results = {}
    for backend in backends:
        print(f"── {backend} ──")
        results[backend] = bench_backend(backend, questions, args.runs)
        print()

    with open(args.out, "w") as f:
        json.dump({b: results[b]["rows"] for b in results}
                  | {"summary": {b: results[b]["summary"] for b in results}}, f, indent=2)

    print("=" * 72)
    print(f"{'backend':10} {'correct':>8} {'tool/q':>7} {'turns/q':>8} "
          f"{'tool_s':>8} {'total_s':>8} {'errors':>7}")
    for backend in backends:
        s = results[backend]["summary"]
        print(f"{s['backend']:10} {s['correct_rate']:>8.0%} {s['avg_tool_calls']:>7} "
              f"{s['avg_llm_turns']:>8} {s['avg_tool_latency_s']:>8} "
              f"{s['avg_total_latency_s']:>8} {s['errors']:>7}")
    print(f"\nWrote per-run detail to {args.out}")

    print("\nNotes on reading these numbers:")
    print("  - 40-row table: latency reflects BigQuery's fixed per-query overhead")
    print("    vs a local subprocess — not scaling. Don't read it as either backend")
    print("    'winning'; that would only show at much larger data sizes.")
    print("  - Run 1 per backend carries one-time warmup; prefer medians, or treat")
    print("    run 1 as warmup, if absolute latency matters.")

    if _LOOP is not None:
        _LOOP.close()


if __name__ == "__main__":
    main()
