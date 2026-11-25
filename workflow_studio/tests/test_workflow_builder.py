import frappe
from frappe.tests import IntegrationTestCase

from workflow_studio.workflow_builder import (
	compile_workflow,
	load_workflow,
	preview_workflow,
	save_workflow,
)

SUBMITTABLE = "Purchase Order"
PLAIN = "ToDo"


def cfg(doctype=SUBMITTABLE, stages=None, name="WS Test PO", **kw):
	stages = stages or [
		("Draft", "Purchase User"),
		("Manager Review", "Purchase Manager"),
		("Finance Approval", "Accounts Manager"),
		("Approved", "Accounts Manager"),
	]
	base = {
		"workflow_name": name,
		"document_type": doctype,
		"is_active": 1,
		"allow_rejection": 1,
		"allow_cancellation": 1,
		"stages": [{"name": n, "role": r} for n, r in stages],
	}
	base.update(kw)
	return frappe._dict(base)


def edges(compiled):
	return {(t["state"], t["action"], t["next_state"], t["allowed"], t["allow_self_approval"]) for t in compiled["transitions"]}


class TestWorkflowBuilder(IntegrationTestCase):
	def setUp(self):
		# Start every test from a known state, whatever is already on the site.
		# All of this happens inside the test transaction and is undone in tearDown,
		# so real workflows on the site are left exactly as they were.
		for name in frappe.get_all("Workflow", filters={"name": ("like", "WS Test%")}, pluck="name"):
			frappe.delete_doc("Workflow", name, force=True)
		for name in frappe.get_all(
			"Workflow", filters={"document_type": ("in", (SUBMITTABLE, PLAIN)), "is_active": 1}, pluck="name"
		):
			frappe.db.set_value("Workflow", name, "is_active", 0, update_modified=False)

	def tearDown(self):
		frappe.db.rollback()

	def test_submittable_docstatus_and_transitions(self):
		c = compile_workflow(cfg())
		ds = {s["state"]: s["doc_status"] for s in c["states"]}
		self.assertEqual(
			ds,
			{"Draft": "0", "Manager Review": "0", "Finance Approval": "0", "Approved": "1", "Rejected": "0", "Cancelled": "2"},
		)
		self.assertEqual(
			edges(c),
			{
				("Draft", "Submit for Approval", "Manager Review", "Purchase User", 1),
				("Manager Review", "Approve", "Finance Approval", "Purchase Manager", 0),
				("Finance Approval", "Approve", "Approved", "Accounts Manager", 0),
				("Manager Review", "Reject", "Rejected", "Purchase Manager", 0),
				("Finance Approval", "Reject", "Rejected", "Accounts Manager", 0),
				("Rejected", "Reopen", "Draft", "Purchase User", 1),
				("Approved", "Cancel", "Cancelled", "Accounts Manager", 1),
			},
		)
		for t in c["transitions"]:
			self.assertFalse(ds[t["state"]] == "1" and ds[t["next_state"]] == "0")

	def test_non_submittable_never_cancels(self):
		c = compile_workflow(cfg(PLAIN, stages=[("Open", "System Manager"), ("Check", "System Manager"), ("Done", "System Manager")]))
		self.assertTrue(all(s["doc_status"] == "0" for s in c["states"]))
		self.assertNotIn("Cancelled", {s["state"] for s in c["states"]})
		self.assertFalse(any(t["action"] == "Cancel" for t in c["transitions"]))

	def test_two_stages_have_no_reject_branch(self):
		c = compile_workflow(cfg(stages=[("Draft", "Purchase User"), ("Approved", "Purchase Manager")]))
		self.assertNotIn("Rejected", {s["state"] for s in c["states"]})
		fwd = [t for t in c["transitions"] if t["kind"] == "forward"]
		self.assertEqual(fwd[0]["action"], "Approve")
		self.assertEqual(fwd[0]["allow_self_approval"], 0)

	def test_toggles_off(self):
		c = compile_workflow(cfg(allow_rejection=0, allow_cancellation=0))
		self.assertEqual({s["state"] for s in c["states"]}, {"Draft", "Manager Review", "Finance Approval", "Approved"})
		self.assertEqual(len(c["transitions"]), 3)

	def test_validation_errors(self):
		r = preview_workflow(cfg(stages=[("Draft", "Purchase User"), ("draft", ""), ("Rejected", "No Such Role")]))
		self.assertFalse(r["ok"])
		text = " ".join(r["errors"])
		for needle in ("more than once", "needs a responsible role", "generated automatically", "does not exist"):
			self.assertIn(needle, text)

	def test_save_update_rename_and_deactivate(self):
		frappe.set_user("Administrator")
		# a competing active workflow on the same doctype
		first = save_workflow(cfg(name="WS Test Old"))
		self.assertEqual(first["deactivated"], [])
		r = save_workflow(cfg(name="WS Test PO"))
		self.assertIn("WS Test Old", r["deactivated"])
		self.assertEqual(frappe.db.get_value("Workflow", "WS Test Old", "is_active"), 0)
		for s in ("Manager Review", "Finance Approval", "Rejected", "Cancelled"):
			self.assertTrue(frappe.db.exists("Workflow State", s))
		for a in ("Submit for Approval", "Approve", "Reject", "Reopen", "Cancel"):
			self.assertTrue(frappe.db.exists("Workflow Action Master", a))

		# shrink + rename: no stale rows may survive
		r = save_workflow(
			cfg(
				name="WS Test PO Renamed",
				original_name="WS Test PO",
				allow_cancellation=0,
				stages=[("Draft", "Purchase User"), ("Manager Review", "Purchase Manager"), ("Approved", "Purchase Manager")],
			)
		)
		self.assertFalse(frappe.db.exists("Workflow", "WS Test PO"))
		wf = frappe.get_doc("Workflow", "WS Test PO Renamed")
		self.assertEqual([s.state for s in wf.states], ["Draft", "Manager Review", "Approved", "Rejected"])
		self.assertEqual(len(wf.transitions), 4)
		self.assertNotIn("Finance Approval", {t.state for t in wf.transitions} | {t.next_state for t in wf.transitions})

		loaded = load_workflow("WS Test PO Renamed")
		self.assertFalse(loaded["simplified"])
		self.assertEqual([s["name"] for s in loaded["config"]["stages"]], ["Draft", "Manager Review", "Approved"])
		self.assertEqual(loaded["config"]["allow_rejection"], 1)
		self.assertEqual(loaded["config"]["allow_cancellation"], 0)

	def test_conditional_workflow_coexists_with_catch_all(self):
		frappe.set_user("Administrator")
		big = [{"field": "grand_total", "condition": ">", "value": "100000"}]
		save_workflow(cfg(name="WS Test Old"))

		r = save_workflow(cfg(name="WS Test Big", conditions=big, priority=10))
		self.assertEqual(r["deactivated"], [])
		self.assertEqual(frappe.db.get_value("Workflow", "WS Test Old", "is_active"), 1)
		wf = frappe.get_doc("Workflow", "WS Test Big")
		self.assertEqual(wf.priority, 10)
		self.assertEqual([(c.field, c.condition, c.value) for c in wf.conditions], [("grand_total", ">", "100000")])

		loaded = load_workflow("WS Test Big")
		self.assertFalse(loaded["simplified"])
		self.assertEqual(loaded["config"]["conditions"], big)
		self.assertEqual(loaded["config"]["priority"], 10)

		# a new catch-all retires the old catch-all and leaves the conditional one active
		r = save_workflow(cfg(name="WS Test PO"))
		self.assertEqual(r["deactivated"], ["WS Test Old"])
		self.assertEqual(frappe.db.get_value("Workflow", "WS Test Old", "is_active"), 0)
		self.assertEqual(frappe.db.get_value("Workflow", "WS Test Big", "is_active"), 1)

	def test_overlapping_peer_at_same_priority_is_rejected(self):
		frappe.set_user("Administrator")
		save_workflow(
			cfg(name="WS Test Big", priority=5, conditions=[{"field": "grand_total", "condition": ">", "value": "100000"}])
		)

		overlapping = [{"field": "grand_total", "condition": ">", "value": "50000"}]
		r = preview_workflow(cfg(name="WS Test Mid", priority=5, conditions=overlapping))
		self.assertFalse(r["ok"])
		self.assertIn("WS Test Big", " ".join(r["errors"]))

		# different priority: allowed, the higher one is matched first
		self.assertTrue(preview_workflow(cfg(name="WS Test Mid", priority=6, conditions=overlapping))["ok"])

		# same priority but provably disjoint: allowed
		disjoint = [{"field": "grand_total", "condition": "<=", "value": "100000"}]
		r = preview_workflow(cfg(name="WS Test Small", priority=5, conditions=disjoint))
		self.assertTrue(r["ok"], r["errors"])
		save_workflow(cfg(name="WS Test Small", priority=5, conditions=disjoint))

	def test_condition_validation(self):
		r = preview_workflow(
			cfg(
				conditions=[
					{"field": "no_such_field", "condition": "=", "value": "x"},
					{"field": "grand_total", "condition": ">", "value": "lots"},
					{"field": "grand_total", "condition": "~", "value": ""},
					{"field": "", "condition": "", "value": ""},  # blank row is ignored
				]
			)
		)
		self.assertFalse(r["ok"])
		text = " ".join(r["errors"])
		for needle in ("is not a field", "is not a valid value", "needs an operator", "needs a value"):
			self.assertIn(needle, text)
		self.assertEqual(len(r["errors"]), 4)

	def test_duplicate_name_rejected(self):
		save_workflow(cfg(name="WS Test Dup", is_active=0))
		with self.assertRaises(frappe.ValidationError):
			save_workflow(cfg(name="WS Test Dup", is_active=0))
