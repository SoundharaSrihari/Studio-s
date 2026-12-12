"""Purchase Analytics section (mirrors Sales Analytics; amounts are Purchase Invoice item base_net_amount)."""

import frappe
from frappe import _
from frappe.utils import cint, flt

from bi_dashboard.api import queries as q
from bi_dashboard.api.common import (
	auto_granularity,
	bucket_label,
	bucketize,
	cached,
	can_read,
	has_column,
	parse_filters,
	require_read,
)
from bi_dashboard.api.sales import _moving_avg, _top

ROW_LIMIT = 500
PI = "Purchase Invoice"
PO = "Purchase Order"


@frappe.whitelist()
def get_purchase_analytics(filters: dict | str | None = None, refresh: int | str | None = 0) -> dict:
	require_read(PI)
	f = parse_filters(filters)
	if not f.granularity:
		f.granularity = auto_granularity(f.from_date, f.to_date)
	return cached("purchase", f, _build, refresh=cint(refresh))


def _build(f):
	out = {"granularity": f.granularity, "currency": f.currency, "notes": []}
	out["trend"] = _trend(f)
	out["po_vs_pi"] = _po_vs_pi(f) if can_read(PO) else None
	out["by_supplier"] = _group(f, "p.supplier", "max(p.supplier_name)", 10)
	out["by_item"] = _group(f, "c.item_code", "max(c.item_name)", 10)
	out["by_item_group"] = _group(f, "c.item_group", None, 12)
	if has_column(PI, "branch"):
		out["by_branch"] = _group(f, "p.branch", None, 12)
	else:
		out["by_branch"] = None
		out["notes"].append(_("Branch is not an accounting dimension on Purchase Invoice, so the branch breakdown does not apply."))
	out["supplier_wise"] = _supplier_wise(f)
	out["item_wise"] = _item_wise(f)
	out["po_fulfillment"] = _po_fulfillment(f) if can_read(PO) else None
	out["supplier_aging"] = (
		{"buckets": ["0-30", "31-60", "61-90", "91-120", "121+"], "rows": q.aging_by_party(f, "Payable", f.to_date)[:ROW_LIMIT]}
		if can_read("Payment Ledger Entry")
		else None
	)
	out["price_trend"] = _price_trend(f)
	out["returns_cancellations"] = _returns_cancellations(f)
	return out


def _daily(f, from_date, to_date, parent=PI, date_field="posting_date"):
	params = {}
	cond = q.txn_conditions(f, parent, from_date, to_date, params)
	ret = "p.is_return" if parent == PI else "0"
	return frappe.db.sql(
		f"""select p.{date_field} as d,
			sum(case when {ret} = 0 then c.base_net_amount else 0 end) as v,
			sum(case when {ret} = 1 then c.base_net_amount else 0 end) as r
		from {q.item_join(parent)} where {cond} group by p.{date_field}""",
		params,
		as_dict=True,
	)


def _trend(f):
	cur, prev = _daily(f, f.from_date, f.to_date), _daily(f, f.prev_from, f.prev_to)
	g = (f.granularity, f.fy_start_month)
	starts, gross = bucketize(cur, f.from_date, f.chart_to, *g)
	_, returns = bucketize(cur, f.from_date, f.chart_to, *g, value_key="r")
	_, pg = bucketize(prev, f.prev_from, f.prev_to, *g)
	_, pr = bucketize(prev, f.prev_from, f.prev_to, *g, value_key="r")
	prev_net = ([a + b for a, b in zip(pg, pr, strict=False)] + [0.0] * len(starts))[: len(starts)]
	net = [flt(a + b, 2) for a, b in zip(gross, returns, strict=False)]
	return {
		"labels": [bucket_label(s, f.granularity) for s in starts],
		"starts": [str(s) for s in starts],
		"net": net,
		"gross": [flt(v, 2) for v in gross],
		"returns": [flt(-v, 2) for v in returns],
		"previous": [flt(v, 2) for v in prev_net],
		"moving_avg": _moving_avg(net, 3),
	}


def _po_vs_pi(f):
	po = _daily(f, f.from_date, f.to_date, PO, "transaction_date")
	pi = _daily(f, f.from_date, f.to_date)
	starts, po_v = bucketize(po, f.from_date, f.chart_to, f.granularity, f.fy_start_month)
	_, pi_v = bucketize(pi, f.from_date, f.chart_to, f.granularity, f.fy_start_month)
	_, pi_r = bucketize(pi, f.from_date, f.chart_to, f.granularity, f.fy_start_month, value_key="r")
	return {
		"labels": [bucket_label(s, f.granularity) for s in starts],
		"orders": [flt(v, 2) for v in po_v],
		"invoices": [flt(a + b, 2) for a, b in zip(pi_v, pi_r, strict=False)],
	}


def _group(f, key_expr, label_expr, limit):
	params = {}
	cond = q.txn_conditions(f, PI, f.from_date, f.to_date, params)
	label_sql = f", {label_expr} as label" if label_expr else ""
	rows = frappe.db.sql(
		f"""select {key_expr} as name{label_sql}, sum(c.base_net_amount) as value
		from {q.item_join(PI)} where {cond} group by {key_expr} order by value desc""",
		params,
		as_dict=True,
	)
	return _top(rows, limit)


