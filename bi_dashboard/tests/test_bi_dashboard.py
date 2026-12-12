"""BI Dashboard tests.

Run:  bench --site <site> run-tests --module bi_dashboard.tests.test_bi_dashboard

* Unit tests cover the pure helpers (periods, buckets, Pareto, forecast, anomalies).
* Validation tests make sure bad / unauthorised filters are rejected server-side.
* Reconciliation tests compare dashboard figures with the standard ERPNext reports on the
  site's existing data for the first company the test user can access (data-independent: they
  compare whatever is there, so they also work on production copies).
"""

from datetime import date

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt

from bi_dashboard.api import common, insights
from bi_dashboard.api import queries as q


class TestHelpers(IntegrationTestCase):
	def test_comparison_period_whole_months(self):
		self.assertEqual(common.comparison_period(date(2026, 4, 1), date(2027, 3, 31), "previous_period"), (date(2025, 4, 1), date(2026, 3, 31)))
		self.assertEqual(common.comparison_period(date(2026, 11, 1), date(2026, 11, 30), "previous_period"), (date(2026, 10, 1), date(2026, 10, 31)))

	def test_comparison_period_days_and_last_year(self):
		self.assertEqual(common.comparison_period(date(2026, 11, 10), date(2026, 11, 19), "previous_period"), (date(2026, 10, 31), date(2026, 11, 9)))
		self.assertEqual(common.comparison_period(date(2026, 11, 10), date(2026, 11, 19), "last_year"), (date(2025, 11, 10), date(2025, 11, 19)))

	def test_buckets(self):
		self.assertEqual(common.bucket_start(date(2026, 11, 26), "weekly"), date(2026, 11, 23))
		self.assertEqual(common.bucket_start(date(2026, 5, 15), "quarterly", 4), date(2026, 4, 1))
		self.assertEqual(common.bucket_start(date(2027, 2, 15), "yearly", 4), date(2026, 4, 1))
		starts, vals = common.bucketize(
			[{"d": date(2026, 4, 5), "v": 10}, {"d": date(2026, 6, 1), "v": 5}, {"d": date(2026, 6, 30), "v": 1}],
			date(2026, 4, 1), date(2026, 6, 30), "monthly", 4,
		)
		self.assertEqual(starts, [date(2026, 4, 1), date(2026, 5, 1), date(2026, 6, 1)])
		self.assertEqual(vals, [10, 0, 6])

	def test_pareto(self):
		rows = [{"name": n, "label": n, "value": v} for n, v in (("a", 50), ("b", 30), ("c", 10), ("d", 10), ("e", -5))]
		p = insights._pareto(rows)
		self.assertEqual(p["count"], 4)  # non-positive rows excluded
		self.assertEqual(p["count_80"], 2)
		self.assertEqual(p["rows"][1]["cumulative"], 80.0)
		self.assertEqual([r["class"] for r in p["rows"]], ["A (top 80%)", "A (top 80%)", "B/C", "B/C"])

	def test_forecast_needs_history_and_follows_trend(self):
		starts = [date(2025, m, 1) for m in range(1, 13)] + [date(2026, m, 1) for m in range(1, 13)]
		self.assertFalse(insights._forecast([0] * 20 + [1, 2, 3, 4], starts)["available"])
		linear = [0] * 12 + [100 * i for i in range(1, 13)]
		fc = insights._forecast(linear, starts)
		self.assertTrue(fc["available"])
		self.assertEqual(len(fc["values"]), 3)
		self.assertGreater(fc["values"][0], 1200)  # continues the upward trend
		self.assertTrue(all(lo <= v <= hi for lo, v, hi in zip(fc["lower"], fc["values"], fc["upper"], strict=False)))

	def test_anomalies(self):
		rows = [{"d": date(2026, 11, i), "v": 100 + (i % 3), "r": 0} for i in range(1, 21)]
		rows.append({"d": date(2026, 11, 25), "v": 5000, "r": 0})
		found = insights._anomalies("Sales", rows)
		self.assertEqual([a["date"] for a in found], ["2026-11-25"])
		self.assertEqual(insights._anomalies("Sales", rows[:5]), [])  # too few points

	def test_moving_avg(self):
		self.assertEqual(insights._moving_avg([3, 6, 9, 12], 3), [3, 4.5, 6, 9])


