"""Shared helpers: filter validation, permissions, periods, bucketing and caching.

Every whitelisted method in this app goes through `parse_filters`, which:
  * accepts only known filter keys,
  * restricts Company to the companies the user may read (incl. User Permissions),
  * validates every link value exists and is readable by the user,
  * expands tree doctypes (Item Group, Warehouse, Cost Center, Sales Person, ...) to descendants.
Raw SQL never leaves the server; the client only sends filter values.
"""

import hashlib
import json
from datetime import date, timedelta

import frappe
from frappe import _
from frappe.utils import add_days, add_months, add_years, cint, date_diff, get_last_day, getdate, now, nowdate

CACHE_VERSION_KEY = "bi_dashboard:data_version"
CACHE_TTL = 15 * 60
MAX_FILTER_VALUES = 200
MAX_RANGE_DAYS = 366 * 10

# filter key -> doctype
MULTI_FILTERS = {
	"customer": "Customer",
	"supplier": "Supplier",
	"item": "Item",
	"item_group": "Item Group",
	"warehouse": "Warehouse",
	"sales_person": "Sales Person",
	"cost_center": "Cost Center",
	"project": "Project",
	"branch": "Branch",
}
COMPANY_SCOPED = {"Warehouse", "Cost Center", "Project"}
COMPARE_MODES = ("previous_period", "last_year")
GRANULARITIES = ("daily", "weekly", "monthly", "quarterly", "yearly")


# ---------------------------------------------------------------- permissions
def get_allowed_companies() -> list[str]:
	return frappe.get_list("Company", pluck="name", order_by="name asc", limit_page_length=0)


def require_read(*doctypes: str):
	"""Throw unless the user can read every doctype (role permission)."""
	for dt in doctypes:
		if not frappe.has_permission(dt, "read"):
			frappe.throw(_("You do not have permission to read {0}").format(_(dt)), frappe.PermissionError)


def can_read(doctype: str) -> bool:
	return bool(frappe.has_permission(doctype, "read"))


def user_restricted_values(doctype: str) -> list[str] | None:
	"""Values the user is limited to through User Permissions, or None when unrestricted."""
	from frappe.permissions import get_user_permissions

	if frappe.session.user == "Administrator":
		return None
	perms = get_user_permissions(frappe.session.user).get(doctype)
	if not perms:
		return None
	return frappe.get_list(doctype, pluck="name", limit_page_length=0)


# ---------------------------------------------------------------- filters
def _as_list(value) -> list[str]:
	if value in (None, "", []):
		return []
	if isinstance(value, str):
		try:
			value = json.loads(value) if value.startswith("[") else [value]
		except ValueError:
			value = [value]
	if not isinstance(value, list | tuple):
		frappe.throw(_("Invalid filter value"))
	out = []
	for v in value:
		if isinstance(v, dict):
			v = v.get("value")
		if not isinstance(v, str) or not v.strip():
			frappe.throw(_("Invalid filter value"))
		out.append(v.strip())
	if len(out) > MAX_FILTER_VALUES:
		frappe.throw(_("Too many values selected (max {0})").format(MAX_FILTER_VALUES))
	return list(dict.fromkeys(out))


def get_fiscal_year_dates(company: str, for_date=None) -> frappe._dict | None:
	from erpnext.accounts.utils import get_fiscal_year

	try:
		fy = get_fiscal_year(for_date or nowdate(), company=company, as_dict=True)
	except Exception:
		return None
	return frappe._dict(name=fy.name, from_date=getdate(fy.year_start_date), to_date=getdate(fy.year_end_date))


