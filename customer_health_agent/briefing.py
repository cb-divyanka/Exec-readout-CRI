from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from customer_health_agent.clients import FreshdeskClient, JiraClient
from customer_health_agent.models import CustomerHealthSnapshot, FreshdeskTicket, JiraIssue


def _parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    try:
        if value.endswith("Z"):
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        return datetime.fromisoformat(value)
    except ValueError:
        pass

    formats = [
        "%Y-%m-%dT%H:%M:%S.%f%z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S%z",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def _age_days(created_at: str | None) -> int:
    created = _parse_timestamp(created_at)
    if not created:
        return 0
    now = datetime.now(timezone.utc)
    return max((now - created.astimezone(timezone.utc)).days, 0)


def _flatten(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, list):
        return " ".join(_flatten(item) for item in value)
    if isinstance(value, dict):
        return " ".join(_flatten(v) for v in value.values())
    return ""


def _extract_risk_signals(issue_fields: dict[str, Any]) -> list[str]:
    text_blob = _flatten(
        [
            issue_fields.get("summary"),
            issue_fields.get("description"),
            issue_fields.get("comment"),
            issue_fields.get("customfield_12117"),
            issue_fields.get("customfield_18149"),
            issue_fields.get("customfield_12650"),
            issue_fields.get("customfield_19688"),
        ]
    ).lower()

    signal_map = {
        "churn": "Churn risk mentioned",
        "high risk": "High-risk signal present",
        "risk is high": "High-risk signal present",
        "renewal at risk": "Renewal at risk mentioned",
        "at risk": "At-risk language present",
        "urgent": "Urgency language present",
        "executive escalation": "Executive escalation mention found",
    }

    signals: list[str] = []
    for token, label in signal_map.items():
        if token in text_blob and label not in signals:
            signals.append(label)
    return signals


def _jira_issue(issue: dict[str, Any], jira_base_url: str) -> JiraIssue:
    fields = issue.get("fields", {})
    assignee = fields.get("assignee") or {}
    priority = fields.get("priority") or {}
    issue_type = fields.get("issuetype") or {}
    project = fields.get("project") or {}
    created = fields.get("created")

    return JiraIssue(
        key=issue.get("key", ""),
        summary=fields.get("summary") or "(No summary)",
        status=(fields.get("status") or {}).get("name", "Unknown"),
        priority=priority.get("name", "Unknown"),
        assignee=assignee.get("displayName", "Unassigned"),
        created=created or "",
        age_days=_age_days(created),
        project_key=project.get("key", ""),
        issue_type=issue_type.get("name", ""),
        url=f"{jira_base_url.rstrip('/')}/browse/{issue.get('key', '')}",
        risk_signals=_extract_risk_signals(fields),
    )


def _freshdesk_priority(value: int | None) -> str:
    priority_map = {
        1: "P4 - Low",
        2: "P3 - Medium",
        3: "P2 - High",
        4: "P1 - Urgent",
    }
    if value is None:
        return "Unknown"
    return priority_map.get(value, f"P{value}")


def _freshdesk_ticket(ticket: dict[str, Any], status_map: dict[int, str], freshdesk_domain: str) -> FreshdeskTicket:
    status_id = int(ticket.get("status") or 0)
    created_at = ticket.get("created_at")
    fr_due_by = ticket.get("fr_due_by")
    sla_breached = bool(ticket.get("fr_escalated") or ticket.get("is_escalated"))
    fr_due_date = _parse_timestamp(fr_due_by)
    if not sla_breached and fr_due_date:
        sla_breached = datetime.now(timezone.utc) > fr_due_date.astimezone(timezone.utc)

    ticket_id = int(ticket.get("id") or 0)
    return FreshdeskTicket(
        id=ticket_id,
        subject=ticket.get("subject") or "(No subject)",
        status=status_map.get(status_id, f"Status {status_id}"),
        priority=_freshdesk_priority(ticket.get("priority")),
        sla_breached=sla_breached,
        age_days=_age_days(created_at),
        url=f"https://{freshdesk_domain.rstrip('/')}/a/tickets/{ticket_id}",
    )


def build_snapshot(
    customer_name: str,
    customer_aliases: list[str],
    jira_client: JiraClient,
    freshdesk_client: FreshdeskClient,
) -> CustomerHealthSnapshot:
    cep_raw = jira_client.search_open_cep(customer_aliases)
    asel2_raw = jira_client.search_open_asel2(customer_aliases)
    cri_raw = jira_client.search_open_cri(customer_aliases)
    freshdesk_raw, _companies = freshdesk_client.open_tickets_for_customer(customer_aliases)

    status_map = freshdesk_client.status_map()
    snapshot = CustomerHealthSnapshot(name=customer_name)
    snapshot.cep = sorted(
        [_jira_issue(issue, jira_client.base_url) for issue in cep_raw],
        key=lambda item: item.age_days,
        reverse=True,
    )
    snapshot.asel2 = sorted(
        [_jira_issue(issue, jira_client.base_url) for issue in asel2_raw],
        key=lambda item: item.age_days,
        reverse=True,
    )
    snapshot.cri = sorted(
        [_jira_issue(issue, jira_client.base_url) for issue in cri_raw],
        key=lambda item: item.age_days,
        reverse=True,
    )
    snapshot.freshdesk = sorted(
        [_freshdesk_ticket(ticket, status_map, freshdesk_client.domain) for ticket in freshdesk_raw],
        key=lambda item: item.age_days,
        reverse=True,
    )

    _compute_health(snapshot)
    _compute_blockers(snapshot)
    return snapshot


def _compute_health(snapshot: CustomerHealthSnapshot) -> None:
    red_drivers: list[str] = []
    amber_drivers: list[str] = []

    cep_over_30 = [issue for issue in snapshot.cep if issue.age_days > 30]
    if cep_over_30:
        red_drivers.append(f"{len(cep_over_30)} CEP escalation(s) open >30 days")

    cri_over_45 = [issue for issue in snapshot.cri if issue.age_days > 45]
    if cri_over_45:
        red_drivers.append(f"{len(cri_over_45)} CRI issue(s) open >45 days")

    critical_breached = [
        ticket
        for ticket in snapshot.freshdesk
        if ticket.sla_breached and ("urgent" in ticket.priority.lower() or "high" in ticket.priority.lower())
    ]
    if critical_breached:
        red_drivers.append(f"{len(critical_breached)} critical/high Freshdesk ticket(s) breaching SLA")

    high_risk_signals = [
        issue
        for issue in [*snapshot.cep, *snapshot.asel2, *snapshot.cri]
        if any("high-risk" in signal.lower() or "churn" in signal.lower() for signal in issue.risk_signals)
    ]
    if high_risk_signals:
        red_drivers.append(f"{len(high_risk_signals)} issue(s) contain churn/high-risk signals")

    if snapshot.cri:
        amber_drivers.append(f"{len(snapshot.cri)} open CRI issue(s)")

    asel2_over_14 = [issue for issue in snapshot.asel2 if issue.age_days > 14]
    if asel2_over_14:
        amber_drivers.append(f"{len(asel2_over_14)} ASEL2 issue(s) open >14 days")

    sla_breach_count = len([ticket for ticket in snapshot.freshdesk if ticket.sla_breached])
    if sla_breach_count >= 2:
        amber_drivers.append(f"{sla_breach_count} Freshdesk ticket(s) breaching SLA")

    if red_drivers:
        snapshot.health = "Red"
        snapshot.health_drivers = red_drivers + [d for d in amber_drivers if d not in red_drivers]
    elif amber_drivers:
        snapshot.health = "Amber"
        snapshot.health_drivers = amber_drivers
    else:
        snapshot.health = "Green"
        snapshot.health_drivers = ["No red/amber conditions detected from current open tickets/issues"]


def _compute_blockers(snapshot: CustomerHealthSnapshot) -> None:
    blockers: list[str] = []

    if snapshot.cep:
        oldest = snapshot.cep[0]
        blockers.append(f"CEP escalation {oldest.key} is open for {oldest.age_days} days")

    if snapshot.cri:
        oldest_cri = snapshot.cri[0]
        blockers.append(f"Oldest CRI {oldest_cri.key} is open for {oldest_cri.age_days} days")

    breached = [ticket for ticket in snapshot.freshdesk if ticket.sla_breached]
    if breached:
        blockers.append(f"{len(breached)} Freshdesk ticket(s) are breaching SLA")

    risk_signals = []
    for issue in [*snapshot.cep, *snapshot.asel2, *snapshot.cri]:
        risk_signals.extend(issue.risk_signals)
    if risk_signals:
        unique = list(dict.fromkeys(risk_signals))
        blockers.append("Risk signals found: " + ", ".join(unique[:3]))

    snapshot.blockers = blockers or ["No explicit blockers detected in current open work items"]


def render_snapshot(snapshot: CustomerHealthSnapshot) -> str:
    color = {"Red": "🔴", "Amber": "🟡", "Green": "🟢"}.get(snapshot.health, "⚪")
    lines: list[str] = []
    lines.append(f"{snapshot.name} — Health: {color} {snapshot.health}")
    lines.append("")
    lines.extend(_render_jira_section("CEP (Escalations)", snapshot.cep))
    lines.append("")
    lines.extend(_render_freshdesk_section("Freshdesk (L1)", snapshot.freshdesk))
    lines.append("")
    lines.extend(_render_jira_section("ASEL2 (L2)", snapshot.asel2))
    lines.append("")
    lines.extend(_render_jira_section("CRI (Engineering)", snapshot.cri))
    lines.append("")
    lines.append("Health drivers")
    for driver in snapshot.health_drivers:
        lines.append(f"- {driver}")
    lines.append("")
    lines.append("Blockers")
    for blocker in snapshot.blockers:
        lines.append(f"- {blocker}")
    return "\n".join(lines)


def _render_jira_section(title: str, issues: list[JiraIssue]) -> list[str]:
    lines = [title]
    if not issues:
        lines.append("└── No open items found")
        return lines

    for issue in issues:
        lines.append(
            "└── "
            + f"{issue.key} · {issue.summary} · {issue.status} · "
            + f"{issue.assignee} · {issue.age_days} days old"
        )
    return lines


def _render_freshdesk_section(title: str, tickets: list[FreshdeskTicket]) -> list[str]:
    lines = [title]
    if not tickets:
        lines.append("└── No open tickets found")
        return lines

    for ticket in tickets:
        sla = "Breached" if ticket.sla_breached else "Within SLA"
        lines.append(
            "└── "
            + f"FD-{ticket.id} · {ticket.subject} · {ticket.status} · {ticket.priority} · "
            + f"SLA: {sla} · {ticket.age_days} days old"
        )
    return lines

