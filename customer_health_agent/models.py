from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class FreshdeskTicket:
    id: int
    subject: str
    status: str
    priority: str
    sla_breached: bool
    age_days: int
    url: str


@dataclass
class JiraIssue:
    key: str
    summary: str
    status: str
    priority: str
    assignee: str
    created: str
    age_days: int
    project_key: str
    issue_type: str
    url: str
    risk_signals: list[str] = field(default_factory=list)


@dataclass
class CustomerHealthSnapshot:
    name: str
    cep: list[JiraIssue] = field(default_factory=list)
    freshdesk: list[FreshdeskTicket] = field(default_factory=list)
    asel2: list[JiraIssue] = field(default_factory=list)
    cri: list[JiraIssue] = field(default_factory=list)
    health: str = "Green"
    health_drivers: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)

