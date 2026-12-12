"""Demo data for the BI Dashboard (development/demo sites only).

    bench --site <site> execute bi_dashboard.demo.create_demo_data --kwargs "{'company': 'SK'}"
    bench --site <site> execute bi_dashboard.demo.delete_demo_data --kwargs "{'company': 'SK'}"

Creates ~24 months of realistic, fully submitted ERPNext documents (orders, invoices with stock,
returns, payments, expense journals, stock transfers/issues, a stock reconciliation) so every KPI card,
chart and table has values. Documents are posted strictly in date order so no stock reposting is needed.
Every created transaction is recorded in <site>/private/files/bi_demo_<company>.json; delete_demo_data
cancels and deletes exactly those (masters are kept).
"""

import json
import os
import random
from datetime import date, timedelta

import frappe
from frappe.utils import add_days, add_months, flt, get_last_day, getdate, today

DEMO_REMARK = "BI Dashboard demo data"

TERRITORIES = ["Tamil Nadu", "Karnataka", "Kerala", "Maharashtra"]
SALES_PERSONS = ["Ravi Kumar", "Priya Sharma", "Anand Mohan"]
NEW_CUSTOMERS = [
	("Kumar Electronics", "Tamil Nadu"), ("Nila Retail", "Kerala"), ("Sakthi Distributors", "Tamil Nadu"),
	("Deccan Mart", "Karnataka"), ("Coastal Traders", "Kerala"), ("Western Gadgets", "Maharashtra"),
]
NEW_SUPPLIERS = ["Bharat Components", "Southern Plastics"]
ITEM_GROUPS = ["Electronics", "Accessories"]
# code, group, buy, sell, hsn prefix, monthly demand, warehouse key
ITEMS = [
	("Wireless Keyboard", "Electronics", 820, 1299, "8471", 60, "fg"),
	("USB-C Hub", "Electronics", 950, 1599, "8471", 45, "fg"),
	("LED Monitor 24in", "Electronics", 7200, 10499, "8528", 14, "fg"),
	("Bluetooth Speaker", "Electronics", 1400, 2299, "8518", 30, "fg"),
	("Smart Watch", "Electronics", 2600, 3999, "8517", 22, "fg"),
	("Laptop Bag", "Accessories", 450, 899, "4202", 40, "stores"),
	("Phone Case", "Accessories", 80, 249, "3926", 120, "stores"),
	("HDMI Cable", "Accessories", 120, 349, "8544", 90, "stores"),
	("Copper Wire", "Raw Material", 600, 0, "7408", 25, "rm"),
	("PCB Board", "Raw Material", 300, 0, "8534", 40, "rm"),
]
SLOW_ITEM = ("Desk Lamp", "Products", 1100, 1899, "9405")
BATCH_ITEM = ("Thermal Paste", "Consumable", 150, 0, "3824")
CUSTOMER_WEIGHTS = None  # computed (Pareto-ish)


# ---------------------------------------------------------------- helpers
def _log_path(company):
	return frappe.get_site_path("private", "files", f"bi_demo_{frappe.scrub(company)}.json")


class Recorder:
	def __init__(self, company):
		self.path = _log_path(company)
		self.docs = []
		if os.path.exists(self.path):
			self.docs = json.load(open(self.path))

	def add(self, doc):
		self.docs.append([doc.doctype, doc.name])

	def save(self):
		os.makedirs(os.path.dirname(self.path), exist_ok=True)
		json.dump(self.docs, open(self.path, "w"))


def _ensure(doctype, name, values):
	if frappe.db.exists(doctype, name):
		return frappe.get_doc(doctype, name)
	doc = frappe.get_doc({"doctype": doctype, **values})
	doc.insert(ignore_permissions=True)
	return doc


def _hsn(prefix):
	"""A real HSN code with the 6 or 8 digits India Compliance requires."""
	for pattern in (f"{prefix}%", "8471%"):
		code = frappe.db.sql(
			"select name from `tabGST HSN Code` where name like %s and char_length(name) in (6, 8) order by name limit 1",
			pattern,
		)
		if code:
			return code[0][0]