def parse_filters(filters) -> frappe._dict:
	if isinstance(filters, str):
		try:
			filters = json.loads(filters or "{}")
		except ValueError:
			frappe.throw(_("Invalid filters"))
	filters = filters or {}
	if not isinstance(filters, dict):
		frappe.throw(_("Invalid filters"))

	f = frappe._dict()
	allowed = get_allowed_companies()
	if not allowed:
		frappe.throw(_("You do not have access to any Company"), frappe.PermissionError)
	company = filters.get("company") or frappe.defaults.get_user_default("Company")
	if not company or company not in allowed:
		if filters.get("company"):
			frappe.throw(_("You are not permitted to access Company {0}").format(company), frappe.PermissionError)
		company = allowed[0]
	f.company = company
	f.currency = frappe.get_cached_value("Company", company, "default_currency")
	f.default_finance_book = frappe.get_cached_value("Company", company, "default_finance_book")

	# period
	fy_name = filters.get("fiscal_year")
	if fy_name:
		if not frappe.db.exists("Fiscal Year", fy_name):
			frappe.throw(_("Invalid Fiscal Year"))
		fy = frappe.db.get_value("Fiscal Year", fy_name, ["year_start_date", "year_end_date"], as_dict=True)
		f.fiscal_year = fy_name
	else:
		fy = None
	from_date, to_date = filters.get("from_date"), filters.get("to_date")
	if not (from_date and to_date):
		if fy:
			from_date, to_date = fy.year_start_date, fy.year_end_date
		else:
			cur = get_fiscal_year_dates(company)
			if not cur:
				frappe.throw(_("No Fiscal Year found for today; select a date range"))
			from_date, to_date, f.fiscal_year = cur.from_date, cur.to_date, cur.name
	try:
		f.from_date, f.to_date = getdate(from_date), getdate(to_date)
	except Exception:
		frappe.throw(_("Invalid date"))
	if f.from_date > f.to_date:
		frappe.throw(_("From Date must be before To Date"))
	if date_diff(f.to_date, f.from_date) > MAX_RANGE_DAYS:
		frappe.throw(_("Date range cannot exceed 10 years"))

	# trend charts stop at the last complete day: future (and today's half-day) buckets would plot as zeros
	f.chart_to = max(f.from_date, min(f.to_date, getdate(add_days(nowdate(), -1))))
	f.compare = filters.get("compare") if filters.get("compare") in COMPARE_MODES else "previous_period"
	f.prev_from, f.prev_to = comparison_period(f.from_date, f.to_date, f.compare)
	f.granularity = filters.get("granularity") if filters.get("granularity") in GRANULARITIES else None
	f.fy_start_month = _fy_start_month(company)

	# multi-select link filters
	for key, doctype in MULTI_FILTERS.items():
		values = _as_list(filters.get(key))
		if not values:
			f[key] = []
			f[key + "_tree"] = []
			continue
		permitted = set(
			frappe.get_list(doctype, filters={"name": ["in", values]}, pluck="name", limit_page_length=0)
		)
		bad = [v for v in values if v not in permitted]
		if bad:
			frappe.throw(_("{0} not found or not permitted: {1}").format(_(doctype), ", ".join(bad[:5])))
		if doctype in COMPANY_SCOPED and frappe.get_meta(doctype).has_field("company"):
			other = frappe.get_all(
				doctype, filters={"name": ["in", values], "company": ["!=", company]}, pluck="name"
			)
			if other:
				frappe.throw(_("{0} {1} does not belong to Company {2}").format(_(doctype), other[0], company))
		f[key] = values
		if frappe.get_meta(doctype).is_tree:
			expanded = []
			for v in values:
				expanded.append(v)
				expanded.extend(frappe.db.get_descendants(doctype, v) or [])
			f[key + "_tree"] = list(dict.fromkeys(expanded))
		else:
			f[key + "_tree"] = values
	return f


def _fy_start_month(company: str) -> int:
	fy = get_fiscal_year_dates(company)
	return fy.from_date.month if fy else 1


def comparison_period(from_date: date, to_date: date, mode: str):
	if mode == "last_year":
		return add_years(from_date, -1), add_years(to_date, -1)
	# whole-month ranges shift by months, otherwise by the same number of days
	if from_date.day == 1 and to_date == getdate(get_last_day(to_date)):
		months = (to_date.year - from_date.year) * 12 + to_date.month - from_date.month + 1
		return getdate(add_months(from_date, -months)), getdate(add_days(from_date, -1))
	days = date_diff(to_date, from_date) + 1
	return getdate(add_days(from_date, -days)), getdate(add_days(from_date, -1))


def period_label(from_date, to_date) -> str:
	return f"{frappe.format(from_date, 'Date')} – {frappe.format(to_date, 'Date')}"


