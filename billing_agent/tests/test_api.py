from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt

from billing_agent import api

CUSTOMER = "BA Test Ravi Traders"
PRICED = "BA-TEST-SUGAR"
UNPRICED = "BA-TEST-RICE"


def ensure_fixtures():
	s = api.settings()
	if not frappe.db.exists("Customer", CUSTOMER):
		frappe.get_doc(
			{
				"doctype": "Customer",
				"customer_name": CUSTOMER,
				"customer_group": frappe.get_all("Customer Group", {"is_group": 0}, pluck="name", limit=1)[0],
				"territory": frappe.get_all("Territory", {"is_group": 0}, pluck="name", limit=1)[0],
			}
		).insert()
	group = frappe.get_all("Item Group", {"is_group": 0}, pluck="name", limit=1)[0]
	for code in (PRICED, UNPRICED):
		if not frappe.db.exists("Item", code):
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": code,
					"item_name": code.replace("BA-TEST-", "Test ").title(),
					"item_group": group,
					"stock_uom": "Nos",
					"is_stock_item": 0,
					"is_sales_item": 1,
				}
			).insert()
	if not frappe.db.exists("Item Price", {"item_code": PRICED, "price_list": s.selling_price_list}):
		frappe.get_doc(
			{"doctype": "Item Price", "item_code": PRICED, "price_list": s.selling_price_list, "price_list_rate": 45}
		).insert()


class TestBillingAgentApi(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		ensure_fixtures()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def draft_invoice(self, **kw):
		return api.create_sales_invoice(CUSTOMER, kw.pop("items", [{"item_code": PRICED, "qty": 10}]), **kw)

	def submitted_invoice(self):
		inv = self.draft_invoice()
		api.submit_document("Sales Invoice", inv["name"])
		return inv

	# ---------------------------------------------------------------- look-ups

	def test_search_customer_and_item(self):
		self.assertIn(CUSTOMER, [c.name for c in api.search_customer("ravi traders")])
		self.assertEqual(api.search_customer("   "), [])
		items = {i["item_code"]: i for i in api.search_item("ba-test")}
		self.assertEqual(items[PRICED]["rate"], 45)
		self.assertIsNone(items[UNPRICED]["rate"], "an item without a price says so")

	# ---------------------------------------------------------------- invoices

	def test_invoice_is_a_draft_priced_from_the_price_list(self):
		inv = self.draft_invoice()
		self.assertEqual(inv["docstatus"], 0)
		self.assertEqual(inv["items"][0]["rate"], 45)
		self.assertEqual(flt(inv["grand_total"]), 450 + flt(inv["taxes"]))
		self.assertEqual(frappe.db.get_value("Sales Invoice", inv["name"], "company"), api.settings().company)

	def test_unpriced_item_needs_a_rate(self):
		with self.assertRaises(frappe.ValidationError):
			self.draft_invoice(items=[{"item_code": UNPRICED, "qty": 5}])
		inv = self.draft_invoice(items=[{"item_code": UNPRICED, "qty": 5, "rate": 60}])
		self.assertEqual(inv["items"][0]["amount"], 300)

	def test_invoice_input_is_checked(self):
		for items in (
			[],
			[{"item_code": "BA-DOES-NOT-EXIST", "qty": 1}],
			[{"item_code": PRICED, "qty": 0}],
			[{"item_code": PRICED, "qty": 1, "rate": -5}],
		):
			with self.assertRaises(frappe.ValidationError, msg=items):
				self.draft_invoice(items=items)
		with self.assertRaises(frappe.ValidationError):
			api.create_sales_invoice("BA No Such Customer", [{"item_code": PRICED, "qty": 1}])

	def test_max_invoice_total(self):
		s = api.settings()
		with patch.object(api, "settings", return_value=frappe._dict(s.as_dict(), max_invoice_total=100)):
			with self.assertRaises(frappe.ValidationError):
				self.draft_invoice()

	# ---------------------------------------------------------------- submit

	def test_submit_only_drafts_of_allowed_doctypes(self):
		inv = self.draft_invoice()
		done = api.submit_document("Sales Invoice", inv["name"])
		self.assertEqual(done["docstatus"], 1)
		with self.assertRaises(frappe.ValidationError):
			api.submit_document("Sales Invoice", inv["name"])  # not a draft any more
		with self.assertRaises(frappe.ValidationError):
			api.submit_document("Journal Entry", "anything")

	def test_other_companies_are_invisible(self):
		inv = self.draft_invoice()
		s = api.settings()
		with patch.object(api, "settings", return_value=frappe._dict(s.as_dict(), company="Some Other Company")):
			with self.assertRaises(frappe.ValidationError):
				api.submit_document("Sales Invoice", inv["name"])
			with self.assertRaises(frappe.ValidationError):
				api.get_document_summary("Sales Invoice", inv["name"])

	# ---------------------------------------------------------------- payments

	def test_partial_then_full_payment(self):
		inv = self.submitted_invoice()
		total = flt(inv["grand_total"])
		self.assertIn(inv["name"], [i.name for i in api.get_outstanding_invoices(CUSTOMER)])

		part = api.create_payment_entry(inv["name"], amount=100)
		self.assertEqual(part["docstatus"], 0)
		self.assertEqual(part["paid_amount"], 100)
		self.assertEqual(part["against"], [{"invoice": inv["name"], "allocated_amount": 100}])
		self.assertEqual(part["mode_of_payment"], "Cash")
		self.assertEqual(part["paid_to"], frappe.db.get_value(
			"Mode of Payment Account", {"parent": "Cash", "company": api.settings().company}, "default_account"
		))
		api.submit_document("Payment Entry", part["name"])
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", inv["name"], "outstanding_amount")), total - 100)

		rest = api.create_payment_entry(inv["name"])  # no amount: the rest
		self.assertEqual(rest["paid_amount"], total - 100)

	def test_payment_input_is_checked(self):
		draft = self.draft_invoice()
		with self.assertRaises(frappe.ValidationError):
			api.create_payment_entry(draft["name"])  # not submitted
		inv = api.submit_document("Sales Invoice", draft["name"])
		for amount in (0, -10, flt(inv["grand_total"]) + 1):
			with self.assertRaises(frappe.ValidationError, msg=amount):
				api.create_payment_entry(inv["name"], amount=amount)
		with self.assertRaises(frappe.ValidationError):
			api.create_payment_entry(inv["name"], mode_of_payment="BA No Such Mode")
		with self.assertRaises(frappe.ValidationError):
			# a mode with no account for this company is refused with ERPNext's own message
			api.create_payment_entry(inv["name"], mode_of_payment="Bank Draft")