def _mapper(package, fn):
	"""Document mappers live in `<doctype>/mapper.py` on v17 and in `<doctype>/<doctype>.py` on v15/v16."""
	doctype_module = package.rsplit(".", 1)[1]
	for module in (f"{package}.mapper", f"{package}.{doctype_module}"):
		try:
			return frappe.get_attr(f"{module}.{fn}")
		except (ImportError, AttributeError):
			continue
	raise ImportError(f"{fn} not found in {package}")


def _abbr(company):
	return frappe.get_cached_value("Company", company, "abbr")


# ---------------------------------------------------------------- masters
def setup_masters(company):
	abbr = _abbr(company)
	for start in (2024, 2025):
		name = f"{start}-{start + 1}"
		if not frappe.db.exists("Fiscal Year", name):
			fy = frappe.get_doc({"doctype": "Fiscal Year", "year": name,
				"year_start_date": f"{start}-04-01", "year_end_date": f"{start + 1}-03-31",
				"companies": [{"company": company}]})
			fy.insert(ignore_permissions=True)

	for t in TERRITORIES:
		_ensure("Territory", t, {"territory_name": t, "parent_territory": "All Territories"})
	for sp in SALES_PERSONS:
		_ensure("Sales Person", sp, {"sales_person_name": sp, "parent_sales_person": "Sales Team"})
	for cc in ("Chennai", "Bangalore"):
		_ensure("Cost Center", f"{cc} - {abbr}", {"cost_center_name": cc, "parent_cost_center": f"{company} - {abbr}", "company": company})
	for g in ITEM_GROUPS:
		_ensure("Item Group", g, {"item_group_name": g, "parent_item_group": "All Item Groups"})
	cg = frappe.db.get_value("Customer Group", {"is_group": 0}, "name", order_by="name asc")
	for name, terr in NEW_CUSTOMERS:
		_ensure("Customer", name, {"customer_name": name, "customer_group": cg, "territory": terr, "customer_type": "Company"})
	sg = frappe.db.get_value("Supplier Group", {"is_group": 0}, "name", order_by="name asc")
	for name in NEW_SUPPLIERS:
		_ensure("Supplier", name, {"supplier_name": name, "supplier_group": sg})

	for code, group, buy, sell, hsn, *_ in ITEMS + [(*SLOW_ITEM, 0, "fg")]:
		_ensure("Item", code, {"item_code": code, "item_name": code, "item_group": group, "stock_uom": "Nos",
			"is_stock_item": 1, "include_item_in_manufacturing": 0, "valuation_rate": buy,
			"standard_rate": sell or 0, "gst_hsn_code": _hsn(hsn)})
	code, group, buy, _sell, hsn = BATCH_ITEM
	if batches_enabled():
		_ensure("Item", code, {"item_code": code, "item_name": code, "item_group": group, "stock_uom": "Nos",
		"is_stock_item": 1, "has_batch_no": 1, "create_new_batch": 1, "batch_number_series": "TP-.#####",
			"has_expiry_date": 1, "shelf_life_in_days": 400, "valuation_rate": buy, "gst_hsn_code": _hsn(hsn)})
	else:
		print("Batch tracking is off in Stock Settings: skipping the batch/expiry demo item")

	# reorder levels: one comfortably met, two that end up below level
	wh = _warehouses(company)
	for item, warehouse, level, qty in (("USB-C Hub", wh["fg"], 400, 200), ("Copper Wire", wh["rm"], 500, 300), ("Phone Case", wh["stores"], 50, 100)):
		doc = frappe.get_doc("Item", item)
		if not any(r.warehouse == warehouse for r in doc.reorder_levels):
			doc.append("reorder_levels", {"warehouse": warehouse, "warehouse_reorder_level": level,
				"warehouse_reorder_qty": qty, "material_request_type": "Purchase"})
			doc.save(ignore_permissions=True)
	frappe.db.commit()


def batches_enabled():
	return bool(frappe.db.get_single_value("Stock Settings", "enable_serial_and_batch_no_for_item"))


def _warehouses(company):
	abbr = _abbr(company)
	return {"fg": f"Finished Goods - {abbr}", "stores": f"Stores - {abbr}", "rm": f"Stores - {abbr}", "wip": f"Work In Progress - {abbr}"}