def _supplier_wise(f):
	params = {}
	cond = q.txn_conditions(f, PI, f.from_date, f.to_date, params)
	rows = frappe.db.sql(
		f"""select p.supplier, max(p.supplier_name) as supplier_name, max(p.supplier_group) as supplier_group,
			count(distinct case when p.is_return = 0 then p.name end) as invoices,
			sum(case when p.is_return = 0 then c.base_net_amount else 0 end) as gross,
			sum(case when p.is_return = 1 then c.base_net_amount else 0 end) as returns,
			sum(c.base_net_amount) as net
		from {q.item_join(PI)} where {cond}
		group by p.supplier order by net desc limit {ROW_LIMIT}""",
		params,
		as_dict=True,
	)
	total = sum(flt(r.net) for r in rows)
	outstanding = {}
	if can_read("Payment Ledger Entry"):
		for r in q.party_outstanding(f, "Payable", f.to_date):
			outstanding[r.party] = outstanding.get(r.party, 0) + flt(r.outstanding)
	for r in rows:
		r.contribution = flt(r.net / total * 100, 2) if total else 0
		r.outstanding = flt(outstanding.get(r.supplier, 0), 2)
	return rows


def _item_wise(f):
	params = {}
	cond = q.txn_conditions(f, PI, f.from_date, f.to_date, params)
	rows = frappe.db.sql(
		f"""select c.item_code, max(c.item_name) as item_name, max(c.item_group) as item_group,
			sum(c.stock_qty) as qty, sum(c.base_net_amount) as net, count(distinct p.supplier) as suppliers
		from {q.item_join(PI)} where {cond}
		group by c.item_code order by net desc limit {ROW_LIMIT}""",
		params,
		as_dict=True,
	)
	total = sum(flt(r.net) for r in rows)
	for r in rows:
		r.avg_rate = flt(r.net / r.qty, 2) if flt(r.qty) else 0
		r.contribution = flt(r.net / total * 100, 2) if total else 0
	return rows


def _po_fulfillment(f):
	params = {}
	cond = q.txn_conditions(f, PO, f.from_date, f.to_date, params, item_level=False)
	return frappe.db.sql(
		f"""select p.name, p.supplier, p.supplier_name, p.transaction_date, p.schedule_date, p.status,
			p.base_net_total as amount, p.per_received, p.per_billed
		from `tabPurchase Order` p where {cond}
		order by p.transaction_date desc, p.name desc limit {ROW_LIMIT}""",
		params,
		as_dict=True,
	)


def _price_trend(f):
	"""Per item: first/last/min/max/average purchase rate (per stock UOM) in the period, non-return invoices."""
	params = {}
	cond = q.txn_conditions(f, PI, f.from_date, f.to_date, params)
	lines = frappe.db.sql(
		f"""select c.item_code, c.item_name, p.posting_date, p.name,
			c.base_net_amount / nullif(c.stock_qty, 0) as rate, c.stock_qty, c.base_net_amount
		from {q.item_join(PI)} where {cond} and p.is_return = 0 and c.stock_qty > 0
		order by p.posting_date, p.posting_time, p.name""",
		params,
		as_dict=True,
	)
	items = {}
	for ln in lines:
		it = items.setdefault(
			ln.item_code,
			frappe._dict(item_code=ln.item_code, item_name=ln.item_name, purchases=0, qty=0.0, value=0.0,
				first_rate=flt(ln.rate, 2), min_rate=flt(ln.rate, 2), max_rate=flt(ln.rate, 2)),
		)
		it.purchases += 1
		it.qty += flt(ln.stock_qty)
		it.value += flt(ln.base_net_amount)
		it.last_rate = flt(ln.rate, 2)
		it.min_rate = min(it.min_rate, flt(ln.rate, 2))
		it.max_rate = max(it.max_rate, flt(ln.rate, 2))
	rows = []
	for it in items.values():
		it.avg_rate = flt(it.value / it.qty, 2) if it.qty else 0
		it.change = flt((it.last_rate - it.first_rate) / it.first_rate * 100, 2) if it.first_rate else None
		it.value = flt(it.value, 2)
		rows.append(it)
	return sorted(rows, key=lambda r: -r.value)[:ROW_LIMIT]


def _returns_cancellations(f):
	rows = []
	params = {}
	cond = q.txn_conditions(f, PI, f.from_date, f.to_date, params, item_level=False)
	rows += frappe.db.sql(
		f"""select 'Return' as kind, '{PI}' as doctype, p.name, p.supplier, p.posting_date as date,
			p.base_net_total as amount, p.return_against as reference, p.status
		from `tabPurchase Invoice` p where {cond} and p.is_return = 1 limit {ROW_LIMIT}""",
		params,
		as_dict=True,
	)
	for dt in (PI, PO):
		if not can_read(dt):
			continue
		params = {}
		cond = q.txn_conditions(f, dt, f.from_date, f.to_date, params, item_level=False, docstatus=2)
		rows += frappe.db.sql(
			f"""select 'Cancelled' as kind, '{dt}' as doctype, p.name, p.supplier, p.{q.DATE_FIELD[dt]} as date,
				p.base_net_total as amount, p.amended_from as reference, p.status
			from `tab{dt}` p where {cond} limit {ROW_LIMIT}""",
			params,
			as_dict=True,
		)
	rows.sort(key=lambda r: (str(r.date), r.name), reverse=True)
	return rows[:ROW_LIMIT]
