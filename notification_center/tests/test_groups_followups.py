"""OR groups in conditions, follow-up documents, and the feed's date filter."""

from datetime import timedelta

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, now_datetime

from notification_center import api, engine
from notification_center.notification_center.doctype.pending_rule.pending_rule import followup_options

USER = "nc-agent@example.com"


def ensure_user():
	if not frappe.db.exists("User", USER):
		frappe.get_doc(
			{"doctype": "User", "email": USER, "first_name": "nc-agent", "send_welcome_email": 0}
		).insert(ignore_permissions=True)
	frappe.get_doc("User", USER).add_roles("System Manager")


def todo_rule(conditions, **kw):
	return frappe.get_doc(
		{
			"doctype": "Pending Rule",
			"rule_name": "NC Test Groups",
			"document_type": "ToDo",
			"start_from": "On Creation",
			"document_status": "Draft",
			"wait_value": 1,
			"wait_unit": "Hours",
			"conditions": conditions,
			"users": [{"user": USER}],
			"enabled": 1,
			**kw,
		}
	)


def note_rule(**kw):
	"""Notes stay pending until a ToDo is created for them (ToDo.reference_name, dynamic).
	Not a link the form offers (ToDo is not submittable), so validation is skipped."""
	rule = frappe.get_doc(
		{
			"doctype": "Pending Rule",
			"rule_name": "NC Test Follow Ups",
			"document_type": "Note",
			"start_from": "On Creation",
			"document_status": "Draft",
			"wait_value": 1,
			"wait_unit": "Hours",
			"conditions": [{"field": "title", "condition": "in", "value": "nc-fu waiting, nc-fu handled"}],
			"follow_ups": [{"link": "ToDo::::reference_name::reference_type", "followup_status": "Draft or Submitted"}],
			"users": [{"user": USER}],
			"enabled": 1,
			**kw,
		}
	)
	rule.flags.ignore_validate = True
	return rule


