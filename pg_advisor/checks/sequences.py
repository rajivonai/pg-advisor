from __future__ import annotations

import psycopg

from ..connection import fetch_all, fetch_one
from ..models import CheckResult, Severity

_WARN_PCT = 80.0
_CRITICAL_PCT = 95.0


def check_sequences(conn: psycopg.Connection) -> CheckResult:
    result = CheckResult(name="sequences")

    # pg_sequences view available in PG 10+
    seqs = fetch_all(conn, """
        SELECT
            schemaname || '.' || sequencename AS seq_name,
            data_type,
            last_value,
            max_value,
            CASE
                WHEN max_value > 0
                THEN round(100.0 * last_value / max_value, 2)
                ELSE 0
            END AS pct_used
        FROM pg_sequences
        WHERE last_value IS NOT NULL
        ORDER BY pct_used DESC
    """)

    for row in seqs:
        pct = float(row["pct_used"] or 0)
        seq = row["seq_name"]
        last = row["last_value"]
        maxv = row["max_value"]
        dtype = row["data_type"]

        if pct >= _CRITICAL_PCT:
            result.add(
                Severity.CRITICAL,
                title=f"Sequence {seq} is {pct}% exhausted ({last:,} / {maxv:,})",
                detail=(
                    f"Sequence {seq} ({dtype}) has used {pct}% of its range. "
                    "When it wraps or exhausts, INSERTs will fail with 'integer out of range' or sequence cycle errors."
                ),
                recommendation=(
                    f"If the column type is integer (2B limit), migrate to bigint:\n"
                    f"  ALTER TABLE <table> ALTER COLUMN <col> TYPE bigint;\n"
                    f"Or extend the sequence maximum:\n"
                    f"  ALTER SEQUENCE {seq} MAXVALUE 9223372036854775807; -- bigint max"
                ),
                seq=seq, pct=pct, last_value=last, max_value=maxv,
            )
        elif pct >= _WARN_PCT:
            result.add(
                Severity.WARNING,
                title=f"Sequence {seq} is {pct}% exhausted",
                detail=f"Sequence {seq} has used {pct}% of its range ({last:,} / {maxv:,}). Plan a migration before it runs out.",
                recommendation=(
                    f"Plan to migrate this column from integer to bigint:\n"
                    f"  ALTER TABLE <table> ALTER COLUMN <col> TYPE bigint;"
                ),
                seq=seq, pct=pct,
            )

    if not seqs:
        result.add(
            Severity.INFO,
            title="No sequences found in this database",
            detail="No user sequences exist — either there are no serial/bigserial columns, or this is a fresh database.",
            recommendation="No action needed.",
        )

    return result
