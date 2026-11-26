"""Tools the billing agent calls, as whitelisted methods.

The agent (see agent/erpnext_agent.py) only ever reaches ERPNext through these. Everything is
checked here, not trusted from the model:

- **One company.** Every read and write is limited to the company in Billing Agent Settings; the
  agent cannot name another one.
- **Real records only.** Customers, items, invoices and modes of payment must exist, be enabled
  and belong to that company.
- **Drafts first.** Invoices and payments are created as drafts (docstatus 0). Submitting is a
  separate call, which the agent makes only after a person confirms.
- **ERPNext does the maths.** Rates come from the price list, payment allocation from ERPNext's
  own get_payment_entry, totals from the documents' own validation.
- **Normal permissions.** Calls run as the API user, so its roles decide what it may read,
  create and submit.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import flt, getdate, nowdate

SUBMITTABLE = ("Sales Invoice", "Payment Entry")
MAX_RESULTS = 10


# --------------------------------------------------------------------------------------------
# Settings and checks
# --------------------------------------------------------------------------------------------


def settings():
	s = frappe.get_cached_doc("Billing Agent Settings")
	if not s.company or not s.selling_price_list:
		frappe.throw(_("Set the company and selling price list in Billing Agent Settings first."))
	return s


def check_customer(customer: str) -> None:
	row = frappe.db.get_value("Customer", customer, ["name", "disabled"], as_dict=True)
	if not row:
		frappe.throw(_("Customer {0} does not exist. Search for it first.").format(customer))
	if row.disabled:
		frappe.throw(_("Customer {0} is disabled.").format(customer))


def check_company(doctype: str, name: str) -> dict:
	row = frappe.db.get_value(doctype, name, ["name", "company", "docstatus"], as_dict=True)
	if not row:
		frappe.throw(_("{0} {1} does not exist.").format(_(doctype), name))
	if row.company != settings().company:
		# Same message as a missing record: another company's documents are not this agent's to see.
		frappe.throw(_("{0} {1} does not exist.").format(_(doctype), name))
	return row


def item_rate(item_code: str, price_list: str) -> float | None:
	rate = frappe.db.get_value(
		"Item Price",
		{"item_code": item_code, "price_list": price_list, "selling": 1},
		"price_list_rate",
		order_by="valid_from desc",
	)
	return flt(rate) if rate is not None else None


# --------------------------------------------------------------------------------------------
# Look-ups
# --------------------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET", "POST"])
def search_customer(query: str) -> list[dict]:
	"""Enabled customers whose name or ID contains `query`."""
	frappe.has_permission("Customer", "read", throw=True)
	query = (query or "").strip()
	if not query:
		return []
	return frappe.get_all(
		"Customer",
		filters={"disabled": 0},
		or_filters={"customer_name": ("like", f"%{query}%"), "name": ("like", f"%{query}%")},
		fields=["name", "customer_name", "customer_group", "mobile_no"],
		limit=MAX_RESULTS,
		order_by="customer_name asc",
	)


@frappe.whitelist(methods=["GET", "POST"])
def search_item(query: str) -> list[dict]:
	"""Sellable items whose name or code contains `query`, with their price-list rate (null when
	the item has no price, in which case the user has to give one)."""
	frappe.has_permission("Item", "read", throw=True)
	query = (query or "").strip()
	if not query:
		return []
	price_list = settings().selling_price_list
	items = frappe.get_all(
		"Item",
		filters={"disabled": 0, "is_sales_item": 1, "has_variants": 0},
		or_filters={"item_name": ("like", f"%{query}%"), "name": ("like", f"%{query}%")},
		fields=["name as item_code", "item_name", "stock_uom"],
		limit=MAX_RESULTS,
		order_by="item_name asc",
	)
	for item in items:
		item["rate"] = item_rate(item["item_code"], price_list)
		item["price_list"] = price_list
	return items


@frappe.whitelist(methods=["GET", "POST"])
def get_outstanding_invoices(customer: str) -> list[dict]:
	"""Submitted, unpaid Sales Invoices of a customer in this company, oldest first."""
	frappe.has_permission("Sales Invoice", "read", throw=True)
	check_customer(customer)
	return frappe.get_all(
		"Sales Invoice",
		filters={
			"customer": customer,
			"company": settings().company,
			"docstatus": 1,
			"outstanding_amount": (">", 0),
		},
		fields=["name", "posting_date", "due_date", "grand_total", "outstanding_amount", "currency"],
		order_by="posting_date asc, name asc",
		limit=50,
	)


@frappe.whitelist(methods=["GET", "POST"])
def get_document_summary(doctype: str, name: str) -> dict:
	"""What a person needs to see before confirming a submit."""
	if doctype not in SUBMITTABLE:
		frappe.throw(_("Only {0} can be summarised here.").format(", ".join(SUBMITTABLE)))
	check_company(doctype, name)
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("read")
	if doctype == "Sales Invoice":
		return {
			"doctype": doctype,
			"name": doc.name,
			"docstatus": doc.docstatus,
			"customer": doc.customer,
			"customer_name": doc.customer_name,
			"posting_date": str(doc.posting_date),
			"items": [
				{"item_code": i.item_code, "item_name": i.item_name, "qty": i.qty, "uom": i.uom, "rate": i.rate, "amount": i.amount}
				for i in doc.items
			],
			"taxes": flt(doc.total_taxes_and_charges),
			"grand_total": doc.grand_total,
			"currency": doc.currency,
		}
	return {
		"doctype": doctype,
		"name": doc.name,
		"docstatus": doc.docstatus,
		"party": doc.party,
		"party_name": doc.party_name,
		"posting_date": str(doc.posting_date),
		"mode_of_payment": doc.mode_of_payment,
		"paid_to": doc.paid_to,
		"paid_amount": doc.paid_amount,
		"currency": doc.paid_to_account_currency,
		"reference_no": doc.reference_no,
		"against": [
			{"invoice": r.reference_name, "allocated_amount": r.allocated_amount} for r in doc.references
		],
	}


# --------------------------------------------------------------------------------------------
# Drafts
# --------------------------------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def create_sales_invoice(customer: str, items: list[dict], posting_date: str | None = None) -> dict:
	"""Create a DRAFT Sales Invoice. Items are `{item_code, qty, rate?}`; without a rate the
	price-list rate is used, and an item with neither is refused."""
	s = settings()
	frappe.has_permission("Sales Invoice", "create", throw=True)
	check_customer(customer)
	if not items:
		frappe.throw(_("Add at least one item."))

	rows = []
	for line in items:
		item_code = (line or {}).get("item_code")
		qty = flt((line or {}).get("qty"))
		rate = line.get("rate") if line else None
		item = frappe.db.get_value(
			"Item", item_code, ["name", "disabled", "is_sales_item", "has_variants"], as_dict=True
		)
		if not item:
			frappe.throw(_("Item {0} does not exist. Search for it first.").format(item_code))
		if item.disabled or not item.is_sales_item or item.has_variants:
			frappe.throw(_("Item {0} cannot be sold.").format(item_code))
		if qty <= 0:
			frappe.throw(_("Quantity for {0} must be more than zero.").format(item_code))
		if rate is not None:
			if flt(rate) < 0:
				frappe.throw(_("Rate for {0} cannot be negative.").format(item_code))
		elif item_rate(item_code, s.selling_price_list) is None:
			frappe.throw(
				_("{0} has no price in {1}. Ask the user for the rate.").format(item_code, s.selling_price_list)
			)
		row = {"item_code": item_code, "qty": qty}
		if rate is not None:
			row["rate"] = flt(rate)
		rows.append(row)

	doc = frappe.get_doc(
		{
			"doctype": "Sales Invoice",
			"customer": customer,
			"company": s.company,
			"selling_price_list": s.selling_price_list,
			"items": rows,
		}
	)
	if posting_date:
		doc.posting_date = getdate(posting_date)
		doc.set_posting_time = 1
	doc.insert()

	if flt(s.max_invoice_total) and flt(doc.grand_total) > flt(s.max_invoice_total):
		frappe.throw(
			_("The total {0} is above the limit of {1} set in Billing Agent Settings.").format(
				doc.grand_total, s.max_invoice_total
			)
		)
	return get_document_summary("Sales Invoice", doc.name)


@frappe.whitelist(methods=["POST"])
def create_payment_entry(
	invoice: str,
	amount: int | float | None = None,
	mode_of_payment: str | None = None,
	reference_no: str | None = None,
	reference_date: str | None = None,
) -> dict:
	"""Create a DRAFT Payment Entry against one submitted Sales Invoice. Without `amount` the
	whole outstanding amount is paid. The mode of payment decides the account the money goes to."""
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
	from erpnext.accounts.doctype.sales_invoice.sales_invoice import get_bank_cash_account

	s = settings()
	frappe.has_permission("Payment Entry", "create", throw=True)
	row = check_company("Sales Invoice", invoice)
	if row.docstatus != 1:
		frappe.throw(_("Sales Invoice {0} is not submitted, so it cannot be paid yet.").format(invoice))
	outstanding = flt(frappe.db.get_value("Sales Invoice", invoice, "outstanding_amount"))
	if outstanding <= 0:
		frappe.throw(_("Sales Invoice {0} is already fully paid.").format(invoice))
	if amount is not None:
		amount = flt(amount)
		if amount <= 0:
			frappe.throw(_("The amount must be more than zero."))
		if amount > outstanding:
			frappe.throw(
				_("{0} is more than the outstanding {1} on {2}.").format(amount, outstanding, invoice)
			)

	mode_of_payment = mode_of_payment or s.default_mode_of_payment or "Cash"
	if not frappe.db.exists("Mode of Payment", {"name": mode_of_payment, "enabled": 1}):
		frappe.throw(_("Mode of payment {0} does not exist or is disabled.").format(mode_of_payment))
	account = get_bank_cash_account(mode_of_payment, s.company)["account"]

	pe = get_payment_entry("Sales Invoice", invoice, party_amount=amount)
	pe.mode_of_payment = mode_of_payment
	pe.paid_to = account
	pe.paid_to_account_currency = frappe.get_cached_value("Account", account, "account_currency")
	if reference_no:
		pe.reference_no = reference_no
		pe.reference_date = getdate(reference_date) if reference_date else getdate(nowdate())
	elif frappe.get_cached_value("Account", account, "account_type") == "Bank":
		frappe.throw(
			_("{0} is a bank payment, so it needs a reference number (UTR, cheque no.).").format(
				mode_of_payment
			)
		)
	pe.insert()
	return get_document_summary("Payment Entry", pe.name)


# --------------------------------------------------------------------------------------------
# Submit (only after a person confirms, see agent/erpnext_agent.py)
# --------------------------------------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def submit_document(doctype: str, name: str) -> dict:
	"""Submit a draft Sales Invoice or Payment Entry of this company."""
	if doctype not in SUBMITTABLE:
		frappe.throw(_("Only {0} can be submitted here.").format(", ".join(SUBMITTABLE)))
	row = check_company(doctype, name)
	if row.docstatus != 0:
		frappe.throw(_("{0} {1} is not a draft.").format(_(doctype), name))
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("submit")
	doc.submit()
	return get_document_summary(doctype, name)
