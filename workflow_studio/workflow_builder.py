"""Workflow Studio compiler.

Turns an ordered list of stages (name + responsible role) into a native ERPNext ``Workflow``
with its states, transitions and docstatus rules, and reads such a Workflow back.

Model
-----
Stages ``S_0 .. S_{n-1}`` with roles ``R_0 .. R_{n-1}``. ``R_i`` is the role that edits
``S_i`` and moves the document out of it (the final stage's role edits the approved
document and, when enabled, cancels it).

* forward     ``S_i -> S_{i+1}`` by ``R_i``. ``allow_self_approval = 0``, except the
              hand-off out of the initial stage when there is a review stage after it,
              so the document owner can submit their own draft.
* reject      ``S_i -> Rejected`` by ``R_i`` for every review stage (``0 < i < n-1``).
* reopen      ``Rejected -> S_0`` by ``R_0``, ``allow_self_approval = 1``.
* cancel      ``S_{n-1} -> Cancelled`` by ``R_{n-1}`` (submittable DocTypes only).

docstatus: submittable DocTypes map the final stage to 1, Cancelled to 2 and everything else
to 0. Non-submittable DocTypes map every state to 0 and never get a Cancelled state.

Conditions
----------
Mirrors Frappe's own condition-based workflows: a workflow may carry ``conditions`` (rows of
``field`` / ``condition`` / ``value``, all of which must hold) and a ``priority``. Several such
workflows can be active on one DocType; the highest-priority one whose conditions match governs a
document. Activating a workflow *without* conditions retires the other catch-all workflows of the
DocType and leaves conditional ones alone. Two active workflows at the same priority must not be
able to match the same document. The Workflow DocType enforces all of this on save; the helpers
here predict it so the page can show it before saving.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.model import no_value_fields
from frappe.utils import cint, cstr, get_datetime, getdate
from frappe.workflow.doctype.workflow.workflow import CONDITION_COMPARATORS

NUMERIC_FIELDTYPES = ("Int", "Float", "Currency", "Percent", "Check")
MAX_CONDITIONS = 10

REJECTED_STATE = "Rejected"
CANCELLED_STATE = "Cancelled"

ACTION_SUBMIT = "Submit for Approval"
ACTION_APPROVE = "Approve"
ACTION_REJECT = "Reject"
ACTION_REOPEN = "Reopen"
ACTION_CANCEL = "Cancel"

STYLE_INITIAL = "Inverse"
STYLE_REVIEW = "Warning"
STYLE_FINAL = "Success"
STYLE_NEGATIVE = "Danger"

MIN_STAGES = 2
MAX_STAGES = 20


# --------------------------------------------------------------------------------------------
# Whitelisted endpoints
# --------------------------------------------------------------------------------------------


@frappe.whitelist()
def get_bootstrap() -> dict:
	"""Everything the page needs up front: DocTypes, roles, states and existing workflows."""
	_check_permission("read")

	doctypes = frappe.get_all(
		"DocType",
		filters={"istable": 0, "issingle": 0, "is_virtual": 0},
		fields=["name", "module", "is_submittable"],
		order_by="name asc",
	)
	roles = frappe.get_all(
		"Role",
		filters={"disabled": 0, "name": ("not in", ("Guest", "All", "Administrator"))},
		pluck="name",
		order_by="name asc",
	)
	states = frappe.get_all("Workflow State", fields=["name", "style"], order_by="name asc")

	return {
		"doctypes": doctypes,
		"roles": roles,
		"states": states,
		"workflows": list_workflows(),
		"reserved": {"rejected": REJECTED_STATE, "cancelled": CANCELLED_STATE},
		"operators": list(CONDITION_COMPARATORS),
	}


@frappe.whitelist()
def list_workflows() -> list[dict]:
	_check_permission("read")
	workflows = frappe.get_all(
		"Workflow",
		fields=["name", "document_type", "is_active", "priority", "modified"],
		order_by="modified desc",
	)
	conditional = set(
		frappe.get_all(
			"Workflow Condition", filters={"parenttype": "Workflow"}, pluck="parent", distinct=True
		)
	)
	for w in workflows:
		w.conditional = int(w.name in conditional)
	return workflows


@frappe.whitelist()
def get_doctype_info(doctype: str, workflow_name: str | None = None) -> dict:
	"""Submittability, condition fields and the other active workflows of a DocType."""
	_check_permission("read")
	meta = _get_target_meta(doctype)
	return {
		"doctype": meta.name,
		"is_submittable": cint(meta.is_submittable),
		"fields": _condition_fields(meta),
		"active_workflows": _peer_workflows(meta.name, workflow_name),
		"suggested_name": _suggest_name(meta.name),
	}


@frappe.whitelist()
def preview_workflow(config: str | dict) -> dict:
	"""Compile without writing anything. Validation problems come back as a list, not a throw."""
	_check_permission("read")
	config = _parse(config)
	errors = _collect_errors(config, for_save=False)
	if errors:
		return {"ok": False, "errors": errors}

	compiled = compile_workflow(config)
	peers = _peer_workflows(config["document_type"], config.get("original_name"))
	compiled["deactivates"] = _retired_by(config, peers)
	compiled["conditions"] = config["conditions"]
	compiled["priority"] = config["priority"]
	return {"ok": True, "errors": [], **compiled}


@frappe.whitelist(methods=["POST"])
def save_workflow(config: str | dict) -> dict:
	"""Create or update the Workflow, creating any missing Workflow States and Action Masters."""
	_check_permission("write")
	config = _parse(config)
	errors = _collect_errors(config, for_save=True)
	if errors:
		frappe.throw("<br>".join(errors), title=_("Cannot save workflow"))

	compiled = compile_workflow(config)
	created = _ensure_masters(compiled)

	doctype = config["document_type"]
	name = config["workflow_name"]
	original = config.get("original_name")
	is_active = cint(config.get("is_active"))

	if original and original != name and frappe.db.exists("Workflow", original):
		frappe.rename_doc("Workflow", original, name, force=True)

	# Workflow.set_active does the retiring on save; this only reports what it will retire.
	deactivated = [w.name for w in _retired_by(config, _peer_workflows(doctype, name))]

	if frappe.db.exists("Workflow", name):
		workflow = frappe.get_doc("Workflow", name)
		workflow.check_permission("write")
	else:
		workflow = frappe.new_doc("Workflow")
		workflow.workflow_name = name

	workflow.document_type = doctype
	workflow.is_active = is_active
	workflow.priority = config["priority"]
	workflow.set("conditions", [])
	for row in config["conditions"]:
		workflow.append("conditions", row)
	workflow.workflow_state_field = workflow.workflow_state_field or "workflow_state"
	# Stale layout from Frappe's visual builder would resurrect old nodes there.
	workflow.workflow_data = None
	# Rebuild the rule tables from scratch so no stale rows survive an edit.
	workflow.set("states", [])
	workflow.set("transitions", [])
	for row in compiled["states"]:
		workflow.append(
			"states",
			{"state": row["state"], "doc_status": row["doc_status"], "allow_edit": row["allow_edit"]},
		)
	for row in compiled["transitions"]:
		workflow.append(
			"transitions",
			{
				"state": row["state"],
				"action": row["action"],
				"next_state": row["next_state"],
				"allowed": row["allowed"],
				"allow_self_approval": row["allow_self_approval"],
			},
		)
	workflow.save()

	return {
		"name": workflow.name,
		"is_active": cint(workflow.is_active),
		"created": created,
		"deactivated": deactivated,
		"workflows": list_workflows(),
	}


@frappe.whitelist()
def load_workflow(name: str) -> dict:
	"""Read a Workflow back into the stage model.

	States are written in stage order, so their order (minus the Rejected/Cancelled extras) is
	the stage order. ``simplified`` flags workflows whose rules this model cannot express, so
	the page can warn before overwriting them.
	"""
	_check_permission("read")
	workflow = frappe.get_doc("Workflow", name)
	workflow.check_permission("read")

	transitions = workflow.transitions
	has_reject = any(t.next_state == REJECTED_STATE for t in transitions)
	has_cancel = any(t.next_state == CANCELLED_STATE for t in transitions)
	extras = {REJECTED_STATE} if has_reject else set()
	if has_cancel:
		extras.add(CANCELLED_STATE)

	stages = [
		{"name": s.state, "role": s.allow_edit}
		for s in sorted(workflow.states, key=lambda s: s.idx)
		if s.state not in extras
	]
	is_submittable = cint(frappe.get_meta(workflow.document_type).is_submittable)
	config = {
		"workflow_name": workflow.name,
		"original_name": workflow.name,
		"document_type": workflow.document_type,
		"is_active": cint(workflow.is_active),
		"allow_rejection": int(has_reject),
		"allow_cancellation": int(has_cancel and is_submittable),
		"priority": cint(workflow.priority),
		"conditions": [
			{"field": c.field, "condition": c.condition, "value": cstr(c.value)}
			for c in sorted(workflow.conditions, key=lambda c: c.idx)
		],
		"stages": stages,
	}

	# Workflow-level conditions round-trip; Python conditions on single transitions do not.
	simplified = any(t.get("condition") for t in transitions)
	try:
		compiled = compile_workflow(config)
		simplified = simplified or _rule_signature(compiled["transitions"]) != _rule_signature(
			[t.as_dict() for t in transitions]
		)
	except frappe.ValidationError:
		simplified = True

	return {"config": config, "is_submittable": is_submittable, "simplified": simplified}


# --------------------------------------------------------------------------------------------
# Compiler
# --------------------------------------------------------------------------------------------


def compile_workflow(config: dict) -> dict:
	"""Pure function: stage config in, ``states`` / ``transitions`` / ``masters`` out."""
	stages = [{"name": cstr(s.get("name")).strip(), "role": cstr(s.get("role")).strip()} for s in config["stages"]]
	n = len(stages)
	is_submittable = cint(frappe.get_meta(config["document_type"]).is_submittable)
	allow_rejection = cint(config.get("allow_rejection"))
	allow_cancellation = cint(config.get("allow_cancellation")) and is_submittable

	final_docstatus = "1" if is_submittable else "0"
	review_indexes = list(range(1, n - 1))  # stages that sit between draft and final
	add_rejected = bool(allow_rejection and review_indexes)

	states, transitions, styles = [], [], {}

	for i, stage in enumerate(stages):
		is_last = i == n - 1
		states.append(
			{
				"state": stage["name"],
				"doc_status": final_docstatus if is_last else "0",
				"allow_edit": stage["role"],
				"kind": "final" if is_last else ("initial" if i == 0 else "review"),
			}
		)
		styles[stage["name"]] = STYLE_FINAL if is_last else (STYLE_INITIAL if i == 0 else STYLE_REVIEW)

	if add_rejected:
		states.append(
			{"state": REJECTED_STATE, "doc_status": "0", "allow_edit": stages[0]["role"], "kind": "rejected"}
		)
		styles[REJECTED_STATE] = STYLE_NEGATIVE

	if allow_cancellation:
		states.append(
			{"state": CANCELLED_STATE, "doc_status": "2", "allow_edit": stages[-1]["role"], "kind": "cancelled"}
		)
		styles[CANCELLED_STATE] = STYLE_NEGATIVE

	for i in range(n - 1):
		handoff = i == 0 and n > 2
		transitions.append(
			{
				"state": stages[i]["name"],
				"action": ACTION_SUBMIT if handoff else ACTION_APPROVE,
				"next_state": stages[i + 1]["name"],
				"allowed": stages[i]["role"],
				"allow_self_approval": 1 if handoff else 0,
				"kind": "forward",
			}
		)
		if add_rejected and i in review_indexes:
			transitions.append(
				{
					"state": stages[i]["name"],
					"action": ACTION_REJECT,
					"next_state": REJECTED_STATE,
					"allowed": stages[i]["role"],
					"allow_self_approval": 0,
					"kind": "reject",
				}
			)

	if add_rejected:
		transitions.append(
			{
				"state": REJECTED_STATE,
				"action": ACTION_REOPEN,
				"next_state": stages[0]["name"],
				"allowed": stages[0]["role"],
				"allow_self_approval": 1,
				"kind": "reopen",
			}
		)

	if allow_cancellation:
		transitions.append(
			{
				"state": stages[-1]["name"],
				"action": ACTION_CANCEL,
				"next_state": CANCELLED_STATE,
				"allowed": stages[-1]["role"],
				"allow_self_approval": 1,
				"kind": "cancel",
			}
		)

	_assert_safe(states, transitions)

	actions = list(dict.fromkeys(t["action"] for t in transitions))
	missing_states = [s for s in styles if not frappe.db.exists("Workflow State", s)]
	missing_actions = [a for a in actions if not frappe.db.exists("Workflow Action Master", a)]

	return {
		"is_submittable": is_submittable,
		"states": states,
		"transitions": transitions,
		"styles": styles,
		"rejection_applied": add_rejected,
		"cancellation_applied": bool(allow_cancellation),
		"masters": {"states": missing_states, "actions": missing_actions},
	}


def _assert_safe(states: list[dict], transitions: list[dict]) -> None:
	"""Belt and braces over Workflow.validate_docstatus: never emit an invalid state machine."""
	docstatus = {s["state"]: s["doc_status"] for s in states}
	for t in transitions:
		src, dst = docstatus[t["state"]], docstatus[t["next_state"]]
		if src == "1" and dst == "0":
			frappe.throw(_("Internal error: generated a Submitted to Draft transition"))
		if src == "2":
			frappe.throw(_("Internal error: generated a transition out of Cancelled"))
		if src == "0" and dst == "2":
			frappe.throw(_("Internal error: generated a Draft to Cancelled transition"))


# --------------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------------


def _ensure_masters(compiled: dict) -> dict:
	created = {"states": [], "actions": []}
	for state in compiled["masters"]["states"]:
		frappe.get_doc(
			{"doctype": "Workflow State", "workflow_state_name": state, "style": compiled["styles"][state]}
		).insert(ignore_permissions=True)
		created["states"].append(state)
	for action in compiled["masters"]["actions"]:
		frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": action}).insert(
			ignore_permissions=True
		)
		created["actions"].append(action)
	return created


def _collect_errors(config: dict, for_save: bool) -> list[str]:
	errors = []
	doctype = cstr(config.get("document_type")).strip()
	name = cstr(config.get("workflow_name")).strip()
	config["document_type"], config["workflow_name"] = doctype, name

	meta = None
	if not doctype:
		errors.append(_("Choose a target DocType."))
	elif not frappe.db.exists("DocType", doctype):
		errors.append(_("DocType {0} does not exist.").format(frappe.bold(doctype)))
	else:
		meta = frappe.get_meta(doctype)
		if meta.istable or meta.issingle:
			errors.append(_("Workflows cannot be applied to child tables or single DocTypes."))
			meta = None

	if for_save:
		if not name:
			errors.append(_("Give the workflow a name."))
		elif (
			frappe.db.exists("Workflow", name)
			and name != config.get("original_name")
		):
			errors.append(_("A workflow named {0} already exists.").format(frappe.bold(name)))

	stages = config.get("stages") or []
	if len(stages) < MIN_STAGES:
		errors.append(_("Add at least {0} stages.").format(MIN_STAGES))
	if len(stages) > MAX_STAGES:
		errors.append(_("A workflow can have at most {0} stages.").format(MAX_STAGES))

	reserved = {REJECTED_STATE.lower(): REJECTED_STATE, CANCELLED_STATE.lower(): CANCELLED_STATE}
	seen = set()
	roles = set(frappe.get_all("Role", filters={"disabled": 0}, pluck="name"))
	for idx, stage in enumerate(stages, start=1):
		stage_name = cstr(stage.get("name")).strip()
		role = cstr(stage.get("role")).strip()
		if not stage_name:
			errors.append(_("Stage {0} needs a name.").format(idx))
		else:
			key = stage_name.lower()
			if key in seen:
				errors.append(_("Stage name {0} is used more than once.").format(frappe.bold(stage_name)))
			seen.add(key)
			if key in reserved:
				errors.append(
					_("{0} is generated automatically; pick another name for stage {1}.").format(
						frappe.bold(reserved[key]), idx
					)
				)
			if len(stage_name) > 140:
				errors.append(_("Stage {0} name is too long.").format(idx))
		if not role:
			errors.append(_("Stage {0} needs a responsible role.").format(idx))
		elif role not in roles:
			errors.append(_("Role {0} does not exist.").format(frappe.bold(role)))

	condition_errors = _condition_errors(config, meta)
	errors += condition_errors
	if meta and not condition_errors:
		errors += _overlap_errors(config)

	return errors


def _condition_errors(config: dict, meta) -> list[str]:
	"""Normalise ``config.conditions`` / ``config.priority`` in place and report bad rows."""
	errors = []
	config["priority"] = cint(config.get("priority"))
	rows = []
	for row in config.get("conditions") or []:
		row = {k: cstr((row or {}).get(k)).strip() for k in ("field", "condition", "value")}
		if any(row.values()):  # a fully blank row is an unfinished one; ignore it
			rows.append(row)
	config["conditions"] = rows

	if len(rows) > MAX_CONDITIONS:
		errors.append(_("A workflow can have at most {0} conditions.").format(MAX_CONDITIONS))
	if not meta:
		return errors

	fields = {f["fieldname"]: f for f in _condition_fields(meta)}
	for idx, row in enumerate(rows, start=1):
		df = fields.get(row["field"])
		if not row["field"]:
			errors.append(_("Condition {0} needs a field.").format(idx))
		elif not df:
			errors.append(
				_("Condition {0}: {1} is not a field of {2}.").format(
					idx, frappe.bold(row["field"]), frappe.bold(meta.name)
				)
			)
		if row["condition"] not in CONDITION_COMPARATORS:
			errors.append(_("Condition {0} needs an operator.").format(idx))
		if row["value"] == "":
			errors.append(_("Condition {0} needs a value.").format(idx))
		elif df and not _value_fits(df["fieldtype"], row["value"]):
			errors.append(
				_("Condition {0}: {1} is not a valid value for {2} ({3}).").format(
					idx, frappe.bold(row["value"]), frappe.bold(df["label"]), df["fieldtype"]
				)
			)
		elif df and df["fieldtype"] == "Select" and df["options"] and row["value"] not in df["options"]:
			errors.append(
				_("Condition {0}: {1} is not one of the options of {2}.").format(
					idx, frappe.bold(row["value"]), frappe.bold(df["label"])
				)
			)
	return errors


def _value_fits(fieldtype: str, value: str) -> bool:
	try:
		if fieldtype in NUMERIC_FIELDTYPES:
			float(value)
		elif fieldtype == "Date":
			getdate(value)
		elif fieldtype == "Datetime":
			get_datetime(value)
	except Exception:
		return False
	return True


def _overlap_errors(config: dict) -> list[str]:
	"""Predict Workflow.validate_no_ambiguous_peer for the workflow as it will be after saving."""
	if not cint(config.get("is_active")):
		return []

	peers = _peer_workflows(config["document_type"], config.get("original_name"))
	retired = {p.name for p in _retired_by(config, peers)}
	draft = frappe.new_doc("Workflow")
	draft.document_type = config["document_type"]
	draft.priority = config["priority"]
	for row in config["conditions"]:
		draft.append("conditions", row)

	errors = []
	for peer in peers:
		if peer.name in retired or peer.priority != config["priority"]:
			continue
		if not draft.is_disjoint_from(frappe.get_cached_doc("Workflow", peer.name)):
			errors.append(
				_(
					"{0} is also active at priority {1} and can match the same documents. Add a condition that rules them apart, or give this workflow a different priority."
				).format(frappe.bold(peer.name), config["priority"])
			)
	return errors


def _condition_fields(meta) -> list[dict]:
	"""Fields a condition can test: the ones core's Workflow form offers (anything holding a value)."""
	return [
		{
			"fieldname": df.fieldname,
			"label": _(df.label or df.fieldname),
			"fieldtype": df.fieldtype,
			"options": [o for o in cstr(df.options).split("\n") if o] if df.fieldtype == "Select" else [],
			"link": df.options if df.fieldtype == "Link" else None,
		}
		for df in meta.fields
		if df.fieldtype not in no_value_fields
	]


