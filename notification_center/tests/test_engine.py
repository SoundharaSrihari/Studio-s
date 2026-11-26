from datetime import timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import get_datetime, now_datetime

from notification_center import api, engine

USER = "nc-agent@example.com"
BOSS = "nc-boss@example.com"
OUTSIDER = "nc-outsider@example.com"
ESCALATION_ROLE = "NC Test Escalation"
OUTSIDER_ROLE = "NC Test Outsider"


def make_user(email, roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0}
		).insert(ignore_permissions=True)
	user = frappe.get_doc("User", email)
	user.add_roles(*roles)
	return user


def make_rule(**kw):
	rule = {
		"doctype": "Pending Rule",
		"rule_name": "NC Test Open ToDos",
		"document_type": "ToDo",
		"start_from": "On Creation",
		"document_status": "Draft",
		"wait_value": 1,
		"wait_unit": "Hours",
		"conditions": [
			{"field": "status", "condition": "=", "value": "Open"},
			{"field": "description", "condition": "=", "value": "nc-test"},
		],
		"users": [{"user": USER}],
		"enabled": 1,
	}
	rule.update(kw)
	return frappe.get_doc(rule).insert()


def make_todo(**kw):
	return frappe.get_doc({"doctype": "ToDo", "description": "nc-test", "status": "Open", **kw}).insert()


def logs_for(user, todo):
	return frappe.get_all(
		"Notification Log",
		filters={"for_user": user, "document_name": todo.name, "type": engine.NOTIFICATION_TYPE},
		fields=["name", "subject", "source_name"],
		order_by="creation asc",
	)


