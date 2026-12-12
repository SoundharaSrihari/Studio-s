"""Advanced analytics: YoY / MoM / period-over-period growth, moving averages, top & bottom performers,
Pareto (80/20), contribution, margin trends, a sales forecast and anomaly detection.

Forecasts and anomalies are statistical ESTIMATES on the ledger data and are labelled as such in the UI.
All base series reuse the same filtered queries as the Sales / Purchase / Accounting sections.
"""

import math
import statistics

import frappe
from frappe import _
from frappe.utils import add_months, cint, flt, get_last_day, getdate

from bi_dashboard.api import accounting, purchase, sales
from bi_dashboard.api import queries as q
from bi_dashboard.api.common import bucket_label, bucketize, cached, can_read, parse_filters, pct_change

HISTORY_MONTHS = 24
FORECAST_MONTHS = 3
ANOMALY_Z = 2.5


@frappe.whitelist()
def get_insights(filters: dict | str | None = None, refresh: int | str | None = 0) -> dict:
	f = parse_filters(filters)
	return cached("insights", f, _build, refresh=cint(refresh))


def _build(f):
	out = {"currency": f.currency, "notes": []}
	# history ends with the last COMPLETE month up to To Date: future and in-progress months would
	# read as zero sales and drag the forecast and MoM/YoY figures down
	today_ = getdate()
	last_full = getdate(add_months(today_.replace(day=1), -1))
	hist_to = getdate(get_last_day(min(getdate(f.to_date), last_full)))
	hist_from = getdate(add_months(hist_to.replace(day=1), -(HISTORY_MONTHS - 1)))
	out["history_period"] = [hist_from, hist_to]
	can_sales, can_buy, can_gl = can_read("Sales Invoice"), can_read("Purchase Invoice"), can_read("GL Entry")

	monthly = {}
	if can_sales:
		monthly["sales"] = _monthly_net(sales._daily(f, hist_from, hist_to), hist_from, hist_to, f)
	if can_buy:
		monthly["purchase"] = _monthly_net(purchase._daily(f, hist_from, hist_to), hist_from, hist_to, f)
	if can_gl:
		monthly["pl"] = _monthly_pl(f, hist_from, hist_to)
	starts = [getdate(add_months(hist_from, i)) for i in range(HISTORY_MONTHS)]
	out["months"] = [bucket_label(s, "monthly") for s in starts]
	out["month_starts"] = [str(s) for s in starts]

	out["growth"] = _growth_table(f, can_sales, can_buy, can_gl)
	if "sales" in monthly:
		s = monthly["sales"]
		out["sales_monthly"] = {
			"values": s,
			"ma3": _moving_avg(s, 3),
			"ma6": _moving_avg(s, 6),
			"mom": [None] + [pct_change(s[i], s[i - 1]) for i in range(1, len(s))],
			"yoy": [None] * 12 + [pct_change(s[i], s[i - 12]) for i in range(12, len(s))],
		}
		out["forecast"] = _forecast(s, starts)
		out["pareto_customers"] = _pareto(sales._group(f, "p.customer", "max(p.customer_name)", 10_000)["rows"])
		out["pareto_items"] = _pareto(sales._group(f, "c.item_code", "max(c.item_name)", 10_000)["rows"])
		out["performers"] = _performers(f)
		out["anomalies"] = _anomalies("Sales", sales._daily(f, f.from_date, f.to_date))
	if "purchase" in monthly:
		out["purchase_monthly"] = monthly["purchase"]
		out["anomalies"] = out.get("anomalies", []) + _anomalies("Purchases", purchase._daily(f, f.from_date, f.to_date))
	if "pl" in monthly:
		out["margins"] = monthly["pl"]
		out["anomalies"] = out.get("anomalies", []) + _expense_anomalies(f)
	out["anomalies"] = sorted(out.get("anomalies", []), key=lambda a: -abs(a["z"] or 0))[:50]
	return out


# ---------------------------------------------------------------- series
def _monthly_net(daily_rows, hist_from, hist_to, f):
	_, gross = bucketize(daily_rows, hist_from, hist_to, "monthly", f.fy_start_month)
	_, ret = bucketize(daily_rows, hist_from, hist_to, "monthly", f.fy_start_month, value_key="r")
	return [flt(g + r, 2) for g, r in zip(gross, ret, strict=False)]


def _monthly_pl(f, hist_from, hist_to):
	g = frappe._dict(f, from_date=hist_from, to_date=hist_to, chart_to=hist_to, granularity="monthly")
	t = accounting._pl_trend(g)
	income, gross, net = t["income"], t["gross_profit"], t["net_profit"]
	return {
		"income": income,
		"expense": t["expense"],
		"gross_profit": gross,
		"net_profit": net,
		"gross_margin": [flt(gp / i * 100, 2) if i else None for gp, i in zip(gross, income, strict=False)],
		"net_margin": [flt(np / i * 100, 2) if i else None for np, i in zip(net, income, strict=False)],
	}


def _moving_avg(values, window):
	"""Trailing average; the first points average over the months available so far."""
	out = []
	for i in range(len(values)):
		chunk = values[max(0, i - window + 1) : i + 1]
		out.append(flt(sum(chunk) / len(chunk), 2))
	return out


