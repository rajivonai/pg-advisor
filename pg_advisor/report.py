from __future__ import annotations

import json
from dataclasses import asdict

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich import box
from rich.text import Text

from .models import AdvisorReport, Severity

console = Console()

_SEVERITY_STYLE = {
    Severity.CRITICAL: "bold red",
    Severity.WARNING: "yellow",
    Severity.INFO: "dim",
}

_SCORE_STYLE = {
    "HEALTHY": "bold green",
    "FAIR": "bold yellow",
    "NEEDS ATTENTION": "bold red",
}


def print_report(report: AdvisorReport) -> None:
    score = report.health_score
    label = report.score_label
    counts = report.counts()

    # Header panel
    header_text = Text()
    header_text.append(f"pg-advisor report  ·  {report.host}:{report.port}/{report.dbname}  ·  {report.pg_version}\n", style="bold")
    header_text.append(f"Health score: {score} / 100  ", style=_SCORE_STYLE[label])
    header_text.append(label, style=_SCORE_STYLE[label])
    console.print(Panel(header_text, expand=False, border_style="blue"))
    console.print()

    findings = report.findings
    if not findings:
        console.print("[bold green]No issues found — cluster looks healthy.[/]")
        return

    for finding in findings:
        style = _SEVERITY_STYLE[finding.severity]
        console.print(
            Text.assemble(
                (f"  {finding.severity.value:<10}", style),
                (" ", ""),
                (f"[{finding.check}]  ", "bold dim"),
                (finding.title, "bold"),
            )
        )
        console.print(f"               {finding.detail}", style="dim")
        console.print(f"               → {finding.recommendation}", style="cyan")
        console.print()

    # Summary line
    summary_parts = [f"{counts['CRITICAL']} critical", f"{counts['WARNING']} warning", f"{counts['INFO']} info"]
    console.print(
        f"  [dim]{len(findings)} finding{'s' if len(findings) != 1 else ''}  ·  "
        + "  ·  ".join(summary_parts)
        + "[/]"
    )


def print_json(report: AdvisorReport) -> None:
    out = {
        "host": report.host,
        "port": report.port,
        "dbname": report.dbname,
        "pg_version": report.pg_version,
        "health_score": report.health_score,
        "score_label": report.score_label,
        "counts": report.counts(),
        "findings": [
            {
                "check": f.check,
                "severity": f.severity.value,
                "title": f.title,
                "detail": f.detail,
                "recommendation": f.recommendation,
                "data": f.data,
            }
            for f in report.findings
        ],
    }
    console.print_json(json.dumps(out, indent=2, default=str))
