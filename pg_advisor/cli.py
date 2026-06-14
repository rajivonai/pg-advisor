from __future__ import annotations

import sys
from typing import Optional

import typer
from rich.console import Console

from . import __version__
from .checks import ALL_CHECKS
from .connection import connect, fetch_version
from .models import AdvisorReport, CheckResult, Severity
from .report import print_json, print_report

app = typer.Typer(
    name="pg-advisor",
    help="PostgreSQL health advisor — prioritized findings, no SaaS required.",
    add_completion=False,
)
console = Console()


def _parse_host_port(url: str) -> tuple[str, int, str]:
    """Extract host, port, dbname from a postgres URL for display."""
    import re
    m = re.match(r"postgresql?://[^@]*@?([^:/]+):?(\d+)?/(\S+?)(\?|$)", url)
    if m:
        return m.group(1), int(m.group(2) or 5432), m.group(3)
    return "unknown", 5432, "unknown"


@app.command()
def analyze(
    url: Optional[str] = typer.Option(None, "--url", "-u", envvar="PG_ADVISOR_URL", help="PostgreSQL connection URL"),
    host: str = typer.Option("localhost", "--host", "-h", envvar="PGHOST"),
    port: int = typer.Option(5432, "--port", "-p", envvar="PGPORT"),
    user: str = typer.Option("postgres", "--user", "-U", envvar="PGUSER"),
    password: Optional[str] = typer.Option(None, "--password", "-W", envvar="PGPASSWORD"),
    dbname: str = typer.Option("postgres", "--dbname", "-d", envvar="PGDATABASE"),
    checks: Optional[str] = typer.Option(
        None, "--checks",
        help=f"Comma-separated list of checks to run. Available: {', '.join(ALL_CHECKS)}",
    ),
    output_format: str = typer.Option("text", "--format", "-f", help="Output format: text or json"),
    fail_on: Optional[str] = typer.Option(
        None, "--fail-on",
        help="Exit with code 1 if findings at this severity or higher exist. Values: critical, warning",
    ),
) -> None:
    """Analyze a PostgreSQL instance and produce a prioritized health report."""

    # Determine which checks to run
    if checks:
        wanted = [c.strip().lower() for c in checks.split(",")]
        unknown = [c for c in wanted if c not in ALL_CHECKS]
        if unknown:
            console.print(f"[red]Unknown checks: {', '.join(unknown)}. Available: {', '.join(ALL_CHECKS)}[/]")
            raise typer.Exit(1)
        check_fns = {k: v for k, v in ALL_CHECKS.items() if k in wanted}
    else:
        check_fns = ALL_CHECKS

    # Connect
    if output_format == "text":
        console.print(f"[dim]Connecting...[/]", end="")
    try:
        if url:
            conn = connect(url=url)
            h, p, db = _parse_host_port(url)
        else:
            kwargs = {"host": host, "port": port, "user": user, "dbname": dbname}
            if password:
                kwargs["password"] = password
            conn = connect(**kwargs)
            h, p, db = host, port, dbname
    except Exception as exc:
        console.print(f"\n[red]Connection failed:[/] {exc}")
        raise typer.Exit(1)

    pg_version_full = fetch_version(conn)
    # Extract short version string e.g. "16.2"
    import re
    vm = re.search(r"PostgreSQL ([\d.]+)", pg_version_full)
    pg_version = vm.group(1) if vm else pg_version_full

    if output_format == "text":
        console.print(f" [green]connected[/] (PG {pg_version})\n")

    report = AdvisorReport(host=h, port=p, dbname=db, pg_version=pg_version)

    # Run checks
    for name, fn in check_fns.items():
        if output_format == "text":
            console.print(f"[dim]  Checking {name}...[/]", end="")
        try:
            cr: CheckResult = fn(conn)
        except Exception as exc:
            cr = CheckResult(name=name, skipped=True, skip_reason=str(exc))
        report.results.append(cr)
        if output_format == "text":
            skipped_note = f" [dim](skipped: {cr.skip_reason})[/]" if cr.skipped else ""
            n_findings = len(cr.findings)
            console.print(f" {n_findings} finding{'s' if n_findings != 1 else ''}{skipped_note}")

    conn.close()

    if output_format == "text":
        console.print()
        print_report(report)
    else:
        print_json(report)

    # Exit code for CI integration
    if fail_on:
        threshold = Severity.CRITICAL if fail_on.lower() == "critical" else Severity.WARNING
        order = list(Severity)
        has_failure = any(
            order.index(f.severity) <= order.index(threshold)
            for f in report.findings
        )
        if has_failure:
            raise typer.Exit(1)


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(False, "--version", help="Print version and exit"),
) -> None:
    if version:
        console.print(f"pg-advisor {__version__}")
        raise typer.Exit()
    if ctx.invoked_subcommand is None:
        console.print(ctx.get_help())
