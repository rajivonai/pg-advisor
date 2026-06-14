from __future__ import annotations

import psycopg

from ..connection import fetch_all, fetch_one
from ..models import CheckResult, Severity

_HIGH_MEAN_MS = 1_000    # warn if a query's mean exceeds 1s
_CRITICAL_MEAN_MS = 5_000


def check_queries(conn: psycopg.Connection) -> CheckResult:
    result = CheckResult(name="queries")

    # Check if pg_stat_statements is available
    ext = fetch_one(conn, """
        SELECT 1 FROM pg_extension WHERE extname = 'pg_stat_statements'
    """)
    if not ext:
        result.add(
            Severity.INFO,
            title="pg_stat_statements is not installed — query-level analysis unavailable",
            detail=(
                "pg_stat_statements is the most important extension for identifying slow queries. "
                "Without it, pg-advisor cannot report on query-level performance."
            ),
            recommendation=(
                "Add to postgresql.conf (requires restart):\n"
                "  shared_preload_libraries = 'pg_stat_statements'\n"
                "Then:\n"
                "  CREATE EXTENSION pg_stat_statements;"
            ),
        )
        result.skipped = True
        result.skip_reason = "pg_stat_statements not installed"
        return result

    # Top queries by total time
    top_queries = fetch_all(conn, """
        SELECT
            left(query, 120)                                            AS query_snippet,
            calls,
            round(total_exec_time::numeric, 0)                         AS total_ms,
            round(mean_exec_time::numeric, 0)                          AS mean_ms,
            round(stddev_exec_time::numeric, 0)                        AS stddev_ms,
            rows,
            round(
                100.0 * total_exec_time / NULLIF(sum(total_exec_time) OVER (), 0), 1
            )                                                           AS pct_of_total
        FROM pg_stat_statements
        WHERE calls > 10
        ORDER BY total_exec_time DESC
        LIMIT 10
    """)

    for row in top_queries:
        mean_ms = row["mean_ms"] or 0
        pct = row["pct_of_total"] or 0
        snippet = (row["query_snippet"] or "").strip().replace("\n", " ")

        if mean_ms >= _CRITICAL_MEAN_MS:
            result.add(
                Severity.CRITICAL,
                title=f"Slow query: mean {mean_ms}ms, {row['calls']:,} calls ({pct}% of DB time)",
                detail=(
                    f"Query (mean {mean_ms}ms, {row['calls']:,} calls) accounts for {pct}% of total query time.\n"
                    f"Snippet: {snippet}"
                ),
                recommendation=(
                    "Run EXPLAIN (ANALYZE, BUFFERS, VERBOSE) on this query to identify the bottleneck.\n"
                    "Look for: Seq Scan on large tables, rows estimate vs actual, high Buffers: read."
                ),
                mean_ms=float(mean_ms), calls=row["calls"], pct=float(pct),
            )
        elif mean_ms >= _HIGH_MEAN_MS:
            result.add(
                Severity.WARNING,
                title=f"Slow query: mean {mean_ms}ms, {row['calls']:,} calls ({pct}% of DB time)",
                detail=(
                    f"This query averages {mean_ms}ms over {row['calls']:,} calls.\n"
                    f"Snippet: {snippet}"
                ),
                recommendation=(
                    "Profile with EXPLAIN (ANALYZE, BUFFERS) and check for missing indexes or bad cardinality estimates."
                ),
                mean_ms=float(mean_ms), calls=row["calls"],
            )

    # High row-examination waste ratio
    wasteful = fetch_all(conn, """
        SELECT
            left(query, 120)               AS query_snippet,
            calls,
            rows                           AS total_rows_returned,
            round(mean_exec_time::numeric, 0) AS mean_ms
        FROM pg_stat_statements
        WHERE calls > 100
          AND rows > 0
          AND mean_exec_time > 100
        ORDER BY mean_exec_time DESC
        LIMIT 5
    """)

    # Hint about pg_stat_statements reset interval
    reset_info = fetch_one(conn, "SELECT stats_reset FROM pg_stat_statements_info")
    if reset_info and reset_info.get("stats_reset"):
        result.add(
            Severity.INFO,
            title=f"pg_stat_statements stats last reset: {reset_info['stats_reset']}",
            detail="Query stats have been accumulating since this time. Numbers reflect the full period.",
            recommendation="Reset when starting a fresh measurement: SELECT pg_stat_statements_reset();",
        )

    return result
