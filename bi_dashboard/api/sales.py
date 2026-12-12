"""Sales Analytics section."""

import frappe
from frappe import _
from frappe.utils import add_years, cint, flt, getdate

from bi_dashboard.api import queries as q
from bi_dashboard.api.common import (
	GRANULARITIES,
	auto_granularity,
	bucket_label,
	bucketize,
	cached,
	can_read,
	has_column,
	parse_filters,
	pct_change,
	require_read,
)

ROW_LIMIT = 500


@frappe.whitelist()
def get_sales_analytics(filters: dict | str | None = None, refresh: int | str | None = 0) -> dict:
	require_read("Sales Invoice")
	f = parse_filters(filters)
	if not f.granularity:
		f.granularity = auto_granularity(f.from_date, f.to_date)
	return cached("sales", f, _build, refresh=cint(refresh))


def _build(f):
	out = {"granularity": f.granularity, "currency": f.currency, "notes": []}
	out["trend"] = _trend(f)
	out["so_vs_si"] = _so_vs_si(f) if can_read("Sales Order") else None
	out["by_customer"] = _group(f, "p.customer", "max(p.customer_name)", limit=10)
	out["by_item"] = _group(f, "c.item_code", "max(c.item_name)", limit=10)
	out["by_item_group"] = _group(f, "c.item_group", None, limit=12)
	out["by_territory"] = _group(f, "p.territory", None, limit=12)
	out["by_sales_person"] = _by_sales_person(f)
	if has_column("Sales Invoice", "branch"):
		out["by_branch"] = _group(f, "p.branch", None, limit=12)
	else:
		out["by_branch"] = None
		out["notes"].append(_("Branch is not an accounting dimension on Sales Invoice, so branch breakdown and the Branch filter do not apply to sales."))
	out["customer_wise"] = _customer_wise(f)
	out["item_wise"] = _item_wise(f)
	out["sales_person_wise"] = _sales_person_table(f)
	out["monthly_comparison"] = _monthly_comparison(f)
	out["customer_aging"] = _customer_aging(f) if can_read("Payment Ledger Entry") or frappe.has_permission("GL Entry") else None
	out["so_fulfillment"] = _so_fulfillment(f) if can_read("Sales Order") else None
	out["returns_cancellations"] = _returns_cancellations(f)
	return out


def _daily(f, from_date, to_date):
	params = {}
	cond = q.txn_conditions(f, "Sales Invoice", from_date, to_date, params)
	return frappe.db.sql(
		f"""select p.posting_date as d,
			sum(case when p.is_return = 0 then c.base_net_amount else 0 end) as v,
			sum(case when p.is_return = 1 then c.base_net_amount else 0 end) as r
		from {q.item_join('Sales Invoice')} where {cond} group by p.posting_date""",
		params,
		as_dict=True,
	)


def _trend(f):
	cur = _daily(f, f.from_date, f.to_date)
	prev = _daily(f, f.prev_from, f.prev_to)
	starts, gross = bucketize(cur, f.from_date, f.chart_to, f.granularity, f.fy_start_month)
	_, returns = bucketize(cur, f.from_date, f.chart_to, f.granularity, f.fy_start_month, value_key="r")
	_, prev_gross = bucketize(prev, f.prev_from, f.prev_to, f.granularity, f.fy_start_month)
	_, prev_ret = bucketize(prev, f.prev_from, f.prev_to, f.granularity, f.fy_start_month, value_key="r")
	prev_net = [g + r for g, r in zip(prev_gross, prev_ret, strict=False)]
	prev_net = (prev_net + [0.0] * len(starts))[: len(starts)]
	net = [flt(g + r, 2) for g, r in zip(gross, returns, strict=False)]
	return {
		"labels": [bucket_label(s, f.granularity) for s in starts],
		"starts": [str(s) for s in starts],
		"net": net,
		"gross": [flt(v, 2) for v in gross],
		"returns": [flt(-v, 2) for v in returns],
		"previous": [flt(v, 2) for v in prev_net],
		"moving_avg": _moving_avg(net, 3),
	}


def _moving_avg(values, window):
	out = []
	for i in range(len(values)):
		chunk = values[max(0, i - window + 1) : i + 1]
		out.append(flt(sum(chunk) / len(chunk), 2))
	return out


