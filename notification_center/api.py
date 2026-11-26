"""Endpoints for the bell and the Notification Studio page.

Everything is scoped to the session user: their own Notification Log rows, and the open Pending
Alerts they were notified about (System Managers can also see every open alert).
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, get_datetime, getdate, now_datetime

from notification_center.engine import NOTIFICATION_TYPE, humanize

CORE_TABS = {
	"pending": NOTIFICATION_TYPE,
	"assigned": "Assignment",
	"mentions": "Mention",
}
LOG_FIELDS = [
	"name",
	"type",
	"title",
	"subject",
	"email_content",
	"document_type",
	"document_name",
	"from_user",
	"read",
	"creation",
	"link",
	"source_doctype",
	"source_name",
]


def _user() -> str:
	return frappe.session.user


def _open_alerts_in_inbox(user: str) -> list[str]:
	"""Pending Alerts still Open among those this user's Pending notifications point at.

	A Pending notification belongs on the Pending tab only while its alert is Open; once the
	alert resolves (or is deleted with its document) it moves to the Resolved tab."""
	sources = frappe.get_all(
		"Notification Log",
		filters={"for_user": user, "type": NOTIFICATION_TYPE, "source_doctype": "Pending Alert"},
		pluck="source_name",
		distinct=True,
	)
	if not sources:
		return []
	return frappe.get_all(
		"Pending Alert", filters={"name": ("in", list(set(sources))), "status": "Open"}, pluck="name"
	)


def _tab_filters(tab: str, from_date: str | None = None, to_date: str | None = None) -> dict:
	filters = {"for_user": _user()}
	if tab in ("pending", "resolved"):
		filters["type"] = NOTIFICATION_TYPE
		# "" keeps the list non-empty: `in []` / `not in []` are not valid filters
		open_alerts = _open_alerts_in_inbox(_user()) or [""]
		filters["source_name"] = ("in" if tab == "pending" else "not in", open_alerts)
	elif tab in CORE_TABS:
		filters["type"] = CORE_TABS[tab]
	elif tab == "other":
		filters["type"] = ("not in", list(CORE_TABS.values()))
	# whole days, both ends inclusive; explicit times so nothing rounds the range
	start = f"{getdate(from_date)} 00:00:00" if from_date else None
	end = f"{getdate(to_date)} 23:59:59.999999" if to_date else None
	if start and end:
		filters["creation"] = ("between", [start, end])
	elif start:
		filters["creation"] = (">=", start)
	elif end:
		filters["creation"] = ("<=", end)
	return filters


@frappe.whitelist()
def get_counts() -> dict:
	"""Small and cheap: what the bell shows."""
	user = _user()
	return {
		"unread": frappe.db.count("Notification Log", {"for_user": user, "read": 0}),
		"pending": len(_open_alert_names(mine_only=True)),
	}


@frappe.whitelist()
def get_feed(
	tab: str = "all",
	unread_only: int = 0,
	start: int = 0,
	limit: int = 30,
	from_date: str | None = None,
	to_date: str | None = None,
) -> dict:
	filters = _tab_filters(tab, from_date, to_date)
	if cint(unread_only):
		filters["read"] = 0
	limit = min(cint(limit) or 30, 100)
	logs = frappe.get_all(
		"Notification Log",
		filters=filters,
		fields=LOG_FIELDS,
		order_by="creation desc",
		start=cint(start),
		limit_page_length=limit + 1,
	)
	has_more = len(logs) > limit
	logs = logs[:limit]

	users = {log.from_user for log in logs if log.from_user}
	people = {
		u.name: u
		for u in frappe.get_all(
			"User", filters={"name": ("in", list(users) or [""])}, fields=["name", "full_name", "user_image"]
		)
	}
	alerts = _alert_map([log.source_name for log in logs if log.source_doctype == "Pending Alert"])
	for log in logs:
		person = people.get(log.from_user)
		log.from_name = person.full_name if person else None
		log.from_image = person.user_image if person else None
		log.alert = alerts.get(log.source_name) if log.source_doctype == "Pending Alert" else None

	return {"items": logs, "has_more": has_more, "counts": get_tab_counts()}


@frappe.whitelist()
def get_tab_counts() -> dict:
	user = _user()
	unread = {
		row.type: row.count
		for row in frappe.get_all(
			"Notification Log",
			filters={"for_user": user, "read": 0},
			fields=["type", {"COUNT": "*", "as": "count"}],
			group_by="type",
		)
	}
	core = set(CORE_TABS.values())
	pending_unread = frappe.db.count("Notification Log", {**_tab_filters("pending"), "read": 0})
	return {
		"all": sum(unread.values()),
		"pending": pending_unread,
		"resolved": unread.get(NOTIFICATION_TYPE, 0) - pending_unread,
		"assigned": unread.get("Assignment", 0),
		"mentions": unread.get("Mention", 0),
		"other": sum(v for k, v in unread.items() if k not in core),
		"open_alerts": len(_open_alert_names(mine_only=True)),
	}


@frappe.whitelist()
def get_pending(scope: str = "mine") -> dict:
	"""The open alerts board: one card per overdue document."""
	all_allowed = "System Manager" in frappe.get_roles()
	names = _open_alert_names(mine_only=not (scope == "all" and all_allowed))
	alerts = list(_alert_map(names).values())
	alerts.sort(key=lambda a: a.due_on or now_datetime())
	return {"alerts": alerts, "can_see_all": all_allowed}


@frappe.whitelist(methods=["POST"])
def mark_read(
	names: list[str] | None = None,
	tab: str | None = None,
	from_date: str | None = None,
	to_date: str | None = None,
) -> dict:
	if names:
		filters = {"for_user": _user(), "name": ("in", names), "read": 0}
	else:
		filters = {**_tab_filters(tab or "all", from_date, to_date), "read": 0}
	for name in frappe.get_all("Notification Log", filters=filters, pluck="name"):
		frappe.db.set_value("Notification Log", name, "read", 1, update_modified=False)
	return get_tab_counts()


@frappe.whitelist(methods=["POST"])
def mark_unread(name: str) -> dict:
	if frappe.db.get_value("Notification Log", name, "for_user") != _user():
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	frappe.db.set_value("Notification Log", name, "read", 0, update_modified=False)
	return get_tab_counts()


@frappe.whitelist(methods=["POST"])
def claim(alert: str) -> dict:
	doc = _alert_for_action(alert)
	if doc.claimed_by and doc.claimed_by != _user():
		frappe.throw(_("{0} is already on it.").format(frappe.utils.get_fullname(doc.claimed_by)))
	doc.db_set({"claimed_by": _user(), "claimed_on": now_datetime()})
	_comment(doc, _("is on it"))
	return _alert_map([doc.name])[doc.name]


@frappe.whitelist(methods=["POST"])
def release(alert: str) -> dict:
	doc = _alert_for_action(alert)
	if doc.claimed_by != _user() and "System Manager" not in frappe.get_roles():
		frappe.throw(_("Only {0} can release it.").format(frappe.utils.get_fullname(doc.claimed_by)))
	doc.db_set({"claimed_by": None, "claimed_on": None})
	return _alert_map([doc.name])[doc.name]


@frappe.whitelist(methods=["POST"])
def snooze(alert: str, hours: float = 4) -> dict:
	"""Pause reminders for everyone on this alert. ``hours <= 0`` wakes it up again."""
	doc = _alert_for_action(alert)
	hours = float(hours or 0)
	until = add_to_date(now_datetime(), hours=hours) if hours > 0 else None
	doc.db_set("snoozed_until", until)
	return _alert_map([doc.name])[doc.name]


# --------------------------------------------------------------------------------------------


def _open_alert_names(mine_only: bool = True) -> list[str]:
	filters = {"status": "Open"}
	if mine_only:
		filters["recipients"] = ("like", f"%{_user()}%")
	names = frappe.get_all("Pending Alert", filters=filters, fields=["name", "recipients"], limit_page_length=500)
	if mine_only:
		# the LIKE is a pre-filter; recipients are stored one per line
		names = [a for a in names if _user() in (a.recipients or "").splitlines()]
	return [a.name for a in names]


def _alert_map(names: list[str]) -> dict:
	if not names:
		return {}
	now = now_datetime()
	rows = frappe.get_all(
		"Pending Alert",
		filters={"name": ("in", names)},
		fields=[
			"name",
			"rule",
			"reference_doctype",
			"reference_name",
			"title",
			"workflow_state",
			"status",
			"claimed_by",
			"snoozed_until",
			"clock_started_on",
			"due_on",
			"reminders_sent",
			"last_sent_on",
			"next_due_on",
			"escalated",
		],
	)
	out = {}
	for a in rows:
		if not frappe.has_permission(a.reference_doctype, "read", doc=a.reference_name):
			continue
		a.overdue_by = humanize(now - get_datetime(a.due_on)) if a.due_on and get_datetime(a.due_on) < now else ""
		a.pending_for = humanize(now - get_datetime(a.clock_started_on)) if a.clock_started_on else ""
		a.claimed_by_name = frappe.utils.get_fullname(a.claimed_by) if a.claimed_by else None
		a.is_mine = a.claimed_by == _user()
		a.snoozed = bool(a.snoozed_until and get_datetime(a.snoozed_until) > now)
		out[a.name] = a
	return out


def _alert_for_action(alert: str):
	doc = frappe.get_doc("Pending Alert", alert)
	if doc.status != "Open":
		frappe.throw(_("This alert is already resolved."))
	notified = _user() in (doc.recipients or "").splitlines()
	if not (notified or "System Manager" in frappe.get_roles()):
		frappe.throw(_("This alert was not sent to you."), frappe.PermissionError)
	if not frappe.has_permission(doc.reference_doctype, "read", doc=doc.reference_name):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	return doc


def _comment(alert, text: str) -> None:
	"""Leave a trace on the document itself so the team sees who picked it up."""
	try:
		frappe.get_doc(alert.reference_doctype, alert.reference_name).add_comment(
			"Info", _("{0} {1} (pending alert: {2})").format(frappe.utils.get_fullname(), text, alert.rule)
		)
	except Exception:
		pass
