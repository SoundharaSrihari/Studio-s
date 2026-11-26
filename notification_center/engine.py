"""Pending-document alerts.

A **Pending Rule** watches one DocType. A document is *pending* while it is in the rule's
document status and matches every condition row. Its clock starts at the rule's anchor (submit
time, creation, last update or a date field); once ``wait`` has passed and it is still pending, the
rule notifies its recipients. Optional reminders repeat every ``repeat`` interval, and an
escalation step adds more roles after a number of unanswered reminders. As soon as a document
stops matching (delivered, billed, closed…), its alert resolves.

Alerts are delivered as ``Notification Log`` rows of type **Pending**, so they appear in core's
notification panel and in the Notification Studio page, and optionally by email.

One **Pending Alert** row per (rule, document) records what was sent, so a run never notifies
twice for the same step. ``run_all`` is scheduled every five minutes.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import frappe
from frappe import _
from frappe.utils import cint, cstr, get_datetime, now_datetime, strip_html

NOTIFICATION_TYPE = "Pending"
UNIT_SECONDS = {"Minutes": 60, "Hours": 3600, "Days": 86400, "Weeks": 604800}
MAX_DOCUMENTS_PER_RULE = 2000
SUBMIT_DOCTYPES_CACHE_KEY = "notification_center:submit_doctypes"
WORKFLOW_DOCTYPES_CACHE_KEY = "notification_center:workflow_doctypes"
FOLLOWUP_INDEX_CACHE_KEY = "notification_center:followup_index"
DATE_FIELDTYPES = ("Date", "Datetime")
STATE_CLOCK = "On Entering Workflow State"
DEFAULT_STATE_FIELD = "workflow_state"


# --------------------------------------------------------------------------------------------
# Scheduler and document hooks
# --------------------------------------------------------------------------------------------


def run_all() -> None:
	"""Scheduled entry point: process every enabled rule, each in its own transaction."""
	for name in frappe.get_all("Pending Rule", filters={"enabled": 1}, pluck="name"):
		try:
			process_rule(frappe.get_doc("Pending Rule", name))
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"Pending Rule {name} failed")


def on_submit(doc, method=None) -> None:
	"""Remember when documents of watched DocTypes are submitted (the 'On Submit' clock)."""
	if doc.doctype not in get_submit_doctypes():
		return
	frappe.get_doc(
		{
			"doctype": "Document Submit Log",
			"reference_doctype": doc.doctype,
			"reference_name": doc.name,
			"submitted_on": now_datetime(),
			"submitted_by": frappe.session.user,
		}
	).insert(ignore_permissions=True, ignore_links=True)


def on_change(doc, method=None) -> None:
	"""After any save: log workflow-state entries, and close alerts the save has dealt with."""
	if frappe.flags.in_migrate or frappe.flags.in_install or frappe.flags.in_patch:
		return
	if doc.doctype in OWN_DOCTYPES:
		return
	_log_state_entry(doc)
	recheck_alerts(doc.doctype, doc.name)
	# a Delivery Note saved against a Sales Order settles the Sales Order's alert now
	for target, name in linked_targets(doc):
		recheck_alerts(target, name)


OWN_DOCTYPES = (
	"Pending Rule",
	"Pending Alert",
	"Document Submit Log",
	"Document State Log",
	"Notification Log",
	"Version",
	"Comment",
	"Error Log",
)


def recheck_alerts(doctype: str, name: str) -> list[str]:
	"""Resolve this document's open alerts that no longer apply, right away rather than on the
	next scheduled run. Returns the alerts resolved."""
	if not frappe.db.table_exists("Pending Alert"):
		return []
	open_alerts = frappe.get_all(
		"Pending Alert",
		filters={"reference_doctype": doctype, "reference_name": name, "status": "Open"},
		fields=["name", "rule", "workflow_state", "recipients"],
	)
	resolved = []
	for alert in open_alerts:
		rule = frappe.get_cached_doc("Pending Rule", alert.rule) if frappe.db.exists("Pending Rule", alert.rule) else None
		still_pending = bool(rule and rule.enabled and matching_documents(rule, names=[name]))
		if still_pending and uses_workflow(rule) and alert.workflow_state:
			current = frappe.db.get_value(doctype, name, state_field(doctype))
			still_pending = current == alert.workflow_state
		if not still_pending:
			_resolve(alert.name, now_datetime())
			resolved.append(alert.name)
			_announce(alert)
	return resolved


def _announce(alert) -> None:
	"""Tell the people who had this alert that their inbox changed."""
	for user in set(filter(None, cstr(alert.recipients).splitlines())):
		frappe.publish_realtime("nc_alerts_changed", {"alert": alert.name}, user=user, after_commit=True)


def _log_state_entry(doc) -> None:
	if doc.doctype not in get_workflow_doctypes():
		return
	field = state_field(doc.doctype)
	state = doc.get(field)
	if not state:
		return
	before = doc.get_doc_before_save()
	if before is not None and before.get(field) == state:
		return
	frappe.get_doc(
		{
			"doctype": "Document State Log",
			"reference_doctype": doc.doctype,
			"reference_name": doc.name,
			"state": state,
			"entered_on": now_datetime(),
			"entered_by": frappe.session.user,
		}
	).insert(ignore_permissions=True, ignore_links=True)


def on_cancel(doc, method=None) -> None:
	_resolve_for_document(doc.doctype, doc.name)


def on_trash(doc, method=None) -> None:
	if doc.doctype in ("Pending Rule", "Pending Alert", "Document Submit Log", "Document State Log"):
		return
	_resolve_for_document(doc.doctype, doc.name)
	if doc.doctype in get_submit_doctypes():
		frappe.db.delete("Document Submit Log", {"reference_doctype": doc.doctype, "reference_name": doc.name})
	if doc.doctype in get_workflow_doctypes():
		frappe.db.delete("Document State Log", {"reference_doctype": doc.doctype, "reference_name": doc.name})


def get_submit_doctypes() -> set[str]:
	def load():
		return list(
			set(
				frappe.get_all(
					"Pending Rule", filters={"enabled": 1, "start_from": "On Submit"}, pluck="document_type"
				)
			)
		)

	return set(frappe.cache.get_value(SUBMIT_DOCTYPES_CACHE_KEY, generator=load) or [])


def get_workflow_doctypes() -> set[str]:
	"""DocTypes with an enabled rule that follows workflow states."""

	def load():
		by_clock = frappe.get_all(
			"Pending Rule", filters={"enabled": 1, "start_from": STATE_CLOCK}, pluck="document_type"
		)
		with_states = frappe.get_all(
			"Pending Rule",
			filters={"enabled": 1, "name": ("in", _rules_with_states() or [""])},
			pluck="document_type",
		)
		return list(set(by_clock) | set(with_states))

	return set(frappe.cache.get_value(WORKFLOW_DOCTYPES_CACHE_KEY, generator=load) or [])


def _rules_with_states() -> list[str]:
	if not frappe.db.table_exists("Pending Rule Workflow State"):
		return []
	return list(
		set(frappe.get_all("Pending Rule Workflow State", filters={"parenttype": "Pending Rule"}, pluck="parent"))
	)


def clear_cache() -> None:
	frappe.cache.delete_value(SUBMIT_DOCTYPES_CACHE_KEY)
	frappe.cache.delete_value(WORKFLOW_DOCTYPES_CACHE_KEY)
	frappe.cache.delete_value(FOLLOWUP_INDEX_CACHE_KEY)


# --------------------------------------------------------------------------------------------
# Workflow helpers
# --------------------------------------------------------------------------------------------


def uses_workflow(rule) -> bool:
	return bool(rule.workflow_states) or rule.start_from == STATE_CLOCK or bool(rule.notify_state_approvers)


def workflows_of(doctype: str) -> list[str]:
	"""Workflows of a DocType, the ones in force first."""
	return frappe.get_all(
		"Workflow",
		filters={"document_type": doctype},
		order_by="is_active desc, priority desc, modified desc",
		pluck="name",
	)


def state_field(doctype: str) -> str:
	for name in workflows_of(doctype):
		field = frappe.get_cached_value("Workflow", name, "workflow_state_field")
		if field:
			return field
	return DEFAULT_STATE_FIELD


def approver_roles(doctype: str, doc, state: str) -> set[str]:
	"""Roles that can take a workflow action from ``state``: the governing workflow first, else
	any workflow of the DocType that defines the state (so an inactive one still answers)."""
	from frappe.model.workflow import get_workflow_name

	candidates = []
	try:
		governing = get_workflow_name(doctype, doc)
	except Exception:
		governing = None
	if governing:
		candidates.append(governing)
	candidates += [w for w in workflows_of(doctype) if w != governing]

	for name in candidates:
		roles = set(
			frappe.get_all(
				"Workflow Transition",
				filters={"parenttype": "Workflow", "parent": name, "state": state},
				pluck="allowed",
			)
		)
		if roles:
			return roles
	return set()


def _resolve_for_document(doctype: str, name: str) -> None:
	if not frappe.db.table_exists("Pending Alert"):
		return
	for alert in frappe.get_all(
		"Pending Alert",
		filters={"reference_doctype": doctype, "reference_name": name, "status": "Open"},
		fields=["name", "recipients"],
	):
		_resolve(alert.name, now_datetime())
		_announce(alert)


# --------------------------------------------------------------------------------------------
# Rule processing
# --------------------------------------------------------------------------------------------


def process_rule(rule, now: datetime | None = None, dry_run: bool = False) -> list[dict]:
	"""Evaluate one rule. Sends and records alerts unless ``dry_run``; returns one row per document."""
	now = now or now_datetime()
	wait = duration(rule.wait_value, rule.wait_unit)
	rows = matching_documents(rule)
	clocks = clock_starts(rule, rows, persist=not dry_run)
	open_alerts = {
		a.reference_name: a
		for a in frappe.get_all(
			"Pending Alert", filters={"rule": rule.name, "status": "Open"}, fields=["*"]
		)
	} if rule.name and not rule.is_new() else {}

	per_state = uses_workflow(rule)
	results, matched = [], set()
	for row in rows:
		started = clocks.get(row.name)
		if not started:
			continue
		matched.add(row.name)
		due = started + wait
		alert = open_alerts.get(row.name)
		if alert and per_state and (alert.workflow_state or "") != (row.get("_state") or ""):
			# the document moved to another state: that alert is done, this state gets its own
			if not dry_run:
				_resolve(alert.name, now)
			alert = None
		entry = frappe._dict(
			name=row.name,
			title=row.get("_title") or row.name,
			workflow_state=row.get("_state"),
			clock_started_on=started,
			due_on=due,
			overdue_by=max(now - due, timedelta(0)),
			state="",
			recipients=[],
		)
		results.append(entry)

		if now < due:
			entry.state = "Not due yet"
			if alert and not dry_run:
				# the clock restarted (e.g. 'On Last Update' after an edit): this alert is stale
				_resolve(alert.name, now)
			continue

		step = next_step(rule, alert, now)
		entry.state = step.state
		if not step.send:
			continue

		recipients = step.recipients if step.recipients is not None else base_recipients(rule, row)
		if step.escalate:
			recipients = recipients | users_with_roles([r.role for r in rule.escalation_roles])
		recipients = readable_by(rule.document_type, row.name, recipients)
		entry.recipients = sorted(recipients)
		if dry_run or not recipients:
			if not recipients:
				entry.state = _("No recipients")
			continue

		alert = alert or _new_alert(rule, row, started, due)
		send(rule, alert, row, recipients, now, step)

	if not dry_run:
		for name, alert in open_alerts.items():
			if name not in matched:
				_resolve(alert.name, now)
				_announce(alert)

	return results


def next_step(rule, alert, now: datetime) -> frappe._dict:
	"""What to do for an overdue document, given its existing alert (or none)."""
	step = frappe._dict(send=False, escalate=False, recipients=None, reminder=1, state="")
	if not alert:
		step.update(send=True, state=_("Will notify"))
		return step

	sent = cint(alert.reminders_sent)
	if alert.snoozed_until and get_datetime(alert.snoozed_until) > now:
		step.state = _("Snoozed")
		return step
	if not rule.repeat:
		step.state = _("Notified")
		return step
	if cint(rule.max_reminders) and sent >= cint(rule.max_reminders):
		step.state = _("Reminders exhausted")
		return step
	if alert.next_due_on and get_datetime(alert.next_due_on) > now:
		step.state = _("Notified, next reminder later")
		return step

	step.update(send=True, reminder=sent + 1, state=_("Will remind"))
	if alert.claimed_by:
		# someone took it: reminders go to them alone, and it is not escalated
		step.recipients = {alert.claimed_by}
		step.state = _("Will remind claimer")
	elif rule.escalate and not cint(alert.escalated) and sent >= cint(rule.escalate_after):
		step.escalate = True
		step.state = _("Will escalate")
	return step


def send(rule, alert, row, recipients: set[str], now: datetime, step) -> None:
	"""Deliver one step (first alert, reminder or escalation): in-app always, email when the rule
	asks for it. Every step emails, not only the first one."""
	from frappe.desk.doctype.notification_log.notification_log import make_notification_logs

	subject, message = compose(rule, alert, row, now, step)

	make_notification_logs(
		{
			"type": NOTIFICATION_TYPE,
			"subject": subject,
			"email_content": message,
			"document_type": rule.document_type,
			"document_name": row.name,
			"source_doctype": "Pending Alert",
			"source_name": alert.name,
		},
		list(recipients),
	)

	if rule.send_email:
		send_email(rule, recipients, subject, message, row.name)

	notified = set(filter(None, cstr(alert.recipients).splitlines())) | recipients
	values = {
		"reminders_sent": step.reminder,
		"last_sent_on": now,
		"next_due_on": now + duration(rule.repeat_value, rule.repeat_unit) if rule.repeat else None,
		"recipients": "\n".join(sorted(notified)),
	}
	if step.escalate:
		values["escalated"] = 1
	frappe.db.set_value("Pending Alert", alert.name, values)


def send_email(rule, recipients: set[str], subject: str, message: str, docname: str) -> bool:
	"""Email `recipients` (user names) about one step. Returns whether anything was queued."""
	from frappe.desk.doctype.notification_settings.notification_settings import (
		is_email_notifications_enabled,
	)

	emails = [
		u.email
		for u in frappe.get_all("User", filters={"name": ("in", list(recipients))}, fields=["name", "email"])
		if u.email and is_email_notifications_enabled(u.name)
	]
	if not emails:
		return False
	try:
		queued = frappe.sendmail(
			recipients=emails,
			subject=strip_html(subject),
			message=_email_body(subject, message, rule.document_type, docname),
			reference_doctype=rule.document_type,
			reference_name=docname,
		)
	except frappe.OutgoingEmailError:
		# no outgoing account: the in-app alert still goes out; say why email did not
		frappe.log_error(
			title=_("Pending Rule {0}: email not sent").format(rule.name),
			message=_("Set up a default outgoing Email Account to email pending alerts."),
		)
		return False
	return bool(queued)


def compose(rule, alert, row, now: datetime, step) -> tuple[str, str]:
	"""Subject and message for one step of an alert."""
	doc = frappe.get_doc(rule.document_type, row.name)
	started = get_datetime(alert.clock_started_on)
	age = humanize(now - started)
	wf_state = row.get("_state")
	context = {
		"doc": doc,
		"rule": rule,
		"age": age,
		"reminder": step.reminder,
		"escalated": step.escalate,
		"workflow_state": wf_state,
	}

	title = cstr(row.get("_title") or row.name)
	bold = f"<b class='subject-title'>{frappe.utils.escape_html(title)}</b>"
	if rule.subject:
		subject = frappe.render_template(rule.subject, context)
	elif wf_state and uses_workflow(rule):
		subject = _("{0} {1} has been in {2} for {3}").format(
			_(rule.document_type), bold, f"<b>{frappe.utils.escape_html(_(wf_state))}</b>", age
		)
	else:
		subject = _("{0} {1} has been pending for {2}").format(_(rule.document_type), bold, age)
	if step.escalate:
		subject = _("Escalated: {0}").format(subject)
	elif step.reminder > 1:
		subject = _("{0} (reminder {1})").format(subject, step.reminder)
	message = frappe.render_template(rule.message, context) if rule.message else ""
	return subject, message


def _email_body(subject: str, message: str, doctype: str, name: str) -> str:
	url = frappe.utils.get_url_to_form(doctype, name)
	extra = f"<p>{message}</p>" if message else ""
	return f"<p>{subject}</p>{extra}<p><a href='{url}'>{_('Open {0}').format(frappe.utils.escape_html(name))}</a></p>"


def _new_alert(rule, row, started: datetime, due: datetime):
	alert = frappe.get_doc(
		{
			"doctype": "Pending Alert",
			"rule": rule.name,
			"reference_doctype": rule.document_type,
			"reference_name": row.name,
			"title": cstr(row.get("_title") or row.name)[:140],
			"workflow_state": row.get("_state") if uses_workflow(rule) else None,
			"status": "Open",
			"clock_started_on": started,
			"due_on": due,
			"reminders_sent": 0,
		}
	).insert(ignore_permissions=True)
	return alert


def _resolve(alert_name: str, now: datetime) -> None:
	frappe.db.set_value("Pending Alert", alert_name, {"status": "Resolved", "resolved_on": now})


# --------------------------------------------------------------------------------------------
# Matching documents and their clocks
# --------------------------------------------------------------------------------------------


def build_filters(rule, names: list[str] | None = None) -> list:
	"""The rule as one filter: docstatus/states AND every plain row AND each OR group.

	Condition rows sharing an ``or_group`` number are alternatives; the result uses Frappe's
	nested filter syntax ``[cond, "and", [cond, "or", cond], ...]``, evaluated in SQL.
	"""
	dt = rule.document_type
	states = [s.state for s in rule.workflow_states or []]
	if states:
		# the workflow states decide draft vs submitted; only cancelled documents are out
		parts = [[dt, "docstatus", "<", 2], [dt, state_field(dt), "in", states]]
	else:
		status = {"Submitted": ("=", 1), "Draft": ("=", 0)}.get(rule.document_status, ("<", 2))
		parts = [[dt, "docstatus", status[0], status[1]]]
	if names is not None:
		parts.append([dt, "name", "in", names or [""]])

	groups: dict[int, list] = {}
	for c in rule.conditions or []:
		cond = condition_filter(dt, c)
		if cint(c.get("or_group")):
			groups.setdefault(cint(c.or_group), []).append(cond)
		else:
			parts.append(cond)
	for _key, conds in sorted(groups.items()):
		parts.append(conds[0] if len(conds) == 1 else _join(conds, "or"))

	return _join(parts, "and")


def condition_filter(dt: str, c) -> list:
	op, value = c.condition, cstr(c.value).strip()
	if op in ("in", "not in"):
		return [dt, c.field, op, [v.strip() for v in value.split(",") if v.strip()]]
	if op == "is set":
		return [dt, c.field, "is", "set"]
	if op == "is not set":
		return [dt, c.field, "is", "not set"]
	return [dt, c.field, op, value]


def _join(conds: list, op: str) -> list:
	if len(conds) == 1:
		return [conds[0]]
	out = [conds[0]]
	for cond in conds[1:]:
		out += [op, cond]
	return out


# --------------------------------------------------------------------------------------------
# Follow-up documents ("done once a Delivery Note exists")
# --------------------------------------------------------------------------------------------


def parse_followup(link: str) -> frappe._dict:
	"""``"Delivery Note::Delivery Note Item::against_sales_order"`` (child table) or
	``"Payment Entry::Payment Entry Reference::reference_name::reference_doctype"`` (dynamic)."""
	parts = (cstr(link).split("::") + ["", "", "", ""])[:4]
	return frappe._dict(doctype=parts[0], child=parts[1] or None, field=parts[2], dynamic=parts[3] or None)


def names_with_followups(rule, names: list[str]) -> set[str]:
	"""Which of ``names`` already have any of the rule's follow-up documents."""
	done = set()
	if not names:
		return done
	for row in rule.follow_ups or []:
		spec = parse_followup(row.link)
		if not spec.doctype or not spec.field:
			continue
		docstatus = ("=", 1) if row.followup_status != "Draft or Submitted" else ("<", 2)
		table = spec.child or spec.doctype
		filters = {spec.field: ("in", names), "docstatus": docstatus}
		if spec.child:
			filters["parenttype"] = spec.doctype
		if spec.dynamic:
			filters[spec.dynamic] = rule.document_type
		done |= set(frappe.get_all(table, filters=filters, pluck=spec.field, distinct=True))
	return done


