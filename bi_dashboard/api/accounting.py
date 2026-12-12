"""Accounting Analytics section — submitted GL Entries (is_cancelled = 0), default/blank finance book,
cost center / project / dimension filters; P&L figures exclude Period Closing Vouchers like the
Profit and Loss Statement, balance-sheet figures include every entry up to To Date like the Balance Sheet."""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt

from bi_dashboard.api import queries as q
from bi_dashboard.api.common import (
	auto_granularity,
	bucket_label,
	bucketize,
	cached,
	can_read,
	parse_filters,
	require_read,
)
from bi_dashboard.api.sales import _top

ROW_LIMIT = 500


@frappe.whitelist()
def get_accounting_analytics(filters: dict | str | None = None, refresh: int | str | None = 0) -> dict:
	require_read("GL Entry")
	f = parse_filters(filters)
	if not f.granularity:
		f.granularity = auto_granularity(f.from_date, f.to_date)
	return cached("accounting", f, _build, refresh=cint(refresh))


def _build(f):
	out = {"granularity": f.granularity, "currency": f.currency, "notes": []}
	out["pl_trend"] = _pl_trend(f)
	out["ar_ap"] = _ar_ap_trend(f) if can_read("Payment Ledger Entry") else None
	out["cash_flow"] = _cash_flow_trend(f)
	accounts = _pl_by_account(f)
	out["revenue_by_account"] = _top([frappe._dict(name=a.account, label=a.account_name, value=a.amount) for a in accounts if a.root_type == "Income"], 10)
	out["expense_by_account"] = _top([frappe._dict(name=a.account, label=a.account_name, value=a.amount) for a in accounts if a.root_type == "Expense"], 10)
	out["profit_and_loss"] = accounts
	out["cost_center"] = _cost_center_profitability(f)
	out["balance_sheet"] = _balance_sheet(f)
	out["cash_accounts"] = _cash_accounts(f)
	out["gl_summary"] = _gl_summary(f)
	buckets = ["0-30", "31-60", "61-90", "91-120", "121+"]
	if can_read("Payment Ledger Entry"):
		out["ar_aging"] = {"buckets": buckets, "rows": q.aging_by_party(f, "Receivable", f.to_date)[:ROW_LIMIT]}
		out["ap_aging"] = {"buckets": buckets, "rows": q.aging_by_party(f, "Payable", f.to_date)[:ROW_LIMIT]}
	return out


def _gl(f, params):
	return q.gl_conditions(f, params)


# ---------------------------------------------------------------- trends
def _pl_trend(f):
	params = {"from_date": f.from_date, "to_date": f.to_date}
	cond = _gl(f, params)
	rows = frappe.db.sql(
		f"""select g.posting_date as d,
			sum(case when a.root_type = 'Income' then g.credit - g.debit else 0 end) as income,
			sum(case when a.root_type = 'Expense' then g.debit - g.credit else 0 end) as expense,
			sum(case when a.account_type = 'Cost of Goods Sold' then g.debit - g.credit else 0 end) as cogs
		from `tabGL Entry` g join `tabAccount` a on a.name = g.account
		where {cond} and g.posting_date between %(from_date)s and %(to_date)s
			and a.root_type in ('Income', 'Expense') and g.voucher_type != 'Period Closing Voucher'
		group by g.posting_date""",
		params,
		as_dict=True,
	)
	g = (f.granularity, f.fy_start_month)
	starts, income = bucketize(rows, f.from_date, f.chart_to, *g, value_key="income")
	_, expense = bucketize(rows, f.from_date, f.chart_to, *g, value_key="expense")
	_, cogs = bucketize(rows, f.from_date, f.chart_to, *g, value_key="cogs")
	return {
		"labels": [bucket_label(s, f.granularity) for s in starts],
		"starts": [str(s) for s in starts],
		"income": [flt(v, 2) for v in income],
		"expense": [flt(v, 2) for v in expense],
		"gross_profit": [flt(i - c, 2) for i, c in zip(income, cogs, strict=False)],
		"net_profit": [flt(i - e, 2) for i, e in zip(income, expense, strict=False)],
	}


