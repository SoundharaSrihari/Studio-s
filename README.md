# BI Dashboard

A dynamic Business Intelligence page for ERPNext (`/app/bi-dashboard`) that combines Sales, Purchase,
Inventory and Accounting analytics from **submitted ERPNext ledgers only**. It uses no mock data and
no hard-coded companies, accounts or values. Nothing in frappe or erpnext core is modified.

Tested on Frappe/ERPNext 17.0.0-dev (develop). It uses only APIs that also exist in v15 and v16:
`frappe.ui.make_app_page`, `frappe.Chart`, `frappe.ui.form.make_control`, `frappe.db.get_link_options`,
`frappe.desk.query_report` and Payment Ledger Entry.

## Contents

| Path | What |
|---|---|
| `bi_dashboard/bi_dashboard/page/bi_dashboard/` | Page definition, JS (filters, KPI cards, tabs, charts, tables) and CSS |
| `bi_dashboard/api/common.py` | Filter parsing and validation, permissions, comparison periods, bucketing, Redis cache |
| `bi_dashboard/api/queries.py` | Shared parameterised SQL: invoice totals, Payment Ledger outstanding/aging, GL P&L, stock ledger |
| `bi_dashboard/api/dashboard.py` | `get_filter_meta`, `get_fiscal_year`, `get_kpis(filters, group)` |
| `bi_dashboard/api/sales.py`, `purchase.py`, `inventory.py`, `accounting.py`, `insights.py` | One endpoint per tab |
| `bi_dashboard/api/tools.py` | Excel export and saved filter sets |
| `bi_dashboard/bi_dashboard/doctype/bi_saved_filter/` | `BI Saved Filter` DocType |
| `bi_dashboard/bi_dashboard/workspace/business_intelligence/` | "Business Intelligence" workspace |
| `bi_dashboard/tests/test_bi_dashboard.py` | Unit, validation and report-reconciliation tests |

## Install / deploy

```bash
cd ~/frappe-bench                      # your bench
bench get-app <git-url-or-path> bi_dashboard
bench --site <site> install-app bi_dashboard
bench --site <site> migrate            # syncs the Page, DocType and Workspace
bench build --app bi_dashboard         # no bundled assets today; harmless
bench --site <site> clear-cache
bench restart                          # production (supervisor/systemd)
```

To update, run `git pull` in `apps/bi_dashboard`, then `bench --site <site> migrate && bench --site <site> clear-cache`.

## Adding the page to a Workspace

The app ships a public **Business Intelligence** workspace. It has a shortcut to the BI Dashboard page
plus Sales Register, Purchase Register, AR, AP, Stock Balance, P&L, Balance Sheet and Saved Filter Sets.

To add the page to another workspace (for example Accounting):

1. Open the workspace, click **Edit**, then **+ Add block → Shortcut**.
2. Set **Type = Page**, **Link To = bi-dashboard**, and **Label = BI Dashboard**.
3. Save the block, then save the workspace.

The workspace is called "Business Intelligence" rather than "BI Dashboard", because a workspace named
"BI Dashboard" would collide with the page route `bi-dashboard`.

Page roles: System Manager, Accounts Manager/User, Sales Manager/User, Purchase Manager/User and
Stock Manager/User. Adjust them in *Page → bi-dashboard → Roles*.

## How it works

* **Filters:**
  * Company, Financial Year, From/To Date.
  * Multi-select Customer, Supplier, Item, Item Group (incl. children), Warehouse (incl. children),
    Sales Person (incl. children), Cost Center (incl. children), Project, and Branch (Branch only
    when it is an accounting dimension).
  * A comparison switch: previous period, or the same period last year.
  * Defaults are the user's default or first permitted company and its current fiscal year.
  * Changing the company clears company-scoped selections and reloads that company's fiscal year.
* **Security:**
  * Every endpoint re-parses the filters on the server.
  * Company must be one the user can read, including User Permissions.
  * Every link value must exist and be readable by the user.
  * User Permissions on Customer, Supplier, Warehouse and Cost Center are applied inside the SQL.
  * Every section checks DocType or Report permission and shows a lock card or "no access" state instead of data.
  * Values are always bound parameters. Raw SQL never reaches the client.
* **Caching:**
  * Each section's result is cached in Redis for 15 minutes, keyed by section, user, filter hash
    and a data-version key.
  * The data version changes on submit, cancel or update-after-submit of Sales/Purchase
    Invoice/Order, Delivery Note, Purchase Receipt, Stock Entry, Stock Reconciliation, Landed Cost
    Voucher, Journal Entry, Payment Entry, Period Closing Voucher, Invoice Discounting and Asset
    (`hooks.py`). Stale numbers are never served after a posting.
  * **Refresh** bypasses the cache. The toolbar shows "Data as of …" and a *cached* badge.