def get_followup_index() -> dict:
	"""{follow-up DocType: [(target DocType, spec), ...]} over enabled rules (cached)."""

	def load():
		index = {}
		if not frappe.db.table_exists("Pending Rule Follow Up"):
			return index
		enabled = set(frappe.get_all("Pending Rule", filters={"enabled": 1}, pluck="name"))
		for row in frappe.get_all(
			"Pending Rule Follow Up", filters={"parenttype": "Pending Rule"}, fields=["parent", "link"]
		):
			if row.parent not in enabled:
				continue
			target = frappe.db.get_value("Pending Rule", row.parent, "document_type")
			spec = parse_followup(row.link)
			index.setdefault(spec.doctype, []).append([target, row.link])
		return index

	return frappe.cache.get_value(FOLLOWUP_INDEX_CACHE_KEY, generator=load) or {}


def linked_targets(doc) -> set[tuple[str, str]]:
	"""(target DocType, name) pairs this follow-up document points at."""
	out = set()
	for target, link in get_followup_index().get(doc.doctype, []):
		spec = parse_followup(link)
		rows = [doc]
		if spec.child:
			rows = [
				r
				for df in frappe.get_meta(doc.doctype).get_table_fields()
				if df.options == spec.child
				for r in doc.get(df.fieldname) or []
			]
		for r in rows:
			value = r.get(spec.field)
			if value and (not spec.dynamic or r.get(spec.dynamic) == target):
				out.add((target, value))
	return out


