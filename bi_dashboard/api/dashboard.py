"""Whitelisted endpoints for the BI Dashboard page."""

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate

from bi_dashboard.api import queries as q
from bi_dashboard.api.common import (
	GRANULARITIES,
	MULTI_FILTERS,
	auto_granularity,
	cached,
	can_read,
	get_allowed_companies,
	get_fiscal_year_dates,
	has_column,
	parse_filters,
	pct_change,
	period_label,
)

KPI_GROUPS = ("sales", "purchase", "inventory", "accounting")


def _report_permitted(name: str) -> bool:
	if frappe.flags.bi_report_perm is None:
		frappe.flags.bi_report_perm = {}
	cache = frappe.flags.bi_report_perm
	if name not in cache:
		cache[name] = bool(frappe.db.exists("Report", name)) and frappe.get_cached_doc("Report", name).is_permitted()
	return cache[name]


def _single(values):
	return values[0] if values and len(values) == 1 else None


def _route(report, filters):
	return {"type": "query-report", "name": report, "filters": {k: v for k, v in filters.items() if v not in (None, "", [])}}


def _card(key, label, value, previous=None, fmt="currency", tooltip="", route=None, higher_is_better=True, sub=None, compare=True):
	return {
		"key": key,
		"label": label,
		"value": value,
		"previous": previous if compare else None,
		"change_pct": pct_change(value, previous) if compare and previous is not None else None,
		"format": fmt,
		"tooltip": tooltip,
		"route": route,
		"higher_is_better": higher_is_better,
		"sub": sub,
	}


def _denied(key, label, report):
	return {"key": key, "label": label, "denied": True, "tooltip": _("Needs permission for {0}").format(report)}


# ---------------------------------------------------------------- filter metadata
@frappe.whitelist()
def get_filter_meta(company: str | None = None) -> dict:
	companies = get_allowed_companies()
	if not companies:
		frappe.throw(_("You do not have access to any Company"), frappe.PermissionError)
	if company not in companies:
		default = frappe.defaults.get_user_default("Company")
		company = default if default in companies else companies[0]
	fy = get_fiscal_year_dates(company)
	return {
		"companies": companies,
		"company": company,
		"currency": frappe.get_cached_value("Company", company, "default_currency"),
		"fiscal_year": fy.name if fy else None,
		"from_date": fy.from_date if fy else None,
		"to_date": fy.to_date if fy else None,
		"today": getdate(),
		"filters": {k: {"doctype": dt, "available": can_read(dt)} for k, dt in MULTI_FILTERS.items()},
		"branch_dimension": any(
			has_column(dt, "branch") for dt in ("Sales Invoice", "Purchase Invoice", "GL Entry")
		),
		"granularities": GRANULARITIES,
	}


@frappe.whitelist()
def get_fiscal_year(fiscal_year: str) -> dict:
	if not frappe.db.exists("Fiscal Year", fiscal_year):
		frappe.throw(_("Invalid Fiscal Year"))
	fy = frappe.db.get_value("Fiscal Year", fiscal_year, ["year_start_date", "year_end_date"], as_dict=True)
	return {"from_date": fy.year_start_date, "to_date": fy.year_end_date}


# ---------------------------------------------------------------- KPIs
@frappe.whitelist()
def get_kpis(filters: dict | str | None = None, group: str = "sales", refresh: int | str | None = 0) -> dict:
	if group not in KPI_GROUPS:
		frappe.throw(_("Invalid KPI group"))
	f = parse_filters(filters)
	return cached("kpi_" + group, f, globals()["_kpi_" + group], refresh=cint(refresh))


def _period_meta(f):
	return {
		"period": period_label(f.from_date, f.to_date),
		"compare_period": period_label(f.prev_from, f.prev_to),
		"currency": f.currency,
	}


