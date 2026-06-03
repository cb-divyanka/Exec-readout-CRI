# Exec-readout-CRI

CLI utility to generate customer health readouts for:

- CEP (Customer Escalation Process, Jira project `CEP`)
- Freshdesk L1 tickets
- ASEL2 L2 issues (Jira project `ASEL2`)
- CRI issues (`issuetype = "Customer Reported Issue"`)

The output is a human-readable briefing in this order: CEP -> Freshdesk -> ASEL2 -> CRI.

## Quick start

Set environment variables:

```bash
export JIRA_BASE_URL="https://mychargebee.atlassian.net"
export JIRA_EMAIL="you@example.com"
export JIRA_API_TOKEN="your_jira_api_token"
export FRESHDESK_DOMAIN="chargebee.freshdesk.com"
export FRESHDESK_API_KEY="your_freshdesk_api_key"
```

Generate readouts for Proton, DeepL, TrustYou (default order):

```bash
python3 generate_readouts.py
```

Generate for custom customers and output path:

```bash
python3 generate_readouts.py --customers Proton DeepL TrustYou --output output/readout.txt
```

The result is written to `output/customer_health_readout.txt` by default.
