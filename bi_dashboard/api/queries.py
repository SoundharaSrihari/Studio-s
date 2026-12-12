"""Parameterised SQL building blocks shared by KPIs and analytics sections.

Logic mirrors the standard ERPNext reports so totals reconcile:
  * Sales/Purchase amounts: submitted invoice *items*, base_net_amount (company currency, before tax)
    -> Item-wise Sales/Purchase Register "Amount" and Sales/Purchase Register "Net Total".
  * Receivables/Payables: Payment Ledger Entry (delinked = 0) up to the report date
    -> Accounts Receivable / Accounts Payable.
  * Income/Expense/Profit: GL Entry, is_cancelled = 0, Period Closing Vouchers excluded
    -> Profit and Loss Statement.
  * Stock: Stock Ledger Entry, is_cancelled = 0, sum(stock_value_difference) / sum(qty change, with
    Stock Reconciliation rows measured from qty_after_transaction) -> Stock Balance.
    -> Stock Balance.
"""

import frappe
from frappe.utils import flt, getdate

from bi_dashboard.api.common import has_column, in_clause, restrict

SELLING = frappe._dict(party="customer", party_type="Customer", team=True)
BUYING = frappe._dict(party="supplier", party_type="Supplier", team=False)

DOC_SIDE = {
	"Sales Invoice": SELLING,
	"Sales Order": SELLING,
	"Delivery Note": SELLING,
	"Purchase Invoice": BUYING,
	"Purchase Order": BUYING,
	"Purchase Receipt": BUYING,
}
DATE_FIELD = {
	"Sales Invoice": "posting_date",
	"Delivery Note": "posting_date",
	"Purchase Invoice": "posting_date",
	"Purchase Receipt": "posting_date",
	"Sales Order": "transaction_date",
	"Purchase Order": "transaction_date",
}


def txn_conditions(f, parent: str, from_date, to_date, params: dict, item_level=True, docstatus=1) -> str:
	"""WHERE clause for `tab{parent}` p [join `tab{parent} Item` c]."""
	side = DOC_SIDE[parent]
	child = parent + " Item"
	date_field = DATE_FIELD[parent]
	params.update(company=f.company, from_date=from_date, to_date=to_date)
	cond = f"p.docstatus = {int(docstatus)} and p.company = %(company)s and p.{date_field} between %(from_date)s and %(to_date)s"

	party = side.party
	cond += in_clause(f"p.{party}", f.get(party) or [], params, party)
	cond += restrict(f"p.{party}", side.party_type, params, "r_" + party)
	if has_column(parent, "branch"):
		cond += in_clause("p.branch", f.branch, params, "branch")

	if side.team and f.sales_person:
		keys = in_clause("st.sales_person", f.sales_person_tree, params, "sp")
		cond += (
			f" and exists (select 1 from `tabSales Team` st where st.parent = p.name"
			f" and st.parenttype = '{parent}'{keys})"
		)

	if item_level:
		cond += in_clause("c.item_code", f.item, params, "item")
		cond += in_clause("c.item_group", f.item_group_tree, params, "ig")
		for fld, key, dt in (
			("warehouse", "warehouse_tree", "Warehouse"),
			("cost_center", "cost_center_tree", "Cost Center"),
		):
			if has_column(child, fld):
				cond += in_clause(f"c.{fld}", f[key], params, fld)
				cond += restrict(f"c.{fld}", dt, params, "r_" + fld)
		if f.project:
			proj = "coalesce(nullif(c.project, ''), p.project)" if has_column(child, "project") else "p.project"
			cond += in_clause(proj, f.project, params, "project")
	else:
		if f.cost_center and has_column(parent, "cost_center"):
			cond += in_clause("p.cost_center", f.cost_center_tree, params, "cost_center")
		if f.project and has_column(parent, "project"):
			cond += in_clause("p.project", f.project, params, "project")
		if f.item or f.item_group or f.warehouse:
			sub = ""
			sub += in_clause("c.item_code", f.item, params, "item")
			sub += in_clause("c.item_group", f.item_group_tree, params, "ig")
			if has_column(child, "warehouse"):
				sub += in_clause("c.warehouse", f.warehouse_tree, params, "warehouse")
			cond += f" and exists (select 1 from `tab{child}` c where c.parent = p.name{sub})"
	return cond


def item_join(parent: str) -> str:
	return f"`tab{parent}` p join `tab{parent} Item` c on c.parent = p.name and c.parenttype = '{parent}'"


