import frappe

from notification_center.engine import NOTIFICATION_TYPE


def ensure_setup() -> None:
	"""Idempotent: the 'Pending' Notification Type our alerts are logged under."""
	if not frappe.db.exists("Notification Type", NOTIFICATION_TYPE):
		frappe.get_doc({"doctype": "Notification Type", "type_name": NOTIFICATION_TYPE, "enabled": 1}).insert(
			ignore_permissions=True
		)
