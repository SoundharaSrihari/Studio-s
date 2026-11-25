# Copyright (c) 2026, Srihari and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model import no_value_fields
from frappe.model.document import Document
from frappe.utils import cint, cstr, get_datetime

from notification_center import engine

VALUE_OPS = ("=", "!=", ">", "<", ">=", "<=")
NUMERIC = ("Int", "Float", "Currency", "Percent", "Check")


class PendingRule(Document):
	def validate(self):
		meta = self._target_meta()
		fields = {f["fieldname"]: f for f in field_options(meta)}

		if self.start_from == "From a Date Field":
			df = fields.get(self.date_field)
			if not df or df["fieldtype"] not in engine.DATE_FIELDTYPES:
				frappe.throw(_("Pick a Date or Datetime field of {0} to start the clock from.").format(meta.name))
		else:
			self.date_field = None

		if self.document_status != "Draft" and not meta.is_submittable:
			self.document_status = "Draft"

		self._validate_workflow(meta)
		self._validate_follow_ups(meta)

		for row in self.conditions:
			df = fields.get(row.field)
			if not df:
				frappe.throw(_("Row {0}: {1} is not a field of {2}.").format(row.idx, frappe.bold(row.field), meta.name))
			value = cstr(row.value).strip()
			if row.condition in ("is set", "is not set"):
				row.value = None
				continue
			if not value:
				frappe.throw(_("Row {0}: give a value for {1}.").format(row.idx, frappe.bold(df["label"])))
			if row.condition in VALUE_OPS and df["fieldtype"] in NUMERIC:
				try:
					float(value)
				except ValueError:
					frappe.throw(_("Row {0}: {1} needs a number.").format(row.idx, frappe.bold(df["label"])))
			if row.condition in VALUE_OPS and df["fieldtype"] in engine.DATE_FIELDTYPES and not get_datetime(value):
				frappe.throw(_("Row {0}: {1} needs a date.").format(row.idx, frappe.bold(df["label"])))

		if self.user_field:
			df = fields.get(self.user_field)
			if not df or df["fieldtype"] != "Link" or df["options"] != "User":
				frappe.throw(_("{0} is not a User field of {1}.").format(frappe.bold(self.user_field), meta.name))

		if cint(self.wait_value) < 0:
			frappe.throw(_("The wait cannot be negative."))
		if self.repeat and cint(self.repeat_value) < 1:
			frappe.throw(_("Repeat every must be at least 1 {0}.").format(_(self.repeat_unit).lower()))
		if self.escalate and not self.repeat:
			frappe.throw(_("Escalation happens after unanswered reminders, so turn on Repeat until resolved."))
		if self.escalate and not self.escalation_roles:
			frappe.throw(_("Choose the roles to escalate to."))
		if not (
			self.roles
			or self.users
			or self.notify_owner
			or self.notify_assignees
			or self.user_field
			or self.notify_state_approvers
		):
			frappe.throw(
				_(
					"Choose at least one recipient: roles, users, the owner, assignees, a user field or the state's approvers."
				)
			)

		for template in (self.subject, self.message):
			if template:
				frappe.utils.jinja.validate_template(template)

	def _validate_workflow(self, meta):
		info = workflow_info(meta.name)
		wants_workflow = self.workflow_states or self.start_from == engine.STATE_CLOCK or self.notify_state_approvers
		if not wants_workflow:
			self.workflow_state_field = None
			return
		if not info["workflows"]:
			frappe.throw(_("{0} has no workflow, so workflow states cannot be used here.").format(meta.name))
		self.workflow_state_field = info["state_field"]
		known = set(info["states"])
		for row in self.workflow_states:
			if row.state not in known:
				frappe.throw(
					_("{0} is not a state of any {1} workflow.").format(frappe.bold(row.state), meta.name)
				)
		if self.workflow_states:
			# states decide draft vs submitted (review states are drafts, the final one is submitted)
			self.document_status = "Draft or Submitted" if meta.is_submittable else "Draft"

	def _validate_follow_ups(self, meta):
		allowed = {o["value"] for o in followup_options(meta.name)}
		seen = set()
		for row in self.follow_ups:
			if row.link not in allowed:
				spec = engine.parse_followup(row.link)
				frappe.throw(
					_("Row {0}: {1} does not link to {2}.").format(
						row.idx, frappe.bold(spec.doctype or row.link), meta.name
					)
				)
			if row.link in seen:
				frappe.throw(_("Row {0}: this follow-up is listed twice.").format(row.idx))
			seen.add(row.link)

	def on_update(self):
		engine.clear_cache()

	def on_trash(self):
		frappe.db.delete("Pending Alert", {"rule": self.name})
		engine.clear_cache()

	def _target_meta(self):
		if not self.document_type or not frappe.db.exists("DocType", self.document_type):
			frappe.throw(_("Choose a Document Type."))
		meta = frappe.get_meta(self.document_type)
		if meta.istable or meta.issingle or meta.is_virtual:
			frappe.throw(_("Rules cannot watch child tables, single or virtual DocTypes."))
		return meta


