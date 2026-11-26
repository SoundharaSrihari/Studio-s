"""
Billing agent: Claude Sonnet 5.5 drafts Sales Invoices and Payment Entries in ERPNext.

Claude only reaches ERPNext through the billing_agent app's whitelisted methods
(billing_agent/api.py), which do all the checking on the server: one company, real customers
and items, prices from the price list, payment allocation by ERPNext, drafts first. Nothing is
submitted until you answer "y" at the prompt this script shows; Claude cannot skip that step.

Setup:
    pip install anthropic requests
    export ANTHROPIC_API_KEY=...          # or `ant auth login`
    export ERP_URL=http://erpnext.localhost:8002
    export ERP_API_KEY=...                # User > API Access, for a user with Accounts User rights
    export ERP_API_SECRET=...

Run:
    python erpnext_agent.py

Try: "Bill Ravi Traders 10 sugar" or "Record a 2000 cash payment from Ravi Traders".
"""

from __future__ import annotations

import json
import os
import sys

import anthropic
import requests

MODEL = "claude-sonnet-5-5"
ERP_URL = os.environ.get("ERP_URL", "http://erpnext.localhost:8002").rstrip("/")
METHOD = ERP_URL + "/api/method/billing_agent.api.{}"


# ---------------------------------------------------------------- ERPNext calls


class ERPError(Exception):
    """An ERPNext refusal, already turned into plain words for Claude to pass on."""


def erp_headers() -> dict:
    key, secret = os.environ.get("ERP_API_KEY"), os.environ.get("ERP_API_SECRET")
    if not key or not secret:
        sys.exit("Set ERP_API_KEY and ERP_API_SECRET (User > API Access in ERPNext).")
    return {"Authorization": f"token {key}:{secret}", "Accept": "application/json"}


def erp_error_text(response: requests.Response) -> str:
    """Frappe puts the readable reason in _server_messages (a JSON list of JSON objects)."""
    try:
        body = response.json()
    except ValueError:
        return f"HTTP {response.status_code}: {response.text[:300]}"
    messages = []
    for raw in json.loads(body.get("_server_messages") or "[]"):
        try:
            messages.append(json.loads(raw).get("message", raw))
        except (ValueError, AttributeError):
            messages.append(str(raw))
    text = " ".join(messages) or body.get("exception") or body.get("exc_type") or str(body)
    return f"HTTP {response.status_code}: {text[:800]}"


def erp(method: str, **params) -> object:
    response = requests.post(METHOD.format(method), json=params, headers=erp_headers(), timeout=60)
    if not response.ok:
        raise ERPError(erp_error_text(response))
    return response.json().get("message")


# ---------------------------------------------------------------- Tools

# Strict tools: the API guarantees each call matches its schema. The server checks the values.
TOOLS = [
    {
        "name": "search_customer",
        "description": "Find enabled customers whose name or ID contains the text. Use it to get the "
        "exact customer ID before creating anything; if several match, ask the user which one.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Part of the customer's name"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_item",
        "description": "Find sellable items whose name or code contains the text. Returns item_code, "
        "stock_uom and the price-list rate; rate is null when the item has no price, and then the "
        "user must give one.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Part of the item's name or code"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_outstanding_invoices",
        "description": "List a customer's submitted, unpaid Sales Invoices, oldest first. Needs the exact "
        "customer ID from search_customer.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {"customer": {"type": "string"}},
            "required": ["customer"],
            "additionalProperties": False,
        },
    },
    {
        "name": "create_sales_invoice",
        "description": "Create a DRAFT Sales Invoice. Leave rate out to use the price-list rate. "
        "Returns the draft with its items and grand total.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "customer": {"type": "string", "description": "Exact customer ID"},
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "item_code": {"type": "string"},
                            "qty": {"type": "number"},
                            "rate": {"type": "number", "description": "Only when the user gives a price"},
                        },
                        "required": ["item_code", "qty"],
                        "additionalProperties": False,
                    },
                },
                "posting_date": {"type": "string", "description": "YYYY-MM-DD, only if the user asks for a date"},
            },
            "required": ["customer", "items"],
            "additionalProperties": False,
        },
    },
    {
        "name": "create_payment_entry",
        "description": "Create a DRAFT Payment Entry against one submitted Sales Invoice. Leave amount "
        "out to pay the whole outstanding amount. Bank modes need a reference_no (UTR, cheque number).",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "invoice": {"type": "string", "description": "Sales Invoice ID"},
                "amount": {"type": "number"},
                "mode_of_payment": {"type": "string", "description": "e.g. Cash, Wire Transfer"},
                "reference_no": {"type": "string"},
                "reference_date": {"type": "string", "description": "YYYY-MM-DD"},
            },
            "required": ["invoice"],
            "additionalProperties": False,
        },
    },
    {
        "name": "submit_document",
        "description": "Ask to submit a draft Sales Invoice or Payment Entry. The user is shown the "
        "document and must confirm; if they decline, it stays a draft.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "doctype": {"type": "string", "enum": ["Sales Invoice", "Payment Entry"]},
                "name": {"type": "string"},
            },
            "required": ["doctype", "name"],
            "additionalProperties": False,
        },
    },
]