def _kpi_sales(f):
	cards = []
	if _report_permitted("Sales Register"):
		cur = q.invoice_totals(f, "Sales Invoice", f.from_date, f.to_date)
		prev = q.invoice_totals(f, "Sales Invoice", f.prev_from, f.prev_to)
		rf = {"company": f.company, "from_date": f.from_date, "to_date": f.to_date, "customer": _single(f.customer)}
		cards += [
			_card("total_sales", _("Total Sales"), cur.gross, prev.gross,
				tooltip=_("Sum of Net Amount (company currency, before tax) on submitted, non-return Sales Invoice items in the period."),
				route=_route("Sales Register", rf)),
			_card("net_sales", _("Net Sales"), cur.net, prev.net,
				tooltip=_("Total Sales minus Sales Returns (credit notes) in the period. Matches Item-wise Sales Register Amount total."),
				route=_route("Item-wise Sales Register", rf), sub={"label": _("Returns"), "value": cur.returns}),
			_card("sales_growth", _("Sales Growth"), pct_change(cur.net, prev.net), fmt="percent", compare=False,
				tooltip=_("(Net Sales − Net Sales of comparison period) ÷ |comparison Net Sales| × 100. Blank when the comparison period has no sales."),
				route=_route("Sales Analytics", {"company": f.company, "from_date": f.from_date, "to_date": f.to_date, "tree_type": "Customer", "value_quantity": "Value", "range": "Monthly"}),
				sub={"label": _("Prev. net"), "value": prev.net}),
			_card("avg_order_value", _("Average Order Value"),
				flt(cur.gross / cur.invoices, 2) if cur.invoices else 0,
				flt(prev.gross / prev.invoices, 2) if prev.invoices else 0,
				tooltip=_("Total Sales ÷ number of submitted, non-return Sales Invoices."),
				route=_route("Sales Register", rf), sub={"label": _("Invoices"), "value": cur.invoices, "format": "int"}),
		]
	else:
		cards.append(_denied("total_sales", _("Total Sales"), "Sales Register"))

	if can_read("Sales Order"):
		cards.append(_card("sales_order_value", _("Sales Order Value"),
			q.order_value(f, "Sales Order", f.from_date, f.to_date),
			q.order_value(f, "Sales Order", f.prev_from, f.prev_to),
			tooltip=_("Sum of Net Amount on submitted Sales Order items by transaction date (includes closed/completed orders)."),
			route=_route("Sales Order Analysis", {"company": f.company, "from_date": f.from_date, "to_date": f.to_date})))

	if _report_permitted("Accounts Receivable"):
		cur = q.outstanding_summary(f, "Receivable", f.to_date)
		prev = q.outstanding_summary(f, "Receivable", f.prev_to)
		rf = {"company": f.company, "report_date": f.to_date, "party_type": "Customer", "party": f.customer}
		cards += [
			_card("outstanding_receivables", _("Outstanding Receivables"), cur.total, prev.total, higher_is_better=False,
				tooltip=_("Payment Ledger balance of customer receivable accounts as on To Date (unpaid invoices minus unallocated advances). Matches Accounts Receivable total."),
				route=_route("Accounts Receivable", rf)),
			_card("overdue_receivables", _("Overdue Receivables"), cur.overdue, prev.overdue, higher_is_better=False,
				tooltip=_("Outstanding on customer invoices whose Due Date is before To Date."),
				route=_route("Accounts Receivable", rf)),
		]
	return {"cards": cards, **_period_meta(f)}