def field_options(meta) -> list[dict]:
	out = [
		{"fieldname": "name", "label": _("ID"), "fieldtype": "Data", "options": ""},
		{"fieldname": "owner", "label": _("Created By"), "fieldtype": "Link", "options": "User"},
		{"fieldname": "creation", "label": _("Created On"), "fieldtype": "Datetime", "options": ""},
		{"fieldname": "modified", "label": _("Last Updated On"), "fieldtype": "Datetime", "options": ""},
	]
	for df in meta.fields:
		if df.fieldtype in no_value_fields or df.fieldtype in ("Attach", "Attach Image", "Signature", "Password"):
			continue
		out.append(
			{
				"fieldname": df.fieldname,
				"label": _(df.label or df.fieldname),
				"fieldtype": df.fieldtype,
				"options": cstr(df.options),
			}
		)
	return out


@frappe.whitelist()
def get_field_options(doctype: str) -> dict:
	"""Field choices for the rule form: condition fields, date fields and user fields."""
	frappe.has_permission("Pending Rule", "read", throw=True)
	meta = frappe.get_meta(doctype)
	fields = field_options(meta)
	return {
		"is_submittable": cint(meta.is_submittable),
		"fields": fields,
		"date_fields": [f for f in fields if f["fieldtype"] in engine.DATE_FIELDTYPES],
		"user_fields": [f for f in fields if f["fieldtype"] == "Link" and f["options"] == "User"],
		"preset": PRESETS.get(doctype) if frappe.db.exists("DocType", doctype) else None,
		"workflow": workflow_info(doctype),
		"follow_ups": followup_options(doctype),
	}


SKIP_LINK_FIELDS = {"amended_from"}


def followup_options(doctype: str) -> list[dict]:
	"""Documents that can be made against ``doctype``: a Link to it on the document or on one of
	its child tables (Delivery Note Item.against_sales_order), or a Dynamic Link in a child table
	of a submittable document (Payment Entry Reference.reference_name)."""
	links = []
	for table in ("DocField", "Custom Field"):
		parent_col = "parent" if table == "DocField" else "dt"
		links += frappe.get_all(
			table,
			filters={"fieldtype": "Link", "options": doctype},
			fields=[f"{parent_col} as parent", "fieldname", "label"],
		)
		links += [
			{**d, "dynamic": d.options}
			for d in frappe.get_all(
				table,
				filters={"fieldtype": "Dynamic Link"},
				fields=[f"{parent_col} as parent", "fieldname", "label", "options"],
			)
		]

	meta_cache = {}

	def meta(name):
		if name not in meta_cache:
			meta_cache[name] = frappe.get_meta(name) if frappe.db.exists("DocType", name) else None
		return meta_cache[name]

	parents_of_child = {}
	for row in frappe.get_all(
		"DocField", filters={"fieldtype": ("in", ["Table", "Table MultiSelect"])}, fields=["parent", "options"]
	):
		parents_of_child.setdefault(row.options, set()).add(row.parent)

	out, seen = [], set()
	for d in links:
		d = frappe._dict(d)
		if d.fieldname in SKIP_LINK_FIELDS:
			continue
		m = meta(d.parent)
		if not m or m.issingle or m.is_virtual:
			continue
		if m.istable:
			for parent in sorted(parents_of_child.get(d.parent, ())):
				pm = meta(parent)
				if not pm or pm.istable or pm.issingle or not pm.is_submittable:
					continue
				if d.get("dynamic") and parent == doctype:
					continue
				value = "::".join([parent, d.parent, d.fieldname] + ([d.dynamic] if d.get("dynamic") else []))
				label = _("{0} (via {1}: {2})").format(_(parent), _(d.parent), _(d.label or d.fieldname))
				if value not in seen:
					seen.add(value)
					out.append({"value": value, "label": label, "doctype": parent})
		elif not d.get("dynamic") and m.is_submittable and d.parent != doctype:
			value = f"{d.parent}::::{d.fieldname}"
			label = _("{0} (via {1})").format(_(d.parent), _(d.label or d.fieldname))
			if value not in seen:
				seen.add(value)
				out.append({"value": value, "label": label, "doctype": d.parent})
	out.sort(key=lambda o: o["label"])
	return out


