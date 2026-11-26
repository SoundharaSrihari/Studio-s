### Billing Agent

Claude (Sonnet 5.5) drafts Sales Invoices and Payment Entries in ERPNext from plain requests like
"Bill Ravi Traders 10 kg sugar" or "Record a 2000 cash payment from Ravi Traders". Everything is
created as a draft and submitted only after a person confirms.

#### How it fits together

```
you ──► agent/erpnext_agent.py ──► Claude API (Sonnet 5.5, tools)
                │
                └──► ERPNext: billing_agent.api.*   (whitelisted, one company, all checks here)
```

- **Server (this app)**: `billing_agent/api.py` exposes the agent's tools as whitelisted methods:
  `search_customer`, `search_item`, `get_outstanding_invoices`, `create_sales_invoice`,
  `create_payment_entry`, `get_document_summary`, `submit_document`. They:
  - limit every read and write to the company in **Billing Agent Settings**;
  - accept only real, enabled customers, items and modes of payment;
  - take rates from the selling price list and refuse an unpriced item without an explicit rate;
  - build payments with ERPNext's own `get_payment_entry` (partial amounts allocated by ERPNext)
    and send the money to the account linked to the chosen mode of payment;
  - refuse amounts over the outstanding, unsubmitted invoices, other doctypes, and
    (optionally) invoices over a set total;
  - run under the API user's own roles and permissions.
- **Agent (`agent/erpnext_agent.py`)**: the Claude loop. Strict tool schemas, medium effort,
  server-side refusal fallback, prompt caching of the tools and system prompt. `submit_document`
  is intercepted: the script prints the draft and asks `Submit this? [y/N]`; Claude can't skip it.

#### Setup

1. Install the app and fill **Billing Agent Settings** (company, selling price list, optional
   default mode of payment and maximum invoice total).
2. Link each mode of payment you will use to an account for that company
   (Mode of Payment → Accounts). Bank modes also need a reference number when recording a payment.
3. Create an API key and secret for a user with Accounts User rights (User → API Access).
4. Run the agent:

```bash
pip install -r agent/requirements.txt
export ANTHROPIC_API_KEY=...        # or `ant auth login`
export ERP_URL=http://erpnext.localhost:8002
export ERP_API_KEY=... ERP_API_SECRET=...
python agent/erpnext_agent.py
```

#### Tests

```bash
bench --site <site> run-tests --app billing_agent
```

#### License

mit