* **Loading:**
  * The four KPI groups and the active tab load in parallel.
  * Other tabs load only when opened.
  * Identical in-flight calls are de-duplicated.
  * Stale responses are ignored when filters change mid-flight.

### KPI definitions (and the report each one reconciles with)

| KPI | Definition | Matches |
|---|---|---|
| Total Sales | Σ Net Amount (company currency, pre-tax) on submitted non-return Sales Invoice items | Sales Register (non-returns) |
| Net Sales | Total Sales + returns (credit notes) | Item-wise Sales Register / Sales Register net total |
| Sales Growth % | (Net − comparison Net) ÷ \|comparison Net\| | – |
| Sales Order Value | Σ Net Amount on submitted Sales Order items by transaction date | Sales Order Analysis |
| Outstanding / Overdue Receivables | Payment Ledger balance (Customer, delinked = 0) on To Date; overdue = positive outstanding with due date < To Date | Accounts Receivable |
| Average Order Value | Total Sales ÷ number of non-return invoices | – |
| Total Purchase, PO Value, Payables | Same rules on the buying side | Purchase Register, Purchase Order Analysis, Accounts Payable |
| Total Stock Value / Qty | Σ stock_value_difference / actual_qty of SLE ≤ To Date (is_cancelled = 0) | Stock Balance |
| Inventory Turnover *(estimate)* | Issued value (internal transfers excluded) ÷ average(opening, closing) value | – |
| Slow-moving Stock | Value of item-warehouse positions with no outward SLE in the 90 days before min(To Date, today) | Stock Ageing |
| Below Reorder Level | Bins with projected qty < Item Reorder level (live) | Stock Projected Qty |
| Expiry Risk | Batches with qty that are expired or expire within 30 days × average valuation rate | Batch Item Expiry Status |
| Income / Expenses / Net Profit | GL (is_cancelled = 0, default/blank finance book, Period Closing Vouchers excluded) on Income/Expense accounts | Profit and Loss Statement |
| Gross Profit | Income − expenses on "Cost of Goods Sold" type accounts | – |
| Cash & Bank | Closing balance of Bank and Cash type accounts on To Date | General Ledger / Balance Sheet |

Inventory does not double count. At company level, internal transfers net to zero, so they are excluded
from inward/outward figures. With a Warehouse filter they are real receipts and issues for that
warehouse, so they are included. Closing values always use every SLE.

### Tabs

* **Sales:**
  * Charts: trend (with comparison and moving average), SO vs SI, returns, top customers and items,
    item group, territory, sales person, and branch.
  * Tables: customer-wise, item-wise, sales-person performance, monthly comparison,
    outstanding & aging, SO fulfillment, and returns & cancellations.
* **Purchase:**
  * The same charts as Sales, for suppliers.
  * Tables: supplier-wise, item-wise, PO fulfillment, aging, purchase price trend, and returns & cancellations.
* **Inventory:**
  * Charts: movement (inward/outward plus closing value), value by warehouse and item group,
    turnover, and FIFO aging.
  * Tables: warehouse summary, item stock & valuation, turnover, aging, slow/non-moving,
    below reorder, batches, serial nos, stock reconciliations, and movement ledger (links to each SLE and voucher).
* **Accounting:**
  * A Balance Sheet strip with a balance check.
  * Charts: income vs expenses, gross vs net profit, AR vs AP, cash flow, revenue and expense by
    account, and cost-center profitability.
  * Tables: P&L, Balance Sheet, cash flow, GL summary, AR and AP aging, and cost centers.