def workflow_info(doctype: str) -> dict:
	"""The DocType's workflows, their states, and which states wait on someone's approval."""
	workflows = frappe.get_all(
		"Workflow",
		filters={"document_type": doctype},
		fields=["name", "is_active", "workflow_state_field"],
		order_by="is_active desc, priority desc, modified desc",
	)
	states, review, approvers = [], [], {}
	for wf in workflows:
		rows = frappe.get_all(
			"Workflow Document State",
			filters={"parenttype": "Workflow", "parent": wf.name},
			fields=["state", "doc_status"],
			order_by="idx asc",
		)
		transitions = frappe.get_all(
			"Workflow Transition",
			filters={"parenttype": "Workflow", "parent": wf.name},
			fields=["state", "next_state", "allowed"],
			order_by="idx asc",
		)
		first = rows[0].state if rows else None
		for row in rows:
			if row.state not in states:
				states.append(row.state)
			out = [t for t in transitions if t.state == row.state]
			approvers.setdefault(row.state, set()).update(t.allowed for t in out)
			# a review state: a draft that is not the start, and that someone moves forward
			# (Rejected only goes back to the start, so it waits on the requester, not an approver)
			forward = [t for t in out if t.next_state not in ("Rejected", "Cancelled", first)]
			if cint(row.doc_status) == 0 and row.state != first and forward and row.state not in review:
				review.append(row.state)
	return {
		"workflows": [{"name": w.name, "is_active": w.is_active} for w in workflows],
		"state_field": next((w.workflow_state_field for w in workflows if w.workflow_state_field), engine.DEFAULT_STATE_FIELD),
		"states": states,
		"review_states": review,
		"approvers": {k: sorted(v) for k, v in approvers.items()},
	}


@frappe.whitelist()
def preview(rule: str | dict) -> dict:
	"""Dry run: which documents match now, which are overdue, and who would be told."""
	frappe.has_permission("Pending Rule", "read", throw=True)
	doc = _as_rule(rule)
	rows = engine.process_rule(doc, dry_run=True)
	followed_up = 0
	if doc.follow_ups:
		base = frappe.get_doc({**doc.as_dict(), "follow_ups": []})
		followed_up = max(len(engine.matching_documents(base)) - len(engine.matching_documents(doc)), 0)
	overdue = [r for r in rows if r.overdue_by.total_seconds() > 0]
	return {
		"matching": len(rows),
		"overdue": len(overdue),
		"capped": len(rows) >= engine.MAX_DOCUMENTS_PER_RULE,
		"followed_up": followed_up,
		"rows": [
			{
				"name": r.name,
				"title": r.title,
				"workflow_state": r.workflow_state,
				"clock_started_on": r.clock_started_on,
				"due_on": r.due_on,
				"overdue_by": engine.humanize(r.overdue_by) if r.overdue_by.total_seconds() > 0 else "",
				"state": r.state,
				"recipients": r.recipients,
			}
			for r in sorted(rows, key=lambda r: r.due_on)[:200]
		],
	}