def _kpi_purchase(f):
	cards = []
	if _report_permitted("Purchase Register"):
		cur = q.invoice_totals(f, "Purchase Invoice", f.from_date, f.to_date)
		prev = q.invoice_totals(f, "Purchase Invoice", f.prev_from, f.prev_to)
		rf = {"company": f.company, "from_date": f.from_date, "to_date": f.to_date, "supplier": _single(f.supplier)}
		cards += [
			_card("total_purchase", _("Total Purchase"), cur.net, prev.net, higher_is_better=False,
				tooltip=_("Net Amount (before tax) on submitted Purchase Invoice items in the period, net of debit notes/returns."),
				route=_route("Purchase Register", rf), sub={"label": _("Returns"), "value": cur.returns}),
			_card("purchase_growth", _("Purchase Growth"), pct_change(cur.net, prev.net), fmt="percent", compare=False,
				higher_is_better=False,
				tooltip=_("(Total Purchase − comparison Total Purchase) ÷ |comparison| × 100."),
				route=_route("Purchase Register", rf), sub={"label": _("Prev."), "value": prev.net}),
		]
	else:
		cards.append(_denied("total_purchase", _("Total Purchase"), "Purchase Register"))
	if can_read("Purchase Order"):
		cards.append(_card("purchase_order_value", _("Purchase Order Value"),
			q.order_value(f, "Purchase Order", f.from_date, f.to_date),
			q.order_value(f, "Purchase Order", f.prev_from, f.prev_to), higher_is_better=False,
			tooltip=_("Net Amount on submitted Purchase Order items by transaction date."),
			route=_route("Purchase Order Analysis", {"company": f.company, "from_date": f.from_date, "to_date": f.to_date})))
	if _report_permitted("Accounts Payable"):
		cur = q.outstanding_summary(f, "Payable", f.to_date)
		prev = q.outstanding_summary(f, "Payable", f.prev_to)
		rf = {"company": f.company, "report_date": f.to_date, "party_type": "Supplier", "party": f.supplier}
		cards += [
			_card("outstanding_payables", _("Outstanding Payables"), cur.total, prev.total, higher_is_better=False,
				tooltip=_("Payment Ledger balance of supplier payable accounts as on To Date. Matches Accounts Payable total."),
				route=_route("Accounts Payable", rf)),
			_card("overdue_payables", _("Overdue Payables"), cur.overdue, prev.overdue, higher_is_better=False,
				tooltip=_("Outstanding on supplier invoices whose Due Date is before To Date."),
				route=_route("Accounts Payable", rf)),
		]
	return {"cards": cards, **_period_meta(f)}


def _kpi_inventory(f):
	if not _report_permitted("Stock Balance"):
		return {"cards": [_denied("stock_value", _("Total Stock Value"), "Stock Balance")], **_period_meta(f)}
	cur, prev = q.stock_position(f, f.to_date), q.stock_position(f, f.prev_to)
	opening = q.stock_position(f, frappe.utils.add_days(f.from_date, -1))
	consumed = q.stock_consumption(f, f.from_date, f.to_date)
	avg_inv = (opening.value + cur.value) / 2
	turnover = flt(consumed / avg_inv, 2) if avg_inv else None
	# risk measures are point-in-time: never evaluate them at a future date
	risk_date = min(f.to_date, getdate())
	slow = q.slow_moving(f, risk_date)
	expiry = q.expiry_risk(f, risk_date)
	sb = {"company": f.company, "from_date": f.from_date, "to_date": f.to_date,
		"item_code": f.item, "warehouse": f.warehouse, "item_group": _single(f.item_group)}
	return {
		"cards": [
			_card("stock_value", _("Total Stock Value"), cur.value, prev.value,
				tooltip=_("Sum of Stock Ledger stock value difference up to To Date (cancelled entries excluded). Matches Stock Balance closing value."),
				route=_route("Stock Balance", sb)),
			_card("stock_qty", _("Stock Qty"), cur.qty, prev.qty, fmt="float",
				tooltip=_("Sum of Stock Ledger actual qty up to To Date, in each item's stock UOM (mixed UOMs are added as-is)."),
				route=_route("Stock Balance", sb)),
			_card("inventory_turnover", _("Inventory Turnover"), turnover, fmt="ratio", compare=False,
				tooltip=_("Estimate: value of stock issued/sold in the period (internal transfers excluded) ÷ average of opening and closing stock value. Not annualised."),
				route=_route("Stock Balance", sb), sub={"label": _("Issued value"), "value": consumed}),
			_card("slow_moving_value", _("Slow-Moving Stock Value"), slow.value, fmt="currency", compare=False,
				higher_is_better=False,
				tooltip=_("Value on hand at To Date (or today, if To Date is in the future) for item–warehouse positions with no outward movement in the 90 days before that date."),
				route=_route("Stock Ageing", {"company": f.company, "to_date": f.to_date, "range": "30, 60, 90"}),
				sub={"label": _("Positions"), "value": slow.positions, "format": "int"}),
			_card("below_reorder", _("Below Reorder Level"), q.below_reorder(f), fmt="int", compare=False,
				higher_is_better=False,
				tooltip=_("Current count of item–warehouse bins whose projected qty is below the Item's warehouse reorder level (live snapshot, not period-based)."),
				route=_route("Stock Projected Qty", {"company": f.company})),
			_card("expiry_risk", _("Stock Expiry Risk"), expiry.value, fmt="currency", compare=False,
				higher_is_better=False,
				tooltip=_("Value of batches with balance qty that are expired or expire within 30 days of To Date or today, whichever is earlier (qty × average valuation rate)."),
				route=_route("Batch Item Expiry Status", {"from_date": f.from_date, "to_date": f.to_date}),
				sub={"label": _("Batches"), "value": expiry.batches, "format": "int"}),
		],
		**_period_meta(f),
	}