class TestGroupsAndFollowUps(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		ensure_user()
		frappe.db.delete("Pending Rule", {"rule_name": ("like", "NC Test%")})
		engine.clear_cache()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		engine.clear_cache()

	# ------------------------------------------------------------------ OR groups

	def test_or_group_with_and_row(self):
		open_ = frappe.get_doc({"doctype": "ToDo", "description": "nc-grp", "status": "Open"}).insert()
		closed = frappe.get_doc({"doctype": "ToDo", "description": "nc-grp", "status": "Closed"}).insert()
		cancelled = frappe.get_doc({"doctype": "ToDo", "description": "nc-grp", "status": "Cancelled"}).insert()
		other = frappe.get_doc({"doctype": "ToDo", "description": "nc-other", "status": "Open"}).insert()

		# (status = Open OR status = Closed) AND description = nc-grp
		rule = todo_rule(
			[
				{"or_group": 1, "field": "status", "condition": "=", "value": "Open"},
				{"or_group": 1, "field": "status", "condition": "=", "value": "Closed"},
				{"field": "description", "condition": "=", "value": "nc-grp"},
			]
		)
		names = {r.name for r in engine.matching_documents(rule)}
		self.assertIn(open_.name, names)
		self.assertIn(closed.name, names)
		self.assertNotIn(cancelled.name, names, "not in the OR group")
		self.assertNotIn(other.name, names, "fails the AND row")

	def test_two_or_groups_and_together(self):
		a = frappe.get_doc({"doctype": "ToDo", "description": "nc-a", "status": "Open", "priority": "High"}).insert()
		b = frappe.get_doc({"doctype": "ToDo", "description": "nc-b", "status": "Open", "priority": "Low"}).insert()
		c = frappe.get_doc({"doctype": "ToDo", "description": "nc-a", "status": "Open", "priority": "Medium"}).insert()
		# (description = nc-a OR description = nc-b) AND (priority = High OR priority = Low)
		rule = todo_rule(
			[
				{"or_group": 1, "field": "description", "condition": "=", "value": "nc-a"},
				{"or_group": 1, "field": "description", "condition": "=", "value": "nc-b"},
				{"or_group": 2, "field": "priority", "condition": "=", "value": "High"},
				{"or_group": 2, "field": "priority", "condition": "=", "value": "Low"},
			]
		)
		names = {r.name for r in engine.matching_documents(rule)}
		self.assertTrue({a.name, b.name} <= names)
		self.assertNotIn(c.name, names)

	def test_plain_rows_still_and(self):
		rule = todo_rule(
			[
				{"field": "status", "condition": "=", "value": "Open"},
				{"field": "status", "condition": "=", "value": "Closed"},
			]
		)
		self.assertEqual(engine.matching_documents(rule), [], "without a group, rows must all hold")

	# ------------------------------------------------------------------ follow-ups

	def test_followup_options_offer_real_links(self):
		values = {o["value"] for o in followup_options("Sales Order")}
		self.assertIn("Delivery Note::Delivery Note Item::against_sales_order", values)
		self.assertIn("Sales Invoice::Sales Invoice Item::sales_order", values)
		self.assertNotIn("Sales Order::::amended_from", values)
		self.assertIn(
			"Payment Entry::Payment Entry Reference::reference_name::reference_doctype",
			{o["value"] for o in followup_options("Sales Invoice")},
		)

	def test_followup_must_link_to_the_doctype(self):
		rule = todo_rule([], rule_name="NC Test Bad Follow Up")
		rule.document_type = "Sales Order"
		rule.document_status = "Submitted"
		rule.start_from = "On Submit"
		rule.append("follow_ups", {"link": "Purchase Receipt::Purchase Receipt Item::purchase_order"})
		with self.assertRaises(frappe.ValidationError):
			rule.insert()

	def test_followup_excludes_and_resolves_on_save(self):
		rule = note_rule().insert()
		engine.clear_cache()
		waiting = frappe.get_doc({"doctype": "Note", "title": "nc-fu waiting", "public": 1}).insert()
		handled = frappe.get_doc({"doctype": "Note", "title": "nc-fu handled", "public": 1}).insert()
		frappe.get_doc(
			{"doctype": "ToDo", "description": "follow up", "reference_type": "Note", "reference_name": handled.name}
		).insert()

		names = {r.name for r in engine.matching_documents(rule)}
		self.assertIn(waiting.name, names)
		self.assertNotIn(handled.name, names, "already has its follow-up")

		engine.process_rule(rule, now=now_datetime() + timedelta(hours=2))
		alert = frappe.db.get_value("Pending Alert", {"reference_name": waiting.name}, "name")
		self.assertEqual(frappe.db.get_value("Pending Alert", alert, "status"), "Open")

		# making the follow-up settles the alert at once, without a scheduled run
		frappe.get_doc(
			{"doctype": "ToDo", "description": "follow up", "reference_type": "Note", "reference_name": waiting.name}
		).insert()
		self.assertEqual(frappe.db.get_value("Pending Alert", alert, "status"), "Resolved")

	# ------------------------------------------------------------------ date filter

	def test_feed_date_filter(self):
		names = []
		for days_ago in (0, 3, 10):
			log = frappe.get_doc(
				{"doctype": "Notification Log", "for_user": USER, "type": "Alert", "subject": f"nc-date {days_ago}"}
			).insert(ignore_permissions=True)
			when = now_datetime() - timedelta(days=days_ago)
			frappe.db.set_value("Notification Log", log.name, "creation", when, update_modified=False)
			names.append(log.name)

		frappe.set_user(USER)
		today = getdate()

		def feed(**kw):
			return {i.name for i in api.get_feed(tab="all", limit=100, **kw)["items"]} & set(names)

		self.assertEqual(feed(), set(names))
		self.assertEqual(feed(from_date=str(today), to_date=str(today)), {names[0]})
		self.assertEqual(feed(from_date=str(add_days(today, -6)), to_date=str(today)), {names[0], names[1]})
		self.assertEqual(feed(to_date=str(add_days(today, -7))), {names[2]})

		api.mark_read(tab="all", from_date=str(add_days(today, -6)), to_date=str(today))
		read = dict(frappe.get_all("Notification Log", filters={"name": ("in", names)}, fields=["name", "read"], as_list=True))
		self.assertEqual((read[names[0]], read[names[1]], read[names[2]]), (1, 1, 0), "only the filtered period")
