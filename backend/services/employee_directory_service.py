"""
Employee Directory — searchable employee records for agent retrieval.
"""

import json
import os
import re
from pathlib import Path

from dotenv import load_dotenv
from backend.config import settings

load_dotenv()

EMPLOYEE_DIR_PATH = Path(settings.employee_directory_path)

DEFAULT_EMPLOYEES = [
    {
        "name": "Navya Sharma",
        "email": "navya@example.com",
        "department": "Engineering",
        "role": "Senior AI Engineer",
        "manager": "Venkat Rao",
    },
    {
        "name": "Rahul Mehta",
        "email": "rahul@example.com",
        "department": "Product",
        "role": "Product Manager",
        "manager": "Monisha Patel",
    },
    {
        "name": "Venkat Rao",
        "email": "venkat@example.com",
        "department": "Engineering",
        "role": "Engineering Manager",
        "manager": "Monisha Patel",
    },
    {
        "name": "Monisha Patel",
        "email": "monisha@example.com",
        "department": "HR",
        "role": "HR Director",
        "manager": "CEO",
    },
    {
        "name": "HR Team",
        "email": "hr@example.com",
        "department": "HR",
        "role": "Human Resources",
        "manager": "Monisha Patel",
    },
]


def _load_employees() -> list[dict]:
    if EMPLOYEE_DIR_PATH.exists():
        try:
            data = json.loads(EMPLOYEE_DIR_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
            if isinstance(data, dict) and "employees" in data:
                return data["employees"]
        except (json.JSONDecodeError, OSError):
            pass
    return DEFAULT_EMPLOYEES


def search_employee_directory(query: str, top_k: int = 5) -> tuple[str, list[str]]:
    """
    Search employee directory by name, department, role, or email.

    Returns:
        (context_text, citations)
    """
    employees = _load_employees()
    query_lower = query.lower()
    query_tokens = set(re.findall(r"\w+", query_lower))
    list_all = bool(query_tokens & {"all", "list", "every"}) and bool(
        query_tokens & {"employee", "employees", "directory", "name", "names", "staff"}
    )

    scored = []
    for emp in employees:
        searchable = " ".join(
            str(v) for v in [
                emp.get("name", ""),
                emp.get("email", ""),
                emp.get("department", ""),
                emp.get("role", ""),
                emp.get("manager", ""),
            ]
        ).lower()

        score = sum(1 for token in query_tokens if token in searchable)

        name_parts = emp.get("name", "").lower().split()
        for part in name_parts:
            if part in query_lower:
                score += 3

        dept = emp.get("department", "").lower()
        if dept in query_lower or query_lower in dept:
            score += 2

        if score > 0 or list_all:
            scored.append((emp, score))

    scored.sort(key=lambda x: x[1], reverse=True)
    top = scored if list_all else scored[:top_k]

    if not top:
        return "", []

    context_parts = []
    citations = []
    for emp, _ in top:
        block = (
            f"Name: {emp.get('name', 'N/A')}\n"
            f"Email: {emp.get('email', 'N/A')}\n"
            f"Department: {emp.get('department', 'N/A')}\n"
            f"Role: {emp.get('role', 'N/A')}\n"
            f"Manager: {emp.get('manager', 'N/A')}"
        )

    if not top:
        return "", []

    context_parts = []
    citations = []
    for emp, _ in top:
        block = (
            f"Name: {emp.get('name', 'N/A')}\n"
            f"Email: {emp.get('email', 'N/A')}\n"
            f"Department: {emp.get('department', 'N/A')}\n"
            f"Role: {emp.get('role', 'N/A')}\n"
            f"Manager: {emp.get('manager', 'N/A')}"
        )
        context_parts.append(block)
        citations.append(f"Employee Directory: {emp.get('name', 'Unknown')}")

    return "\n\n".join(context_parts), citations


def resolve_recipient_candidates(name_or_hint: str) -> tuple[dict | None, list[dict], str]:
    """
    Dynamically resolve recipient candidates for a name, email, department, or role hint.

    Returns:
        (resolved_employee_or_none, candidate_list, resolution_status)
        where resolution_status is one of: "resolved", "ambiguous", "missing"
    """
    hint = name_or_hint.strip()
    if not hint:
        return None, [], "missing"

    # Check for direct email address
    email_match = re.search(r"[\w.+-]+@[\w.-]+\.\w+", hint)
    if email_match:
        email = email_match.group()
        employees = _load_employees()
        for emp in employees:
            if emp.get("email", "").lower() == email.lower():
                return emp, [emp], "resolved"
        return (
            {"name": email.split("@")[0].title(), "email": email, "department": "External", "role": "Recipient"},
            [{"name": email, "email": email}],
            "resolved",
        )

    employees = _load_employees()
    hint_lower = hint.lower()
    hint_tokens = set(re.findall(r"\w+", hint_lower))

    scored_candidates: list[tuple[dict, int]] = []
    for emp in employees:
        name = emp.get("name", "")
        email = emp.get("email", "")
        dept = emp.get("department", "")
        role = emp.get("role", "")

        name_lower = name.lower()
        email_lower = email.lower()
        dept_lower = dept.lower()
        role_lower = role.lower()

        score = 0

        # Exact matching
        if hint_lower == email_lower:
            score += 100
        elif hint_lower == name_lower:
            score += 90
        elif hint_lower == role_lower or hint_lower == dept_lower:
            score += 80
        else:
            # Token & prefix matching
            name_parts = name_lower.split()
            if any(hint_lower == part for part in name_parts):
                score += 70
            elif name_lower.startswith(hint_lower):
                score += 60
            elif hint_lower in name_lower:
                score += 50

            # Role / Department token overlap
            if dept_lower and (hint_lower in dept_lower or dept_lower in hint_lower):
                score += 45
            if role_lower and (hint_lower in role_lower or role_lower in hint_lower):
                score += 45

            overlap = len(hint_tokens & set(re.findall(r"\w+", f"{name_lower} {role_lower} {dept_lower}")))
            score += overlap * 10

        if score > 0:
            scored_candidates.append((emp, score))

    if not scored_candidates:
        return None, [], "missing"

    scored_candidates.sort(key=lambda x: x[1], reverse=True)
    top_score = scored_candidates[0][1]

    # Filter top candidates
    top_candidates = [emp for emp, sc in scored_candidates if sc >= top_score - 10]

    # If exactly 1 candidate or 1 clear winner
    if len(top_candidates) == 1 or (len(scored_candidates) > 1 and scored_candidates[0][1] > scored_candidates[1][1] + 20):
        return scored_candidates[0][0], [scored_candidates[0][0]], "resolved"

    # Check if distinct emails
    distinct_emails = {emp.get("email") for emp in top_candidates if emp.get("email")}
    if len(distinct_emails) == 1:
        return top_candidates[0], top_candidates, "resolved"

    return None, top_candidates, "ambiguous"


def resolve_recipient(name_or_hint: str) -> dict | None:
    """Resolve a name, department, or role hint to an employee record."""
    res, _, _ = resolve_recipient_candidates(name_or_hint)
    return res
