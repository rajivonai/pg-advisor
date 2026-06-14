from __future__ import annotations

import psycopg

from ..connection import fetch_all, fetch_one
from ..models import CheckResult, Severity

_LAG_WARN_BYTES = 50 * 1024 * 1024    # 50 MB
_LAG_CRITICAL_BYTES = 500 * 1024 * 1024  # 500 MB
_SLOT_LAG_WARN_BYTES = 100 * 1024 * 1024


def check_replication(conn: psycopg.Connection) -> CheckResult:
    result = CheckResult(name="replication")

    # Is this a primary or replica?
    is_replica = fetch_one(conn, "SELECT pg_is_in_recovery() AS is_replica")
    if is_replica and is_replica["is_replica"]:
        # We're on a replica — report lag
        lag = fetch_one(conn, """
            SELECT
                EXTRACT(EPOCH FROM now() - pg_last_xact_replay_timestamp()) AS lag_seconds,
                pg_is_wal_receiver_up()                                      AS wal_receiver_up,
                pg_last_xlog_replay_location()                               AS replay_lsn
        """)
        if lag:
            lag_s = lag["lag_seconds"] or 0
            if not lag["wal_receiver_up"]:
                result.add(
                    Severity.CRITICAL,
                    title="WAL receiver is DOWN on this replica",
                    detail="This replica is not receiving WAL from the primary. Replication is broken.",
                    recommendation=(
                        "Check: SELECT * FROM pg_stat_wal_receiver;\n"
                        "And primary: SELECT * FROM pg_stat_replication;"
                    ),
                )
            elif lag_s > 300:
                result.add(
                    Severity.WARNING,
                    title=f"Replica lag: {round(lag_s, 0):.0f}s behind primary",
                    detail=f"This replica is {round(lag_s/60, 1)} minutes behind in replay.",
                    recommendation=(
                        "Check if a long-running query is blocking apply:\n"
                        "  SELECT * FROM pg_stat_activity WHERE state = 'active';\n"
                        "Check WAL receiver: SELECT * FROM pg_stat_wal_receiver;"
                    ),
                    lag_seconds=lag_s,
                )
            else:
                result.add(
                    Severity.INFO,
                    title=f"Replica lag: {round(lag_s, 1)}s (healthy)",
                    detail="This is a replica; replication lag is within normal range.",
                    recommendation="No action needed.",
                    lag_seconds=lag_s,
                )
        return result

    # We're on a primary — check standbys
    standbys = fetch_all(conn, """
        SELECT
            client_addr,
            application_name,
            state,
            sync_state,
            pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn) AS lag_bytes,
            pg_wal_lsn_diff(pg_current_wal_lsn(), sent_lsn)   AS unsent_bytes
        FROM pg_stat_replication
    """)

    if not standbys:
        result.add(
            Severity.INFO,
            title="No standbys connected",
            detail="No streaming replication standbys are currently connected to this primary.",
            recommendation=(
                "If this is production, consider adding a hot standby for high availability and read scaling."
            ),
        )
    else:
        for sb in standbys:
            lag_b = sb["lag_bytes"] or 0
            name = sb["application_name"] or str(sb["client_addr"])
            if lag_b >= _LAG_CRITICAL_BYTES:
                result.add(
                    Severity.CRITICAL,
                    title=f"Replica {name}: {lag_b // 1024 // 1024}MB replay lag",
                    detail=f"Replica {name} is {lag_b // 1024 // 1024}MB behind in WAL replay.",
                    recommendation=(
                        "Check replica for slow apply:\n"
                        f"  On replica: SELECT now() - pg_last_xact_replay_timestamp();\n"
                        "  Check for long queries blocking apply: SELECT * FROM pg_stat_activity WHERE state='active';"
                    ),
                    lag_bytes=lag_b, client=name,
                )
            elif lag_b >= _LAG_WARN_BYTES:
                result.add(
                    Severity.WARNING,
                    title=f"Replica {name}: {lag_b // 1024 // 1024}MB replay lag",
                    detail=f"Replica {name} has {lag_b // 1024 // 1024}MB of unreplayed WAL.",
                    recommendation="Monitor and investigate if lag is growing.",
                    lag_bytes=lag_b, client=name,
                )

    # Replication slots — unused ones can cause WAL to accumulate indefinitely
    slots = fetch_all(conn, """
        SELECT
            slot_name,
            plugin,
            slot_type,
            active,
            pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn) AS retained_bytes
        FROM pg_replication_slots
    """)
    for slot in slots:
        retained = slot["retained_bytes"] or 0
        if not slot["active"] and retained > _SLOT_LAG_WARN_BYTES:
            result.add(
                Severity.WARNING,
                title=f"Inactive replication slot '{slot['slot_name']}' retaining {retained // 1024 // 1024}MB of WAL",
                detail=(
                    f"Slot '{slot['slot_name']}' is inactive and forcing the primary to retain "
                    f"{retained // 1024 // 1024}MB of WAL. If a consumer never reconnects, "
                    "disk can fill up silently."
                ),
                recommendation=(
                    f"If the slot is no longer needed:\n"
                    f"  SELECT pg_drop_replication_slot('{slot['slot_name']}');"
                ),
                slot=slot["slot_name"], retained_mb=retained // 1024 // 1024,
            )

    return result