class TestPendingRules(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		for role in (ESCALATION_ROLE, OUTSIDER_ROLE):
			if not frappe.db.exists("Role", role):
				frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert()
		make_user(USER, ["System Manager"])
		make_user(BOSS, ["System Manager", ESCALATION_ROLE])
		make_user(OUTSIDER, [OUTSIDER_ROLE])
		frappe.db.delete("Pending Rule", {"rule_name": ("like", "NC Test%")})
		frappe.db.delete("Pending Alert", {"rule": ("like", "NC Test%")})
		engine.clear_cache()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		engine.clear_cache()

	# ------------------------------------------------------------------ timing

	def test_notifies_once_when_overdue(self):
		rule = make_rule()
		todo = make_todo()
		now = now_datetime()

		engine.process_rule(rule, now=now + timedelta(minutes=59))
		self.assertFalse(logs_for(USER, todo), "not due yet")
		self.assertFalse(frappe.db.exists("Pending Alert", {"reference_name": todo.name}))

		engine.process_rule(rule, now=now + timedelta(minutes=61))
		logs = logs_for(USER, todo)
		self.assertEqual(len(logs), 1)
		self.assertIn("has been pending for", logs[0].subject)
		alert = frappe.get_doc("Pending Alert", logs[0].source_name)
		self.assertEqual((alert.status, alert.reminders_sent), ("Open", 1))
		self.assertEqual(alert.recipients, USER)

		engine.process_rule(rule, now=now + timedelta(hours=5))
		self.assertEqual(len(logs_for(USER, todo)), 1, "no repeat configured: never twice")

	def test_units_and_date_field_clock(self):
		rule = make_rule(start_from="From a Date Field", date_field="date", wait_value=2, wait_unit="Days")
		todo = make_todo(date=(now_datetime() - timedelta(days=1)).date())
		midnight = get_datetime(todo.date)
		engine.process_rule(rule, now=midnight + timedelta(days=2) - timedelta(minutes=1))
		self.assertFalse(logs_for(USER, todo))
		engine.process_rule(rule, now=midnight + timedelta(days=2, minutes=1))
		self.assertEqual(len(logs_for(USER, todo)), 1)

	def test_submit_clock_uses_log_then_falls_back(self):
		rule = make_rule(start_from="On Submit")
		logged, unlogged = make_todo(), make_todo()
		then = now_datetime() - timedelta(hours=10)
		frappe.get_doc(
			{
				"doctype": "Document Submit Log",
				"reference_doctype": "ToDo",
				"reference_name": logged.name,
				"submitted_on": then,
			}
		).insert(ignore_permissions=True)
		clocks = engine.clock_starts(rule, engine.matching_documents(rule))
		self.assertEqual(clocks[logged.name], then)
		# no log and no submit in the history: last modification, persisted for next time
		self.assertEqual(clocks[unlogged.name], get_datetime(unlogged.modified))
		self.assertTrue(
			frappe.db.exists("Document Submit Log", {"reference_doctype": "ToDo", "reference_name": unlogged.name})
		)

	# ------------------------------------------------------------------ reminders

	def test_repeat_max_and_escalation(self):
		rule = make_rule(
			repeat=1,
			repeat_value=4,
			repeat_unit="Hours",
			max_reminders=4,
			escalate=1,
			escalate_after=2,
			escalation_roles=[{"role": ESCALATION_ROLE}],
		)
		todo = make_todo()
		t0 = now_datetime() + timedelta(hours=1, minutes=1)

		engine.process_rule(rule, now=t0)  # reminder 1
		engine.process_rule(rule, now=t0 + timedelta(hours=2))  # too early for reminder 2
		self.assertEqual(len(logs_for(USER, todo)), 1)
		engine.process_rule(rule, now=t0 + timedelta(hours=4))  # reminder 2
		self.assertFalse(logs_for(BOSS, todo), "escalation waits for unanswered reminders")
		engine.process_rule(rule, now=t0 + timedelta(hours=8))  # reminder 3: escalates
		boss = logs_for(BOSS, todo)
		self.assertEqual(len(boss), 1)
		self.assertTrue(boss[0].subject.startswith("Escalated"))
		engine.process_rule(rule, now=t0 + timedelta(hours=12))  # reminder 4 (the last)
		engine.process_rule(rule, now=t0 + timedelta(hours=40))  # exhausted
		self.assertEqual(len(logs_for(USER, todo)), 4)
		alert = frappe.get_doc("Pending Alert", {"reference_name": todo.name})
		self.assertEqual((alert.reminders_sent, alert.escalated), (4, 1))

	def test_claim_and_snooze(self):
		rule = make_rule(repeat=1, repeat_value=1, repeat_unit="Hours", max_reminders=0, users=[{"user": USER}, {"user": BOSS}])
		todo = make_todo()
		t0 = now_datetime() + timedelta(hours=1, minutes=1)
		engine.process_rule(rule, now=t0)
		alert = frappe.get_doc("Pending Alert", {"reference_name": todo.name})

		frappe.set_user(USER)
		api.claim(alert.name)
		frappe.set_user("Administrator")
		engine.process_rule(rule, now=t0 + timedelta(hours=1))
		self.assertEqual(len(logs_for(USER, todo)), 2)
		self.assertEqual(len(logs_for(BOSS, todo)), 1, "a claimed alert reminds only the claimer")

		frappe.set_user(BOSS)
		with self.assertRaises(frappe.ValidationError):
			api.claim(alert.name)  # already claimed by someone else
		frappe.db.set_value("Pending Alert", alert.name, "snoozed_until", t0 + timedelta(hours=10))
		frappe.set_user("Administrator")
		engine.process_rule(rule, now=t0 + timedelta(hours=5))
		self.assertEqual(len(logs_for(USER, todo)), 2, "snoozed")
		engine.process_rule(rule, now=t0 + timedelta(hours=11))
		self.assertEqual(len(logs_for(USER, todo)), 3, "wakes up after the snooze")

	def test_resolves_when_document_moves_on(self):
		rule = make_rule()
		todo = make_todo()
		engine.process_rule(rule, now=now_datetime() + timedelta(hours=2))
		alert = frappe.db.get_value("Pending Alert", {"reference_name": todo.name}, "name")
		todo.db_set("status", "Closed")
		engine.process_rule(rule, now=now_datetime() + timedelta(hours=3))
		self.assertEqual(frappe.db.get_value("Pending Alert", alert, "status"), "Resolved")

	def test_resolves_on_save_without_waiting_for_the_schedule(self):
		rule = make_rule()
		todo = make_todo()
		engine.process_rule(rule, now=now_datetime() + timedelta(hours=2))
		alert = frappe.db.get_value("Pending Alert", {"reference_name": todo.name}, "name")
		todo.reload()
		todo.description = "nc-test"  # an unrelated save keeps it open
		todo.save()
		self.assertEqual(frappe.db.get_value("Pending Alert", alert, "status"), "Open")
		todo.status = "Closed"  # processed: no scheduler run needed
		todo.save()
		self.assertEqual(frappe.db.get_value("Pending Alert", alert, "status"), "Resolved")

	# ------------------------------------------------------------------ recipients and permissions

	def test_recipients_need_read_access(self):
		rule = make_rule(users=[{"user": USER}, {"user": OUTSIDER}], notify_owner=1)
		todo = make_todo()
		rows = engine.process_rule(rule, now=now_datetime() + timedelta(hours=2), dry_run=True)
		row = next(r for r in rows if r.name == todo.name)
		self.assertIn(USER, row.recipients)
		self.assertNotIn(OUTSIDER, row.recipients, "cannot read ToDos of others")
		self.assertIn("Administrator", row.recipients, "the owner, via notify_owner")

	def test_dry_run_writes_nothing(self):
		rule = make_rule()
		todo = make_todo()
		rows = engine.process_rule(rule, now=now_datetime() + timedelta(hours=2), dry_run=True)
		self.assertEqual(next(r for r in rows if r.name == todo.name).state, "Will notify")
		self.assertFalse(logs_for(USER, todo))
		self.assertFalse(frappe.db.exists("Pending Alert", {"reference_name": todo.name}))

	def test_every_reminder_is_emailed(self):
		rule = make_rule(send_email=1, repeat=1, repeat_value=4, repeat_unit="Hours", max_reminders=3)
		make_todo()
		t0 = now_datetime() + timedelta(hours=1, minutes=1)
		with patch("frappe.sendmail", return_value=[object()]) as sendmail:
			for hours in (0, 4, 8, 12):  # alert, reminder 2, reminder 3, then exhausted
				engine.process_rule(rule, now=t0 + timedelta(hours=hours))
		subjects = [c.kwargs["subject"] for c in sendmail.call_args_list]
		self.assertEqual(len(subjects), 3, subjects)
		self.assertNotIn("reminder", subjects[0])
		self.assertIn("(reminder 2)", subjects[1])
		self.assertIn("(reminder 3)", subjects[2])
		for call in sendmail.call_args_list:
			self.assertEqual(call.kwargs["recipients"], [USER])

	def test_email_is_queued_when_enabled(self):
		rule = make_rule(send_email=1)
		todo = make_todo()
		has_account = frappe.db.exists("Email Account", {"default_outgoing": 1, "enable_outgoing": 1})
		with patch("frappe.log_error") as log_error:
			engine.process_rule(rule, now=now_datetime() + timedelta(hours=2))
		self.assertEqual(len(logs_for(USER, todo)), 1, "in-app delivery never depends on email")
		queued = frappe.db.exists("Email Queue", {"reference_doctype": "ToDo", "reference_name": todo.name})
		if has_account:
			self.assertTrue(queued)
		else:
			self.assertFalse(queued)
			titles = [c.kwargs.get("title", "") for c in log_error.call_args_list]
			self.assertTrue(any("email not sent" in t for t in titles), titles)

	def test_feed_and_counts(self):
		rule = make_rule()
		todo = make_todo()
		engine.process_rule(rule, now=now_datetime() + timedelta(hours=2))
		frappe.set_user(USER)
		counts = api.get_counts()
		self.assertGreaterEqual(counts["unread"], 1)
		self.assertGreaterEqual(counts["pending"], 1)
		feed = api.get_feed(tab="pending")
		item = next(i for i in feed["items"] if i.document_name == todo.name)
		self.assertEqual(item.alert.status, "Open")
		self.assertIn(todo.name, [a.reference_name for a in api.get_pending()["alerts"]])
		api.mark_read(names=[item.name])
		self.assertEqual(frappe.db.get_value("Notification Log", item.name, "read"), 1)
		frappe.set_user(OUTSIDER)
		with self.assertRaises(frappe.PermissionError):
			api.claim(item.alert.name)

	def test_resolved_alerts_leave_the_pending_tab(self):
		rule = make_rule()
		todo = make_todo()
		engine.process_rule(rule, now=now_datetime() + timedelta(hours=2))

		def docs(tab):
			return [i.document_name for i in api.get_feed(tab=tab)["items"] if i.document_name == todo.name]

		frappe.set_user(USER)
		self.assertEqual(docs("pending"), [todo.name])
		self.assertEqual(docs("resolved"), [])
		before = api.get_tab_counts()

		frappe.set_user("Administrator")
		todo.reload()
		todo.status = "Closed"
		todo.save()

		frappe.set_user(USER)
		self.assertEqual(docs("pending"), [], "a resolved alert is not pending any more")
		self.assertEqual(docs("resolved"), [todo.name])
		self.assertEqual(docs("all"), [todo.name], "All still shows it")
		after = api.get_tab_counts()
		self.assertEqual(after["pending"], before["pending"] - 1)
		self.assertEqual(after["resolved"], before["resolved"] + 1)

		api.mark_read(tab="resolved")
		self.assertEqual(api.get_tab_counts()["resolved"], 0)
		self.assertEqual(api.get_tab_counts()["pending"], after["pending"], "marking Resolved read leaves Pending alone")

	# ------------------------------------------------------------------ validation

	def test_validation(self):
		with self.assertRaises(frappe.ValidationError):
			make_rule(rule_name="NC Test No Recipients", users=[])
		with self.assertRaises(frappe.ValidationError):
			make_rule(rule_name="NC Test Bad Field", conditions=[{"field": "nope", "condition": "=", "value": "x"}])
		with self.assertRaises(frappe.ValidationError):
			make_rule(rule_name="NC Test Escalate", escalate=1, escalation_roles=[{"role": ESCALATION_ROLE}])
		with self.assertRaises(frappe.ValidationError):
			make_rule(rule_name="NC Test Date", start_from="From a Date Field", date_field="description")