def _ar_ap_trend(f):
	"""Receivable and payable balance at the end of each period (Payment Ledger, as AR/AP reports)."""
	out = {}
	for account_type, key in (("Receivable", "receivable"), ("Payable", "payable")):
		party_type = "Customer" if account_type == "Receivable" else "Supplier"
		params = {"company": f.company, "at": account_type, "pt": party_type, "from_date": f.from_date, "to_date": f.to_date}
		cond = "company = %(company)s and account_type = %(at)s and party_type = %(pt)s and delinked = 0"
		cond += q.in_clause("party", f.customer if party_type == "Customer" else f.supplier, params, "party")
		cond += q.restrict("party", party_type, params, "r_party")
		cond += q.in_clause("cost_center", f.cost_center_tree, params, "cc")
		opening = flt(frappe.db.sql(f"select coalesce(sum(amount), 0) from `tabPayment Ledger Entry` where {cond} and posting_date < %(from_date)s", params)[0][0])
		rows = frappe.db.sql(
			f"""select posting_date as d, sum(amount) as v from `tabPayment Ledger Entry`
			where {cond} and posting_date between %(from_date)s and %(to_date)s group by posting_date""",
			params,
			as_dict=True,
		)
		starts, change = bucketize(rows, f.from_date, f.chart_to, f.granularity, f.fy_start_month)
		running, series = opening, []
		for c in change:
			running += c
			series.append(flt(running, 2))
		out[key] = series
		out["labels"] = [bucket_label(s, f.granularity) for s in starts]
	return out


def _cash_flow_trend(f):
	params = {"from_date": f.from_date, "to_date": f.to_date}
	cond = _gl(f, params)
	base = f"""from `tabGL Entry` g join `tabAccount` a on a.name = g.account
		where {cond} and a.account_type in ('Bank', 'Cash')"""
	opening = flt(frappe.db.sql(f"select coalesce(sum(g.debit - g.credit), 0) {base} and g.posting_date < %(from_date)s", params)[0][0])
	rows = frappe.db.sql(
		f"""select g.posting_date as d, sum(g.debit) as inflow, sum(g.credit) as outflow
		{base} and g.posting_date between %(from_date)s and %(to_date)s group by g.posting_date""",
		params,
		as_dict=True,
	)
	g = (f.granularity, f.fy_start_month)
	starts, inflow = bucketize(rows, f.from_date, f.chart_to, *g, value_key="inflow")
	_, outflow = bucketize(rows, f.from_date, f.chart_to, *g, value_key="outflow")
	running, closing = opening, []
	for i, o in zip(inflow, outflow, strict=False):
		running += i - o
		closing.append(flt(running, 2))
	return {
		"labels": [bucket_label(s, f.granularity) for s in starts],
		"inflow": [flt(v, 2) for v in inflow],
		"outflow": [flt(-v, 2) for v in outflow],
		"net": [flt(i - o, 2) for i, o in zip(inflow, outflow, strict=False)],
		"closing": closing,
		"opening": flt(opening, 2),
	}


# ---------------------------------------------------------------- tables
def _pl_by_account(f):
	params = {"from_date": f.from_date, "to_date": f.to_date}
	cond = _gl(f, params)
	rows = frappe.db.sql(
		f"""select g.account, max(a.account_name) as account_name, max(a.parent_account) as parent_account,
			max(a.root_type) as root_type, max(a.account_type) as account_type,
			sum(case when a.root_type = 'Income' then g.credit - g.debit else g.debit - g.credit end) as amount
		from `tabGL Entry` g join `tabAccount` a on a.name = g.account
		where {cond} and g.posting_date between %(from_date)s and %(to_date)s
			and a.root_type in ('Income', 'Expense') and g.voucher_type != 'Period Closing Voucher'
		group by g.account having abs(amount) > 0.005 order by max(a.root_type) desc, amount desc""",
		params,
		as_dict=True,
	)
	income = sum(flt(r.amount) for r in rows if r.root_type == "Income")
	for r in rows:
		r.amount = flt(r.amount, 2)
		r.pct_of_income = flt(r.amount / income * 100, 2) if income else None
	return rows