def _so_vs_si(f):
	params = {}
	cond = q.txn_conditions(f, "Sales Order", f.from_date, f.to_date, params)
	so = frappe.db.sql(
		f"select p.transaction_date as d, sum(c.base_net_amount) as v from {q.item_join('Sales Order')} where {cond} group by p.transaction_date",
		params,
		as_dict=True,
	)
	si = _daily(f, f.from_date, f.to_date)
	starts, so_v = bucketize(so, f.from_date, f.chart_to, f.granularity, f.fy_start_month)
	_, si_v = bucketize(si, f.from_date, f.chart_to, f.granularity, f.fy_start_month)
	return {
		"labels": [bucket_label(s, f.granularity) for s in starts],
		"orders": [flt(v, 2) for v in so_v],
		"invoices": [flt(v, 2) for v in si_v],
	}


def _group(f, key_expr, label_expr, limit=10):
	"""Net sales (incl. returns) grouped by an expression; top `limit` plus 'Others'."""
	params = {}
	cond = q.txn_conditions(f, "Sales Invoice", f.from_date, f.to_date, params)
	label_sql = f", {label_expr} as label" if label_expr else ""
	rows = frappe.db.sql(
		f"""select {key_expr} as name{label_sql}, sum(c.base_net_amount) as value
		from {q.item_join('Sales Invoice')} where {cond}
		group by {key_expr} order by value desc""",
		params,
		as_dict=True,
	)
	return _top(rows, limit)


def _top(rows, limit):
	total = sum(flt(r.value) for r in rows)
	top = [
		{"name": r.name or _("Not Set"), "label": r.get("label") or r.name or _("Not Set"), "value": flt(r.value, 2)}
		for r in rows[:limit]
	]
	rest = sum(flt(r.value) for r in rows[limit:])
	if rest:
		top.append({"name": None, "label": _("Others"), "value": flt(rest, 2)})
	return {"rows": top, "total": flt(total, 2)}


def _by_sales_person(f):
	return _top(_sales_person_rows(f), 10)


def _sales_person_rows(f):
	params = {}
	cond = q.txn_conditions(f, "Sales Invoice", f.from_date, f.to_date, params)
	sp = ""
	if f.sales_person:
		from bi_dashboard.api.common import in_clause

		sp = in_clause("st.sales_person", f.sales_person_tree, params, "sp2")
	return frappe.db.sql(
		f"""select st.sales_person as name, sum(c.base_net_amount * st.allocated_percentage / 100) as value,
			count(distinct p.name) as invoices
		from {q.item_join('Sales Invoice')}
		join `tabSales Team` st on st.parent = p.name and st.parenttype = 'Sales Invoice'
		where {cond}{sp} group by st.sales_person order by value desc""",
		params,
		as_dict=True,
	)


def _customer_wise(f):
	params = {}
	cond = q.txn_conditions(f, "Sales Invoice", f.from_date, f.to_date, params)
	rows = frappe.db.sql(
		f"""select p.customer, max(p.customer_name) as customer_name, max(p.customer_group) as customer_group,
			max(p.territory) as territory,
			count(distinct case when p.is_return = 0 then p.name end) as invoices,
			sum(case when p.is_return = 0 then c.base_net_amount else 0 end) as gross,
			sum(case when p.is_return = 1 then c.base_net_amount else 0 end) as returns,
			sum(c.base_net_amount) as net
		from {q.item_join('Sales Invoice')} where {cond}
		group by p.customer order by net desc limit {ROW_LIMIT}""",
		params,
		as_dict=True,
	)
	total = sum(flt(r.net) for r in rows) or 0
	outstanding = {}
	if frappe.has_permission("Payment Ledger Entry", "read"):
		for r in q.party_outstanding(f, "Receivable", f.to_date):
			outstanding[r.party] = outstanding.get(r.party, 0) + flt(r.outstanding)
	for r in rows:
		r.contribution = flt(r.net / total * 100, 2) if total else 0
		r.outstanding = flt(outstanding.get(r.customer, 0), 2)
	return rows


