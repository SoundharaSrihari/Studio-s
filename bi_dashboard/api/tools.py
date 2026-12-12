"""Excel export and saved filter sets for the BI Dashboard."""

import json
import re

import frappe
from frappe import _
from frappe.utils import cint

from bi_dashboard.api.common import MULTI_FILTERS, parse_filters

MAX_EXPORT_ROWS = 20000
MAX_EXPORT_COLS = 60
SAVED_FILTER_KEYS = {"company", "fiscal_year", "from_date", "to_date", "compare", *MULTI_FILTERS.keys()}


def _loads(value, kind):
	if isinstance(value, str):
		try:
			value = json.loads(value)
		except ValueError:
			frappe.throw(_("Invalid {0}").format(kind))
	return value


# ---------------------------------------------------------------- Excel
@frappe.whitelist(methods=["POST"])
def export_xlsx(title: str, columns: str | list, rows: str | list) -> None:
	"""Turn a table the user is already looking at into an .xlsx download.
	The rows come from this app's own permission-checked endpoints; here we only validate shape and size."""
	columns, rows = _loads(columns, "columns"), _loads(rows, "rows")
	if not isinstance(columns, list) or not columns or len(columns) > MAX_EXPORT_COLS:
		frappe.throw(_("Invalid columns"))
	if not isinstance(rows, list) or len(rows) > MAX_EXPORT_ROWS:
		frappe.throw(_("Too many rows to export (max {0})").format(MAX_EXPORT_ROWS))
	clean = [[str(c)[:140] for c in columns]]
	for row in rows:
		if not isinstance(row, list) or len(row) != len(columns):
			frappe.throw(_("Invalid row"))
		clean.append([c if isinstance(c, int | float) or c is None else str(c)[:2000] for c in row])

	from frappe.utils.xlsxutils import make_xlsx

	name = re.sub(r"[^A-Za-z0-9_-]+", "_", title or "bi_export").strip("_")[:60] or "bi_export"
	xlsx = make_xlsx(clean, name[:31])
	frappe.response["filename"] = f"{name}.xlsx"
	frappe.response["filecontent"] = xlsx.getvalue()
	frappe.response["type"] = "binary"


# ---------------------------------------------------------------- saved filters
def _clean_filters(filters) -> dict:
	filters = _loads(filters, "filters") or {}
	if not isinstance(filters, dict):
		frappe.throw(_("Invalid filters"))
	filters = {k: v for k, v in filters.items() if k in SAVED_FILTER_KEYS and v not in (None, "", [])}
	parse_filters(filters)  # validates values and permissions; raises on anything invalid
	return filters


@frappe.whitelist()
def list_saved_filters() -> list[dict]:
	user = frappe.session.user
	rows = frappe.get_all(
		"BI Saved Filter",
		or_filters={"owner": user, "is_shared": 1},
		fields=["name", "title", "filters", "is_default", "is_shared", "owner"],
		order_by="title asc",
		limit_page_length=200,
	)
	for r in rows:
		r["mine"] = r.owner == user
		r["is_default"] = cint(r.is_default) and r["mine"]
		r["filters"] = json.loads(r.filters or "{}")
	return rows


@frappe.whitelist(methods=["POST"])
def save_filter(title: str, filters: str | dict, is_default: int | str = 0, is_shared: int | str = 0, name: str | None = None) -> str:
	title = (title or "").strip()
	if not title or len(title) > 140:
		frappe.throw(_("Title is required (max 140 characters)"))
	clean = _clean_filters(filters)
	if cint(is_shared) and not frappe.has_permission("BI Saved Filter", "create"):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	if name:
		doc = frappe.get_doc("BI Saved Filter", name)
		if doc.owner != frappe.session.user:
			frappe.throw(_("You can only update your own saved filters"), frappe.PermissionError)
	else:
		doc = frappe.new_doc("BI Saved Filter")
	doc.update({"title": title, "filters": json.dumps(clean, sort_keys=True, default=str),
		"is_default": cint(is_default), "is_shared": cint(is_shared)})
	doc.save(ignore_permissions=True)  # ownership is enforced above
	if cint(is_default):
		frappe.db.set_value("BI Saved Filter", {"owner": frappe.session.user, "name": ["!=", doc.name], "is_default": 1}, "is_default", 0)
	return doc.name


@frappe.whitelist(methods=["POST"])
def delete_saved_filter(name: str) -> None:
	doc = frappe.get_doc("BI Saved Filter", name)
	if doc.owner != frappe.session.user and "System Manager" not in frappe.get_roles():
		frappe.throw(_("You can only delete your own saved filters"), frappe.PermissionError)
	doc.delete(ignore_permissions=True)
