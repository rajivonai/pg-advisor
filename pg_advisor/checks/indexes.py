from __future__ import annotations

import psycopg

from ..connection import fetch_all
from ..models import CheckResult, Severity

_MIN_INDEX_SIZE_BYTES = 1024 * 1024  # 1 MB — ignore trivially small indexes
_MIN_TABLE_ROWS_FOR_SCAN_CHECK = 10_000
_SEQ_SCAN_THRESHOLD = 1_000          # seq scans since last stats reset


def check_indexes(conn: psycopg.Connection) -> CheckResult:
    result = CheckResult(name="indexes")

    # Unused indexes (zero scans since last stats reset, not small)
    unused = fetch_all(conn, """
        SELECT
            s.schemaname || '.' || s.relname          AS table_name,
            s.indexrelname                             AS index_name,
            s.idx_scan,
            pg_size_pretty(pg_relation_size(s.indexrelid)) AS index_size,
            pg_relation_size(s.indexrelid)             AS index_size_bytes
        FROM pg_stat_user_indexes s
        JOIN pg_index i ON i.indexrelid = s.indexrelid
        WHERE s.idx_scan = 0
          AND NOT i.indisprimary
          AND NOT i.indisunique
          AND pg_relation_size(s.indexrelid) >= %s
        ORDER BY pg_relation_size(s.indexrelid) DESC
    """, (_MIN_INDEX_SIZE_BYTES,))

    for row in unused:
        result.add(
            Severity.WARNING,
            title=f"Unused index {row['index_name']} on {row['table_name']} ({row['index_size']})",
            detail=(
                f"Index {row['index_name']} has had 0 scans since the last statistics reset. "
                f"It occupies {row['index_size']} of disk and slows every INSERT/UPDATE/DELETE on the table."
            ),
            recommendation=(
                f"If it's not needed for writes or constraints, drop it:\n"
                f"DROP INDEX CONCURRENTLY {row['index_name']};\n"
                "(Note: verify stats haven't been reset recently with SELECT pg_stat_reset();)"
            ),
            index=row["index_name"], table=row["table_name"],
        )

    # Tables with high sequential scans and low index scan ratio (potential missing index)
    hot_scans = fetch_all(conn, """
        SELECT
            schemaname || '.' || relname AS table_name,
            seq_scan,
            idx_scan,
            n_live_tup,
            ROUND(
                100.0 * seq_scan / NULLIF(seq_scan + idx_scan, 0), 1
            )                            AS seq_pct
        FROM pg_stat_user_tables
        WHERE n_live_tup >= %s
          AND seq_scan >= %s
          AND seq_scan > idx_scan
        ORDER BY seq_scan DESC
        LIMIT 15
    """, (_MIN_TABLE_ROWS_FOR_SCAN_CHECK, _SEQ_SCAN_THRESHOLD))

    for row in hot_scans:
        tbl = row["table_name"]
        seq = row["seq_scan"]
        rows_live = row["n_live_tup"]
        seq_pct = row["seq_pct"] or 0.0
        severity = Severity.CRITICAL if seq_pct > 90 and rows_live > 100_000 else Severity.WARNING
        result.add(
            severity,
            title=f"{tbl}: {seq:,} seq scans ({seq_pct}% of all scans) on {rows_live:,} rows",
            detail=(
                f"Table {tbl} is being scanned sequentially {seq:,} times ({seq_pct}% of access). "
                f"With {rows_live:,} rows, each seq scan reads the whole table. "
                "This suggests a WHERE clause predicate that has no supporting index."
            ),
            recommendation=(
                "Find the query shapes using pg_stat_statements:\n"
                "  SELECT query, calls, total_exec_time FROM pg_stat_statements\n"
                f"  WHERE query ILIKE '%{tbl.split('.')[-1]}%' ORDER BY total_exec_time DESC LIMIT 5;\n"
                "Then add an index covering the most-filtered column(s):\n"
                f"  CREATE INDEX CONCURRENTLY idx_{tbl.split('.')[-1]}_<col> ON {tbl} (<col>);"
            ),
            table=tbl, seq_scan=seq, seq_pct=float(seq_pct), live_rows=rows_live,
        )

    # Foreign keys with no supporting index (common N+1 / join performance trap)
    unindexed_fks = fetch_all(conn, """
        SELECT
            tc.table_schema || '.' || tc.table_name AS table_name,
            kcu.column_name,
            ccu.table_schema || '.' || ccu.table_name AS referenced_table
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
            ON tc.constraint_name = kcu.constraint_name
            AND tc.table_schema = kcu.table_schema
        JOIN information_schema.constraint_column_usage ccu
            ON ccu.constraint_name = tc.constraint_name
        WHERE tc.constraint_type = 'FOREIGN KEY'
          AND NOT EXISTS (
              SELECT 1
              FROM pg_index i
              JOIN pg_attribute a ON a.attrelid = i.indrelid
                  AND a.attnum = ANY(i.indkey)
              JOIN pg_class c ON c.oid = i.indrelid
              JOIN pg_namespace n ON n.oid = c.relnamespace
              WHERE n.nspname = tc.table_schema
                AND c.relname = tc.table_name
                AND a.attname = kcu.column_name
          )
        ORDER BY tc.table_schema, tc.table_name, kcu.column_name
        LIMIT 20
    """)

    for row in unindexed_fks:
        tbl = row["table_name"]
        col = row["column_name"]
        ref = row["referenced_table"]
        result.add(
            Severity.WARNING,
            title=f"{tbl}.{col}: FK to {ref} with no supporting index",
            detail=(
                f"The foreign key {tbl}.{col} → {ref} has no index on {tbl}. "
                "JOINs from the parent table and ON DELETE/UPDATE operations will trigger full scans."
            ),
            recommendation=(
                f"CREATE INDEX CONCURRENTLY idx_{tbl.split('.')[-1]}_{col} ON {tbl} ({col});"
            ),
            table=tbl, column=col, referenced_table=ref,
        )

    return result
