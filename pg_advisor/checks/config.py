from __future__ import annotations

import psycopg

from ..connection import fetch_all, fetch_one
from ..models import CheckResult, Severity


def _get_settings(conn: psycopg.Connection, names: list[str]) -> dict[str, str]:
    rows = fetch_all(conn, """
        SELECT name, setting, unit
        FROM pg_settings
        WHERE name = ANY(%s)
    """, (names,))
    return {r["name"]: r["setting"] for r in rows}


def _bytes(value: str, unit: str | None) -> int:
    v = int(value)
    if unit == "8kB":
        return v * 8192
    if unit == "kB":
        return v * 1024
    if unit == "MB":
        return v * 1024 * 1024
    if unit == "GB":
        return v * 1024 * 1024 * 1024
    return v


def check_config(conn: psycopg.Connection) -> CheckResult:
    result = CheckResult(name="config")

    settings_needed = [
        "shared_buffers", "effective_cache_size", "work_mem",
        "maintenance_work_mem", "random_page_cost",
        "checkpoint_completion_target", "max_connections",
        "autovacuum", "wal_level", "max_wal_size",
        "log_min_duration_statement", "track_io_timing",
    ]
    rows = fetch_all(conn, """
        SELECT name, setting, unit, short_desc
        FROM pg_settings
        WHERE name = ANY(%s)
    """, (settings_needed,))
    cfg = {r["name"]: r for r in rows}

    def val(name: str) -> str:
        return cfg[name]["setting"] if name in cfg else ""

    def val_int(name: str) -> int:
        row = cfg.get(name)
        if not row:
            return 0
        return _bytes(row["setting"], row.get("unit"))

    # random_page_cost
    rpc = float(val("random_page_cost") or 4.0)
    if rpc >= 3.0:
        result.add(
            Severity.WARNING,
            title=f"random_page_cost = {rpc} (default — assumes spinning disk)",
            detail=(
                f"random_page_cost is {rpc}. "
                "The default (4.0) was designed for spinning disks. "
                "On SSD/NVMe storage, this makes the planner unnecessarily prefer full sequential scans over index lookups."
            ),
            recommendation=(
                "If your storage is SSD/NVMe, set:\n"
                "  ALTER SYSTEM SET random_page_cost = 1.1;\n"
                "  SELECT pg_reload_conf();"
            ),
            current_value=rpc,
        )

    # work_mem too low
    wm_bytes = val_int("work_mem")
    if wm_bytes and wm_bytes < 4 * 1024 * 1024:  # < 4MB
        result.add(
            Severity.WARNING,
            title=f"work_mem = {wm_bytes // 1024}kB — sorts and hashes may spill to disk",
            detail=(
                f"work_mem is {wm_bytes // 1024}kB. "
                "This controls per-sort-node memory; if too small, queries spill to TEMP, "
                "causing 'temporary file' log messages and significant latency spikes."
            ),
            recommendation=(
                "Raise for interactive workloads (note: this is PER sort node PER connection):\n"
                "  ALTER SYSTEM SET work_mem = '16MB';\n"
                "  SELECT pg_reload_conf();\n"
                "Check current temp file usage: SELECT sum(temp_bytes) FROM pg_stat_database;"
            ),
            current_bytes=wm_bytes,
        )

    # checkpoint_completion_target
    cct = float(val("checkpoint_completion_target") or 0.5)
    if cct < 0.9:
        result.add(
            Severity.WARNING,
            title=f"checkpoint_completion_target = {cct} (recommend 0.9)",
            detail=(
                f"checkpoint_completion_target = {cct} means Postgres tries to complete a checkpoint "
                f"in {int(cct * 100)}% of the checkpoint interval, creating write bursts at the end. "
                "Setting it to 0.9 smooths I/O over 90% of the interval."
            ),
            recommendation=(
                "ALTER SYSTEM SET checkpoint_completion_target = 0.9;\n"
                "SELECT pg_reload_conf();"
            ),
            current_value=cct,
        )

    # autovacuum off
    if val("autovacuum") == "off":
        result.add(
            Severity.CRITICAL,
            title="autovacuum is DISABLED globally",
            detail=(
                "autovacuum = off means no automatic vacuuming or stats gathering happens. "
                "Dead tuples will accumulate, table bloat will grow, "
                "and planner statistics will become stale over time."
            ),
            recommendation=(
                "Re-enable immediately unless you're running aggressive manual VACUUM:\n"
                "ALTER SYSTEM SET autovacuum = on;\n"
                "SELECT pg_reload_conf();"
            ),
        )

    # wal_level too low for replication or logical decoding
    wal_lv = val("wal_level")
    if wal_lv == "minimal":
        result.add(
            Severity.WARNING,
            title="wal_level = minimal — replication and WAL archiving unavailable",
            detail=(
                "wal_level = minimal produces the minimum WAL. "
                "You cannot add standbys, use logical replication, or do point-in-time recovery."
            ),
            recommendation=(
                "Unless this is a standalone dev instance with no DR requirements:\n"
                "ALTER SYSTEM SET wal_level = replica;\n"
                "(Requires restart)"
            ),
            current_value=wal_lv,
        )

    # max_connections very high without a pooler
    max_conn = int(val("max_connections") or 100)
    if max_conn > 500:
        result.add(
            Severity.WARNING,
            title=f"max_connections = {max_conn} — each connection costs ~5–10MB RAM",
            detail=(
                f"max_connections is {max_conn}. "
                "Postgres allocates shared memory per connection slot. "
                "High values are often a workaround for missing connection pooling; "
                "they also reduce the amount of parallelism and memory Postgres can use for work."
            ),
            recommendation=(
                "Deploy a connection pooler (PgBouncer in transaction mode) and lower max_connections:\n"
                "  ALTER SYSTEM SET max_connections = 200;\n"
                "(Requires restart)"
            ),
            current_value=max_conn,
        )

    # track_io_timing off
    if val("track_io_timing") != "on":
        result.add(
            Severity.INFO,
            title="track_io_timing = off — EXPLAIN ANALYZE I/O timing is unavailable",
            detail=(
                "track_io_timing = off means EXPLAIN (ANALYZE, BUFFERS) won't show I/O timing. "
                "On modern OS/hardware, enabling it has negligible overhead."
            ),
            recommendation=(
                "ALTER SYSTEM SET track_io_timing = on;\n"
                "SELECT pg_reload_conf();"
            ),
        )

    # log_min_duration_statement not set (no slow query log)
    lmds = val("log_min_duration_statement")
    if lmds == "-1":
        result.add(
            Severity.INFO,
            title="log_min_duration_statement = -1 (slow query logging disabled)",
            detail=(
                "Slow query logging is disabled. Without it, identifying rogue queries "
                "requires pg_stat_statements or live pg_stat_activity sampling."
            ),
            recommendation=(
                "Enable slow query logging at a reasonable threshold:\n"
                "  ALTER SYSTEM SET log_min_duration_statement = 1000; -- 1 second\n"
                "  SELECT pg_reload_conf();"
            ),
        )

    return result