def _item_wise(f):
	params = {}
	cond = q.txn_conditions(f, "Sales Invoice", f.from_date, f.to_date, params)
	rows = frappe.db.sql(
		f"""select c.item_code, max(c.item_name) as item_name, max(c.item_group) as item_group,
			sum(c.stock_qty) as qty, max(c.stock_uom) as uom, sum(c.base_net_amount) as net,
			count(distinct p.customer) as customers
		from {q.item_join('Sales Invoice')} where {cond}
		group by c.item_code order by net desc limit {ROW_LIMIT}""",
		params,
		as_dict=True,
	)
	total = sum(flt(r.net) for r in rows)
	for r in rows:
		r.avg_rate = flt(r.net / r.qty, 2) if flt(r.qty) else 0
		r.contribution = flt(r.net / total * 100, 2) if total else 0
	return rows


def _sales_person_table(f):
	rows = _sales_person_rows(f)
	total = sum(flt(r.value) for r in rows)
	return [
		{"sales_person": r.name, "invoices": r.invoices, "net": flt(r.value, 2),
		 "contribution": flt(r.value / total * 100, 2) if total else 0}
		for r in rows
	]


def _monthly_comparison(f):
	"""Each month of the selected range vs. the same month a year earlier."""
	cur = _daily(f, f.from_date, f.to_date)
	ly_from, ly_to = getdate(add_years(f.from_date, -1)), getdate(add_years(f.to_date, -1))
	prev = _daily(f, ly_from, ly_to)
	starts, cur_v = bucketize(cur, f.from_date, f.chart_to, "monthly", f.fy_start_month)
	_, cur_r = bucketize(cur, f.from_date, f.chart_to, "monthly", f.fy_start_month, value_key="r")
	_, prev_v = bucketize(prev, ly_from, ly_to, "monthly", f.fy_start_month)
	_, prev_r = bucketize(prev, ly_from, ly_to, "monthly", f.fy_start_month, value_key="r")
	rows = []
	for i, s in enumerate(starts):
		c = flt(cur_v[i] + cur_r[i], 2)
		p = flt((prev_v[i] + prev_r[i]) if i < len(prev_v) else 0, 2)
		rows.append({"month": bucket_label(s, "monthly"), "current": c, "last_year": p,
			"change": flt(c - p, 2), "growth": pct_change(c, p)})
	return rows


def _customer_aging(f):
	rows = q.aging_by_party(f, "Receivable", f.to_date)[:ROW_LIMIT]
	return {"buckets": ["0-30", "31-60", "61-90", "91-120", "121+"], "rows": rows}


def _so_fulfillment(f):
	params = {}
	cond = q.txn_conditions(f, "Sales Order", f.from_date, f.to_date, params, item_level=False)
	return frappe.db.sql(
		f"""select p.name, p.customer, p.customer_name, p.transaction_date, p.delivery_date, p.status,
			p.base_net_total as amount, p.per_delivered, p.per_billed
		from `tabSales Order` p where {cond}
		order by p.transaction_date desc, p.name desc limit {ROW_LIMIT}""",
		params,
		as_dict=True,
	)


def _returns_cancellations(f):
	rows = []
	params = {}
	cond = q.txn_conditions(f, "Sales Invoice", f.from_date, f.to_date, params, item_level=False)
	rows += frappe.db.sql(
		f"""select 'Return' as kind, 'Sales Invoice' as doctype, p.name, p.customer, p.posting_date as date,
			p.base_net_total as amount, p.return_against as reference, p.status
		from `tabSales Invoice` p where {cond} and p.is_return = 1 limit {ROW_LIMIT}""",
		params,
		as_dict=True,
	)
	for dt in ("Sales Invoice", "Sales Order"):
		if not can_read(dt):
			continue
		params = {}
		cond = q.txn_conditions(f, dt, f.from_date, f.to_date, params, item_level=False, docstatus=2)
		date_field = q.DATE_FIELD[dt]
		rows += frappe.db.sql(
			f"""select 'Cancelled' as kind, '{dt}' as doctype, p.name, p.customer, p.{date_field} as date,
				p.base_net_total as amount, p.amended_from as reference, p.status
			from `tab{dt}` p where {cond} limit {ROW_LIMIT}""",
			params,
			as_dict=True,
		)
	rows.sort(key=lambda r: (str(r.date), r.name), reverse=True)
	return rows[:ROW_LIMIT]