@frappe.whitelist(methods=["POST"])
def run_now(rule: str) -> dict:
	"""Process a saved rule immediately instead of waiting for the five-minute schedule."""
	frappe.has_permission("Pending Rule", "write", throw=True)
	doc = frappe.get_doc("Pending Rule", rule)
	if not doc.enabled:
		frappe.throw(_("Enable the rule first."))
	before = frappe.db.count("Notification Log", {"source_doctype": "Pending Alert"})
	engine.process_rule(doc)
	sent = frappe.db.count("Notification Log", {"source_doctype": "Pending Alert"}) - before
	return {"notifications": sent, "open_alerts": frappe.db.count("Pending Alert", {"rule": doc.name, "status": "Open"})}


def _as_rule(rule):
	if isinstance(rule, str):
		try:
			rule = frappe.parse_json(rule)
		except Exception:
			return frappe.get_doc("Pending Rule", rule)
	if isinstance(rule, str):
		return frappe.get_doc("Pending Rule", rule)
	doc = frappe.get_doc({**rule, "doctype": "Pending Rule"})
	doc._target_meta()
	return doc


# Ready-made starting points: "pending" means nothing downstream has happened yet.
PRESETS = {
	"Sales Order": {
		"rule_name": "Sales Order not delivered or billed",
		"description": "Submitted Sales Orders with no Delivery Note and no Sales Invoice made yet.",
		"start_from": "On Submit",
		"wait_value": 1,
		"wait_unit": "Days",
		"conditions": [{"field": "status", "condition": "not in", "value": "On Hold, Closed, Completed"}],
		"follow_ups": [
			"Delivery Note::Delivery Note Item::against_sales_order",
			"Sales Invoice::Sales Invoice Item::sales_order",
		],
		"roles": ["Sales Manager"],
	},
	"Purchase Order": {
		"rule_name": "Purchase Order not received",
		"description": "Submitted Purchase Orders with no Purchase Receipt or Purchase Invoice yet.",
		"start_from": "On Submit",
		"wait_value": 2,
		"wait_unit": "Days",
		"conditions": [{"field": "status", "condition": "not in", "value": "On Hold, Closed, Completed"}],
		"follow_ups": [
			"Purchase Receipt::Purchase Receipt Item::purchase_order",
			"Purchase Invoice::Purchase Invoice Item::purchase_order",
		],
		"roles": ["Purchase Manager"],
	},
	"Material Request": {
		"rule_name": "Material Request not ordered",
		"description": "Submitted Material Requests with no Purchase Order made against them.",
		"start_from": "On Submit",
		"wait_value": 1,
		"wait_unit": "Days",
		"conditions": [{"field": "status", "condition": "not in", "value": "Stopped, Cancelled"}],
		"follow_ups": ["Purchase Order::Purchase Order Item::material_request"],
		"roles": ["Purchase Manager"],
	},
	"Quotation": {
		"rule_name": "Quotation awaiting customer",
		"description": "Submitted Quotations still open with the customer.",
		"start_from": "On Submit",
		"wait_value": 3,
		"wait_unit": "Days",
		"conditions": [{"field": "status", "condition": "=", "value": "Open"}],
		"follow_ups": ["Sales Order::Sales Order Item::prevdoc_docname"],
		"roles": ["Sales User"],
		"notify_owner": 1,
	},
	"Sales Invoice": {
		"rule_name": "Sales Invoice overdue",
		"description": "Unpaid Sales Invoices past their due date.",
		"start_from": "From a Date Field",
		"date_field": "due_date",
		"wait_value": 1,
		"wait_unit": "Days",
		"conditions": [{"field": "outstanding_amount", "condition": ">", "value": "0"}],
		"roles": ["Accounts Manager"],
	},
	"Purchase Invoice": {
		"rule_name": "Purchase Invoice due",
		"description": "Unpaid Purchase Invoices reaching their due date.",
		"start_from": "From a Date Field",
		"date_field": "due_date",
		"wait_value": 0,
		"wait_unit": "Days",
		"conditions": [{"field": "outstanding_amount", "condition": ">", "value": "0"}],
		"roles": ["Accounts Manager"],
	},
}
