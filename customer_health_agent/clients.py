from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any


def _build_basic_auth(username: str, password: str) -> str:
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("utf-8")
    return f"Basic {token}"


class ApiError(RuntimeError):
    pass


@dataclass
class JiraClient:
    base_url: str
    email: str
    api_token: str
    timeout_seconds: int = 30

    def _request(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        url = f"{self.base_url.rstrip('/')}{path}{query}"
        request = urllib.request.Request(
            url=url,
            headers={
                "Authorization": _build_basic_auth(self.email, self.api_token),
                "Accept": "application/json",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                payload = response.read().decode("utf-8")
                return json.loads(payload) if payload else {}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise ApiError(f"Jira API error {exc.code} on {path}: {body}") from exc
        except urllib.error.URLError as exc:
            raise ApiError(f"Jira API request failed for {path}: {exc.reason}") from exc

    @staticmethod
    def _text_clause(customer_terms: list[str]) -> str:
        safe_terms = []
        for term in customer_terms:
            escaped = term.replace("\\", "\\\\").replace('"', '\\"')
            safe_terms.append(f'text ~ "\\"{escaped}\\""')
        if not safe_terms:
            return ""
        return "(" + " OR ".join(safe_terms) + ")"

    def search_jql(self, jql: str, fields: list[str], max_results: int = 100) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        next_page_token: str | None = None

        while True:
            params: dict[str, Any] = {
                "jql": jql,
                "maxResults": min(max_results, 100),
            }
            if fields:
                params["fields"] = ",".join(fields)
            if next_page_token:
                params["nextPageToken"] = next_page_token

            payload = self._request("/rest/api/3/search/jql", params=params)
            batch = payload.get("issues", [])
            results.extend(batch)
            next_page_token = payload.get("nextPageToken")
            is_last = payload.get("isLast", True)

            if is_last or not next_page_token or len(results) >= max_results:
                break

        return results[:max_results]

    def search_open_cep(self, customer_terms: list[str], max_results: int = 50) -> list[dict[str, Any]]:
        clause = self._text_clause(customer_terms)
        jql = f"project = CEP AND statusCategory != Done"
        if clause:
            jql += f" AND {clause}"
        return self.search_jql(jql=jql, fields=_jira_fields(), max_results=max_results)

    def search_open_asel2(self, customer_terms: list[str], max_results: int = 50) -> list[dict[str, Any]]:
        clause = self._text_clause(customer_terms)
        jql = "project = ASEL2 AND statusCategory != Done"
        if clause:
            jql += f" AND {clause}"
        return self.search_jql(jql=jql, fields=_jira_fields(), max_results=max_results)

    def search_open_cri(self, customer_terms: list[str], max_results: int = 100) -> list[dict[str, Any]]:
        clause = self._text_clause(customer_terms)
        jql = 'issuetype = "Customer Reported Issue" AND statusCategory != Done'
        if clause:
            jql += f" AND {clause}"
        return self.search_jql(jql=jql, fields=_jira_fields(), max_results=max_results)


@dataclass
class FreshdeskClient:
    domain: str
    api_key: str
    timeout_seconds: int = 30

    def __post_init__(self) -> None:
        self._status_map_cache: dict[int, str] | None = None
        self._status_category_cache: dict[int, str] | None = None

    def _request(self, path: str, params: dict[str, Any] | None = None) -> Any:
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        url = f"https://{self.domain.rstrip('/')}{path}{query}"
        request = urllib.request.Request(
            url=url,
            headers={
                "Authorization": _build_basic_auth(self.api_key, "X"),
                "Accept": "application/json",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                payload = response.read().decode("utf-8")
                return json.loads(payload) if payload else {}
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise ApiError(f"Freshdesk API error {exc.code} on {path}: {body}") from exc
        except urllib.error.URLError as exc:
            raise ApiError(f"Freshdesk API request failed for {path}: {exc.reason}") from exc

    @staticmethod
    def _normalize(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", value.lower())

    def resolve_companies(self, customer_terms: list[str], max_companies: int = 5) -> list[dict[str, Any]]:
        scored: dict[int, tuple[int, dict[str, Any]]] = {}

        for term in customer_terms:
            payload = self._request("/api/v2/companies/autocomplete", params={"name": term})
            for company in payload.get("companies", []):
                company_name = (company.get("name") or "").strip()
                company_norm = self._normalize(company_name)
                score = 10

                for alias in customer_terms:
                    alias_norm = self._normalize(alias)
                    if not alias_norm:
                        continue
                    if company_norm == alias_norm:
                        score = min(score, 0)
                    elif alias_norm in company_norm:
                        score = min(score, 1)
                    elif company_norm in alias_norm:
                        score = min(score, 2)

                if score > 2:
                    continue

                company_id = int(company["id"])
                current = scored.get(company_id)
                if current is None or score < current[0]:
                    scored[company_id] = (score, company)

        return [item[1] for item in sorted(scored.values(), key=lambda x: (x[0], x[1]["name"]))[:max_companies]]

    def status_map(self) -> dict[int, str]:
        if self._status_map_cache is not None:
            return self._status_map_cache

        payload = self._request("/api/v2/ticket_fields")
        status_field = next((f for f in payload if f.get("name") == "status"), None)
        mapping: dict[int, str] = {}
        categories: dict[int, str] = {}

        if status_field:
            choices = status_field.get("choices", [])
            if isinstance(choices, dict):
                for raw_value, choice_value in choices.items():
                    try:
                        status_id = int(raw_value)
                    except (TypeError, ValueError):
                        continue

                    label = ""
                    category = ""
                    if isinstance(choice_value, list):
                        if choice_value:
                            label = str(choice_value[0]).strip()
                        if len(choice_value) > 1:
                            category = str(choice_value[1]).strip()
                    else:
                        label = str(choice_value).strip()

                    if not label:
                        continue
                    mapping[status_id] = label
                    categories[status_id] = category or label
            elif isinstance(choices, list):
                for choice in choices:
                    if not isinstance(choice, dict):
                        continue
                    raw_value = choice.get("value")
                    label = (choice.get("label") or choice.get("name") or "").strip()
                    if raw_value is None or not label:
                        continue
                    try:
                        status_id = int(raw_value)
                    except (TypeError, ValueError):
                        continue
                    mapping[status_id] = label
                    categories[status_id] = str(choice.get("category") or label)

        if not mapping:
            mapping = {
                2: "Open",
                3: "Pending",
                4: "Resolved",
                5: "Closed",
            }
            categories = mapping.copy()

        self._status_map_cache = mapping
        self._status_category_cache = categories
        return mapping

    def is_open_status(self, status_id: int) -> bool:
        self.status_map()
        status_name = (self._status_map_cache or {}).get(status_id, f"Status {status_id}").lower()
        category = (self._status_category_cache or {}).get(status_id, status_name).lower()
        return (
            "closed" not in status_name
            and "resolved" not in status_name
            and "closed" not in category
            and "resolved" not in category
        )

    def tickets_for_company(self, company_id: int, max_pages: int = 8) -> list[dict[str, Any]]:
        all_tickets: list[dict[str, Any]] = []
        for page in range(1, max_pages + 1):
            page_data = self._request(
                "/api/v2/tickets",
                params={
                    "company_id": company_id,
                    "page": page,
                    "per_page": 100,
                },
            )
            if not page_data:
                break
            all_tickets.extend(page_data)
            if len(page_data) < 100:
                break
        return all_tickets

    def open_tickets_for_customer(self, customer_terms: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
        companies = self.resolve_companies(customer_terms)
        matched_company_names = [company.get("name", "") for company in companies]
        open_tickets: list[dict[str, Any]] = []

        for company in companies:
            company_id = int(company["id"])
            tickets = self.tickets_for_company(company_id=company_id)
            for ticket in tickets:
                status = int(ticket.get("status") or 0)
                if self.is_open_status(status):
                    open_tickets.append(ticket)

        return open_tickets, matched_company_names


def _jira_fields() -> list[str]:
    # Include core issue fields plus risk/sentiment fields frequently used at Chargebee.
    return [
        "summary",
        "status",
        "priority",
        "assignee",
        "created",
        "issuetype",
        "project",
        "description",
        "comment",
        "components",
        "labels",
        "customfield_12117",  # Churn Risk
        "customfield_18149",  # Customer Sentiment
        "customfield_12650",  # Reason for Churn
        "customfield_19688",  # Risk Severity
        "customfield_10221",  # Customer Name
        "customfield_10205",  # Customer Name
        "customfield_12339",  # Account Name
        "customfield_10599",  # Account name
        "customfield_12419",  # Account Name
    ]