# ---------------------------------------------------------------- growth
def _growth_table(f, can_sales, can_buy, can_gl):
	"""Each metric: current period vs previous period and vs same period last year."""
	from frappe.utils import add_years

	ly_from, ly_to = getdate(add_years(f.from_date, -1)), getdate(add_years(f.to_date, -1))
	periods = {"cur": (f.from_date, f.to_date), "prev": (f.prev_from, f.prev_to) if f.compare != "last_year" else None, "ly": (ly_from, ly_to)}
	if periods["prev"] is None:
		from bi_dashboard.api.common import comparison_period

		periods["prev"] = comparison_period(f.from_date, f.to_date, "previous_period")
	rows = []

	def add(label, fn, higher_is_better=True, fmt="currency"):
		vals = {k: fn(*v) for k, v in periods.items()}
		rows.append({
			"metric": label, "current": vals["cur"], "previous": vals["prev"], "last_year": vals["ly"],
			"pop": pct_change(vals["cur"], vals["prev"]), "yoy": pct_change(vals["cur"], vals["ly"]),
			"higher_is_better": higher_is_better, "format": fmt,
		})

	if can_sales:
		add(_("Net Sales"), lambda a, b: q.invoice_totals(f, "Sales Invoice", a, b).net)
		add(_("Sales Returns"), lambda a, b: 0.0 - q.invoice_totals(f, "Sales Invoice", a, b).returns, higher_is_better=False)
		add(_("Sales Invoices"), lambda a, b: q.invoice_totals(f, "Sales Invoice", a, b).invoices, fmt="int")
	if can_buy:
		add(_("Net Purchases"), lambda a, b: q.invoice_totals(f, "Purchase Invoice", a, b).net, higher_is_better=False)
	if can_gl:
		pl = {}

		def plv(a, b, key):
			if (a, b) not in pl:
				pl[(a, b)] = q.profit_and_loss(f, a, b)
			return pl[(a, b)][key]

		add(_("Income"), lambda a, b: plv(a, b, "income"))
		add(_("Expenses"), lambda a, b: plv(a, b, "expense"), higher_is_better=False)
		add(_("Gross Profit"), lambda a, b: plv(a, b, "gross_profit"))
		add(_("Net Profit"), lambda a, b: plv(a, b, "net_profit"))
		add(_("Gross Margin %"), lambda a, b: flt(plv(a, b, "gross_profit") / plv(a, b, "income") * 100, 2) if plv(a, b, "income") else None, fmt="percent")
		add(_("Net Margin %"), lambda a, b: flt(plv(a, b, "net_profit") / plv(a, b, "income") * 100, 2) if plv(a, b, "income") else None, fmt="percent")
	return {"rows": rows, "periods": {k: [str(v[0]), str(v[1])] for k, v in periods.items()}}


# ---------------------------------------------------------------- pareto / performers
def _pareto(rows):
	rows = [r for r in rows if r["name"] and flt(r["value"]) > 0]
	rows.sort(key=lambda r: -flt(r["value"]))
	total = sum(flt(r["value"]) for r in rows)
	out, running, cutoff = [], 0.0, None
	for i, r in enumerate(rows):
		running += flt(r["value"])
		cum = running / total * 100 if total else 0
		out.append({"name": r["name"], "label": r["label"], "value": flt(r["value"], 2),
			"share": flt(flt(r["value"]) / total * 100, 2) if total else 0, "cumulative": flt(cum, 2), "class": None})
		if cutoff is None and cum >= 80:
			cutoff = i + 1
	for i, r in enumerate(out):
		r["class"] = "A (top 80%)" if cutoff and i < cutoff else "B/C"
	return {
		"rows": out[:500],
		"total": flt(total, 2),
		"count": len(out),
		"count_80": cutoff or len(out),
		"pct_entities_80": flt((cutoff or len(out)) / len(out) * 100, 1) if out else None,
	}


def _performers(f):
	"""Top / bottom 5 customers & items by net sales, and biggest growers/decliners vs previous period."""
	cur_c = {r["name"]: r for r in sales._group(f, "p.customer", "max(p.customer_name)", 10_000)["rows"] if r["name"]}
	prev_f = frappe._dict(f, from_date=f.prev_from, to_date=f.prev_to)
	prev_c = {r["name"]: r["value"] for r in sales._group(prev_f, "p.customer", "max(p.customer_name)", 10_000)["rows"] if r["name"]}
	items = [r for r in sales._group(f, "c.item_code", "max(c.item_name)", 10_000)["rows"] if r["name"]]
	cust = list(cur_c.values())
	positive = lambda rows: [r for r in rows if r["value"] > 0]  # noqa: E731
	growth = []
	for name in set(cur_c) | set(prev_c):
		c, p = flt(cur_c.get(name, {}).get("value")), flt(prev_c.get(name))
		growth.append({"name": name, "label": cur_c.get(name, {}).get("label", name), "current": c, "previous": p,
			"change": flt(c - p, 2), "growth": pct_change(c, p)})
	growth.sort(key=lambda r: -r["change"])
	return {
		"top_customers": sorted(positive(cust), key=lambda r: -r["value"])[:5],
		"bottom_customers": sorted(positive(cust), key=lambda r: r["value"])[:5],
		"top_items": sorted(positive(items), key=lambda r: -r["value"])[:5],
		"bottom_items": sorted(positive(items), key=lambda r: r["value"])[:5],
		"growers": [g for g in growth if g["change"] > 0][:5],
		"decliners": sorted([g for g in growth if g["change"] < 0], key=lambda r: r["change"])[:5],
	}


