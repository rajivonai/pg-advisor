from __future__ import annotations

import psycopg

from ..connection import fetch_all, fetch_one
from ..models import CheckResult, Severity

_DEAD_PCT_CRITICAL = 30.0
_DEAD_PCT_WARNING = 10.0
_MIN_ROWS_FOR_VACUUM_CHECK = 10_000
_AUTOVACUUM_STALE_DAYS = 7


def check_vacuum(conn: psycopg.Connection) -> CheckResult:
    result = CheckResult(name="vacuum")

    # Dead tuple ratio per table
    rows = fetch_all(conn, """
        SELECT
            schemaname || '.' || relname             AS table_name,
            n_live_tup,
            n_dead_tup,
            ROUND(
                100.0 * n_dead_tup / NULLIF(n_live_tup + n_dead_tup, 0), 1
            )                                        AS dead_pct,
            last_autovacuum,
            last_autoanalyze,
            now() - last_autovacuum                  AS since_last_autovacuum,
            EXTRACT(EPOCH FROM now() - last_autovacuum) / 86400
                                                     AS days_since_autovacuum
        FROM pg_stat_user_tables
        WHERE n_live_tup + n_dead_tup >= %s
        ORDER BY n_dead_tup DESC
        LIMIT 30
    """, (_MIN_ROWS_FOR_VACUUM_CHECK,))

    for row in rows:
        tbl = row["table_name"]
        dead_pct = row["dead_pct"] or 0.0
        dead = row["n_dead_tup"]
        live = row["n_live_tup"]

        if dead_pct >= _DEAD_PCT_CRITICAL:
            result.add(
                Severity.CRITICAL,
                title=f"{tbl}: {dead_pct}% dead tuples ({dead:,} dead / {live:,} live)",
                detail=(
                    f"Table {tbl} has {dead_pct}% dead tuples. "
                    "This bloats the table, slows sequential scans, and keeps the xmin horizon high — "
                    "blocking VACUUM on other tables too."
                ),
                recommendation=(
                    f"VACUUM ANALYZE {tbl};\n"
                    "If this recurs frequently, lower autovacuum_vacuum_scale_factor for this table:\n"
                    f"ALTER TABLE {tbl} SET (autovacuum_vacuum_scale_factor = 0.02);"
                ),
                table=tbl, dead_pct=float(dead_pct), dead_tuples=dead, live_tuples=live,
            )
        elif dead_pct >= _DEAD_PCT_WARNING:
            result.add(
                Severity.WARNING,
                title=f"{tbl}: {dead_pct}% dead tuples",
                detail=f"Table {tbl} has {dead_pct}% dead tuples ({dead:,} dead, {live:,} live). Autovacuum may be lagging.",
                recommendation=(
                    f"Monitor with: SELECT n_dead_tup, last_autovacuum FROM pg_stat_user_tables WHERE relname = '{tbl.split('.')[-1]}';\n"
                    f"If it keeps rising, run: VACUUM ANALYZE {tbl};"
                ),
                table=tbl, dead_pct=float(dead_pct),
            )

    # Tables that haven't been autovacuumed in >7 days and are non-trivial
    stale = [
        r for r in rows
        if r["days_since_autovacuum"] is not None
        and r["days_since_autovacuum"] > _AUTOVACUUM_STALE_DAYS
        and r["n_live_tup"] > 100_000
    ]
    for row in stale:
        tbl = row["table_name"]
        days = round(row["days_since_autovacuum"], 1)
        result.add(
            Severity.WARNING,
            title=f"{tbl}: no autovacuum in {days} days ({row['n_live_tup']:,} live rows)",
            detail=f"Large table {tbl} has not been autovacuumed in {days} days. Stats may be stale and bloat may be building.",
            recommendation=(
                "Check if autovacuum is throttled or disabled:\n"
                f"SELECT reloptions FROM pg_class WHERE relname = '{tbl.split('.')[-1]}';\n"
                f"Run manually: VACUUM ANALYZE {tbl};"
            ),
            table=tbl, days_since_autovacuum=days,
        )

    # Tables with autovacuum explicitly disabled
    disabled = fetch_all(conn, """
        SELECT schemaname || '.' || relname AS table_name
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind = 'r'
          AND n.nspname NOT IN ('pg_catalog', 'information_schema')
          AND c.reloptions::text LIKE '%autovacuum_enabled=false%'
    """)
    for row in disabled:
        tbl = row["table_name"]
        result.add(
            Severity.WARNING,
            title=f"{tbl}: autovacuum is DISABLED",
            detail=f"autovacuum_enabled=false is set on {tbl}. Dead tuples will accumulate until a manual VACUUM is run.",
            recommendation=(
                f"Re-enable unless there is a deliberate reason:\n"
                f"ALTER TABLE {tbl} RESET (autovacuum_enabled);"
            ),
            table=tbl,
        )

    return result