def _financial_statement_filters(f):
	"""Filters for P&L / Balance Sheet / Cash Flow. A whole fiscal year uses 'Fiscal Year' mode
	(opening the report in 'Date Range' mode makes it run once before the dates are applied)."""
	base = {"company": f.company, "periodicity": "Yearly", "cost_center": f.cost_center, "project": f.project}
	fy = f.fiscal_year and frappe.db.get_value(
		"Fiscal Year", f.fiscal_year, ["year_start_date", "year_end_date"], as_dict=True
	)
	if fy and getdate(fy.year_start_date) == f.from_date and getdate(fy.year_end_date) == f.to_date:
		return {**base, "filter_based_on": "Fiscal Year", "from_fiscal_year": f.fiscal_year, "to_fiscal_year": f.fiscal_year}
	return {**base, "filter_based_on": "Date Range", "period_start_date": f.from_date, "period_end_date": f.to_date}


def _kpi_accounting(f):
	if not _report_permitted("Profit and Loss Statement"):
		return {"cards": [_denied("income", _("Total Income"), "Profit and Loss Statement")], **_period_meta(f)}
	cur, prev = q.profit_and_loss(f, f.from_date, f.to_date), q.profit_and_loss(f, f.prev_from, f.prev_to)
	pl = _financial_statement_filters(f)
	cash, cash_prev = q.cash_bank_balance(f, f.to_date), q.cash_bank_balance(f, f.prev_to)
	return {
		"cards": [
			_card("income", _("Total Income"), cur.income, prev.income,
				tooltip=_("Credit − Debit on Income accounts in submitted GL entries for the period (Period Closing Vouchers excluded). Matches P&L Income."),
				route=_route("Profit and Loss Statement", pl)),
			_card("expense", _("Total Expenses"), cur.expense, prev.expense, higher_is_better=False,
				tooltip=_("Debit − Credit on Expense accounts for the period. Matches P&L Expense."),
				route=_route("Profit and Loss Statement", pl)),
			_card("gross_profit", _("Gross Profit"), cur.gross_profit, prev.gross_profit,
				tooltip=_("Total Income − expenses booked to 'Cost of Goods Sold' type accounts."),
				route=_route("Profit and Loss Statement", pl),
				sub={"label": _("Margin"), "value": flt(cur.gross_profit / cur.income * 100, 1) if cur.income else None, "format": "percent"}),
			_card("net_profit", _("Net Profit"), cur.net_profit, prev.net_profit,
				tooltip=_("Total Income − Total Expenses. Matches P&L Net Profit/Loss."),
				route=_route("Profit and Loss Statement", pl),
				sub={"label": _("Margin"), "value": flt(cur.net_profit / cur.income * 100, 1) if cur.income else None, "format": "percent"}),
			_card("cash_bank", _("Cash & Bank Balance"), cash.total, cash_prev.total,
				tooltip=_("Closing balance on To Date of all Bank and Cash type accounts."),
				route=_route("General Ledger", {"company": f.company, "from_date": f.from_date, "to_date": f.to_date,
					"account": cash.accounts})),
		],
		**_period_meta(f),
	}