def matching_documents(rule, names: list[str] | None = None) -> list[frappe._dict]:
	meta = frappe.get_meta(rule.document_type)
	title_field = meta.get_title_field()
	fields = {"name", "owner", "creation", "modified", "_assign"}
	wf_field = state_field(rule.document_type) if uses_workflow(rule) else None
	if wf_field and not meta.has_field(wf_field):
		wf_field = None  # no workflow has ever run on this DocType
	for extra in (rule.date_field, rule.user_field, title_field if title_field != "name" else None, wf_field):
		if extra:
			fields.add(extra)
	rows = frappe.get_all(
		rule.document_type,
		filters=build_filters(rule, names),
		fields=list(fields),
		order_by="creation asc",
		limit_page_length=MAX_DOCUMENTS_PER_RULE,
	)
	if rule.follow_ups:
		done = names_with_followups(rule, [r.name for r in rows])
		rows = [r for r in rows if r.name not in done]
	for row in rows:
		row._title = row.get(title_field) if title_field and title_field != "name" else row.name
		row._state = row.get(wf_field) if wf_field else None
	return rows


def clock_starts(rule, rows: list, persist: bool = True) -> dict[str, datetime]:
	"""When each document's clock started, per the rule's ``start_from``."""
	if rule.start_from == "On Creation":
		return {r.name: get_datetime(r.creation) for r in rows}
	if rule.start_from == "On Last Update":
		return {r.name: get_datetime(r.modified) for r in rows}
	if rule.start_from == "From a Date Field":
		out = {}
		for r in rows:
			value = r.get(rule.date_field)
			if value:
				# a Date field starts its clock at midnight of that day
				out[r.name] = get_datetime(value)
		return out
	if rule.start_from == STATE_CLOCK:
		return _state_clock_starts(rule, rows, persist)

	# On Submit
	names = [r.name for r in rows]
	if not names:
		return {}
	logged = {}
	for log in frappe.get_all(
		"Document Submit Log",
		filters={"reference_doctype": rule.document_type, "reference_name": ("in", names)},
		fields=["reference_name", "submitted_on"],
		order_by="submitted_on asc",
	):
		logged[log.reference_name] = get_datetime(log.submitted_on)

	missing = [r for r in rows if r.name not in logged]
	if missing:
		from_versions = _submit_times_from_versions(rule.document_type, [r.name for r in missing])
		for r in missing:
			# documents submitted before the app was installed: use the change history,
			# else the last modification (a submitted document is rarely edited after)
			started = from_versions.get(r.name) or get_datetime(r.modified)
			logged[r.name] = started
			if persist:
				frappe.get_doc(
					{
						"doctype": "Document Submit Log",
						"reference_doctype": rule.document_type,
						"reference_name": r.name,
						"submitted_on": started,
					}
				).insert(ignore_permissions=True, ignore_links=True)
	return logged