# ---------------------------------------------------------------- document builders
class Seeder:
	def __init__(self, company, rng):
		self.company = company
		self.abbr = _abbr(company)
		self.rng = rng
		self.rec = Recorder(company)
		self.wh = _warehouses(company)
		self.stock = {}  # (item, warehouse) -> qty
		self.bank = f"Canara Bank - {self.abbr}"
		self.ccs = [f"Main - {self.abbr}", f"Chennai - {self.abbr}", f"Bangalore - {self.abbr}"]
		self.open_sis, self.open_pis = [], []
		self.times = {}
		customers = [c for c in frappe.get_all("Customer", filters={"disabled": 0}, pluck="name") if c != "Test Customer"]
		customers.sort()
		self.customers = customers
		weights = [rng.paretovariate(1.2) for _ in customers]
		self.cust_weights = weights
		self.territory = {c: (frappe.db.get_value("Customer", c, "territory") or "India") for c in customers}
		self.suppliers = [s for s in frappe.get_all("Supplier", filters={"disabled": 0}, pluck="name") if s not in ("Test Supplier", "Flipkart")]

	def _ptime(self, d):
		"""Strictly increasing posting time per date, so same-day documents keep their order."""
		key = str(getdate(d))
		n = self.times.get(key, 0) + 1
		self.times[key] = n
		return f"{8 + n // 60:02d}:{n % 60:02d}:00"

	def _submit(self, doc):
		doc.flags.ignore_permissions = True
		doc.insert()
		doc.submit()
		self.rec.add(doc)
		self.rec.save()
		return doc

	def _stock_add(self, item, wh, qty):
		self.stock[(item, wh)] = self.stock.get((item, wh), 0) + qty

	# -------------------------------------------------- buying
	def purchase(self, d, lines, from_po=False, open_po=False):
		supplier = self.rng.choice(self.suppliers)
		items = [{"item_code": i, "qty": q, "rate": r, "warehouse": w, "schedule_date": add_days(d, 5)} for i, q, r, w in lines]
		if from_po or open_po:
			po = frappe.get_doc({"doctype": "Purchase Order", "company": self.company, "supplier": supplier,
				"transaction_date": add_days(d, -3), "schedule_date": add_days(d, 5), "items": items})
			self._submit(po)
			if open_po:
				return po
			pi = _mapper("erpnext.buying.doctype.purchase_order", "make_purchase_invoice")(po.name)
		else:
			pi = frappe.get_doc({"doctype": "Purchase Invoice", "company": self.company, "supplier": supplier,
				"items": [{k: v for k, v in it.items() if k != "schedule_date"} for it in items]})
		pi.update({"posting_date": d, "set_posting_time": 1, "posting_time": self._ptime(d), "update_stock": 1,
			"bill_date": d, "due_date": add_days(d, 30), "remarks": DEMO_REMARK})
		pi.set("payment_schedule", [])
		for row in pi.items:
			row.cost_center = self.ccs[0]
		self._submit(pi)
		for i, q, _r, w in lines:
			self._stock_add(i, w, q)
		self.open_pis.append(pi)
		return pi

	def purchase_batch_item(self, d, qty):
		code, _g, buy, *_ = BATCH_ITEM
		self.purchase(d, [(code, qty, buy, self.wh["stores"])])

	def debit_note(self, d, pi):
		from erpnext.controllers.sales_and_purchase_return import make_return_doc

		ret = make_return_doc("Purchase Invoice", pi.name)
		row = ret.items[0]
		avail = self.stock.get((row.item_code, row.warehouse), 0)
		qty = min(max(1, int(abs(row.qty) * 0.2)), int(avail))
		if qty <= 0:
			return
		ret.items = [row]
		row.qty = -qty
		row.received_qty = -qty
		ret.update({"posting_date": d, "set_posting_time": 1, "posting_time": self._ptime(d), "remarks": DEMO_REMARK})
		self._submit(ret)
		self._stock_add(row.item_code, row.warehouse, -qty)

	# -------------------------------------------------- selling
	def _pick_customer(self):
		return self.rng.choices(self.customers, weights=self.cust_weights)[0]

	def _team(self):
		if self.rng.random() < 0.25:
			a, b = self.rng.sample(SALES_PERSONS, 2)
			return [{"sales_person": a, "allocated_percentage": 60}, {"sales_person": b, "allocated_percentage": 40}]
		return [{"sales_person": self.rng.choice(SALES_PERSONS), "allocated_percentage": 100}]

	def _sale_lines(self, scale):
		lines = []
		sellable = [it for it in ITEMS if it[3]]
		for code, _g, _buy, sell, _h, demand, whk in self.rng.sample(sellable, self.rng.randint(1, 3)):
			wh = self.wh["fg"] if whk in ("fg", "stores") else self.wh[whk]
			qty = max(1, int(self.rng.gauss(demand / 2 * scale, demand / 8)))
			avail = int(self.stock.get((code, wh), 0))
			qty = min(qty, avail)
			if qty > 0:
				rate = round(sell * self.rng.uniform(0.93, 1.03))
				lines.append((code, qty, rate, wh))
		return lines

	def sale(self, d, scale=1.0, via_so=False, open_so=False, lines=None, customer=None):
		lines = lines or self._sale_lines(scale)
		if not lines:
			return None
		customer = customer or self._pick_customer()
		cc = self.rng.choice(self.ccs)
		items = [{"item_code": i, "qty": q, "rate": r, "warehouse": w, "cost_center": cc, "delivery_date": add_days(d, 7)} for i, q, r, w in lines]
		common = {"company": self.company, "customer": customer, "territory": self.territory.get(customer, "India"), "sales_team": self._team()}
		if via_so or open_so:
			so = frappe.get_doc({"doctype": "Sales Order", **common, "transaction_date": add_days(d, -4),
				"delivery_date": add_days(d, 7), "items": items})
			self._submit(so)
			if open_so:
				return so
			si = _mapper("erpnext.selling.doctype.sales_order", "make_sales_invoice")(so.name)
		else:
			si = frappe.get_doc({"doctype": "Sales Invoice", **common,
				"items": [{k: v for k, v in it.items() if k != "delivery_date"} for it in items]})
		si.update({"posting_date": d, "set_posting_time": 1, "posting_time": self._ptime(d), "update_stock": 1,
			"due_date": add_days(d, 30), "remarks": DEMO_REMARK, "territory": self.territory.get(customer, "India")})
		si.set("payment_schedule", [])
		for row in si.items:
			row.warehouse = row.warehouse or lines[0][3]
			row.cost_center = cc
		self._submit(si)
		for i, q, _r, w in lines:
			self._stock_add(i, w, -q)
		self.open_sis.append(si)
		return si

	def credit_note(self, d, si):
		from erpnext.controllers.sales_and_purchase_return import make_return_doc

		ret = make_return_doc("Sales Invoice", si.name)
		row = ret.items[0]
		qty = max(1, int(abs(row.qty) * self.rng.uniform(0.2, 0.5)))
		ret.items = [row]
		row.qty = -qty
		ret.update({"posting_date": d, "set_posting_time": 1, "posting_time": self._ptime(d), "remarks": DEMO_REMARK, "update_stock": 1})
		self._submit(ret)
		self._stock_add(row.item_code, row.warehouse, qty)

	# -------------------------------------------------- payments / journals / stock
	def settle(self, d):
		"""Pay invoices that fell due, with some customers paying late and a few never in the window."""
		from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

		for lst, dt, prob in ((self.open_sis, "Sales Invoice", 0.9), (self.open_pis, "Purchase Invoice", 0.93)):
			keep = []
			for inv in lst:
				due = getdate(inv.due_date)
				pay_day = add_days(due, int(self.rng.uniform(-10, 20)))
				if getdate(pay_day) <= getdate(d) and getdate(pay_day) >= getdate(inv.posting_date):
					if self.rng.random() < prob:
						pe = get_payment_entry(dt, inv.name, bank_account=None)
						pe.update({"posting_date": pay_day, "reference_no": f"DEMO-{inv.name}", "reference_date": pay_day,
							"remarks": DEMO_REMARK})
						if dt == "Sales Invoice":
							pe.paid_to = self.bank
						else:
							pe.paid_from = self.bank
						if self.rng.random() < 0.15:  # part payment
							amt = flt(pe.paid_amount * 0.6, 0)
							pe.paid_amount = pe.received_amount = amt
							pe.references[0].allocated_amount = amt
						self._submit(pe)
					# unpaid ones stay outstanding (become overdue)
					continue
				keep.append(inv)
			lst[:] = keep

	def journal(self, d, lines, remark):
		je = frappe.get_doc({"doctype": "Journal Entry", "company": self.company, "posting_date": d, "voucher_type": "Journal Entry",
			"user_remark": f"{remark} ({DEMO_REMARK})", "cheque_no": f"DEMO-{d}", "cheque_date": d, "accounts": lines})
		return self._submit(je)

	def expenses(self, d, month_index, spike=False):
		a = self.abbr
		salary = 60000 * (1 + 0.01 * month_index)
		rows, total = [], 0
		for acc, amt in ((f"Salary - {a}", salary), (f"Office Rent - {a}", 18000), (f"Utility Expenses - {a}", self.rng.uniform(3500, 6000)),
			(f"Telephone Expenses - {a}", self.rng.uniform(1200, 1800)), (f"Marketing Expenses - {a}", self.rng.uniform(6000, 12000) * (5 if spike else 1)),
			(f"Freight and Forwarding Charges - {a}", self.rng.uniform(2500, 5000))):
			amt = round(amt)
			total += amt
			rows.append({"account": acc, "debit_in_account_currency": amt, "cost_center": self.rng.choice(self.ccs)})
		rows.append({"account": self.bank, "credit_in_account_currency": total, "cost_center": self.ccs[0]})
		self.journal(d, rows, "Monthly operating expenses")

	def interest(self, d):
		amt = round(self.rng.uniform(1500, 3500))
		self.journal(d, [{"account": self.bank, "debit_in_account_currency": amt, "cost_center": self.ccs[0]},
			{"account": f"Interest Income - {self.abbr}", "credit_in_account_currency": amt, "cost_center": self.ccs[0]}], "Bank interest")

	def stock_entry(self, d, purpose, rows):
		se = frappe.get_doc({"doctype": "Stock Entry", "company": self.company, "stock_entry_type": purpose, "purpose": purpose,
			"posting_date": d, "set_posting_time": 1, "posting_time": self._ptime(d), "remarks": DEMO_REMARK, "items": rows})
		self._submit(se)
		for r in rows:
			if r.get("s_warehouse"):
				self._stock_add(r["item_code"], r["s_warehouse"], -r["qty"])
			if r.get("t_warehouse"):
				self._stock_add(r["item_code"], r["t_warehouse"], r["qty"])

	def reconcile(self, d, item, wh, new_qty, rate):
		sr = frappe.get_doc({"doctype": "Stock Reconciliation", "company": self.company, "purpose": "Stock Reconciliation",
			"posting_date": d, "set_posting_time": 1, "posting_time": self._ptime(d),
			"expense_account": f"Stock Adjustment - {self.abbr}", "cost_center": self.ccs[0],
			"items": [{"item_code": item, "warehouse": wh, "qty": new_qty, "valuation_rate": rate}]})
		self._submit(sr)
		self.stock[(item, wh)] = new_qty