# ---------------------------------------------------------------- invoice totals
def invoice_totals(f, parent: str, from_date, to_date) -> frappe._dict:
	"""gross (non-return), returns (negative), net, invoice count for Sales/Purchase Invoice."""
	params = {}
	cond = txn_conditions(f, parent, from_date, to_date, params)
	row = frappe.db.sql(
		f"""select
			coalesce(sum(case when p.is_return = 0 then c.base_net_amount else 0 end), 0) as gross,
			coalesce(sum(case when p.is_return = 1 then c.base_net_amount else 0 end), 0) as returns,
			count(distinct case when p.is_return = 0 then p.name end) as invoices
		from {item_join(parent)} where {cond}""",
		params,
		as_dict=True,
	)[0]
	row.gross, row.returns = flt(row.gross, 2), flt(row.returns, 2)
	row.net = flt(row.gross + row.returns, 2)
	return row


def order_value(f, parent: str, from_date, to_date) -> float:
	params = {}
	cond = txn_conditions(f, parent, from_date, to_date, params)
	return flt(
		frappe.db.sql(
			f"select coalesce(sum(c.base_net_amount), 0) from {item_join(parent)} where {cond}", params
		)[0][0],
		2,
	)


# ---------------------------------------------------------------- receivables / payables
def party_outstanding(f, account_type: str, as_of, by_voucher=False):
	"""Outstanding per against-voucher from the Payment Ledger (same source as AR/AP reports)."""
	party_type = "Customer" if account_type == "Receivable" else "Supplier"
	key = "customer" if party_type == "Customer" else "supplier"
	params = {"company": f.company, "account_type": account_type, "as_of": as_of, "party_type": party_type}
	cond = (
		"ple.company = %(company)s and ple.account_type = %(account_type)s and ple.delinked = 0"
		" and ple.party_type = %(party_type)s and ple.posting_date <= %(as_of)s"
	)
	cond += in_clause("ple.party", f.get(key) or [], params, "party")
	cond += restrict("ple.party", party_type, params, "r_party")
	cond += in_clause("ple.cost_center", f.cost_center_tree, params, "cc")
	if f.project and has_column("Payment Ledger Entry", "project"):
		cond += in_clause("ple.project", f.project, params, "project")
	return frappe.db.sql(
		f"""select ple.party, ple.against_voucher_type as voucher_type, ple.against_voucher_no as voucher_no,
			sum(ple.amount) as outstanding,
			max(case when ple.voucher_no = ple.against_voucher_no then ple.due_date end) as due_date,
			min(case when ple.voucher_no = ple.against_voucher_no then ple.posting_date end) as posting_date,
			min(ple.posting_date) as first_posting_date
		from `tabPayment Ledger Entry` ple where {cond}
		group by ple.party, ple.against_voucher_type, ple.against_voucher_no
		having abs(sum(ple.amount)) > 0.005""",
		params,
		as_dict=True,
	)


def outstanding_summary(f, account_type: str, as_of) -> frappe._dict:
	as_of = getdate(as_of)
	total = overdue = 0.0
	for r in party_outstanding(f, account_type, as_of):
		total += flt(r.outstanding)
		due = getdate(r.due_date or r.posting_date or r.first_posting_date)
		if flt(r.outstanding) > 0 and due < as_of:
			overdue += flt(r.outstanding)
	return frappe._dict(total=flt(total, 2), overdue=flt(overdue, 2))


AGING_BUCKETS = ((0, 30), (31, 60), (61, 90), (91, 120), (121, None))


def aging_by_party(f, account_type: str, as_of):
	"""Per party: not-due + day buckets based on due date (AR/AP default 'Due Date' ageing)."""
	as_of = getdate(as_of)
	out = {}
	for r in party_outstanding(f, account_type, as_of):
		row = out.setdefault(
			r.party,
			frappe._dict(party=r.party, total=0.0, not_due=0.0, **{f"b{i}": 0.0 for i in range(len(AGING_BUCKETS))}),
		)
		amt = flt(r.outstanding)
		row.total += amt
		due = getdate(r.due_date or r.posting_date or r.first_posting_date)
		age = (as_of - due).days
		if age < 0:
			row.not_due += amt
			continue
		for i, (lo, hi) in enumerate(AGING_BUCKETS):
			if age >= lo and (hi is None or age <= hi):
				row[f"b{i}"] += amt
				break
	rows = sorted(out.values(), key=lambda x: -x.total)
	for r in rows:
		for k in list(r):
			if k != "party":
				r[k] = flt(r[k], 2)
	return rows