# ---------------------------------------------------------------- forecast
def _forecast(values, starts):
	"""Holt's linear (double) exponential smoothing on monthly net sales; ±1.96·RMSE band.
	Needs at least 6 months since the first non-zero month."""
	first = next((i for i, v in enumerate(values) if v), None)
	labels = [bucket_label(getdate(add_months(starts[-1], i + 1)), "monthly") for i in range(FORECAST_MONTHS)]
	if first is None or len(values) - first < 6:
		return {"available": False, "labels": labels,
			"reason": _("Needs at least 6 months of sales history; found {0}.").format(0 if first is None else len(values) - first)}
	series = values[first:]
	best = None
	for alpha in (0.2, 0.4, 0.6, 0.8):
		for beta in (0.1, 0.2, 0.3):
			level, trend, errs = series[0], series[1] - series[0], []
			for y in series[1:]:
				pred = level + trend
				errs.append(y - pred)
				new_level = alpha * y + (1 - alpha) * (level + trend)
				trend = beta * (new_level - level) + (1 - beta) * trend
				level = new_level
			rmse = math.sqrt(sum(e * e for e in errs) / len(errs))
			if best is None or rmse < best[0]:
				best = (rmse, alpha, beta, level, trend)
	rmse, alpha, beta, level, trend = best
	fc = [flt(level + (h + 1) * trend, 2) for h in range(FORECAST_MONTHS)]
	return {
		"available": True,
		"labels": labels,
		"values": fc,
		"lower": [flt(v - 1.96 * rmse * math.sqrt(h + 1), 2) for h, v in enumerate(fc)],
		"upper": [flt(v + 1.96 * rmse * math.sqrt(h + 1), 2) for h, v in enumerate(fc)],
		"method": _("Holt linear exponential smoothing (α={0}, β={1}), fitted on {2} months; band = ±1.96 × RMSE × √h").format(alpha, beta, len(series)),
	}


# ---------------------------------------------------------------- anomalies
def _anomalies(metric, daily_rows):
	"""Days whose net value deviates > ANOMALY_Z robust z-scores (median / MAD) from the period's active days."""
	vals = [(r["d"], flt(r["v"]) + flt(r.get("r"))) for r in daily_rows]
	vals = [(d, v) for d, v in vals if v]
	if len(vals) < 10:
		return []
	nums = [v for _, v in vals]
	med = statistics.median(nums)
	mad = statistics.median([abs(v - med) for v in nums]) * 1.4826
	if not mad:
		return []
	out = []
	for d, v in vals:
		z = (v - med) / mad
		if abs(z) >= ANOMALY_Z:
			out.append({"date": str(d), "metric": metric, "value": flt(v, 2), "expected": flt(med, 2), "z": flt(z, 2),
				"direction": _("Spike") if z > 0 else _("Drop")})
	return out


def _expense_anomalies(f):
	"""Expense accounts whose spend in a month of the period is > ANOMALY_Z std-devs and ≥ 50% above
	their monthly average of the prior 12 months."""
	params = {"from_date": f.from_date, "to_date": f.to_date, "hist_from": add_months(f.from_date, -12)}
	cond = q.gl_conditions(f, params)
	rows = frappe.db.sql(
		f"""select g.account, date_format(g.posting_date, '%%Y-%%m') as ym,
			sum(g.debit - g.credit) as amount, max(g.posting_date >= %(from_date)s) as in_period
		from `tabGL Entry` g join `tabAccount` a on a.name = g.account
		where {cond} and a.root_type = 'Expense' and g.voucher_type != 'Period Closing Voucher'
			and g.posting_date between %(hist_from)s and %(to_date)s
		group by g.account, ym""",
		params,
		as_dict=True,
	)
	by_acc = {}
	for r in rows:
		by_acc.setdefault(r.account, {"hist": [], "cur": []})["cur" if r.in_period else "hist"].append(flt(r.amount))
	out = []
	for acc, d in by_acc.items():
		if len(d["hist"]) < 3 or not d["cur"]:
			continue
		mean, sd = statistics.mean(d["hist"]), statistics.pstdev(d["hist"])
		cur = max(d["cur"])
		if sd and (cur - mean) / sd >= ANOMALY_Z and cur >= mean * 1.5:  # big AND material jump, not steady growth
			out.append({"date": "", "metric": _("Expense: {0}").format(acc), "value": flt(cur, 2), "expected": flt(mean, 2),
				"z": flt((cur - mean) / sd, 2), "direction": _("Spike")})
	return out
