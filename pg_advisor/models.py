from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    WARNING = "WARNING"
    INFO = "INFO"


# Score deductions per severity
_DEDUCTIONS = {Severity.CRITICAL: 15, Severity.WARNING: 5, Severity.INFO: 0}


@dataclass
class Finding:
    check: str          # e.g. "vacuum"
    severity: Severity
    title: str          # one-line headline
    detail: str         # explanation of what was found
    recommendation: str # exactly what to do about it
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class CheckResult:
    name: str
    findings: list[Finding] = field(default_factory=list)
    skipped: bool = False
    skip_reason: str = ""

    def add(
        self,
        severity: Severity,
        title: str,
        detail: str,
        recommendation: str,
        **data: Any,
    ) -> None:
        self.findings.append(
            Finding(
                check=self.name,
                severity=severity,
                title=title,
                detail=detail,
                recommendation=recommendation,
                data=data,
            )
        )


@dataclass
class AdvisorReport:
    host: str
    port: int
    dbname: str
    pg_version: str
    results: list[CheckResult] = field(default_factory=list)

    @property
    def findings(self) -> list[Finding]:
        all_findings: list[Finding] = []
        for r in self.results:
            all_findings.extend(r.findings)
        return sorted(all_findings, key=lambda f: list(Severity).index(f.severity))

    @property
    def health_score(self) -> int:
        score = 100
        for f in self.findings:
            score -= _DEDUCTIONS[f.severity]
        return max(0, score)

    @property
    def score_label(self) -> str:
        s = self.health_score
        if s >= 90:
            return "HEALTHY"
        if s >= 70:
            return "FAIR"
        return "NEEDS ATTENTION"

    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = {s.value: 0 for s in Severity}
        for f in self.findings:
            counts[f.severity.value] += 1
        return counts