# ---------------------------------------------------------------- general ledger
def gl_conditions(f, params: dict) -> str:
	params.update(company=f.company, fb=f.default_finance_book or "")
	cond = (
		"g.company = %(company)s and g.is_cancelled = 0"
		" and (g.finance_book is null or g.finance_book = '' or g.finance_book = %(fb)s)"
	)
	cond += in_clause("g.cost_center", f.cost_center_tree, params, "cc")
	cond += restrict("g.cost_center", "Cost Center", params, "r_cc")
	if f.project:
		cond += in_clause("g.project", f.project, params, "project")
	if f.branch and has_column("GL Entry", "branch"):
		cond += in_clause("g.branch", f.branch, params, "branch")
	return cond


def profit_and_loss(f, from_date, to_date) -> frappe._dict:
	params = {"from_date": from_date, "to_date": to_date}
	cond = gl_conditions(f, params)
	rows = frappe.db.sql(
		f"""select a.root_type, a.account_type, sum(g.debit) as debit, sum(g.credit) as credit
		from `tabGL Entry` g join `tabAccount` a on a.name = g.account
		where {cond} and g.posting_date between %(from_date)s and %(to_date)s
			and a.root_type in ('Income', 'Expense') and g.voucher_type != 'Period Closing Voucher'
		group by a.root_type, a.account_type""",
		params,
		as_dict=True,
	)
	income = sum(flt(r.credit) - flt(r.debit) for r in rows if r.root_type == "Income")
	expense = sum(flt(r.debit) - flt(r.credit) for r in rows if r.root_type == "Expense")
	cogs = sum(flt(r.debit) - flt(r.credit) for r in rows if r.account_type == "Cost of Goods Sold")
	return frappe._dict(
		income=flt(income, 2),
		expense=flt(expense, 2),
		cogs=flt(cogs, 2),
		gross_profit=flt(income - cogs, 2),
		net_profit=flt(income - expense, 2),
	)


def cash_bank_balance(f, as_of) -> frappe._dict:
	params = {"as_of": as_of}
	cond = gl_conditions(f, params)
	rows = frappe.db.sql(
		f"""select g.account, sum(g.debit - g.credit) as balance
		from `tabGL Entry` g join `tabAccount` a on a.name = g.account
		where {cond} and g.posting_date <= %(as_of)s and a.account_type in ('Bank', 'Cash')
		group by g.account""",
		params,
		as_dict=True,
	)
	return frappe._dict(total=flt(sum(flt(r.balance) for r in rows), 2), accounts=[r.account for r in rows])


# ---------------------------------------------------------------- stock
# Stock Ledger Entries with a `qty_change` column. Stock Reconciliation rows carry actual_qty = 0 and
# set the balance through qty_after_transaction, so their change is the jump from the previous balance
# of that item-warehouse (exactly what the Stock Balance report does). Needs %(company)s.
SLE_SRC = """(select s.*,
	case when s.voucher_type = 'Stock Reconciliation'
		then s.qty_after_transaction - coalesce(lag(s.qty_after_transaction) over (
			partition by s.item_code, s.warehouse order by s.posting_datetime, s.creation), 0)
		else s.actual_qty end as qty_change
	from `tabStock Ledger Entry` s where s.company = %(company)s and s.is_cancelled = 0)"""


def sle_conditions(f, params: dict, alias="sle") -> str:
	params.update(company=f.company)
	cond = f"{alias}.company = %(company)s and {alias}.is_cancelled = 0"
	cond += in_clause(f"{alias}.item_code", f.item, params, "item")
	cond += in_clause(f"{alias}.warehouse", f.warehouse_tree, params, "wh")
	cond += restrict(f"{alias}.warehouse", "Warehouse", params, "r_wh")
	if f.item_group:
		keys = in_clause("i.item_group", f.item_group_tree, params, "ig")
		cond += f" and exists (select 1 from `tabItem` i where i.name = {alias}.item_code{keys})"
	if f.project and has_column("Stock Ledger Entry", "project"):
		cond += in_clause(f"{alias}.project", f.project, params, "project")
	return cond


