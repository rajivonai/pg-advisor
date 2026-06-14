from __future__ import annotations

import psycopg

from ..connection import fetch_one, fetch_all
from ..models import CheckResult, Severity

_CONN_PCT_WARNING = 75
_CONN_PCT_CRITICAL = 90
_IDLE_IN_TXN_WARNING_SECS = 60


def check_connections(conn: psycopg.Connection) -> CheckResult:
    result = CheckResult(name="connections")

    summary = fetch_one(conn, """
        SELECT
            COUNT(*)                                                        AS total,
            COUNT(*) FILTER (WHERE state = 'active')                       AS active,
            COUNT(*) FILTER (WHERE state = 'idle')                         AS idle,
            COUNT(*) FILTER (WHERE state = 'idle in transaction')          AS idle_in_txn,
            COUNT(*) FILTER (WHERE state = 'idle in transaction (aborted)') AS idle_in_txn_aborted,
            MAX(EXTRACT(EPOCH FROM now() - xact_start))
                FILTER (WHERE state = 'idle in transaction')               AS max_idle_in_txn_secs,
            (SELECT setting::int FROM pg_settings WHERE name = 'max_connections') AS max_connections
        FROM pg_stat_activity
        WHERE backend_type = 'client backend'
    """)

    if not summary:
        result.skipped = True
        result.skip_reason = "Could not read pg_stat_activity"
        return result

    total = summary["total"] or 0
    max_conn = summary["max_connections"] or 100
    idle_in_txn = summary["idle_in_txn"] or 0
    max_idle_secs = summary["max_idle_in_txn_secs"] or 0
    conn_pct = round(100.0 * total / max_conn, 1) if max_conn else 0

    # Connection saturation
    if conn_pct >= _CONN_PCT_CRITICAL:
        result.add(
            Severity.CRITICAL,
            title=f"Connection saturation: {total}/{max_conn} connections used ({conn_pct}%)",
            detail=(
                f"{conn_pct}% of max_connections is in use. "
                "New connections will be refused if this reaches 100%. "
                "Superuser reserve slots (default 3) are the only buffer."
            ),
            recommendation=(
                "Immediate: kill idle connections and investigate application pool settings.\n"
                "Long-term: deploy PgBouncer (transaction pooling) and lower max_connections."
            ),
            total=total, max_connections=max_conn, pct=conn_pct,
        )
    elif conn_pct >= _CONN_PCT_WARNING:
        result.add(
            Severity.WARNING,
            title=f"High connection usage: {total}/{max_conn} ({conn_pct}%)",
            detail=f"{conn_pct}% of max_connections in use. Consider a connection pooler.",
            recommendation=(
                "Add PgBouncer in transaction mode to reduce the number of real server connections."
            ),
            total=total, max_connections=max_conn, pct=conn_pct,
        )

    # Idle-in-transaction sessions
    if idle_in_txn > 0:
        max_min = round(max_idle_secs / 60, 1) if max_idle_secs else 0
        severity = Severity.CRITICAL if max_idle_secs > 300 else Severity.WARNING
        result.add(
            severity,
            title=f"{idle_in_txn} idle-in-transaction session(s) (longest: {max_min}m)",
            detail=(
                f"{idle_in_txn} sessions are idle inside a transaction. "
                "These sessions hold an open transaction, keeping the xmin horizon low — "
                "blocking autovacuum from cleaning dead tuples across the whole database. "
                f"The longest has been open for {max_min} minutes."
            ),
            recommendation=(
                "Find and kill them:\n"
                "  SELECT pid, usename, now()-xact_start AS age, left(query,80)\n"
                "  FROM pg_stat_activity WHERE state = 'idle in transaction'\n"
                "  ORDER BY xact_start;\n"
                "  SELECT pg_terminate_backend(<pid>);\n\n"
                "Prevent recurrence:\n"
                "  ALTER SYSTEM SET idle_in_transaction_session_timeout = '5min';\n"
                "  SELECT pg_reload_conf();"
            ),
            count=idle_in_txn, longest_seconds=float(max_idle_secs or 0),
        )

    # Check whether idle_in_transaction_session_timeout is set
    iitst = fetch_one(conn, """
        SELECT setting FROM pg_settings WHERE name = 'idle_in_transaction_session_timeout'
    """)
    if iitst and iitst["setting"] == "0":
        result.add(
            Severity.INFO,
            title="idle_in_transaction_session_timeout is not set (0 = no timeout)",
            detail=(
                "Without a timeout, a forgotten open transaction can block autovacuum indefinitely. "
                "Setting a timeout forces idle-in-transaction sessions to be closed automatically."
            ),
            recommendation=(
                "ALTER SYSTEM SET idle_in_transaction_session_timeout = '5min';\n"
                "SELECT pg_reload_conf();"
            ),
        )

    return result
