"""Rules that follow a workflow: pending in chosen states, clocked from entering the state,
sent to whoever can act on the state.

The test workflow runs on ToDo with ``status`` as its state field (Open ⇄ Closed), so creating it
needs no new column and everything rolls back with the test transaction.
"""

from datetime import timedelta

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime

from notification_center import engine

OPEN_APPROVER = "nc-open-approver@example.com"
CLOSED_APPROVER = "nc-closed-approver@example.com"
OPEN_ROLE = "NC Test Open Approver"
CLOSED_ROLE = "NC Test Closed Approver"
WORKFLOW = "NC Test ToDo Flow"


def ensure_role(role):
	if not frappe.db.exists("Role", role):
		frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert()


def ensure_user(email, roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0}
		).insert(ignore_permissions=True)
	frappe.get_doc("User", email).add_roles(*roles)


def make_workflow():
	for state in ("Open", "Closed"):
		if not frappe.db.exists("Workflow State", state):
			frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": state}).insert()
	for action in ("Close", "Reopen"):
		if not frappe.db.exists("Workflow Action Master", action):
			frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": action}).insert()
	return frappe.get_doc(
		{
			"doctype": "Workflow",
			"workflow_name": WORKFLOW,
			"document_type": "ToDo",
			"workflow_state_field": "status",
			"is_active": 1,
			"states": [
				{"state": "Open", "doc_status": "0", "allow_edit": OPEN_ROLE},
				{"state": "Closed", "doc_status": "0", "allow_edit": CLOSED_ROLE},
			],
			"transitions": [
				{"state": "Open", "action": "Close", "next_state": "Closed", "allowed": OPEN_ROLE, "allow_self_approval": 1},
				{"state": "Closed", "action": "Reopen", "next_state": "Open", "allowed": CLOSED_ROLE, "allow_self_approval": 1},
			],
		}
	).insert()


def make_rule(**kw):
	rule = {
		"doctype": "Pending Rule",
		"rule_name": "NC Test Workflow Rule",
		"document_type": "ToDo",
		"start_from": engine.STATE_CLOCK,
		"wait_value": 1,
		"wait_unit": "Hours",
		"workflow_states": [{"state": "Open"}, {"state": "Closed"}],
		"conditions": [{"field": "description", "condition": "=", "value": "nc-wf-test"}],
		"notify_state_approvers": 1,
		"enabled": 1,
	}
	rule.update(kw)
	doc = frappe.get_doc(rule).insert()
	engine.clear_cache()
	return doc


def logs(user, todo):
	return frappe.get_all(
		"Notification Log",
		filters={"for_user": user, "document_name": todo.name, "type": engine.NOTIFICATION_TYPE},
		fields=["subject", "source_name"],
		order_by="creation asc",
	)


def set_state_entered(todo, state, when):
	"""Pin when the document entered ``state`` so the test controls the clock."""
	name = frappe.db.get_value(
		"Document State Log",
		{"reference_doctype": "ToDo", "reference_name": todo.name, "state": state},
		"name",
		order_by="entered_on desc",
	)
	frappe.db.set_value("Document State Log", name, "entered_on", when)


class TestWorkflowRules(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		for role in (OPEN_ROLE, CLOSED_ROLE):
			ensure_role(role)
		# System Manager too, so they may read ToDos owned by others
		ensure_user(OPEN_APPROVER, ["System Manager", OPEN_ROLE])
		ensure_user(CLOSED_APPROVER, ["System Manager", CLOSED_ROLE])
		frappe.db.delete("Pending Rule", {"rule_name": ("like", "NC Test%")})
		frappe.db.set_value("Workflow", {"document_type": "ToDo", "is_active": 1}, "is_active", 0)
		make_workflow()
		frappe.clear_cache(doctype="ToDo")
		engine.clear_cache()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		frappe.clear_cache(doctype="ToDo")
		engine.clear_cache()

	def test_form_info_lists_states_and_approvers(self):
		from notification_center.notification_center.doctype.pending_rule.pending_rule import workflow_info

		info = workflow_info("ToDo")
		self.assertEqual(info["state_field"], "status")
		self.assertIn("Open", info["states"])
		self.assertEqual(info["approvers"]["Open"], [OPEN_ROLE])
		self.assertIn(WORKFLOW, [w["name"] for w in info["workflows"]])

	def test_state_clock_and_approvers(self):
		rule = make_rule()
		todo = frappe.get_doc({"doctype": "ToDo", "description": "nc-wf-test", "status": "Open"}).insert()
		t0 = now_datetime()
		set_state_entered(todo, "Open", t0)

		engine.process_rule(rule, now=t0 + timedelta(minutes=59))
		self.assertFalse(logs(OPEN_APPROVER, todo))
		engine.process_rule(rule, now=t0 + timedelta(minutes=61))
		sent = logs(OPEN_APPROVER, todo)
		self.assertEqual(len(sent), 1)
		self.assertIn("has been in", sent[0].subject)
		self.assertIn("Open", sent[0].subject)
		self.assertFalse(logs(CLOSED_APPROVER, todo), "only the current state's approvers")
		self.assertEqual(frappe.db.get_value("Pending Alert", sent[0].source_name, "workflow_state"), "Open")

		# moving on to the next state: the Open alert resolves and Closed gets its own clock
		todo.reload()
		todo.status = "Closed"
		todo.save()
		t1 = t0 + timedelta(hours=2)
		set_state_entered(todo, "Closed", t1)
		engine.process_rule(rule, now=t1 + timedelta(minutes=30))
		self.assertEqual(frappe.db.get_value("Pending Alert", sent[0].source_name, "status"), "Resolved")
		self.assertFalse(logs(CLOSED_APPROVER, todo), "Closed is not overdue yet")

		engine.process_rule(rule, now=t1 + timedelta(minutes=61))
		closed = logs(CLOSED_APPROVER, todo)
		self.assertEqual(len(closed), 1)
		self.assertIn("Closed", closed[0].subject)
		self.assertEqual(len(logs(OPEN_APPROVER, todo)), 1, "the Open approver is not told about Closed")

	def test_only_chosen_states_match(self):
		rule = make_rule(workflow_states=[{"state": "Closed"}])
		todo = frappe.get_doc({"doctype": "ToDo", "description": "nc-wf-test", "status": "Open"}).insert()
		names = [r.name for r in engine.matching_documents(rule)]
		self.assertNotIn(todo.name, names)

	def test_state_entry_is_logged_on_save(self):
		make_rule()
		todo = frappe.get_doc({"doctype": "ToDo", "description": "nc-wf-test", "status": "Open"}).insert()
		todo.status = "Closed"
		todo.save()
		states = frappe.get_all(
			"Document State Log",
			filters={"reference_doctype": "ToDo", "reference_name": todo.name},
			pluck="state",
			order_by="creation asc",
		)
		self.assertEqual(states, ["Open", "Closed"])

	def test_validation(self):
		with self.assertRaises(frappe.ValidationError):
			make_rule(rule_name="NC Test Bad State", workflow_states=[{"state": "Approved"}])
		with self.assertRaises(frappe.ValidationError):
			# Note has no workflow
			make_rule(
				rule_name="NC Test No Workflow",
				document_type="Note",
				workflow_states=[],
				conditions=[],
				users=[{"user": OPEN_APPROVER}],
			)