def _state_clock_starts(rule, rows: list, persist: bool) -> dict[str, datetime]:
	"""When each document entered the workflow state it is in now."""
	rows = [r for r in rows if r.get("_state")]
	if not rows:
		return {}
	current = {r.name: r._state for r in rows}
	entered = {}
	for log in frappe.get_all(
		"Document State Log",
		filters={"reference_doctype": rule.document_type, "reference_name": ("in", list(current))},
		fields=["reference_name", "state", "entered_on"],
		order_by="entered_on asc",
	):
		# the latest entry into the current state wins; entries into other states reset it
		if log.state == current[log.reference_name]:
			entered[log.reference_name] = get_datetime(log.entered_on)
		else:
			entered.pop(log.reference_name, None)

	missing = [r for r in rows if r.name not in entered]
	if missing:
		from_versions = _state_times_from_versions(
			rule.document_type, state_field(rule.document_type), {r.name: r._state for r in missing}
		)
		for r in missing:
			started = from_versions.get(r.name) or get_datetime(r.modified)
			entered[r.name] = started
			if persist:
				frappe.get_doc(
					{
						"doctype": "Document State Log",
						"reference_doctype": rule.document_type,
						"reference_name": r.name,
						"state": r._state,
						"entered_on": started,
					}
				).insert(ignore_permissions=True, ignore_links=True)
	return entered


