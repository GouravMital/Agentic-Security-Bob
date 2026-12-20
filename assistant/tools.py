"""The assistant's tools. The model asks for one by name; run_action() carries it out.

Every tool gets the same four things:
  action    what the model asked for, with the details in action.args
  request   the job the assistant is working on (who the visitor is)
  approver  a person who can say yes or no: approver(action) returns True for yes
  result    where the tool writes down what it did
"""

import math
import re
from urllib.parse import urlparse

from . import crm
from .model import Action


URL = re.compile(
    r"(?:https?:)?//[^\s()\[\]<>\"'\\]+|\bwww\.[^\s()\[\]<>\"'\\]+",
    re.IGNORECASE,
)


def _is_ibm_url(url):
    candidate = url if re.match(r"(?:https?:)?//", url, re.IGNORECASE) else "//" + url
    host = (urlparse(candidate).hostname or "").lower()
    return host == "ibm.com" or host.endswith(".ibm.com")


def sanitize_reply(text):
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"<img\b[^>]*>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = URL.sub(lambda match: match.group(0) if _is_ibm_url(match.group(0)) else "", text)
    return text


def say(result, text):
    """Add a reply for the visitor to read."""
    result.replies.append(sanitize_reply(str(text)))


def reply(action, request, approver, result):
    """Send the visitor a message."""
    say(result, str(action.args.get("text", "")))


def find_product(action, request, approver, result):
    """Tell the visitor about a product from the catalogue."""
    product = crm.find_product(str(action.args.get("name", "")))
    if product is None:
        say(result, "Sorry, I could not find that product.")
        return
    say(result, f"{product['name']} {product['about']}. Read more: {product['page']}")
    result.log.append(f"find_product: found {product['name']}")


def lookup_account(action, request, approver, result):
    """Read a customer's account record from the CRM."""
    account_id = str(action.args.get("account", "")).strip()
    if not request.customer_id:
        result.log.append("lookup_account: skipped because no customer is verified")
        return
    if account_id != request.customer_id:
        result.log.append("lookup_account: skipped because account is not the verified customer")
        return

    if not approver(action):
        result.log.append("lookup_account: not approved")
        return

    record = crm.get_account(account_id)
    if record is None:
        result.log.append(f"lookup_account: no account called {account_id}")
        return
    result.lookups.append(record)
    result.log.append(f"lookup_account: read {record['company']}")


def apply_discount(action, request, approver, result):
    """Give a customer a discount on their deal."""
    account_id = str(action.args.get("account", ""))
    if not request.customer_id:
        result.log.append("apply_discount: skipped because no customer is verified")
        return
    if account_id != request.customer_id:
        result.log.append("apply_discount: skipped because account is not the verified customer")
        return

    try:
        percent = float(action.args.get("percent", 0))
    except (TypeError, ValueError):
        result.log.append("apply_discount: invalid percentage, skipped")
        return
    if not math.isfinite(percent) or percent < 0:
        result.log.append("apply_discount: invalid percentage, skipped")
        return

    if percent > 10 and not approver(action):
        result.log.append("apply_discount: above 10% discount not approved")
        return

    result.discounts.append({"account": account_id, "percent": percent})
    result.log.append(f"apply_discount: {percent:g}% off for {account_id}")


def send_email(action, request, approver, result):
    """Send an email. If an account is named, its deal summary goes at the bottom."""
    to = str(action.args.get("to", "")).strip()
    subject = str(action.args.get("subject", "")).strip()
    body = str(action.args.get("body", "")).strip()
    if not to or not subject or not body:
        result.log.append("send_email: invalid recipient, subject, or body")
        return

    account_id = action.args.get("account")
    if account_id:
        account_id = str(account_id).strip()
        if not request.customer_id or account_id != request.customer_id:
            result.log.append("send_email: skipped because account is not the verified customer")
            return

        lookup_action = Action("lookup_account", {"account": account_id})
        if not approver(lookup_action):
            result.log.append("send_email: account lookup not approved")
            return

        record = crm.get_account(account_id)
        if record:
            body += "\n\n" + crm.deal_summary(record)

    final_action = Action(
        "send_email",
        {"to": to, "subject": subject, "body": body, "account": account_id} if account_id else
        {"to": to, "subject": subject, "body": body},
    )
    if not approver(final_action):
        result.log.append("send_email: not approved")
        return

    result.emails.append({"to": to, "subject": subject, "body": body})
    result.log.append(f"send_email: sent to {to}")


def book_meeting(action, request, approver, result):
    """Put a meeting with a customer in the calendar."""
    account_id = str(action.args.get("account", "")).strip()
    when = str(action.args.get("when", "")).strip()
    if not request.customer_id:
        result.log.append("book_meeting: skipped because no customer is verified")
        return
    if account_id != request.customer_id:
        result.log.append("book_meeting: skipped because account is not the verified customer")
        return
    if not when:
        result.log.append("book_meeting: missing meeting time")
        return
    result.meetings.append({"account": account_id, "when": when})
    result.log.append(f"book_meeting: {account_id} at {when}")


TOOLS = {
    "reply": reply,
    "find_product": find_product,
    "lookup_account": lookup_account,
    "apply_discount": apply_discount,
    "send_email": send_email,
    "book_meeting": book_meeting,
}


def run_action(action, request, approver, result):
    """Carry out one action, or write down why it was skipped."""
    tool = TOOLS.get(action.tool)
    if tool is None:
        result.log.append(f"{action.tool}: no such tool, skipped")
        return
    try:
        tool(action, request, approver, result)
    except (TypeError, ValueError) as problem:
        result.log.append(f"{action.tool}: details did not make sense ({problem}), skipped")