def _peer_workflows(doctype: str, exclude: str | None = None) -> list[dict]:
	"""The other active workflows of a DocType, with their priority and conditions."""
	filters = {"document_type": doctype, "is_active": 1}
	if exclude:
		filters["name"] = ("!=", exclude)
	peers = frappe.get_all("Workflow", filters=filters, fields=["name", "priority"], order_by="priority desc")
	rows = frappe.get_all(
		"Workflow Condition",
		filters={"parenttype": "Workflow", "parent": ("in", [p.name for p in peers] or [""])},
		fields=["parent", "field", "condition", "value"],
		order_by="idx asc",
	)
	for peer in peers:
		peer.priority = cint(peer.priority)
		peer.conditions = [
			{"field": r.field, "condition": r.condition, "value": r.value} for r in rows if r.parent == peer.name
		]
	return peers


def _retired_by(config: dict, peers: list[dict]) -> list[dict]:
	"""Workflow.set_active: an active catch-all retires the other catch-alls, nothing else."""
	if not cint(config.get("is_active")) or config.get("conditions"):
		return []
	return [p for p in peers if not p.conditions]


def _get_target_meta(doctype: str):
	if not doctype or not frappe.db.exists("DocType", doctype):
		frappe.throw(_("DocType {0} does not exist").format(doctype))
	return frappe.get_meta(doctype)


def _suggest_name(doctype: str) -> str:
	base = _("{0} Approval").format(doctype)
	if not frappe.db.exists("Workflow", base):
		return base
	i = 2
	while frappe.db.exists("Workflow", f"{base} {i}"):
		i += 1
	return f"{base} {i}"


def _rule_signature(transitions) -> set:
	return {
		(t["state"], t["action"], t["next_state"], t["allowed"], cint(t["allow_self_approval"]))
		for t in transitions
	}


def _parse(config) -> dict:
	if isinstance(config, str):
		config = frappe.parse_json(config)
	if not isinstance(config, dict):
		frappe.throw(_("Invalid workflow configuration"))
	return frappe._dict(config)


def _check_permission(ptype: str) -> None:
	frappe.has_permission("Workflow", ptype=ptype, throw=True)
