# pg-advisor

The "Montecristo for Postgres" — a standalone CLI that connects to any live PostgreSQL
instance and produces a **prioritized health report** with actionable recommendations.
No SaaS dependency. No agents to install. One connection string.

```
$ pg-advisor analyze --url "postgresql://postgres:postgres@localhost:5432/lab"

╔══════════════════════════════════════════════════════════╗
║  pg-advisor report  ·  localhost:5432/lab  ·  PG 16.2   ║
║  Health score: 74 / 100  ⚠  FAIR                        ║
╚══════════════════════════════════════════════════════════╝

CRITICAL  [vacuum]   orders: 38% dead tuples (1.9M dead / 5M live)
                     → Run VACUUM ANALYZE orders; consider raising autovacuum_vacuum_scale_factor
CRITICAL  [indexes]  users: 8,420 seq scans on a 1.2M-row table with no index on (status)
                     → CREATE INDEX CONCURRENTLY idx_users_status ON users (status)
WARNING   [config]   random_page_cost = 4.0 on a likely-SSD system (recommend 1.1)
WARNING   [config]   work_mem = 4MB — queries may spill to disk on complex sorts
WARNING   [connect]  12 idle-in-transaction sessions (longest: 4m 33s)
                     → Set idle_in_transaction_session_timeout = '5min'
INFO      [queries]  pg_stat_statements not enabled — query-level analysis unavailable
INFO      [replic]   No standbys connected

6 findings  ·  2 critical  ·  2 warning  ·  2 info
```

## Why

[pganalyze](https://pganalyze.com) is the gold standard for Postgres health analysis — but it's SaaS.
[crystaldba/postgres-mcp](https://github.com/crystaldba/postgres-mcp) is excellent but MCP-native.
pg-advisor is the open-source, **CLI-first**, zero-dependency-beyond-psycopg alternative that you can
run locally, in CI, or in a cron job.

## Install

```bash
pip install pg-advisor
# or from source:
git clone https://github.com/rajivonai/pg-advisor && cd pg-advisor
pip install -e .
```

Requires Python 3.11+ and a Postgres 12+ target.

## Usage

```bash
# Analyze by URL
pg-advisor analyze --url "postgresql://user:pass@host:5432/dbname"

# By individual args
pg-advisor analyze --host localhost --port 5432 --user postgres --dbname mydb

# JSON output (for automation / CI / piping to jq)
pg-advisor analyze --url "..." --format json

# Specific checks only
pg-advisor analyze --url "..." --checks vacuum,indexes,config

# Run as a cron / scheduled job (exit code 1 if any CRITICAL finding)
pg-advisor analyze --url "$PG_URL" --fail-on critical
```

## What it checks

| Category | What it finds |
|---|---|
| `vacuum` | High dead-tuple ratio, tables with autovacuum disabled, no recent autovacuum on large tables |
| `indexes` | Unused indexes wasting space/writes, tables with heavy seq scans suggesting missing indexes |
| `config` | `random_page_cost`, `work_mem`, `shared_buffers`, `checkpoint_completion_target`, `autovacuum`, `max_connections` |
| `connections` | Connection usage vs `max_connections`, idle-in-transaction sessions (vacuum blockers) |
| `queries` | Top queries by total time, high p99 queries (requires `pg_stat_statements`) |
| `replication` | Replication lag per replica, replication slot accumulation |
| `sequences` | Sequences approaching exhaustion (>80% consumed) |

## Part of the rajivonai polyglot database toolkit

[rajivonai.com](https://rajivonai.com) · [easy-pg-lab](https://github.com/rajivonai/easy-pg-lab) · [skills](https://github.com/rajivonai/skills)
