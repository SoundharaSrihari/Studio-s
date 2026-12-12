"""Inventory Analytics section — all values from submitted Stock Ledger Entries (is_cancelled = 0).

Double counting: at company level, internal transfers (Stock Entry purposes in TRANSFER_PURPOSES) move
value between warehouses and net to zero, so they are excluded from inward/outward movement figures.
When a Warehouse filter is applied, transfers are real receipts/issues for those warehouses and are included.
Closing values always use every SLE, so they reconcile with Stock Balance.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, getdate

from bi_dashboard.api import queries as q
from bi_dashboard.api.common import (
	auto_granularity,
	bucket_label,
	bucketize,
	cached,
	can_read,
	in_clause,
	parse_filters,
	require_read,
)

ROW_LIMIT = 500
AGE_BUCKETS = ((0, 30), (31, 60), (61, 90), (91, 180), (181, None))


@frappe.whitelist()
def get_inventory_analytics(filters: dict | str | None = None, refresh: int | str | None = 0) -> dict:
	require_read("Stock Ledger Entry")
	f = parse_filters(filters)
	if not f.granularity:
		f.granularity = auto_granularity(f.from_date, f.to_date)
	return cached("inventory", f, _build, refresh=cint(refresh))


def _transfer_excl(f, params) -> tuple[str, str]:
	"""(join, condition) excluding internal transfers unless a warehouse filter is active."""
	if f.warehouse:
		return "", ""
	purposes = in_clause("se.purpose", list(q.TRANSFER_PURPOSES), params, "tp").replace(" and ", "", 1)
	return (
		" left join `tabStock Entry` se on se.name = sle.voucher_no and sle.voucher_type = 'Stock Entry'",
		f" and not (sle.voucher_type = 'Stock Entry' and {purposes})",
	)


def _build(f):
	f.risk_date = min(f.to_date, getdate())
	out = {"granularity": f.granularity, "currency": f.currency, "notes": []}
	if not f.warehouse:
		out["notes"].append(_("Internal transfers between warehouses are excluded from inward/outward movement (they net to zero for the company). Select a warehouse to include them."))
	positions = _positions(f, f.to_date)
	out["by_warehouse"] = _top_rows(positions, "warehouse", 12)
	out["by_item_group"] = _top_rows(positions, "item_group", 12)
	out["movement"] = _movement(f)
	out["warehouse_summary"] = _warehouse_summary(f)
	out["item_summary"] = _item_summary(f)
	out["turnover"] = _turnover(f)
	out["aging"] = _aging(f)
	out["slow_moving"] = _slow_moving(f)
	out["below_reorder"] = _below_reorder(f)
	out["batches"] = _batches(f) if can_read("Batch") else None
	out["serials"] = _serials(f) if can_read("Serial No") else None
	out["reconciliations"] = _reconciliations(f)
	out["ledger"] = _ledger(f)
	out["risk_date"] = f.risk_date
	return out


# ---------------------------------------------------------------- positions
def _positions(f, as_of):
	params = {"as_of": as_of}
	cond = q.sle_conditions(f, params)
	return frappe.db.sql(
		f"""select sle.item_code, sle.warehouse, i.item_name, i.item_group, i.stock_uom,
			sum(sle.qty_change) as qty, sum(sle.stock_value_difference) as value
		from {q.SLE_SRC} sle join `tabItem` i on i.name = sle.item_code
		where {cond} and sle.posting_date <= %(as_of)s
		group by sle.item_code, sle.warehouse""",
		params,
		as_dict=True,
	)


def _top_rows(positions, key, limit):
	agg = defaultdict(float)
	for p in positions:
		agg[p[key] or _("Not Set")] += flt(p.value)
	rows = sorted(({"name": k, "label": k, "value": flt(v, 2)} for k, v in agg.items() if abs(v) > 0.005), key=lambda r: -r["value"])
	top, rest = rows[:limit], sum(r["value"] for r in rows[limit:])
	if rest:
		top.append({"name": None, "label": _("Others"), "value": flt(rest, 2)})
	return {"rows": top, "total": flt(sum(agg.values()), 2)}


# ---------------------------------------------------------------- movement
def _movement(f):
	params = {"from_date": f.from_date, "to_date": f.to_date}
	cond = q.sle_conditions(f, params)
	join, excl = _transfer_excl(f, params)
	rows = frappe.db.sql(
		f"""select sle.posting_date as d,
			sum(case when sle.stock_value_difference > 0{excl} then sle.stock_value_difference else 0 end) as inward,
			sum(case when sle.stock_value_difference < 0{excl} then -sle.stock_value_difference else 0 end) as outward,
			sum(sle.stock_value_difference) as net
		from `tabStock Ledger Entry` sle{join}
		where {cond} and sle.posting_date between %(from_date)s and %(to_date)s
		group by sle.posting_date""",
		params,
		as_dict=True,
	)
	g = (f.granularity, f.fy_start_month)
	starts, inward = bucketize(rows, f.from_date, f.chart_to, *g, value_key="inward")
	_, outward = bucketize(rows, f.from_date, f.chart_to, *g, value_key="outward")
	_, net = bucketize(rows, f.from_date, f.chart_to, *g, value_key="net")
	closing, running = [], q.stock_position(f, add_days(f.from_date, -1)).value
	for n in net:
		running += n
		closing.append(flt(running, 2))
	return {
		"labels": [bucket_label(s, f.granularity) for s in starts],
		"starts": [str(s) for s in starts],
		"inward": [flt(v, 2) for v in inward],
		"outward": [flt(v, 2) for v in outward],
		"closing": closing,
	}


def _opening_in_out(f, group_fields: str, extra_select: str = ""):
	params = {"from_date": f.from_date, "to_date": f.to_date}
	cond = q.sle_conditions(f, params)
	return frappe.db.sql(
		f"""select {group_fields}{extra_select},
			sum(case when sle.posting_date < %(from_date)s then sle.qty_change else 0 end) as opening_qty,
			sum(case when sle.posting_date < %(from_date)s then sle.stock_value_difference else 0 end) as opening_value,
			sum(case when sle.posting_date >= %(from_date)s and sle.qty_change > 0 then sle.qty_change else 0 end) as in_qty,
			sum(case when sle.posting_date >= %(from_date)s and sle.qty_change < 0 then -sle.qty_change else 0 end) as out_qty,
			sum(case when sle.posting_date >= %(from_date)s and sle.stock_value_difference > 0 then sle.stock_value_difference else 0 end) as in_value,
			sum(case when sle.posting_date >= %(from_date)s and sle.stock_value_difference < 0 then -sle.stock_value_difference else 0 end) as out_value,
			sum(sle.qty_change) as closing_qty, sum(sle.stock_value_difference) as closing_value
		from {q.SLE_SRC} sle join `tabItem` i on i.name = sle.item_code
		where {cond} and sle.posting_date <= %(to_date)s
		group by {group_fields}
		order by closing_value desc limit {ROW_LIMIT}""",
		params,
		as_dict=True,
	)


def _round(rows):
	for r in rows:
		for k, v in list(r.items()):
			if isinstance(v, float):
				r[k] = flt(v, 3 if k.endswith("qty") else 2)
	return rows


def _warehouse_summary(f):
	rows = _opening_in_out(f, "sle.warehouse", ", count(distinct sle.item_code) as items")
	return _round(rows)


def _item_summary(f):
	rows = _opening_in_out(f, "sle.item_code, sle.warehouse", ", max(i.item_name) as item_name, max(i.item_group) as item_group, max(i.stock_uom) as uom")
	for r in rows:
		r.valuation_rate = flt(r.closing_value / r.closing_qty, 2) if flt(r.closing_qty) else None
	return _round(rows)


def _turnover(f):
	"""Per item: issued value in period (transfers excluded) ÷ average of opening & closing value."""
	params = {"from_date": f.from_date, "to_date": f.to_date}
	cond = q.sle_conditions(f, params)
	join, excl = _transfer_excl(f, params)
	rows = frappe.db.sql(
		f"""select sle.item_code, max(i.item_name) as item_name,
			sum(case when sle.posting_date < %(from_date)s then sle.stock_value_difference else 0 end) as opening_value,
			sum(sle.stock_value_difference) as closing_value,
			sum(case when sle.posting_date >= %(from_date)s and sle.actual_qty < 0 {excl} then -sle.stock_value_difference else 0 end) as issued_value
		from `tabStock Ledger Entry` sle join `tabItem` i on i.name = sle.item_code{join}
		where {cond} and sle.posting_date <= %(to_date)s
		group by sle.item_code""",
		params,
		as_dict=True,
	)
	days = date_diff(f.to_date, f.from_date) + 1
	for r in rows:
		avg = (flt(r.opening_value) + flt(r.closing_value)) / 2
		r.avg_value = flt(avg, 2)
		r.turnover = flt(r.issued_value / avg, 2) if avg > 0 else None
		r.days_of_stock = flt(days / r.turnover, 0) if r.turnover else None
	rows.sort(key=lambda r: -(flt(r.issued_value)))
	return _round(rows[:ROW_LIMIT])


# ---------------------------------------------------------------- aging / slow moving
def _aging(f):
	"""FIFO aging at the risk date: remaining qty is matched to the most recent receipts."""
	as_of = f.risk_date
	positions = [p for p in _positions(f, as_of) if flt(p.qty) > 0]
	positions.sort(key=lambda p: -flt(p.value))
	positions = positions[:ROW_LIMIT]
	if not positions:
		return {"buckets": [_bucket_name(b) for b in AGE_BUCKETS], "rows": []}
	params = {"as_of": as_of}
	cond = q.sle_conditions(f, params)
	receipts = defaultdict(list)
	for r in frappe.db.sql(
		f"""select sle.item_code, sle.warehouse, sle.posting_date, sle.actual_qty
		from `tabStock Ledger Entry` sle where {cond} and sle.posting_date <= %(as_of)s and sle.actual_qty > 0
		order by sle.posting_date desc, sle.posting_time desc, sle.creation desc""",
		params,
		as_dict=True,
	):
		receipts[(r.item_code, r.warehouse)].append(r)
	rows = []
	for p in positions:
		rate = flt(p.value) / flt(p.qty)
		remaining, age_qty = flt(p.qty), [0.0] * len(AGE_BUCKETS)
		oldest = None
		for rc in receipts.get((p.item_code, p.warehouse), []):
			take = min(remaining, flt(rc.actual_qty))
			age = (getdate(as_of) - getdate(rc.posting_date)).days
			age_qty[_bucket_index(age)] += take
			oldest = rc.posting_date
			remaining -= take
			if remaining <= 0:
				break
		if remaining > 0:  # stock with no traceable receipt (e.g. opening) -> oldest bucket
			age_qty[-1] += remaining
		row = frappe._dict(item_code=p.item_code, item_name=p.item_name, warehouse=p.warehouse,
			qty=flt(p.qty, 3), value=flt(p.value, 2), oldest_receipt=oldest,
			age_days=(getdate(as_of) - getdate(oldest)).days if oldest else None)
		for i, qty in enumerate(age_qty):
			row[f"b{i}"] = flt(qty * rate, 2)
		rows.append(row)
	return {"buckets": [_bucket_name(b) for b in AGE_BUCKETS], "rows": rows}


def _bucket_index(age):
	for i, (lo, hi) in enumerate(AGE_BUCKETS):
		if age >= lo and (hi is None or age <= hi):
			return i
	return 0


def _bucket_name(b):
	return f"{b[0]}-{b[1]}" if b[1] else f"{b[0]}+"


def _slow_moving(f):
	params = {"as_of": f.risk_date, "slow": add_days(f.risk_date, -90)}
	cond = q.sle_conditions(f, params)
	rows = frappe.db.sql(
		f"""select * from (
			select sle.item_code, max(i.item_name) as item_name, sle.warehouse,
				sum(sle.qty_change) as qty, sum(sle.stock_value_difference) as value,
				max(case when sle.actual_qty < 0 then sle.posting_date end) as last_out,
				max(case when sle.actual_qty > 0 then sle.posting_date end) as last_in
			from {q.SLE_SRC} sle join `tabItem` i on i.name = sle.item_code
			where {cond} and sle.posting_date <= %(as_of)s
			group by sle.item_code, sle.warehouse
		) t where t.qty > 0 and (t.last_out is null or t.last_out <= %(slow)s)
		order by t.value desc limit {ROW_LIMIT}""",
		params,
		as_dict=True,
	)
	for r in rows:
		ref = r.last_out or r.last_in
		r.idle_days = (getdate(f.risk_date) - getdate(ref)).days if ref else None
		r.category = _("Non-moving") if (r.idle_days or 0) > 180 else _("Slow-moving")
	return _round(rows)


def _below_reorder(f):
	params = {"company": f.company}
	cond = "w.company = %(company)s"
	cond += in_clause("b.item_code", f.item, params, "item")
	cond += in_clause("b.warehouse", f.warehouse_tree, params, "wh")
	cond += in_clause("i.item_group", f.item_group_tree, params, "ig")
	return frappe.db.sql(
		f"""select b.item_code, i.item_name, b.warehouse, b.actual_qty, b.projected_qty,
			r.warehouse_reorder_level as reorder_level, r.warehouse_reorder_qty as reorder_qty,
			r.warehouse_reorder_level - b.projected_qty as shortfall
		from `tabItem Reorder` r
		join `tabBin` b on b.item_code = r.parent and b.warehouse = r.warehouse
		join `tabWarehouse` w on w.name = b.warehouse join `tabItem` i on i.name = b.item_code
		where r.parenttype = 'Item' and {cond} and b.projected_qty < r.warehouse_reorder_level
		order by shortfall desc limit {ROW_LIMIT}""",
		params,
		as_dict=True,
	)


# ---------------------------------------------------------------- batch / serial / reconciliation / ledger
def _batches(f):
	params = {"as_of": f.risk_date}
	cond = "bt.disabled = 0 and bt.batch_qty > 0"
	cond += in_clause("bt.item", f.item, params, "item")
	cond += in_clause("i.item_group", f.item_group_tree, params, "ig")
	rows = frappe.db.sql(
		f"""select bt.name as batch, bt.item as item_code, i.item_name, bt.batch_qty as qty, bt.stock_uom as uom,
			bt.manufacturing_date, bt.expiry_date, datediff(bt.expiry_date, %(as_of)s) as days_to_expiry
		from `tabBatch` bt join `tabItem` i on i.name = bt.item
		where {cond} order by bt.expiry_date is null, bt.expiry_date limit {ROW_LIMIT}""",
		params,
		as_dict=True,
	)
	for r in rows:
		d = r.days_to_expiry
		r.status = _("No expiry") if d is None else _("Expired") if d < 0 else _("Expiring ≤30d") if d <= 30 else _("OK")
	return rows


def _serials(f):
	params = {"company": f.company}
	cond = "sn.company = %(company)s and sn.status = 'Active'"
	cond += in_clause("sn.item_code", f.item, params, "item")
	cond += in_clause("sn.warehouse", f.warehouse_tree, params, "wh")
	return frappe.db.sql(
		f"""select sn.item_code, max(sn.item_name) as item_name, sn.warehouse, count(*) as serials
		from `tabSerial No` sn where {cond} group by sn.item_code, sn.warehouse
		order by serials desc limit {ROW_LIMIT}""",
		params,
		as_dict=True,
	)


def _reconciliations(f):
	params = {"from_date": f.from_date, "to_date": f.to_date}
	cond = q.sle_conditions(f, params)
	rows = frappe.db.sql(
		f"""select sle.voucher_no as name, max(sle.posting_date) as posting_date, max(sr.purpose) as purpose,
			count(distinct sle.item_code) as items, sum(sle.qty_change) as qty_difference,
			sum(sle.stock_value_difference) as value_difference
		from {q.SLE_SRC} sle join `tabStock Reconciliation` sr on sr.name = sle.voucher_no
		where {cond} and sle.voucher_type = 'Stock Reconciliation'
			and sle.posting_date between %(from_date)s and %(to_date)s
		group by sle.voucher_no order by posting_date desc limit {ROW_LIMIT}""",
		params,
		as_dict=True,
	)
	return _round(rows)


def _ledger(f):
	params = {"from_date": f.from_date, "to_date": f.to_date}
	cond = q.sle_conditions(f, params)
	return _round(
		frappe.db.sql(
			f"""select sle.name, sle.posting_date, sle.item_code, sle.warehouse, sle.voucher_type, sle.voucher_no,
				sle.actual_qty, sle.qty_after_transaction, sle.valuation_rate, sle.stock_value_difference,
				sle.stock_value
			from `tabStock Ledger Entry` sle where {cond} and sle.posting_date between %(from_date)s and %(to_date)s
			order by sle.posting_date desc, sle.posting_time desc, sle.creation desc limit {ROW_LIMIT}""",
			params,
			as_dict=True,
		)
	)
