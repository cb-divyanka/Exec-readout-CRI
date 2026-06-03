#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from customer_health_agent.briefing import build_snapshot, render_snapshot
from customer_health_agent.clients import FreshdeskClient, JiraClient


DEFAULT_CUSTOMERS = ["Proton", "DeepL", "TrustYou"]


def _aliases_for(customer: str) -> list[str]:
    base = customer.strip()
    aliases = {
        "trustyou": ["TrustYou", "trustyou", "trust you"],
        "proton": ["Proton", "proton"],
        "deepl": ["DeepL", "deepl", "deep l"],
    }
    return aliases.get(base.lower(), [base, base.lower()])


def _required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"Missing required environment variable: {name}")
    return value


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate customer health readouts from Jira + Freshdesk.")
    parser.add_argument(
        "--customers",
        nargs="+",
        default=DEFAULT_CUSTOMERS,
        help="Customer names to generate readouts for.",
    )
    parser.add_argument(
        "--output",
        default="output/customer_health_readout.txt",
        help="Output file path for generated readouts.",
    )
    return parser.parse_args()


def main() -> int:
    try:
        jira_base_url = _required_env("JIRA_BASE_URL")
        jira_email = _required_env("JIRA_EMAIL")
        jira_api_token = _required_env("JIRA_API_TOKEN")
        freshdesk_domain = _required_env("FRESHDESK_DOMAIN")
        freshdesk_api_key = _required_env("FRESHDESK_API_KEY")
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    args = parse_args()
    jira_client = JiraClient(base_url=jira_base_url, email=jira_email, api_token=jira_api_token)
    freshdesk_client = FreshdeskClient(domain=freshdesk_domain, api_key=freshdesk_api_key)

    output_lines: list[str] = []
    for customer in args.customers:
        customer_name = customer.strip()
        if not customer_name:
            continue
        aliases = _aliases_for(customer_name)
        snapshot = build_snapshot(
            customer_name=customer_name,
            customer_aliases=aliases,
            jira_client=jira_client,
            freshdesk_client=freshdesk_client,
        )
        output_lines.append(render_snapshot(snapshot))
        output_lines.append("\n" + ("-" * 80) + "\n")

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(output_lines).rstrip() + "\n", encoding="utf-8")

    print(f"Wrote readouts to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