# ---------------------------------------------------------------- buckets
def bucket_start(d: date, granularity: str, fy_start_month: int = 1) -> date:
	if granularity == "daily":
		return d
	if granularity == "weekly":
		return d - timedelta(days=d.weekday())
	if granularity == "monthly":
		return d.replace(day=1)
	if granularity == "quarterly":
		offset = (d.month - fy_start_month) % 3
		return getdate(add_months(d.replace(day=1), -offset))
	# yearly = fiscal year
	year = d.year if d.month >= fy_start_month else d.year - 1
	return date(year, fy_start_month, 1)


def bucket_label(start: date, granularity: str) -> str:
	if granularity in ("daily", "weekly"):
		return start.strftime("%d %b %y")
	if granularity == "monthly":
		return start.strftime("%b %y")
	if granularity == "quarterly":
		return "Q " + start.strftime("%b %y")
	end_year = (start.year + 1) % 100
	return f"FY {start.year}-{end_year:02d}" if start.month != 1 else f"FY {start.year}"


def buckets_between(from_date: date, to_date: date, granularity: str, fy_start_month: int) -> list[date]:
	out, cur = [], bucket_start(from_date, granularity, fy_start_month)
	step = {
		"daily": lambda x: add_days(x, 1),
		"weekly": lambda x: add_days(x, 7),
		"monthly": lambda x: add_months(x, 1),
		"quarterly": lambda x: add_months(x, 3),
		"yearly": lambda x: add_months(x, 12),
	}[granularity]
	while cur <= to_date and len(out) < 1000:
		out.append(cur)
		cur = getdate(step(cur))
	return out


def auto_granularity(from_date: date, to_date: date) -> str:
	days = date_diff(to_date, from_date)
	if days <= 45:
		return "daily"
	if days <= 120:
		return "weekly"
	if days <= 800:
		return "monthly"
	return "quarterly"


def bucketize(rows, from_date, to_date, granularity, fy_start_month, date_key="d", value_key="v"):
	"""rows: iterable of dicts with a date and a value -> list of totals aligned to buckets."""
	starts = buckets_between(from_date, to_date, granularity, fy_start_month)
	index = {s: i for i, s in enumerate(starts)}
	values = [0.0] * len(starts)
	for r in rows:
		s = bucket_start(getdate(r[date_key]), granularity, fy_start_month)
		if s in index:
			values[index[s]] += float(r[value_key] or 0)
	return starts, values


# ---------------------------------------------------------------- SQL helpers
def in_clause(field: str, values: list, params: dict, name: str) -> str:
	"""Parameterised `field in (...)` clause; values are bound, never interpolated."""
	if not values:
		return ""
	keys = []
	for i, v in enumerate(values):
		k = f"{name}_{i}"
		params[k] = v
		keys.append(f"%({k})s")
	return f" and {field} in ({', '.join(keys)})"


def restrict(field: str, doctype: str, params: dict, name: str) -> str:
	"""Apply the user's User Permissions on `doctype` to `field`."""
	allowed = user_restricted_values(doctype)
	if allowed is None:
		return ""
	if not allowed:
		return " and 1=0"
	return in_clause(field, allowed, params, name)


def has_column(doctype: str, fieldname: str) -> bool:
	return frappe.get_meta(doctype).has_field(fieldname)


def pct_change(current, previous):
	current, previous = float(current or 0), float(previous or 0)
	if previous == 0:
		return None
	return round((current - previous) / abs(previous) * 100, 2)


# ---------------------------------------------------------------- caching
def _version() -> str:
	return frappe.cache.get_value(CACHE_VERSION_KEY) or "0"


def cached(section: str, f: frappe._dict, builder, refresh: bool = False, extra=None):
	payload = json.dumps({"f": f, "x": extra}, sort_keys=True, default=str)
	digest = hashlib.md5(payload.encode()).hexdigest()
	key = f"bi_dashboard:{section}:{frappe.session.user}:{_version()}:{digest}"
	if not refresh:
		hit = frappe.cache.get_value(key)
		if hit is not None:
			hit["from_cache"] = True
			return hit
	data = builder(f)
	data["generated_on"] = now()
	data["from_cache"] = False
	frappe.cache.set_value(key, data, expires_in_sec=CACHE_TTL)
	return data


def invalidate_cache(doc=None, method=None):
	"""doc_events hook: any submit/cancel of a relevant voucher bumps the data version."""
	frappe.cache.set_value(CACHE_VERSION_KEY, frappe.generate_hash(length=10))


def as_bool(v) -> bool:
	return bool(cint(v)) if not isinstance(v, bool) else v