def stock_position(f, as_of) -> frappe._dict:
	params = {"as_of": as_of}
	cond = sle_conditions(f, params)
	row = frappe.db.sql(
		f"""select coalesce(sum(sle.stock_value_difference), 0) as value, coalesce(sum(sle.qty_change), 0) as qty
		from {SLE_SRC} sle where {cond} and sle.posting_date <= %(as_of)s""",
		params,
		as_dict=True,
	)[0]
	return frappe._dict(value=flt(row.value, 2), qty=flt(row.qty, 3))


TRANSFER_PURPOSES = ("Material Transfer", "Material Transfer for Manufacture", "Send to Subcontractor")


def stock_consumption(f, from_date, to_date) -> float:
	"""Value of stock that left the company in the period (issues/sales), excluding internal transfers."""
	params = {"from_date": from_date, "to_date": to_date}
	cond = sle_conditions(f, params)
	purposes = ", ".join(frappe.db.escape(p) for p in TRANSFER_PURPOSES)
	return flt(
		frappe.db.sql(
			f"""select coalesce(-sum(sle.stock_value_difference), 0)
		from `tabStock Ledger Entry` sle
		left join `tabStock Entry` se on se.name = sle.voucher_no and sle.voucher_type = 'Stock Entry'
		where {cond} and sle.posting_date between %(from_date)s and %(to_date)s and sle.actual_qty < 0
			and ifnull(se.purpose, '') not in ({purposes})""",
			params,
		)[0][0],
		2,
	)


def slow_moving(f, as_of, days=90) -> frappe._dict:
	"""Item-warehouse positions with stock on hand but no outward movement in the last `days` days."""
	from frappe.utils import add_days

	params = {"as_of": as_of, "since": add_days(as_of, -days)}
	cond = sle_conditions(f, params)
	row = frappe.db.sql(
		f"""select count(*) as positions, coalesce(sum(t.value), 0) as value from (
			select sle.item_code, sle.warehouse, sum(sle.stock_value_difference) as value,
				sum(sle.qty_change) as qty,
				sum(case when sle.actual_qty < 0 and sle.posting_date > %(since)s then 1 else 0 end) as recent_out
			from {SLE_SRC} sle where {cond} and sle.posting_date <= %(as_of)s
			group by sle.item_code, sle.warehouse
		) t where t.qty > 0 and t.recent_out = 0""",
		params,
		as_dict=True,
	)[0]
	return frappe._dict(positions=row.positions, value=flt(row.value, 2))


def below_reorder(f) -> int:
	"""Bins whose projected qty is below the Item Reorder level (current snapshot, as Stock Projected Qty)."""
	params = {"company": f.company}
	cond = "w.company = %(company)s"
	cond += in_clause("b.item_code", f.item, params, "item")
	cond += in_clause("b.warehouse", f.warehouse_tree, params, "wh")
	cond += restrict("b.warehouse", "Warehouse", params, "r_wh")
	cond += in_clause("i.item_group", f.item_group_tree, params, "ig")
	return frappe.db.sql(
		f"""select count(*) from `tabItem Reorder` r
		join `tabBin` b on b.item_code = r.parent and b.warehouse = r.warehouse
		join `tabWarehouse` w on w.name = b.warehouse
		join `tabItem` i on i.name = b.item_code
		where r.parenttype = 'Item' and {cond} and b.projected_qty < r.warehouse_reorder_level""",
		params,
	)[0][0]


def expiry_risk(f, as_of, days=30) -> frappe._dict:
	"""Batches with qty that are expired or expire within `days` of the report date."""
	from frappe.utils import add_days

	params = {"company": f.company, "until": add_days(as_of, days)}
	cond = "bt.disabled = 0 and bt.batch_qty > 0 and bt.expiry_date is not null and bt.expiry_date <= %(until)s"
	cond += in_clause("bt.item", f.item, params, "item")
	cond += in_clause("i.item_group", f.item_group_tree, params, "ig")
	row = frappe.db.sql(
		f"""select count(*) as batches, coalesce(sum(bt.batch_qty * coalesce(v.rate, 0)), 0) as value
		from `tabBatch` bt join `tabItem` i on i.name = bt.item
		left join (
			select b.item_code, sum(b.stock_value) / nullif(sum(b.actual_qty), 0) as rate
			from `tabBin` b join `tabWarehouse` w on w.name = b.warehouse
			where w.company = %(company)s group by b.item_code
		) v on v.item_code = bt.item
		where {cond}""",
		params,
		as_dict=True,
	)[0]
	return frappe._dict(batches=row.batches, value=flt(row.value, 2))