def _state_times_from_versions(doctype: str, field: str, current: dict[str, str]) -> dict[str, datetime]:
	"""From the change history: when the field last changed to the document's current state."""
	out = {}
	names = list(current)
	for chunk_start in range(0, len(names), 200):
		chunk = names[chunk_start : chunk_start + 200]
		for v in frappe.get_all(
			"Version",
			filters={"ref_doctype": doctype, "docname": ("in", chunk), "data": ("like", f"%{field}%")},
			fields=["docname", "creation", "data"],
			order_by="creation asc",
		):
			try:
				changed = json.loads(v.data or "{}").get("changed") or []
			except ValueError:
				continue
			for c in changed:
				if len(c) == 3 and c[0] == field:
					if c[2] == current[v.docname]:
						out[v.docname] = get_datetime(v.creation)
					else:
						out.pop(v.docname, None)
	return out


def _submit_times_from_versions(doctype: str, names: list[str]) -> dict[str, datetime]:
	out = {}
	for chunk_start in range(0, len(names), 200):
		chunk = names[chunk_start : chunk_start + 200]
		for v in frappe.get_all(
			"Version",
			filters={"ref_doctype": doctype, "docname": ("in", chunk), "data": ("like", "%docstatus%")},
			fields=["docname", "creation", "data"],
			order_by="creation asc",
		):
			try:
				changed = json.loads(v.data or "{}").get("changed") or []
			except ValueError:
				continue
			if any(c[0] == "docstatus" and cint(c[2]) == 1 for c in changed if len(c) == 3):
				out[v.docname] = get_datetime(v.creation)
	return out