# ---------------------------------------------------------------- main
def create_demo_data(company: str = "SK", months: int = 24, seed: int = 7):
	if not frappe.conf.developer_mode and not frappe.conf.allow_tests:
		frappe.throw("Demo data can only be created on a development site")
	if not frappe.db.exists("Company", company):
		frappe.throw(f"Company {company} not found")
	if os.path.exists(_log_path(company)) and json.load(open(_log_path(company))):
		frappe.throw("Demo data already exists for this company; run delete_demo_data first")
	frappe.flags.mute_emails = True
	frappe.flags.in_import = False
	rng = random.Random(seed)
	setup_masters(company)
	s = Seeder(company, rng)

	end = getdate(add_days(today(), -1))
	first_month = getdate(add_months(end.replace(day=1), -(months - 1)))
	a = s.abbr

	# opening capital so the bank does not go negative
	s.journal(first_month, [{"account": s.bank, "debit_in_account_currency": 2500000, "cost_center": s.ccs[0]},
		{"account": f"Capital Stock - {a}", "credit_in_account_currency": 2500000, "cost_center": s.ccs[0]}], "Capital introduced")
	frappe.db.commit()

	spike_month = months - 3          # marketing spend spike -> expense anomaly
	big_order_month = months - 4      # one exceptional sales day -> sales anomaly
	for m in range(months):
		ms = getdate(add_months(first_month, m))
		me = min(getdate(get_last_day(ms)), end)
		if ms > end:
			break
		growth = 1 + 0.035 * m
		season = 1.35 if ms.month in (10, 11) else (0.85 if ms.month in (6, 7) else 1.0)
		scale = growth * season
		day = lambda n: min(add_days(ms, n - 1), me)  # noqa: E731

		events = []  # (date, order, fn) executed in date order so stock is never back-dated

		def at(d, fn, order=50):
			events.append((getdate(d), order, len(events), fn))

		# ---- purchases (early in the month), sized to expected demand
		def buy_all(scale=scale, m=m):
			lines = []
			for code, _g, buy, _sell, _h, demand, whk in ITEMS:
				wh = s.wh["stores"] if whk == "stores" else s.wh[whk]
				target = int(demand * scale * 1.3)
				have = s.stock.get((code, wh), 0) + (s.stock.get((code, s.wh["fg"]), 0) if whk == "stores" else 0)
				if target - have > 0:
					lines.append((code, target - have, round(buy * rng.uniform(0.96, 1.05) * (1 - 0.003 * m)), wh))
			rng.shuffle(lines)
			return [lines[k::3] for k in range(3)]

		chunks = buy_all()
		for n, chunk in enumerate(chunks):
			if chunk:
				at(day(1 + n), lambda chunk=chunk, n=n: s.purchase(day(1 + n), chunk, from_po=(n == 0)), order=10)
		if m == 2:
			code, _g, buy, _sell, _h = SLOW_ITEM
			at(day(2), lambda: s.purchase(day(2), [(SLOW_ITEM[0], 35, SLOW_ITEM[2], s.wh["fg"])]), order=11)  # never sold
		if m == months - 13 and batches_enabled():
			at(day(2), lambda: s.purchase_batch_item(day(2), 80), order=12)  # expires ~400 days later
		if m >= months - 2:
			opens = [it for it in ITEMS if it[6] == "fg"][:2]
			at(day(3), lambda opens=opens: s.purchase(day(3), [(c, int(dm * 2), b, s.wh["fg"]) for c, _g, b, _s, _h, dm, _w in opens], open_po=True), order=13)

		# ---- transfers Stores -> Finished Goods for accessories, consumption of raw material
		def do_transfer():
			rows = []
			for it in [x for x in ITEMS if x[6] == "stores"]:
				q = int(s.stock.get((it[0], s.wh["stores"]), 0) * 0.8)
				if q > 0:
					rows.append({"item_code": it[0], "qty": q, "s_warehouse": s.wh["stores"], "t_warehouse": s.wh["fg"]})
			if rows:
				s.stock_entry(day(4), "Material Transfer", rows)

		def do_issue(scale=scale):
			rows = []
			for it in [x for x in ITEMS if x[6] == "rm"]:
				q = min(int(it[5] * scale * rng.uniform(0.8, 1.1)), int(s.stock.get((it[0], s.wh["rm"]), 0)))
				if q > 0:
					rows.append({"item_code": it[0], "qty": q, "s_warehouse": s.wh["rm"], "cost_center": rng.choice(s.ccs)})
			if rows:
				s.stock_entry(day(5), "Material Issue", rows)

		at(day(4), do_transfer, order=20)
		at(day(5), do_issue, order=21)

		# ---- sales through the month
		sold = []
		n_sales = max(4, int(rng.gauss(9 * scale, 1.5)))
		for k in range(n_sales):
			sd = day(rng.randint(6, max(6, me.day)))
			at(sd, lambda sd=sd, k=k: (lambda si: si and sold.append(si))(s.sale(sd, via_so=(k % 3 == 0))), order=40)
		if m == big_order_month:
			def big(d=day(18)):
				q = int(s.stock.get(("LED Monitor 24in", s.wh["fg"]), 0) * 0.9)
				if q > 0:
					s.sale(d, lines=[("LED Monitor 24in", q, 9800, s.wh["fg"])], customer=s.customers[0])
			at(day(18), big, order=41)
		if m >= months - 2:
			at(day(20), lambda: s.sale(day(20), open_so=True), order=42)
			at(day(22), lambda: s.sale(day(22), open_so=True), order=42)

		# ---- returns
		if m % 3 == 1:
			at(day(26), lambda: sold and s.credit_note(day(26), rng.choice(sold)), order=60)
		if m % 4 == 2:
			at(day(25), lambda: s.open_pis and s.debit_note(day(25), s.open_pis[-1]), order=60)

		# ---- stock reconciliation once (count found fewer phone cases)
		if m == months - 9:
			def recon():
				# physical count of the best-stocked finished-goods item came in 5% short
				fg = [(q, i) for (i, w), q in s.stock.items() if w == s.wh["fg"] and q > 10 and i != SLOW_ITEM[0]]
				if fg:
					q, item = max(fg)
					rate = [it[2] for it in ITEMS if it[0] == item][0]
					s.reconcile(day(27), item, s.wh["fg"], int(q * 0.95), rate)
			at(day(27), recon, order=70)

		for _d, _o, _i, fn in sorted(events, key=lambda e: (e[0], e[1], e[2])):
			fn()

		# ---- money
		s.settle(me)
		s.expenses(day(28), m, spike=(m == spike_month))
		if ms.month in (3, 6, 9, 12):
			s.interest(day(28))

		s.rec.save()
		frappe.db.commit()
		print(f"{ms:%b %Y}: {len(s.rec.docs)} documents so far")

	s.rec.save()
	frappe.db.commit()
	from bi_dashboard.api.common import invalidate_cache

	invalidate_cache()
	print(f"Done: {len(s.rec.docs)} demo documents for {company}")
	return len(s.rec.docs)