def _cost_center_profitability(f):
	params = {"from_date": f.from_date, "to_date": f.to_date}
	cond = _gl(f, params)
	rows = frappe.db.sql(
		f"""select ifnull(g.cost_center, '') as cost_center,
			sum(case when a.root_type = 'Income' then g.credit - g.debit else 0 end) as income,
			sum(case when a.root_type = 'Expense' then g.debit - g.credit else 0 end) as expense
		from `tabGL Entry` g join `tabAccount` a on a.name = g.account
		where {cond} and g.posting_date between %(from_date)s and %(to_date)s
			and a.root_type in ('Income', 'Expense') and g.voucher_type != 'Period Closing Voucher'
		group by g.cost_center""",
		params,
		as_dict=True,
	)
	for r in rows:
		r.cost_center = r.cost_center or _("Not Set")
		r.income, r.expense = flt(r.income, 2), flt(r.expense, 2)
		r.profit = flt(r.income - r.expense, 2)
		r.margin = flt(r.profit / r.income * 100, 2) if r.income else None
	return sorted(rows, key=lambda r: -r.profit)


def _balance_sheet(f):
	"""Account balances at To Date + provisional (unclosed) profit; `difference` should be 0."""
	params = {"to_date": f.to_date}
	cond = _gl(f, params)
	rows = frappe.db.sql(
		f"""select g.account, max(a.account_name) as account_name, max(a.root_type) as root_type,
			max(a.account_type) as account_type, sum(g.debit - g.credit) as dr_balance
		from `tabGL Entry` g join `tabAccount` a on a.name = g.account
		where {cond} and g.posting_date <= %(to_date)s
		group by g.account""",
		params,
		as_dict=True,
	)
	totals = defaultdict(float)
	accounts = []
	for r in rows:
		if r.root_type in ("Income", "Expense"):
			totals["provisional_profit"] += -flt(r.dr_balance)
			continue
		balance = flt(r.dr_balance) if r.root_type == "Asset" else -flt(r.dr_balance)
		totals[r.root_type] += balance
		if abs(balance) > 0.005:
			accounts.append(frappe._dict(account=r.account, account_name=r.account_name, root_type=r.root_type,
				account_type=r.account_type, balance=flt(balance, 2)))
	summary = {
		"assets": flt(totals["Asset"], 2),
		"liabilities": flt(totals["Liability"], 2),
		"equity": flt(totals["Equity"], 2),
		"provisional_profit": flt(totals["provisional_profit"], 2),
	}
	summary["difference"] = flt(summary["assets"] - summary["liabilities"] - summary["equity"] - summary["provisional_profit"], 2)
	order = {"Asset": 0, "Liability": 1, "Equity": 2}
	accounts.sort(key=lambda r: (order.get(r.root_type, 9), -abs(r.balance)))
	return {"summary": summary, "accounts": accounts[:ROW_LIMIT]}


def _cash_accounts(f):
	params = {"from_date": f.from_date, "to_date": f.to_date}
	cond = _gl(f, params)
	rows = frappe.db.sql(
		f"""select g.account, max(a.account_type) as account_type,
			sum(case when g.posting_date < %(from_date)s then g.debit - g.credit else 0 end) as opening,
			sum(case when g.posting_date >= %(from_date)s then g.debit else 0 end) as inflow,
			sum(case when g.posting_date >= %(from_date)s then g.credit else 0 end) as outflow,
			sum(g.debit - g.credit) as closing
		from `tabGL Entry` g join `tabAccount` a on a.name = g.account
		where {cond} and g.posting_date <= %(to_date)s and a.account_type in ('Bank', 'Cash')
		group by g.account order by closing desc""",
		params,
		as_dict=True,
	)
	for r in rows:
		for k in ("opening", "inflow", "outflow", "closing"):
			r[k] = flt(r[k], 2)
	return rows


def _gl_summary(f):
	params = {"from_date": f.from_date, "to_date": f.to_date}
	cond = _gl(f, params)
	rows = frappe.db.sql(
		f"""select g.voucher_type, count(*) as entries, count(distinct g.voucher_no) as vouchers,
			sum(g.debit) as debit, sum(g.credit) as credit
		from `tabGL Entry` g where {cond} and g.posting_date between %(from_date)s and %(to_date)s
		group by g.voucher_type order by debit desc""",
		params,
		as_dict=True,
	)
	for r in rows:
		r.debit, r.credit = flt(r.debit, 2), flt(r.credit, 2)
	return rows