SYSTEM = [
    {
        "type": "text",
        "text": """You are a billing assistant for a shop that uses ERPNext. You create sales invoices and record customer payments.

How to work:
- Look customers and items up with the search tools and use the exact IDs they return. If more than one matches, ask the user which one. If none matches, say so; do not invent IDs.
- Create invoices and payments as drafts, then call submit_document. The user confirms each submit on their side, so just call it once the draft is right.
- For a payment that does not name an invoice, list the customer's outstanding invoices and ask which one to pay, suggesting the oldest.
- When a tool returns an error, tell the user in plain words what ERPNext said and what would fix it (for example a missing price or an unlinked mode of payment). Do not retry the same call unchanged.
- ERPNext calculates rates, taxes and totals. Report its figures; do not work them out yourself.
- Keep replies short: what you created or found, its total, and the next step. Amounts are in the company's currency.""",
        # Caches the tools and this prompt (tools render before system), the parts every request repeats.
        "cache_control": {"type": "ephemeral"},
    }
]


def confirm_submit(doctype: str, name: str) -> dict:
    """The human gate: show the draft and ask. Claude never submits on its own."""
    doc = erp("get_document_summary", doctype=doctype, name=name)
    print(f"\n----- {doctype} {name} -----")
    if doctype == "Sales Invoice":
        print(f"Customer: {doc['customer_name']} ({doc['customer']})   Date: {doc['posting_date']}")
        for item in doc["items"]:
            print(f"  {item['qty']:g} {item['uom']} {item['item_name']} @ {item['rate']:g} = {item['amount']:g}")
        if doc.get("taxes"):
            print(f"  Taxes: {doc['taxes']:g}")
        print(f"Total: {doc['grand_total']:g} {doc['currency']}")
    else:
        print(f"From: {doc['party_name']} ({doc['party']})   Mode: {doc['mode_of_payment']} -> {doc['paid_to']}")
        for ref in doc["against"]:
            print(f"  {ref['allocated_amount']:g} against {ref['invoice']}")
        print(f"Amount: {doc['paid_amount']:g} {doc['currency']}")
    answer = input("Submit this? [y/N] ").strip().lower()
    if answer != "y":
        return {"submitted": False, "reason": "The user declined. The document is still a draft."}
    return {"submitted": True, **erp("submit_document", doctype=doctype, name=name)}


def run_tool(block) -> dict:
    try:
        if block.name == "submit_document":
            result = confirm_submit(**block.input)
        else:
            result = erp(block.name, **block.input)
        return {"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(result, default=str)}
    except ERPError as e:
        return {"type": "tool_result", "tool_use_id": block.id, "content": f"ERPNext refused: {e}", "is_error": True}
    except requests.RequestException as e:
        return {"type": "tool_result", "tool_use_id": block.id, "content": f"Could not reach ERPNext: {e}", "is_error": True}


# ---------------------------------------------------------------- Agent loop


def ask_claude(client: anthropic.Anthropic, messages: list):
    return client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        system=SYSTEM,
        tools=TOOLS,
        messages=messages,
        # Multi-step tool use: medium effort is the recommended starting point on Sonnet 5.5.
        output_config={"effort": "medium"},
        # If Sonnet 5.5 declines a request for policy reasons, the API retries it on its default
        # fallback model inside the same call, instead of the turn just stopping.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        # Also cache the growing conversation, so each turn re-reads it at the cached rate.
        cache_control={"type": "ephemeral"},
    )


def take_turn(client: anthropic.Anthropic, messages: list) -> None:
    """Run Claude and its tool calls until it hands the conversation back to the user."""
    while True:
        try:
            response = ask_claude(client, messages)
        except anthropic.RateLimitError:
            print("\n[Claude is rate limited; try again in a minute.]")
            return
        except anthropic.APIStatusError as e:
            print(f"\n[Claude API error {e.status_code}: {e.message}]")
            return
        except anthropic.APIConnectionError:
            print("\n[Could not reach the Claude API. Check the connection.]")
            return

        # Keep every block (tool calls, thinking, fallback markers): the next request needs them.
        messages.append({"role": "assistant", "content": response.content})
        for block in response.content:
            if block.type == "text" and block.text.strip():
                print(f"\nClaude: {block.text}")

        if response.stop_reason == "tool_use":
            calls = [b for b in response.content if b.type == "tool_use"]
            for call in calls:
                print(f"  [{call.name}] {json.dumps(call.input)}")
            # All results go back together in one user message.
            messages.append({"role": "user", "content": [run_tool(call) for call in calls]})
            continue
        if response.stop_reason == "pause_turn":
            continue
        if response.stop_reason == "refusal":
            reason = getattr(response.stop_details, "explanation", None) if response.stop_details else None
            print(f"\n[Claude declined this request{': ' + reason if reason else ''}. Try rephrasing it.]")
        elif response.stop_reason == "max_tokens":
            # A tool call cut off mid-way still needs a result, or the next request is rejected.
            dangling = [b for b in response.content if b.type == "tool_use"]
            if dangling:
                messages.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": b.id, "is_error": True,
                     "content": "Not run: the reply was cut off before this call was complete."}
                    for b in dangling
                ]})
            print("\n[The reply was cut off. Ask Claude to continue.]")
        return


def main() -> None:
    erp_headers()  # fail early if ERPNext credentials are missing
    client = anthropic.Anthropic()
    messages: list = []
    print("Billing agent ready (Ctrl+C to quit). Try: 'Bill Ravi Traders 10 sugar'")
    while True:
        text = input("\nYou: ").strip()
        if not text:
            continue
        messages.append({"role": "user", "content": text})
        take_turn(client, messages)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nBye.")