def _wait_for_queue(limit=150, timeout=900):
	"""Deleting documents enqueues link clean-up jobs; pause so the queue never overflows."""
	import time

	from frappe.utils.background_jobs import get_queue

	start = time.time()
	while get_queue("default").count > limit and time.time() - start < timeout:
		time.sleep(3)


def delete_demo_data(company: str = "SK"):
	"""Cancel and delete every transaction created by create_demo_data (newest first)."""
	path = _log_path(company)
	if not os.path.exists(path):
		print("No demo log found")
		return 0
	docs = json.load(open(path))
	frappe.flags.mute_emails = True
	done = 0
	for doctype, name in reversed(docs):
		if not frappe.db.exists(doctype, name):
			continue
		if done % 25 == 0:
			frappe.db.commit()
			_wait_for_queue()
		doc = frappe.get_doc(doctype, name)
		if doc.docstatus == 1:
			doc.flags.ignore_permissions = True
			doc.flags.ignore_links = True
			doc.cancel()
		frappe.delete_doc(doctype, name, ignore_permissions=True, force=True)
		done += 1
		if done % 50 == 0:
			frappe.db.commit()
	os.remove(path)
	# cancelling stock documents queues reposting for the demo items; they no longer have any
	# transactions, so those queued reposts are pointless and are removed
	demo_items = [i[0] for i in ITEMS] + [SLOW_ITEM[0], BATCH_ITEM[0]]
	reposts = frappe.get_all("Repost Item Valuation", filters={"status": "Queued", "company": company,
		"item_code": ["in", demo_items]}, pluck="name")
	for name in reposts:
		frappe.db.delete("Repost Item Valuation", name)
	frappe.db.commit()
	from bi_dashboard.api.common import invalidate_cache

	invalidate_cache()
	print(f"Deleted {done} demo documents and {len(reposts)} queued reposts")
	return done