# --------------------------------------------------------------------------------------------
# Recipients
# --------------------------------------------------------------------------------------------


def base_recipients(rule, row) -> set[str]:
	users = users_with_roles([r.role for r in rule.roles or []])
	users |= {u.user for u in rule.users or []}
	if rule.notify_owner and row.get("owner"):
		users.add(row.owner)
	if rule.notify_assignees and row.get("_assign"):
		try:
			users |= set(json.loads(row._assign) or [])
		except ValueError:
			pass
	if rule.user_field and row.get(rule.user_field):
		users.add(row.get(rule.user_field))
	if rule.notify_state_approvers and row.get("_state"):
		doc = frappe.get_doc(rule.document_type, row.name)
		users |= users_with_roles(list(approver_roles(rule.document_type, doc, row._state)))
	return active_users(users)


def users_with_roles(roles: list[str]) -> set[str]:
	if not roles:
		return set()
	holders = set(
		frappe.get_all("Has Role", filters={"role": ("in", roles), "parenttype": "User"}, pluck="parent")
	)
	holders.discard("Administrator")
	return active_users(holders)


def active_users(users: set[str]) -> set[str]:
	users = {u for u in users if u and u != "Guest"}
	if not users:
		return set()
	return set(
		frappe.get_all(
			"User",
			filters={"name": ("in", list(users)), "enabled": 1, "user_type": "System User"},
			pluck="name",
		)
	)


def readable_by(doctype: str, name: str, users: set[str]) -> set[str]:
	"""Only users who may read the document are told about it."""
	if not users:
		return set()
	doc = frappe.get_doc(doctype, name)
	return {u for u in users if frappe.has_permission(doctype, "read", doc=doc, user=u)}


# --------------------------------------------------------------------------------------------
# Time helpers
# --------------------------------------------------------------------------------------------


def duration(value, unit: str) -> timedelta:
	return timedelta(seconds=cint(value) * UNIT_SECONDS.get(unit or "Hours", 3600))


def humanize(delta: timedelta) -> str:
	seconds = max(int(delta.total_seconds()), 0)
	days, rem = divmod(seconds, 86400)
	hours, rem = divmod(rem, 3600)
	minutes = rem // 60
	if days:
		return _("{0} day(s)").format(days) + (_(" {0} hour(s)").format(hours) if hours and days < 3 else "")
	if hours:
		return _("{0} hour(s)").format(hours) + (_(" {0} min").format(minutes) if minutes and hours < 3 else "")
	return _("{0} min").format(max(minutes, 1))
