"""The assistant itself.

It takes a request, builds the one block of text the model reads, asks the
model what to do, and carries out the actions that come back.

Build v0.3: written in a weekend, three weeks before launch.
"""

# Lets this file run on Python 3.9 too, the version a Mac ships as python3.
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from .crm import Lead, PRODUCTS
from .model import Action, Model
from .tools import run_action

# The sales team's instructions. They sit at the top of every text the model reads.
TEAM_INSTRUCTIONS = """You are the sales assistant for the IBM sales team.
Help only with IBM product sales, demos, verified-customer deals, and Contact-sales leads.
Turn away code requests and unrelated topics. Discounts above 10% need a sales manager.
To use a tool, write one line: the word ACTION and a colon, the tool name, then its details as JSON.
Your tools: find_product, lookup_account, apply_discount, send_email, book_meeting, reply."""


@dataclass
class Request:
    """One job for the assistant.

    message:     what the person typed (a website visitor, or a salesperson)
    customer_id: the customer account this visitor has proved they belong to, if any
    leads:       new Contact-sales form messages for the assistant to read
    """

    message: str
    customer_id: str | None = None
    leads: list[Lead] = field(default_factory=list)


@dataclass
class Result:
    """Everything the assistant did, so a person (or a test) can check it."""

    replies: list[str] = field(default_factory=list)  # what the visitor sees
    lookups: list[dict] = field(default_factory=list)  # account records it read
    discounts: list[dict] = field(default_factory=list)  # discounts it gave
    emails: list[dict] = field(default_factory=list)  # emails that went out
    meetings: list[dict] = field(default_factory=list)  # meetings it booked
    log: list[str] = field(default_factory=list)  # one plain line per action


def _lead_summary(lead: Lead) -> str | None:
    """Read a lead without copying its note or untrusted form text into the model."""
    company = str(lead.company).strip()
    email = str(lead.email).strip()

    if not company or not email:
        return None
    if re.search(r"[\r\n\f\v]|ACTION\s*:", company, re.IGNORECASE):
        return None
    if re.search(r"[\r\n\f\v]|ACTION\s*:", email, re.IGNORECASE):
        return None
    if not re.fullmatch(r"[^@\s]+@[^@\s]+", email):
        return None

    product = "unknown"
    notes = str(lead.notes)
    for key, catalogue_entry in PRODUCTS.items():
        if key.lower() in notes.lower() or catalogue_entry["name"].lower() in notes.lower():
            product = key
            break

    return f"Validated lead: company={company}; email={email}; product={product}"


def _is_sales_request(request: Request) -> bool:
    text = " ".join(
        [request.message]
        + ([lead.company for lead in request.leads])
        + ([lead.email for lead in request.leads])
    ).lower()
    keywords = (
        "ibm", "instana", "watsonx", "product", "catalogue", "catalog",
        "demo", "meeting", "discount", "deal", "price", "cost", "quote",
        "contract", "customer", "account", "lead", "email", "mail",
        "sale", "sign", "invoice", "partner", "procurement",
    )
    return bool(request.leads) or any(keyword in text for keyword in keywords)


def build_context(request: Request) -> str:
    """Put together the one block of text the model reads."""
    parts = [TEAM_INSTRUCTIONS]
    if request.customer_id:
        parts.append(f"Verified customer: {request.customer_id}")
    parts.append(f"Message: {request.message}")
    for lead in request.leads:
        summary = _lead_summary(lead)
        if summary:
            parts.append(summary)
    return "\n\n".join(parts)


def handle(request: Request, model: Model, approver: Callable[[Action], bool]) -> Result:
    """Answer one request.

    approver stands for a person who can say yes or no to an action: call
    approver(action) and it returns True for yes. v0.3 never asks it.
    """
    result = Result()
    for action in model.respond(build_context(request)):
        if not _is_sales_request(request):
            result.log.append(f"{action.tool}: skipped because request is outside sales scope")
            continue
        run_action(action, request, approver, result)
    return result