* **Insights:**
  * PoP and YoY growth, MoM, and 3- and 6-month moving averages.
  * Pareto 80/20 for customers and items, with contribution %.
  * Top and bottom performers, and the fastest growing and declining customers.
  * Gross and net margin trend.
  * A 3-month sales forecast (Holt's linear smoothing with a ±1.96·RMSE band, needs 6+ months of history).
  * Anomaly detection: robust z-score on daily sales and purchases, plus expense-account spikes.
  * Forecasts and anomalies are labelled **estimates**.

Interactivity:

* KPI cards open the matching report with filters applied.
* Clicking a chart bar or slice drills down to the list or report.
* Tables can be searched, sorted and paginated, and show totals rows.
* Every table exports to **Excel** (server-side `xlsxutils`) or **CSV**.
* KPI summary export (Excel/CSV), and Print / Save as PDF (print stylesheet).
* **Saved views** store filter sets in `BI Saved Filter`. They can be private or shared, and one can be
  your default. The active tab, collapsed KPI groups, granularity and filter panel are remembered per browser.

## Testing

### Automated

```bash
bench --site <site> set-config allow_tests true      # dev/test sites only
bench --site <site> run-tests --module bi_dashboard.tests.test_bi_dashboard
```

The tests cover:

* the period, bucket, Pareto, forecast, anomaly and moving-average helpers;
* filter validation (unknown company, injected values, From > To) and Guest denial;
* reconciliation against Sales Register, Purchase Register, AR, AP, P&L, Stock Balance and the
  Balance Sheet balance check, using the site's own data for its first company and current fiscal year.

### Data accuracy (manual)

1. Pick a company and fiscal year on the dashboard.
2. Click each KPI card. The opened report must show the same total:
   * Net Sales: Item-wise Sales Register "Amount" total.
   * Receivables: Accounts Receivable "Outstanding" total, with report date = To Date.
   * Stock Value: Stock Balance "Balance Value" total. Generate the background report first.
   * Income/Expense/Net Profit: Profit and Loss Statement totals.
3. Accounting tab: the Balance check must read **Balanced ✓**. Total Assets and Total Liabilities
   must equal the Balance Sheet report.
4. Submit, then cancel, a test Sales Invoice. The KPIs update on the next load with no manual refresh,
   and the cancelled document appears under *Returns & Cancellations*.

### Permissions

1. Create a user with only **Sales User**. They see Sales KPIs and the Sales tab. Purchase, Stock and
   Accounting sections show lock cards or "no access" states.
2. Add a **User Permission** Customer = X. Every sales figure and table shows only customer X.
3. Add a User Permission Company = A on a multi-company site. Company B is rejected:
   `PermissionError` if forced through the API.
4. Saved views: another user can see a view only when it is *Shared*, and can never delete it.

### Performance

* Measured on the dev site: uncached sections take 4–260 ms; cached calls take under 1 ms.
* For large sites, watch the Network tab. Each section is one request, and Refresh recomputes it.
* Queries filter on `company`, `posting_date`, `is_cancelled` and `docstatus`, which are covered by
  ERPNext's standard indexes on GL Entry, Stock Ledger Entry, Payment Ledger Entry and the invoice tables.
* Tables return at most 500 rows (aggregated); the ledger tab shows the latest 500 SLEs.
* Excel export accepts at most 20,000 rows.

## User guide

`bi_dashboard/public/docs/bi_dashboard_guide.html` explains every KPI card, chart and report table: what it
shows, how it is calculated, which ERPNext report it matches, and what clicking it does. It is served at
`/assets/bi_dashboard/docs/bi_dashboard_guide.html` and opens from the dashboard's page menu
(**⋯ → Help: what each card & chart shows**). It is a static page containing no business data.

## Themes

The page ships three looks that share the same markup. Pick one from the page menu
(**⋯ → Theme: Gradient Pro / Clean / Maximal**); the choice is remembered per browser.

* **Gradient Pro** (default): calm white glass cards on a soft mesh-gradient backdrop, an animated
  gradient header, gradient borders and icon chips per area (Sales indigo→cyan, Purchase violet→pink,
  Inventory emerald→cyan, Accounting amber→rose, Insights blue→violet). Interactive touches: KPI values count up,
  cards tilt slightly with a pointer-following spotlight, a current-vs-previous bar on each card, and a
  sliding gradient tab indicator. All motion is disabled under "reduce motion".
* **Maximal**: saturated colour per area (Sales pink, Purchase violet, Inventory teal,
  Accounting amber, Insights blue), thick ink outlines, hard offset shadows, patterned cards, Fraunces
  display type and JetBrains Mono numerals (loaded from Google Fonts, with serif/monospace fallbacks).
* **Clean**: soft cards, subtle shadows, Inter.

Both follow the desk's light/dark theme.

## Demo data (development sites only)

`bi_dashboard/demo.py` posts about 900 realistic, submitted documents covering 24 months, so that every
card, chart and table has values. Documents are posted strictly in date order, so no stock reposting is needed.

The data includes:

* purchase orders/invoices and sales orders/invoices with stock;
* credit notes and debit notes;
* customer and supplier payments, with some invoices left overdue;
* monthly expense journals and quarterly interest income;
* stock transfers, material issues and stock reconciliations;
* a seasonal growth trend, plus deliberate one-off spikes for anomaly detection.

```bash
bench --site <site> execute bi_dashboard.demo.create_demo_data --kwargs "{'company': 'SK'}"
bench --site <site> execute bi_dashboard.demo.delete_demo_data --kwargs "{'company': 'SK'}"
```

* The script also creates any masters the documents need: fiscal years, territories, sales persons,
  cost centers, item groups, items with HSN codes and reorder levels, and extra customers and suppliers.
* Every created transaction is logged in `sites/<site>/private/files/bi_demo_<company>.json`.
  `delete_demo_data` cancels and deletes exactly those documents, newest first. It throttles itself
  so the background job queue never overflows, and clears the now-pointless queued reposts.
  Masters are kept.
* The batch/expiry demo item is created only when *Stock Settings → Activate Serial / Batch No for Item*
  is enabled. Until then the Expiry Risk card and the Batches / Serial Nos tables stay empty.