class TestFilterValidation(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.company = (common.get_allowed_companies() or [None])[0]
		if not self.company:
			self.skipTest("No company on this site")

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_rejects_unknown_company_and_values(self):
		with self.assertRaises(frappe.PermissionError):
			common.parse_filters({"company": "__no_such_company__"})
		with self.assertRaises(frappe.ValidationError):
			common.parse_filters({"company": self.company, "customer": ["x' or '1'='1"]})
		with self.assertRaises(frappe.ValidationError):
			common.parse_filters({"company": self.company, "from_date": "2026-12-01", "to_date": "2026-01-01"})

	def test_guest_is_denied(self):
		from bi_dashboard.api import dashboard, sales

		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			dashboard.get_kpis({"company": self.company}, "sales", 1)
		with self.assertRaises(frappe.PermissionError):
			sales.get_sales_analytics({"company": self.company}, 1)

	def test_defaults_to_current_fiscal_year(self):
		f = common.parse_filters({"company": self.company})
		fy = common.get_fiscal_year_dates(self.company)
		if fy:
			self.assertEqual((f.from_date, f.to_date), (fy.from_date, fy.to_date))


class TestReconciliation(IntegrationTestCase):
	"""Dashboard numbers must equal the standard reports for the same company and period."""

	def setUp(self):
		frappe.set_user("Administrator")
		self.company = (common.get_allowed_companies() or [None])[0]
		fy = self.company and common.get_fiscal_year_dates(self.company)
		if not fy:
			self.skipTest("No company / fiscal year on this site")
		self.f = common.parse_filters({"company": self.company, "fiscal_year": fy.name})
		self.base = {"company": self.company, "from_date": str(self.f.from_date), "to_date": str(self.f.to_date)}

	def run_report(self, name, filters):
		from frappe.desk.query_report import run

		return [r for r in run(name, filters=filters, ignore_prepared_report=True)["result"] if isinstance(r, dict)]

	def test_sales_and_purchase_registers(self):
		rows = self.run_report("Sales Register", self.base)
		self.assertAlmostEqual(q.invoice_totals(self.f, "Sales Invoice", self.f.from_date, self.f.to_date).net,
			flt(sum(flt(r.get("net_total")) for r in rows), 2), places=2)
		rows = self.run_report("Purchase Register", self.base)
		self.assertAlmostEqual(q.invoice_totals(self.f, "Purchase Invoice", self.f.from_date, self.f.to_date).net,
			flt(sum(flt(r.get("net_total")) for r in rows), 2), places=2)

	def test_receivables_and_payables(self):
		for report, account_type, party_type in (("Accounts Receivable", "Receivable", "Customer"), ("Accounts Payable", "Payable", "Supplier")):
			rows = self.run_report(report, {"company": self.company, "report_date": str(self.f.to_date), "party_type": party_type,
				"ageing_based_on": "Due Date", "range": "30, 60, 90, 120", "calculate_ageing_with": "Report Date"})
			expected = flt(sum(flt(r.get("outstanding")) for r in rows if r.get("voucher_no")), 2)
			self.assertAlmostEqual(q.outstanding_summary(self.f, account_type, self.f.to_date).total, expected, places=2, msg=report)

	def test_profit_and_loss(self):
		rows = self.run_report("Profit and Loss Statement", {"company": self.company, "filter_based_on": "Fiscal Year",
			"from_fiscal_year": self.f.fiscal_year, "to_fiscal_year": self.f.fiscal_year, "periodicity": "Yearly"})
		totals = {str(r.get("account_name")).strip("'"): flt(r.get("total")) for r in rows}
		pl = q.profit_and_loss(self.f, self.f.from_date, self.f.to_date)
		if "Total Income (Credit)" in totals:
			self.assertAlmostEqual(pl.income, totals["Total Income (Credit)"], places=2)
		if "Total Expense (Debit)" in totals:
			self.assertAlmostEqual(pl.expense, totals["Total Expense (Debit)"], places=2)

	def test_balance_sheet_balances(self):
		from bi_dashboard.api import accounting

		self.assertAlmostEqual(accounting._balance_sheet(self.f)["summary"]["difference"], 0, places=2)

	def test_stock_balance(self):
		rows = self.run_report("Stock Balance", self.base)
		pos = q.stock_position(self.f, self.f.to_date)
		self.assertAlmostEqual(pos.value, flt(sum(flt(r.get("bal_val")) for r in rows), 2), places=2)
		self.assertAlmostEqual(pos.qty, flt(sum(flt(r.get("bal_qty")) for r in rows), 3), places=3)
