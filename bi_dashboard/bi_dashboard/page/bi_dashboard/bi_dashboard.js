// BI Dashboard — dynamic Business Intelligence page for ERPNext.
// All numbers come from whitelisted methods in bi_dashboard.api.*; the client only sends filter values.

frappe.provide("bi_dashboard");

frappe.pages["bi-dashboard"].on_page_load = function (wrapper) {
	wrapper.bi = new bi_dashboard.Dashboard(wrapper);
};

const API = "bi_dashboard.api.";
const KPI_GROUPS = [
	{ key: "sales", label: __("Sales"), icon: "trend", desc: __("Revenue, orders and receivables") },
	{ key: "purchase", label: __("Purchase"), icon: "bag", desc: __("Spend, orders and payables") },
	{ key: "inventory", label: __("Inventory"), icon: "box", desc: __("Stock value, movement and risk") },
	{ key: "accounting", label: __("Accounting"), icon: "bank", desc: __("Income, expenses, profit and cash") },
];
const TABS = [
	{ key: "sales", label: __("Sales"), icon: "trend" },
	{ key: "purchase", label: __("Purchase"), icon: "bag" },
	{ key: "inventory", label: __("Inventory"), icon: "box" },
	{ key: "accounting", label: __("Accounting"), icon: "bank" },
	{ key: "insights", label: __("Insights"), icon: "spark" },
];

// Small stroke icon set (inherits currentColor) so the page does not depend on the desk icon sprite.
const ICON_PATHS = {
	trend: "M3 17l6-6 4 4 8-8M14 7h7v7",
	trend_down: "M3 7l6 6 4-4 8 8M14 17h7v-7",
	bag: "M6 7h12l-1 13H7L6 7zM9 7a3 3 0 0 1 6 0",
	box: "M3 7.5l9-4.5 9 4.5-9 4.5-9-4.5zM3 7.5v9l9 4.5 9-4.5v-9M12 12v9",
	bank: "M3 10h18M5 10v7M9.5 10v7M14.5 10v7M19 10v7M3 20h18M12 3l9 5H3l9-5z",
	spark: "M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5L18 18M6 18l2.5-2.5M15.5 8.5L18 6",
	money: "M12 2v20M17 6H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6",
	receipt: "M5 3v18l2.5-1.5L10 21l2-1.5 2 1.5 2.5-1.5L19 21V3l-2.5 1.5L14 3l-2 1.5L10 3 7.5 4.5 5 3zM9 9h6M9 13h6",
	clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3 2",
	alert: "M12 9v4M12 17h.01M10.3 3.9L2 18a2 2 0 0 0 1.7 3h16.6a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z",
	layers: "M12 3l9 5-9 5-9-5 9-5zM3 13l9 5 9-5",
	cycle: "M21 12a9 9 0 0 1-15.5 6.2M3 12a9 9 0 0 1 15.5-6.2M18 2v4h-4M6 22v-4h4",
	hourglass: "M6 3h12M6 21h12M7 3c0 5 10 5 10 9s-10 4-10 9M17 3c0 5-10 5-10 9",
	percent: "M19 5L5 19M7 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM17 19a2 2 0 1 0 0-4 2 2 0 0 0 0 4z",
	wallet: "M3 7h15a3 3 0 0 1 3 3v7a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V7zM3 7l12-4v4M16 14h.01",
	lock: "M6 11h12v10H6V11zM8 11V7a4 4 0 0 1 8 0v4",
	chart: "M4 20V10M10 20V4M16 20v-7M22 20H2",
	calendar: "M4 6h16v15H4V6zM4 10h16M8 3v4M16 3v4",
	filter: "M3 5h18l-7 8v6l-4 2v-8L3 5z",
};
const icon = (name, size = 16) =>
	`<svg class="bi-icon" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${ICON_PATHS[name] || ICON_PATHS.chart}"/></svg>`;
const KPI_ICONS = {
	total_sales: "money", net_sales: "money", sales_growth: "trend", avg_order_value: "receipt", sales_order_value: "receipt",
	outstanding_receivables: "clock", overdue_receivables: "alert",
	total_purchase: "bag", purchase_growth: "trend", purchase_order_value: "receipt", outstanding_payables: "clock", overdue_payables: "alert",
	stock_value: "box", stock_qty: "layers", inventory_turnover: "cycle", slow_moving_value: "hourglass", below_reorder: "alert", expiry_risk: "hourglass",
	income: "trend", expense: "trend_down", gross_profit: "percent", net_profit: "percent", cash_bank: "wallet",
};
const MULTI_FILTERS = [
	["customer", __("Customer"), "Customer"],
	["supplier", __("Supplier"), "Supplier"],
	["item", __("Item"), "Item"],
	["item_group", __("Item Group"), "Item Group"],
	["warehouse", __("Warehouse"), "Warehouse", true],
	["sales_person", __("Sales Person"), "Sales Person"],
	["cost_center", __("Cost Center"), "Cost Center", true],
	["project", __("Project"), "Project", true],
	["branch", __("Branch"), "Branch"],
];
const COLORS = {
	primary: "#4F6BED",
	compare: "#A3AEC2",
	accent: "#F5A524",
	positive: "#16B378",
	negative: "#EF5350",
	violet: "#8B5CF6",
	teal: "#14B8A6",
	palette: ["#4F6BED", "#8B5CF6", "#14B8A6", "#F5A524", "#EF5350", "#0EA5E9", "#EC4899", "#16B378", "#F97316", "#6366F1", "#A3AEC2"],
};

// Two visual themes share the same markup: "max" (maximalist, default) and "clean".
const THEME_COLORS = {
	clean: { ...COLORS },
	max: {
		primary: "#3D5AFE", compare: "#9E9E9E", accent: "#FFB000", positive: "#00C853", negative: "#FF1744",
		violet: "#7B2FF7", teal: "#00C2A8",
		palette: ["#FF3D7F", "#7B2FF7", "#00C2A8", "#FFB000", "#3D5AFE", "#FF6B35", "#00C853", "#E040FB", "#00B0FF", "#FF1744", "#9E9E9E"],
	},
};
THEME_COLORS.pro = {
	primary: "#6366F1", compare: "#A5B4C8", accent: "#F59E0B", positive: "#10B981", negative: "#F43F5E",
	violet: "#8B5CF6", teal: "#14B8A6",
	palette: ["#6366F1", "#06B6D4", "#10B981", "#F59E0B", "#EC4899", "#8B5CF6", "#F97316", "#14B8A6", "#3B82F6", "#F43F5E", "#A5B4C8"],
};
const THEMES = [
	{ key: "pro", label: __("Gradient Pro") },
	{ key: "clean", label: __("Clean") },
	{ key: "max", label: __("Maximal") },
];
bi_dashboard.set_theme = (theme) => Object.assign(COLORS, THEME_COLORS[theme] || THEME_COLORS.pro);
const REDUCED_MOTION = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

bi_dashboard.Dashboard = class Dashboard {
	constructor(wrapper) {
		this.wrapper = wrapper;
		this.page = frappe.ui.make_app_page({
			parent: wrapper,
			title: __("Business Intelligence"),
			single_column: true,
		});
		this.inflight = {};
		this.seq = 0;
		this.controls = {};
		this.charts = {};
		this.loaded_tabs = {};
		this.generated = {};
		this.active_tab = TABS.some((t) => t.key === this.get_pref("active_tab")) ? this.get_pref("active_tab") : "sales";
		this.make_layout();
		this.page.set_primary_action(__("Refresh"), () => this.refresh(true), "refresh");
		this.page.add_menu_item(__("Toggle Filters"), () => this.toggle_filters());
		this.page.add_menu_item(__("Export KPI Summary (Excel)"), () => this.export_kpis("xlsx"));
		this.page.add_menu_item(__("Export KPI Summary (CSV)"), () => this.export_kpis("csv"));
		this.page.add_menu_item(__("Print / Save as PDF"), () => window.print());
		this.page.add_menu_item(__("Help: what each card & chart shows"), () =>
			window.open("/assets/bi_dashboard/docs/bi_dashboard_guide.html", "_blank", "noopener")
		);
		THEMES.forEach((t) => this.page.add_menu_item(__("Theme: {0}", [t.label]), () => this.set_theme_choice(t.key)));
		this.load_meta();
	}

	// ------------------------------------------------------------ layout
	make_layout() {
		this.$root = $(`<div class="bi-root">
			<div class="bi-hero">
				<div class="bi-hero-main">
					<div class="bi-hero-sticker">${__("Live ledger data")}</div>
					<div class="bi-hero-eyebrow">${icon("calendar", 14)} ${__("Reporting period")}</div>
					<div class="bi-period-value">—</div>
					<div class="bi-compare-value"></div>
				</div>
				<div class="bi-toolbar-right">
					<div class="dropdown bi-saved">
						<button class="btn bi-hero-btn dropdown-toggle" data-toggle="dropdown" data-bs-toggle="dropdown">${icon("layers", 14)} <span class="bi-saved-label">${__("Saved views")}</span></button>
						<div class="dropdown-menu dropdown-menu-right bi-saved-menu"></div>
					</div>
					<div class="bi-compare-select"></div>
					<button class="btn bi-hero-btn bi-filter-toggle">${icon("filter", 14)} <span>${__("Filters")}</span></button>
				</div>
				<div class="bi-refreshed"></div>
			</div>
			<div class="bi-filters">
				<div class="bi-filters-head">
					<div class="bi-filters-title">${icon("filter", 15)} ${__("Filters")}</div>
					<span class="bi-filter-hint"></span>
				</div>
				<div class="bi-filter-grid"></div>
				<div class="bi-filter-actions">
					<button class="btn btn-default btn-sm bi-clear">${__("Reset")}</button>
					<button class="btn btn-primary btn-sm bi-apply">${__("Apply filters")}</button>
				</div>
			</div>
			<div class="bi-kpis"></div>
			<div class="bi-tabs">
				<ul class="nav bi-tab-nav"></ul>
				<div class="bi-tab-panes"></div>
			</div>
		</div>`).appendTo(this.page.main);
		$(this.wrapper).addClass("bi-page");
		this.apply_theme(this.get_pref("theme_v2") || "pro");

		const $kpis = this.$root.find(".bi-kpis");
		KPI_GROUPS.forEach((g) => {
			$kpis.append(`<section class="bi-kpi-group" data-group="${g.key}">
				<header class="bi-kpi-group-title" title="${__("Click to collapse / expand")}">
					<span class="bi-group-icon">${icon(g.icon, 16)}</span>
					<span class="bi-group-text"><span class="bi-group-name">${g.label}</span><span class="bi-group-desc">${g.desc}</span></span>
					<span class="bi-caret">▾</span>
				</header>
				<div class="bi-kpi-row"></div>
			</section>`);
		});

		const $nav = this.$root.find(".bi-tab-nav");
		const $panes = this.$root.find(".bi-tab-panes");
		TABS.forEach((t) => {
			$(`<li class="nav-item"><a class="nav-link" data-tab="${t.key}">${icon(t.icon, 15)}<span>${t.label}</span></a></li>`).appendTo($nav);
			$panes.append(`<div class="bi-pane" data-tab="${t.key}"></div>`);
		});
		$nav.on("click", "a", (e) => this.show_tab($(e.currentTarget).data("tab")));

		this.$root.find(".bi-apply").on("click", () => this.apply());
		this.$root.find(".bi-clear").on("click", () => this.clear());
		this.$root.find(".bi-filter-toggle").on("click", () => this.toggle_filters());
		if (this.get_pref("filters_collapsed")) this.$root.find(".bi-filters").addClass("collapsed");

		// personalised layout: collapsible KPI groups (remembered per browser)
		const collapsed = this.get_pref("collapsed_groups") || [];
		collapsed.forEach((g) => this.$root.find(`.bi-kpi-group[data-group="${g}"]`).addClass("collapsed"));
		this.$root.find(".bi-kpi-group-title").on("click", (e) => {
			$(e.currentTarget).closest(".bi-kpi-group").toggleClass("collapsed");
			this.set_pref("collapsed_groups", this.$root.find(".bi-kpi-group.collapsed").map((_, el) => el.dataset.group).get());
		});

		this.$root.find(".bi-tab-nav").append(`<li class="bi-tab-indicator" aria-hidden="true"></li>`);
		this.bind_interactions();
		this.$root.find(".bi-saved").on("show.bs.dropdown", () => this.render_saved_menu());
		this.$root.find(".bi-saved > button").on("click", () => this.render_saved_menu());
	}

	// ------------------------------------------------------------ saved views
	async load_saved() {
		try {
			this.saved = await this.call("tools.list_saved_filters", {});
		} catch (e) {
			this.saved = [];
		}
		return this.saved;
	}

	render_saved_menu() {
		const $m = this.$root.find(".bi-saved-menu");
		const esc = frappe.utils.escape_html;
		const items = (this.saved || [])
			.map((s) => `<div class="dropdown-item bi-saved-item" data-name="${esc(s.name)}">
				<span class="bi-saved-title">${esc(s.title)}</span>
				${s.is_default ? `<span class="indicator-pill blue">${__("default")}</span>` : ""}
				${s.is_shared ? `<span class="indicator-pill gray">${s.mine ? __("shared") : esc(s.owner)}</span>` : ""}
				${s.mine ? `<a class="bi-saved-del text-muted" title="${__("Delete")}">✕</a>` : ""}
			</div>`)
			.join("");
		$m.html(`${items || `<div class="dropdown-item text-muted disabled">${__("No saved views yet")}</div>`}
			<div class="dropdown-divider"></div>
			<a class="dropdown-item bi-saved-new">${__("Save current filters…")}</a>`);
		$m.off("click");
		$m.on("click", ".bi-saved-del", (e) => {
			e.stopPropagation();
			const name = $(e.currentTarget).closest(".bi-saved-item").data("name");
			const s = this.saved.find((x) => x.name === name);
			frappe.confirm(__("Delete saved view {0}?", [esc(s.title)]), async () => {
				await frappe.call({ method: API + "tools.delete_saved_filter", args: { name } });
				await this.load_saved();
				frappe.show_alert({ message: __("Saved view deleted"), indicator: "green" });
			});
		});
		$m.on("click", ".bi-saved-item", (e) => {
			const s = this.saved.find((x) => x.name === $(e.currentTarget).data("name"));
			if (s) this.apply_saved(s);
		});
		$m.on("click", ".bi-saved-new", () => this.save_view_dialog());
	}

	save_view_dialog() {
		const d = new frappe.ui.Dialog({
			title: __("Save current filters"),
			fields: [
				{ fieldname: "title", fieldtype: "Data", label: __("Name"), reqd: 1 },
				{ fieldname: "is_default", fieldtype: "Check", label: __("Open with this view by default") },
				{ fieldname: "is_shared", fieldtype: "Check", label: __("Share with other dashboard users") },
			],
			primary_action_label: __("Save"),
			primary_action: async (v) => {
				await frappe.call({
					method: API + "tools.save_filter",
					args: { title: v.title, filters: JSON.stringify(this.get_filter_values()), is_default: v.is_default ? 1 : 0, is_shared: v.is_shared ? 1 : 0 },
				});
				d.hide();
				await this.load_saved();
				this.$root.find(".bi-saved-label").text(v.title);
				frappe.show_alert({ message: __("Saved view {0}", [frappe.utils.escape_html(v.title)]), indicator: "green" });
			},
		});
		d.show();
	}

	async apply_saved(s, run = true) {
		const f = s.filters || {};
		this.initializing = true;
		const jobs = [];
		if (f.company && f.company !== this.controls.company.get_value()) jobs.push(this.controls.company.set_value(f.company));
		this.current_company = f.company || this.current_company;
		for (const k of ["fiscal_year", "from_date", "to_date"]) if (f[k] !== undefined) jobs.push(this.controls[k].set_value(f[k]));
		jobs.push(this.controls.compare.set_value(f.compare || "previous_period"));
		MULTI_FILTERS.forEach(([k]) => this.controls[k] && jobs.push(this.controls[k].set_value(f[k] || [])));
		await Promise.all(jobs);
		this.initializing = false;
		this.$root.find(".bi-saved-label").text(s.title);
		if (run) this.apply();
	}

	apply_theme(theme) {
		this.theme = THEMES.some((t) => t.key === theme) ? theme : "pro";
		$(this.wrapper).attr("data-bi-theme", this.theme);
		bi_dashboard.set_theme(this.theme);
	}

	set_theme_choice(theme) {
		this.apply_theme(theme);
		this.set_pref("theme_v2", this.theme);
		// charts take their colours at render time; re-render the open tab (served from cache)
		this.loaded_tabs = {};
		this.show_tab(this.active_tab);
		requestAnimationFrame(() => this.move_tab_indicator());
		frappe.show_alert({ message: __("Theme: {0}", [THEMES.find((t) => t.key === this.theme).label]), indicator: "blue" }, 2);
	}

	// ------------------------------------------------------------ interactions (Gradient Pro)
	bind_interactions() {
		// cards tilt a little and carry a soft spotlight that follows the pointer
		const $k = this.$root.find(".bi-kpis");
		$k.on("pointermove", ".bi-card:not(.skeleton)", (e) => {
			if (this.theme !== "pro" || REDUCED_MOTION) return;
			const el = e.currentTarget;
			const r = el.getBoundingClientRect();
			const x = (e.clientX - r.left) / r.width;
			const y = (e.clientY - r.top) / r.height;
			el.style.setProperty("--px", `${(x * 100).toFixed(1)}%`);
			el.style.setProperty("--py", `${(y * 100).toFixed(1)}%`);
			el.style.setProperty("--rx", `${((0.5 - y) * 5).toFixed(2)}deg`);
			el.style.setProperty("--ry", `${((x - 0.5) * 7).toFixed(2)}deg`);
		});
		$k.on("pointerleave", ".bi-card", (e) => {
			["--rx", "--ry"].forEach((v) => e.currentTarget.style.setProperty(v, "0deg"));
		});
		$(window).on("resize.bi", frappe.utils.debounce(() => this.move_tab_indicator(), 100));
	}

	move_tab_indicator() {
		const $nav = this.$root.find(".bi-tab-nav");
		const $a = $nav.find("a.active");
		const $ind = $nav.find(".bi-tab-indicator");
		if (!$a.length || !$ind.length) return;
		const nav = $nav[0].getBoundingClientRect();
		const r = $a[0].getBoundingClientRect();
		$ind.css({ width: r.width, transform: `translate(${r.left - nav.left + $nav[0].scrollLeft}px, ${r.top - nav.top}px)`, height: r.height });
	}

	count_up($row) {
		if (REDUCED_MOTION || this.theme !== "pro") return;
		$row.find(".bi-card-value[data-target]").each((_, el) => {
			const target = Number(el.dataset.target);
			const { format, currency } = el.dataset;
			const final = el.innerHTML;
			if (!isFinite(target) || target === 0) return;
			const start = performance.now();
			const dur = 900;
			const step = (now) => {
				const t = Math.min(1, (now - start) / dur);
				const ease = 1 - Math.pow(1 - t, 3);
				el.textContent = this.fmt(target * ease, format, currency, true);
				if (t < 1) requestAnimationFrame(step);
				else el.innerHTML = final;
			};
			requestAnimationFrame(step);
		});
	}

	toggle_filters() {
		const $f = this.$root.find(".bi-filters").toggleClass("collapsed");
		this.set_pref("filters_collapsed", $f.hasClass("collapsed") ? 1 : 0);
	}

	get_pref(key) {
		try {
			return JSON.parse(localStorage.getItem("bi_dashboard:" + key));
		} catch (e) {
			return null;
		}
	}

	set_pref(key, value) {
		try {
			localStorage.setItem("bi_dashboard:" + key, JSON.stringify(value));
		} catch (e) {
			// storage unavailable; preference simply isn't remembered
		}
	}

	// ------------------------------------------------------------ filters
	async load_meta() {
		this.set_kpi_skeletons();
		try {
			this.meta = await this.call("dashboard.get_filter_meta", {});
		} catch (e) {
			this.$root.find(".bi-kpis").html(this.error_state(e));
			return;
		}
		await this.make_filters();
		const saved = await this.load_saved();
		const def = saved.find((s) => s.is_default);
		if (def) await this.apply_saved(def, false);
		this.apply();
	}

	async make_filters() {
		const m = this.meta;
		this.initializing = true;
		this.current_company = m.company;
		const $grid = this.$root.find(".bi-filter-grid").empty();
		const add = (df) => {
			const $w = $(`<div class="bi-filter" data-fieldname="${df.fieldname}"></div>`).appendTo($grid);
			const c = frappe.ui.form.make_control({ parent: $w, df, render_input: true });
			c.refresh();
			this.controls[df.fieldname] = c;
			return c;
		};

		add({
			fieldtype: "Link",
			fieldname: "company",
			label: __("Company"),
			options: "Company",
			reqd: 1,
			get_query: () => ({ filters: { name: ["in", m.companies] } }),
			onchange: () => this.company_changed(),
		});
		add({
			fieldtype: "Link",
			fieldname: "fiscal_year",
			label: __("Financial Year"),
			options: "Fiscal Year",
			get_query: () => ({ filters: { disabled: 0 } }),
			onchange: () => this.fiscal_year_changed(),
		});
		add({ fieldtype: "Date", fieldname: "from_date", label: __("From Date"), reqd: 1 });
		add({ fieldtype: "Date", fieldname: "to_date", label: __("To Date"), reqd: 1 });

		MULTI_FILTERS.forEach(([key, label, doctype, company_scoped]) => {
			const info = m.filters[key] || {};
			if (!info.available) return;
			if (key === "branch" && !m.branch_dimension) return; // Branch isn't a dimension on transactions here
			add({
				fieldtype: "MultiSelectList",
				fieldname: key,
				label,
				options: doctype,
				get_data: (txt) => {
					const filters = company_scoped ? { company: this.controls.company.get_value() } : {};
					return frappe.db.get_link_options(doctype, txt, filters, 20);
				},
			});
		});

		const $cmp = this.$root.find(".bi-compare-select");
		this.controls.compare = frappe.ui.form.make_control({
			parent: $cmp,
			df: {
				fieldtype: "Select",
				fieldname: "compare",
				options: [
					{ value: "previous_period", label: __("vs Previous Period") },
					{ value: "last_year", label: __("vs Same Period Last Year") },
				],
				onchange: () => !this.initializing && this.filters && this.apply(),
			},
			render_input: true,
			only_input: true,
		});
		await Promise.all([
			this.controls.company.set_value(m.company),
			this.controls.fiscal_year.set_value(m.fiscal_year || ""),
			this.controls.from_date.set_value(m.from_date),
			this.controls.to_date.set_value(m.to_date),
			this.controls.compare.set_value("previous_period"),
		]);
		this.initializing = false;
	}

	async company_changed() {
		if (this.initializing) return;
		const company = this.controls.company.get_value();
		if (!company || company === this.current_company) return;
		this.current_company = company;
		// company-scoped selections no longer apply
		["warehouse", "cost_center", "project"].forEach((k) => this.controls[k]?.set_value([]));
		const meta = await this.call("dashboard.get_filter_meta", { company });
		this.meta.currency = meta.currency;
		if (meta.fiscal_year) {
			this.controls.fiscal_year.set_value(meta.fiscal_year);
			this.controls.from_date.set_value(meta.from_date);
			this.controls.to_date.set_value(meta.to_date);
		}
	}

	async fiscal_year_changed() {
		if (this.initializing) return;
		const fy = this.controls.fiscal_year.get_value();
		if (!fy) return;
		const r = await this.call("dashboard.get_fiscal_year", { fiscal_year: fy });
		this.controls.from_date.set_value(r.from_date);
		this.controls.to_date.set_value(r.to_date);
	}

	get_filter_values() {
		const v = {};
		["company", "fiscal_year", "from_date", "to_date"].forEach((k) => (v[k] = this.controls[k].get_value() || null));
		MULTI_FILTERS.forEach(([k]) => {
			if (this.controls[k]) {
				const val = this.controls[k].get_value();
				if (val && val.length) v[k] = val;
			}
		});
		v.compare = this.controls.compare.get_value() || "previous_period";
		return v;
	}

	apply() {
		const v = this.get_filter_values();
		if (!v.company || !v.from_date || !v.to_date) {
			frappe.msgprint(__("Company, From Date and To Date are required"));
			return;
		}
		if (v.from_date > v.to_date) {
			frappe.msgprint(__("From Date must be before To Date"));
			return;
		}
		this.current_company = v.company;
		this.filters = v;
		const active = MULTI_FILTERS.filter(([k]) => v[k]).length;
		this.$root.find(".bi-filter-hint").text(active ? __("{0} dimension filter(s) active", [active]) : "");
		this.$root.find(".bi-filter-toggle span").text(active ? __("Filters ({0})", [active]) : __("Filters"));
		this.refresh(false);
	}

	async clear() {
		const m = await this.call("dashboard.get_filter_meta", { company: this.meta.company });
		this.initializing = true;
		this.current_company = m.company;
		await Promise.all([
			...MULTI_FILTERS.map(([k]) => this.controls[k]?.set_value([])),
			this.controls.company.set_value(m.company),
			this.controls.fiscal_year.set_value(m.fiscal_year || ""),
			this.controls.from_date.set_value(m.from_date),
			this.controls.to_date.set_value(m.to_date),
			this.controls.compare.set_value("previous_period"),
		]);
		this.initializing = false;
		this.apply();
	}

	// ------------------------------------------------------------ data loading
	call(method, args) {
		// de-duplicate identical in-flight requests
		const key = method + JSON.stringify(args);
		if (this.inflight[key]) return this.inflight[key];
		const p = new Promise((resolve, reject) => {
			frappe.call({
				method: API + method,
				args,
				error: (r) => reject(r),
				callback: (r) => resolve(r.message),
			}).fail?.((e) => reject(e));
		}).finally(() => delete this.inflight[key]);
		this.inflight[key] = p;
		return p;
	}

	args(extra = {}) {
		return { filters: JSON.stringify(this.filters), ...extra };
	}

	refresh(force) {
		if (!this.filters) return;
		const seq = ++this.seq;
		this.generated = {};
		this.loaded_tabs = {};
		this.load_kpis(seq, force);
		this.show_tab(this.active_tab, force, seq);
	}

	load_kpis(seq, force) {
		this.set_kpi_skeletons();
		KPI_GROUPS.forEach((g) => {
			this.call("dashboard.get_kpis", this.args({ group: g.key, refresh: force ? 1 : 0 }))
				.then((r) => {
					if (seq !== this.seq) return;
					this.kpi_data = this.kpi_data || {};
					this.kpi_data[g.key] = r;
					this.render_kpis(g.key, r);
					this.set_period(r);
					this.mark_generated("kpi_" + g.key, r);
				})
				.catch((e) => {
					if (seq !== this.seq) return;
					this.$root.find(`.bi-kpi-group[data-group="${g.key}"] .bi-kpi-row`).html(this.error_state(e));
				});
		});
	}

	set_period(r) {
		this.$root.find(".bi-period-value").text(r.period);
		this.$root.find(".bi-compare-value").text(__("compared with {0}", [r.compare_period]));
	}

	mark_generated(key, r) {
		this.generated[key] = r;
		const times = Object.values(this.generated).map((x) => x.generated_on).filter(Boolean).sort();
		if (!times.length) return;
		const cached = Object.values(this.generated).some((x) => x.from_cache);
		this.$root
			.find(".bi-refreshed")
			.html(
				`${__("Data as of")} ${frappe.datetime.str_to_user(times[0])}` +
					(cached ? ` <span class="indicator-pill gray" title="${__("Served from cache; click Refresh to recompute")}">${__("cached")}</span>` : "")
			);
	}

	show_tab(tab, force = false, seq = this.seq) {
		this.active_tab = tab;
		this.set_pref("active_tab", tab);
		this.$root.find(".bi-tab-nav a").removeClass("active").filter(`[data-tab="${tab}"]`).addClass("active");
		this.$root.find(".bi-pane").hide().filter(`[data-tab="${tab}"]`).show();
		requestAnimationFrame(() => this.move_tab_indicator());
		if (!this.filters || this.loaded_tabs[tab]) return;
		this.loaded_tabs[tab] = true;
		const $pane = this.$root.find(`.bi-pane[data-tab="${tab}"]`);
		if (tab === "sales") {
			new bi_dashboard.SalesTab(this, $pane).load(seq, force);
		} else {
			new bi_dashboard.SectionTab(this, $pane, bi_dashboard.sections[tab]).load(seq, force);
		}
	}

	// ------------------------------------------------------------ KPI rendering
	set_kpi_skeletons() {
		this.$root.find(".bi-kpi-row").each((_, el) => {
			$(el).html(Array(5).fill(`<div class="bi-card skeleton"><div class="bi-card-top"><div class="sk sk-icon"></div><div class="sk sk-1"></div></div><div class="sk sk-2"></div><div class="sk sk-3"></div></div>`).join(""));
		});
	}

	render_kpis(group, r) {
		const $row = this.$root.find(`.bi-kpi-group[data-group="${group}"] .bi-kpi-row`).empty();
		r.cards.forEach((c) => $row.append(this.card_html(c, r.currency)));
		this.count_up($row);
		$row.find(".bi-card[data-route]").on("click", (e) => {
			const c = r.cards.find((x) => x.key === $(e.currentTarget).data("key"));
			this.open_route(c.route);
		});
	}

	card_html(c, currency) {
		const esc = frappe.utils.escape_html;
		const ic = `<span class="bi-card-icon">${icon(KPI_ICONS[c.key] || "chart", 16)}</span>`;
		if (c.denied) {
			return `<div class="bi-card denied" title="${esc(c.tooltip)}">
				<div class="bi-card-top"><span class="bi-card-icon">${icon("lock", 16)}</span><div class="bi-card-label">${c.label}</div></div>
				<div class="bi-card-value bi-muted">${__("No access")}</div>
				<div class="bi-card-foot"><span class="bi-muted">${esc(c.tooltip)}</span></div></div>`;
		}
		const value = this.fmt(c.value, c.format, currency, true);
		const full = this.fmt(c.value, c.format, currency, false);
		let delta = "";
		let vs = "";
		if (c.change_pct !== null && c.change_pct !== undefined) {
			const up = c.change_pct > 0;
			const good = c.change_pct === 0 ? null : up === !!c.higher_is_better;
			const cls = good === null ? "neutral" : good ? "positive" : "negative";
			const arrow = c.change_pct === 0 ? "•" : up ? "▲" : "▼";
			delta = `<span class="bi-delta ${cls}">${arrow} ${Math.abs(c.change_pct).toFixed(1)}%</span>`;
			vs = `<span class="bi-vs">${__("vs")} ${this.fmt(c.previous, c.format, currency, true)}</span>`;
		} else if (c.previous !== null && c.previous !== undefined) {
			// previous is 0: "new" only when there is something now, otherwise unchanged
			delta = Number(c.value) ? `<span class="bi-delta neutral">${__("new")}</span>` : `<span class="bi-delta neutral">${__("no change")}</span>`;
			vs = `<span class="bi-vs">${__("vs")} ${this.fmt(c.previous, c.format, currency, true)}</span>`;
		} else if (c.format === "percent" && (c.value === null || c.value === undefined)) {
			vs = `<span class="bi-vs">${__("No comparison data")}</span>`;
		}
		const sub = c.sub
			? `<div class="bi-card-sub"><span>${c.sub.label}</span><b>${this.fmt(c.sub.value, c.sub.format || (["percent", "ratio", "int"].includes(c.format) ? "currency" : c.format), currency, true)}</b></div>`
			: `<div class="bi-card-sub bi-card-sub-empty"></div>`;
		const tip = esc(`${c.label}: ${full}\n\n${c.tooltip || ""}`);
		const tone = c.format === "percent" && c.value ? ((c.value > 0) === !!c.higher_is_better ? "positive" : "negative") : Number(c.value) < 0 ? "negative" : "";
		return `<div class="bi-card ${c.route ? "clickable" : ""}" data-key="${c.key}" ${c.route ? 'data-route="1"' : ""} title="${tip}">
			<div class="bi-card-top">${ic}<div class="bi-card-label">${c.label}</div>${c.route ? `<span class="bi-card-go">↗</span>` : ""}</div>
			<div class="bi-card-value ${tone}" data-target="${Number(c.value) || 0}" data-format="${c.format}" data-currency="${currency}">${value}</div>
			${this.compare_bar(c)}
			<div class="bi-card-foot">${delta}${vs}</div>
			${sub}
		</div>`;
	}

	compare_bar(c) {
		// current vs previous as two thin bars (only when both are comparable positive amounts)
		const cur = Number(c.value), prev = Number(c.previous);
		if (c.previous === null || c.previous === undefined || !(cur > 0 || prev > 0) || cur < 0 || prev < 0) return "";
		const max = Math.max(cur, prev);
		return `<div class="bi-card-bar" title="${__("Current vs previous")}">
			<span class="bi-bar-cur" style="width:${((cur / max) * 100).toFixed(1)}%"></span>
			<span class="bi-bar-prev" style="width:${((prev / max) * 100).toFixed(1)}%"></span>
		</div>`;
	}

	fmt(value, format, currency, short) {
		if (value === null || value === undefined || value === "") return "—";
		const n = Number(value);
		switch (format) {
			case "percent":
				return `${n.toFixed(1)}%`;
			case "ratio":
				return `${n.toFixed(2)}×`;
			case "int":
				return format_number(n, null, 0);
			case "float":
				return short ? this.short(n) : format_number(n, null, 2);
			default:
				if (short && Math.abs(n) >= 10000) return `${get_currency_symbol(currency) || ""} ${this.short(n)}`;
				return format_currency(n, currency, Math.abs(n) >= 1000 ? 0 : 2);
		}
	}

	short(n) {
		const country = frappe.sys_defaults?.country;
		const s = frappe.utils.shorten_number(Math.abs(n), country, 5, 2);
		return (n < 0 ? "-" : "") + s;
	}

	open_route(route) {
		if (!route) return;
		if (route.type === "query-report") {
			frappe.route_options = Object.assign({}, route.filters);
			frappe.set_route("query-report", route.name);
		} else if (route.type === "List") {
			frappe.route_options = Object.assign({}, route.filters);
			frappe.set_route("List", route.doctype);
		} else if (route.type === "Form") {
			frappe.set_route("Form", route.doctype, route.name);
		}
	}

	export_kpis(format = "csv") {
		if (!this.kpi_data) return;
		const header = [__("Group"), __("KPI"), __("Current"), __("Previous"), __("Change %"), __("Calculation")];
		const rows = [];
		KPI_GROUPS.forEach((g) => {
			(this.kpi_data[g.key]?.cards || []).forEach((c) => {
				if (c.denied) return;
				rows.push([g.label, c.label, c.value ?? "", c.previous ?? "", c.change_pct ?? "", c.tooltip]);
			});
		});
		const title = `bi_kpi_summary_${this.filters.company}_${this.filters.from_date}_${this.filters.to_date}`;
		bi_dashboard.download(format, title, header, rows);
	}

	// ------------------------------------------------------------ states
	empty_state(title, msg) {
		return `<div class="bi-empty"><div class="bi-empty-icon">${icon("chart", 22)}</div><div class="bi-empty-title">${title}</div><div class="bi-empty-msg">${msg || ""}</div></div>`;
	}

	error_state(e) {
		let msg = __("Could not load data.");
		try {
			const server = e?._server_messages && JSON.parse(e._server_messages);
			if (server?.length) msg = JSON.parse(server[0]).message || msg;
			else if (e?.exc_type) msg = e.exc_type;
		} catch (_) {
			// keep generic message
		}
		return `<div class="bi-error">${frappe.utils.icon("solid-error", "sm")} ${frappe.utils.escape_html(String(msg).replace(/<[^>]+>/g, ""))}</div>`;
	}
};

// ============================================================ chart helper
bi_dashboard.chart = function (dash, $el, type, data, opts = {}) {
	$el.empty();
	const has_rows = (data.labels || []).length > 0;
	const has_data = (data.datasets || []).some((d) => (d.values || []).some((v) => Number(v) !== 0));
	if (!has_data) {
		$el.html(
			has_rows && opts.zero_note
				? dash.empty_state(__("All values are zero"), opts.zero_note)
				: dash.empty_state(__("No data"), __("Nothing recorded for the selected filters and period."))
		);
		return null;
	}
	const currency = dash.meta.currency;
	const chart = new frappe.Chart($el[0], {
		type,
		data,
		height: opts.height || 240,
		colors: opts.colors || COLORS.palette,
		axisOptions: { xIsSeries: opts.series ? 1 : 0, shortenYAxisNumbers: 1, xAxisMode: "tick" },
		barOptions: { spaceRatio: 0.4, stacked: opts.stacked ? 1 : 0 },
		lineOptions: { regionFill: 0, hideDots: data.labels.length > 20 ? 1 : 0, dotSize: 3 },
		tooltipOptions: { formatTooltipY: (v) => (opts.number ? format_number(v) : format_currency(v, currency, 0)) },
		maxSlices: 12,
		truncateLegends: 1,
	});
	if (opts.on_select) bi_dashboard.bind_drill(chart, $el, opts.on_select);
	return chart;
};

// Drill-down without frappe-charts' `isNavigable` (its bar overlay throws on redraw).
// Axis charts: remember the index the tooltip is showing; donut/pie: the clicked slice.
bi_dashboard.bind_drill = function (chart, $el, on_select) {
	chart._bi_index = -1;
	if (typeof chart.mapTooltipXPosition === "function") {
		const orig = chart.mapTooltipXPosition.bind(chart);
		chart.mapTooltipXPosition = function (relX, ...rest) {
			const pos = this.state?.xAxis?.positions || [];
			let best = -1, dist = Infinity;
			pos.forEach((p, i) => {
				if (Math.abs(p - relX) < dist) {
					dist = Math.abs(p - relX);
					best = i;
				}
			});
			this._bi_index = best;
			return orig(relX, ...rest);
		};
		$(chart.container).on("mouseleave", () => (chart._bi_index = -1));
	}
	$(chart.container).on("click", (e) => {
		let index = chart._bi_index;
		const slices = chart.components?.get?.("donutSlices") || chart.components?.get?.("pieSlices");
		if (slices?.store) index = slices.store.indexOf(e.target);
		if (index >= 0) on_select(index);
	});
	$el.addClass("bi-drillable").attr("title", __("Click a bar / slice to drill down"));
};

// ============================================================ downloads
// Excel is built server-side (frappe xlsxutils); CSV client-side. Data is what the user already sees.
bi_dashboard.download = function (format, title, header, rows) {
	const name = String(title).replace(/\W+/g, "_").toLowerCase();
	if (format === "xlsx") {
		open_url_post("/api/method/bi_dashboard.api.tools.export_xlsx", {
			title: name,
			columns: JSON.stringify(header),
			rows: JSON.stringify(rows),
		});
	} else {
		frappe.tools.downloadify([header, ...rows], null, name);
	}
};

// ============================================================ table helper
bi_dashboard.Table = class Table {
	constructor(dash, $el, { columns, rows, title, page_length = 15, note }) {
		Object.assign(this, { dash, $el, columns, rows: rows || [], title, page_length, note });
		this.page = 0;
		this.sort = null;
		this.search = "";
		this.render();
	}

	filtered() {
		let rows = this.rows;
		if (this.search) {
			const s = this.search.toLowerCase();
			rows = rows.filter((r) => this.columns.some((c) => String(r[c.key] ?? "").toLowerCase().includes(s)));
		}
		if (this.sort) {
			const { key, dir } = this.sort;
			rows = [...rows].sort((a, b) => {
				const x = a[key] ?? "", y = b[key] ?? "";
				const cmp = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
				return dir * cmp;
			});
		}
		return rows;
	}

	render() {
		this.$el.html(`<div class="bi-table">
			<div class="bi-table-toolbar">
				<input type="search" class="form-control input-xs bi-table-search" placeholder="${__("Search")}">
				<span class="text-muted bi-table-count"></span>
				<button class="btn btn-default btn-xs bi-table-export" data-format="xlsx">${frappe.utils.icon("download", "xs")} ${__("Excel")}</button>
				<button class="btn btn-default btn-xs bi-table-export" data-format="csv">${__("CSV")}</button>
			</div>
			<div class="bi-table-scroll"><table class="table table-sm"><thead></thead><tbody></tbody><tfoot></tfoot></table></div>
			<div class="bi-table-pager"></div>
			${this.note ? `<div class="bi-table-note text-muted">${this.note}</div>` : ""}
		</div>`);
		this.$el.find(".bi-table-search").on("input", frappe.utils.debounce((e) => {
			this.search = e.target.value;
			this.page = 0;
			this.draw();
		}, 250));
		this.$el.find(".bi-table-export").on("click", (e) => this.export($(e.currentTarget).data("format")));
		this.$el.find("thead").html(
			`<tr>${this.columns
				.map((c) => `<th class="${this.numeric(c) ? "text-right" : ""}" data-key="${c.key}">${c.label} <span class="bi-sort"></span></th>`)
				.join("")}</tr>`
		);
		this.$el.find("thead").on("click", "th", (e) => {
			const key = $(e.currentTarget).data("key");
			this.sort = this.sort?.key === key ? { key, dir: -this.sort.dir } : { key, dir: this.numeric(this.columns.find((c) => c.key === key)) ? -1 : 1 };
			this.draw();
		});
		this.$el.off("click.bipager").on("click.bipager", ".bi-pager-btn", (e) => {
			this.page = Number($(e.currentTarget).data("page"));
			this.draw();
		});
		this.draw();
	}

	numeric(c) {
		return ["currency", "float", "int", "percent", "auto"].includes(c.type);
	}

	cell(c, r) {
		if (c.type === "auto") c = Object.assign({}, c, { type: ["int", "percent", "float"].includes(r.format) ? r.format : "currency" });
		const v = r[c.key];
		const cur = this.dash.meta.currency;
		if (c.type === "link" && v) {
			const dt = typeof c.doctype === "function" ? c.doctype(r) : c.doctype;
			return `<a href="/app/${frappe.router.slug(dt)}/${encodeURIComponent(v)}">${frappe.utils.escape_html(v)}</a>`;
		}
		if (v === null || v === undefined || v === "") return "";
		if (c.type === "currency") return `<span class="${v < 0 ? "text-danger" : ""}">${format_currency(v, cur, 2)}</span>`;
		if (c.type === "float") return format_number(v, null, 2);
		if (c.type === "int") return format_number(v, null, 0);
		if (c.type === "percent") {
			// signed: 1 = up is good, -1 = up is bad (e.g. purchase prices)
			const sign = typeof c.signed === "function" ? c.signed(r) : c.signed;
			const good = sign ? Math.sign(v) * sign : 0;
			const cls = good > 0 ? "text-success" : good < 0 ? "text-danger" : "";
			return `<span class="${cls}">${Number(v).toFixed(1)}%</span>`;
		}
		if (c.type === "date") return frappe.datetime.str_to_user(v);
		if (c.type === "status") return `<span class="indicator-pill ${c.color?.(v) || "gray"}">${__(v)}</span>`;
		return frappe.utils.escape_html(String(v));
	}

	draw() {
		const rows = this.filtered();
		const pages = Math.max(1, Math.ceil(rows.length / this.page_length));
		this.page = Math.min(this.page, pages - 1);
		const slice = rows.slice(this.page * this.page_length, (this.page + 1) * this.page_length);
		const $tb = this.$el.find("tbody").empty();
		if (!slice.length) {
			$tb.html(`<tr><td colspan="${this.columns.length}" class="text-center text-muted bi-table-empty">${__("No records for the selected filters")}</td></tr>`);
		} else {
			slice.forEach((r) => {
				$tb.append(`<tr>${this.columns.map((c) => `<td class="${this.numeric(c) ? "text-right" : ""}">${this.cell(c, r)}</td>`).join("")}</tr>`);
			});
		}
		// totals row for currency/number columns that are additive
		const totals = this.columns.map((c) => (c.total ? rows.reduce((s, r) => s + (Number(r[c.key]) || 0), 0) : null));
		this.$el.find("tfoot").html(
			rows.length && totals.some((t) => t !== null)
				? `<tr>${this.columns.map((c, i) => `<td class="${this.numeric(c) ? "text-right" : ""}">${i === 0 ? `<b>${__("Total")}</b>` : totals[i] !== null ? `<b>${this.cell(c, { [c.key]: totals[i] })}</b>` : ""}</td>`).join("")}</tr>`
				: ""
		);
		this.$el.find("th .bi-sort").text("");
		if (this.sort) this.$el.find(`th[data-key="${this.sort.key}"] .bi-sort`).text(this.sort.dir > 0 ? "▲" : "▼");
		this.$el.find(".bi-table-count").text(__("{0} rows", [rows.length]));
		let pager = "";
		if (pages > 1) {
			for (let i = 0; i < pages && i < 50; i++) {
				pager += `<button class="btn btn-xs ${i === this.page ? "btn-primary" : "btn-default"} bi-pager-btn" data-page="${i}">${i + 1}</button>`;
			}
		}
		this.$el.find(".bi-table-pager").html(pager);
	}

	export(format = "csv") {
		const rows = this.filtered().map((r) => this.columns.map((c) => r[c.key] ?? ""));
		bi_dashboard.download(format, this.title || "bi_table", this.columns.map((c) => c.label), rows);
	}
};

// ============================================================ Sales tab
bi_dashboard.SalesTab = class SalesTab {
	constructor(dash, $pane) {
		this.dash = dash;
		this.$pane = $pane;
	}

	load(seq, force) {
		const d = this.dash;
		const gran = d.get_pref("sales_granularity") || "";
		this.$pane.html(`
			<div class="bi-section-toolbar">
				<div class="bi-gran"></div>
				<div class="bi-notes text-muted"></div>
			</div>
			<div class="bi-chart-grid">
				<div class="bi-chart-card span-2" data-chart="trend"><div class="bi-chart-title">${__("Sales Trend")} <small class="text-muted">${__("click a period to open its invoices")}</small></div><div class="bi-chart"></div></div>
				<div class="bi-chart-card" data-chart="so_vs_si"><div class="bi-chart-title">${__("Sales Orders vs Sales Invoices")}</div><div class="bi-chart"></div></div>
				<div class="bi-chart-card" data-chart="returns"><div class="bi-chart-title">${__("Sales Returns")}</div><div class="bi-chart"></div></div>
				<div class="bi-chart-card" data-chart="by_customer"><div class="bi-chart-title">${__("Top 10 Customers")}</div><div class="bi-chart"></div></div>
				<div class="bi-chart-card" data-chart="by_item"><div class="bi-chart-title">${__("Top 10 Items")}</div><div class="bi-chart"></div></div>
				<div class="bi-chart-card" data-chart="by_item_group"><div class="bi-chart-title">${__("Sales by Item Group")}</div><div class="bi-chart"></div></div>
				<div class="bi-chart-card" data-chart="by_territory"><div class="bi-chart-title">${__("Sales by Territory")}</div><div class="bi-chart"></div></div>
				<div class="bi-chart-card" data-chart="by_sales_person"><div class="bi-chart-title">${__("Sales by Sales Person")}</div><div class="bi-chart"></div></div>
				<div class="bi-chart-card" data-chart="by_branch"><div class="bi-chart-title">${__("Sales by Branch")}</div><div class="bi-chart"></div></div>
			</div>
			<div class="bi-report-block">
				<ul class="nav bi-subtab-nav"></ul>
				<div class="bi-subtab-body"></div>
			</div>`);
		this.$pane.find(".bi-chart").html(`<div class="sk sk-chart"></div>`);

		const gc = frappe.ui.form.make_control({
			parent: this.$pane.find(".bi-gran"),
			df: {
				fieldtype: "Select",
				fieldname: "granularity",
				options: [
					{ value: "", label: __("Auto granularity") },
					{ value: "daily", label: __("Daily") },
					{ value: "weekly", label: __("Weekly") },
					{ value: "monthly", label: __("Monthly") },
					{ value: "quarterly", label: __("Quarterly") },
					{ value: "yearly", label: __("Yearly") },
				],
				onchange: () => {
					const v = gc.get_value() || "";
					if (v === this.granularity) return;
					d.set_pref("sales_granularity", v);
					this.load(d.seq, false);
				},
			},
			render_input: true,
			only_input: true,
		});
		this.granularity = gran;
		gc.set_value(gran);

		const filters = Object.assign({}, d.filters, gran ? { granularity: gran } : {});
		d.call("sales.get_sales_analytics", { filters: JSON.stringify(filters), refresh: force ? 1 : 0 })
			.then((r) => {
				if (seq !== d.seq) return;
				this.data = r;
				d.mark_generated("sales", r);
				this.render(r);
			})
			.catch((e) => {
				if (seq !== d.seq) return;
				this.$pane.find(".bi-chart-grid").html(d.error_state(e));
			});
	}

	render(r) {
		const d = this.dash;
		const f = d.filters;
		this.$pane.find(".bi-notes").text((r.notes || []).join(" "));
		const $c = (k) => this.$pane.find(`[data-chart="${k}"] .bi-chart`);

		// trend with drill-down to invoices in the bucket
		const t = r.trend;
		bi_dashboard.chart(d, $c("trend"), "axis-mixed", {
			labels: t.labels,
			datasets: [
				{ name: __("Sales"), chartType: "bar", values: t.gross },
				{ name: __("Returns"), chartType: "bar", values: t.returns.map((v) => -v) },
				{ name: __("Net Sales"), chartType: "line", values: t.net },
				{ name: __("Prior net"), chartType: "line", values: t.previous },
				{ name: __("3-pt avg"), chartType: "line", values: t.moving_avg },
			],
		}, {
			height: 280,
			series: true,
			colors: [COLORS.primary, COLORS.negative, "#64748B", COLORS.compare, COLORS.accent],
			on_select: (i) => {
				const start = t.starts[i];
				const end = t.starts[i + 1] ? frappe.datetime.add_days(t.starts[i + 1], -1) : f.to_date;
				this.drill_invoices({ posting_date: ["Between", [start < f.from_date ? f.from_date : start, end > f.to_date ? f.to_date : end]] });
			},
		});

		if (r.so_vs_si) {
			bi_dashboard.chart(d, $c("so_vs_si"), "bar", {
				labels: r.so_vs_si.labels,
				datasets: [
					{ name: __("Sales Orders"), values: r.so_vs_si.orders },
					{ name: __("Sales Invoices"), values: r.so_vs_si.invoices },
				],
			}, { colors: [COLORS.palette[1], COLORS.primary], series: true });
		} else {
			$c("so_vs_si").html(d.empty_state(__("No access"), __("Needs read permission on Sales Order")));
		}

		bi_dashboard.chart(d, $c("returns"), "bar", {
			labels: t.labels,
			datasets: [{ name: __("Returns"), values: t.returns }],
		}, {
			colors: [COLORS.negative],
			series: true,
			on_select: (i) => {
				const start = t.starts[i];
				const end = t.starts[i + 1] ? frappe.datetime.add_days(t.starts[i + 1], -1) : f.to_date;
				this.drill_invoices({ is_return: 1, posting_date: ["Between", [start < f.from_date ? f.from_date : start, end > f.to_date ? f.to_date : end]] });
			},
		});

		const zero_note = (data) =>
			__("Net sales are zero for {0}: sales in the period are fully offset by returns.", [
				data.rows.map((x) => frappe.utils.escape_html(x.label)).join(", "),
			]);
		const bar = (key, data, on) =>
			bi_dashboard.chart(d, $c(key), "bar", {
				labels: data.rows.map((x) => x.label),
				datasets: [{ name: __("Net Sales"), values: data.rows.map((x) => x.value) }],
			}, { on_select: on ? (i) => data.rows[i]?.name && on(data.rows[i].name) : null, colors: [COLORS.primary], zero_note: zero_note(data) });
		const donut = (key, data, on) =>
			bi_dashboard.chart(d, $c(key), "donut", {
				labels: data.rows.map((x) => x.label),
				datasets: [{ values: data.rows.map((x) => Math.max(x.value, 0)) }],
			}, { on_select: on ? (i) => data.rows[i]?.name && on(data.rows[i].name) : null, height: 260, zero_note: zero_note(data) });

		bar("by_customer", r.by_customer, (name) => this.drill_invoices({ customer: name }));
		bar("by_item", r.by_item, (name) => this.drill_report("Item-wise Sales Register", { item_code: name }));
		donut("by_item_group", r.by_item_group, (name) => this.drill_report("Item-wise Sales Register", { item_group: name }));
		donut("by_territory", r.by_territory, (name) => this.drill_invoices({ territory: name }));
		bar("by_sales_person", r.by_sales_person, (name) =>
			this.drill_report("Sales Person-wise Transaction Summary", { sales_person: name, doc_type: "Sales Invoice" })
		);
		if (r.by_branch) {
			bar("by_branch", r.by_branch, (name) => this.drill_invoices({ branch: name }));
		} else {
			this.$pane.find('[data-chart="by_branch"]').remove();
		}

		this.render_reports(r);
	}

	drill_invoices(extra) {
		const f = this.dash.filters;
		this.dash.open_route({
			type: "List",
			doctype: "Sales Invoice",
			filters: Object.assign({ company: f.company, docstatus: 1, posting_date: ["Between", [f.from_date, f.to_date]] }, extra),
		});
	}

	drill_report(report, extra) {
		const f = this.dash.filters;
		this.dash.open_route({
			type: "query-report",
			name: report,
			filters: Object.assign({ company: f.company, from_date: f.from_date, to_date: f.to_date }, extra),
		});
	}

	render_reports(r) {
		const d = this.dash;
		const status_color = (s) =>
			({ Completed: "green", "To Deliver and Bill": "orange", "To Bill": "orange", "To Deliver": "orange", Overdue: "red", Cancelled: "red", Closed: "gray", Return: "gray" })[s] || "blue";
		const aging_cols = (r.customer_aging?.buckets || []).map((b, i) => ({ key: `b${i}`, label: b, type: "currency", total: true }));
		const reports = [
			{
				key: "customer_wise", label: __("Customer-wise"), rows: r.customer_wise,
				columns: [
					{ key: "customer", label: __("Customer"), type: "link", doctype: "Customer" },
					{ key: "customer_name", label: __("Name") },
					{ key: "territory", label: __("Territory") },
					{ key: "invoices", label: __("Invoices"), type: "int", total: true },
					{ key: "gross", label: __("Sales"), type: "currency", total: true },
					{ key: "returns", label: __("Returns"), type: "currency", total: true },
					{ key: "net", label: __("Net Sales"), type: "currency", total: true },
					{ key: "contribution", label: __("Contribution"), type: "percent" },
					{ key: "outstanding", label: __("Outstanding"), type: "currency", total: true },
				],
			},
			{
				key: "item_wise", label: __("Item-wise"), rows: r.item_wise,
				columns: [
					{ key: "item_code", label: __("Item"), type: "link", doctype: "Item" },
					{ key: "item_name", label: __("Item Name") },
					{ key: "item_group", label: __("Item Group") },
					{ key: "qty", label: __("Qty (Stock UOM)"), type: "float", total: true },
					{ key: "avg_rate", label: __("Avg Rate"), type: "currency" },
					{ key: "net", label: __("Net Sales"), type: "currency", total: true },
					{ key: "customers", label: __("Customers"), type: "int" },
					{ key: "contribution", label: __("Contribution"), type: "percent" },
				],
			},
			{
				key: "sales_person_wise", label: __("Sales Person Performance"), rows: r.sales_person_wise,
				note: __("Net sales allocated by each Sales Team row's allocated %."),
				columns: [
					{ key: "sales_person", label: __("Sales Person"), type: "link", doctype: "Sales Person" },
					{ key: "invoices", label: __("Invoices"), type: "int", total: true },
					{ key: "net", label: __("Allocated Net Sales"), type: "currency", total: true },
					{ key: "contribution", label: __("Contribution"), type: "percent" },
				],
			},
			{
				key: "monthly_comparison", label: __("Monthly Comparison"), rows: r.monthly_comparison,
				note: __("Each month in the period vs the same month one year earlier."),
				columns: [
					{ key: "month", label: __("Month") },
					{ key: "current", label: __("Net Sales"), type: "currency", total: true },
					{ key: "last_year", label: __("Last Year"), type: "currency", total: true },
					{ key: "change", label: __("Change"), type: "currency", total: true },
					{ key: "growth", label: __("Growth"), type: "percent", signed: 1 },
				],
			},
			r.customer_aging && {
				key: "customer_aging", label: __("Outstanding & Aging"), rows: r.customer_aging.rows,
				note: __("As on {0}, from the Payment Ledger, aged by due date (negative = unallocated advances/credit notes). Total matches Accounts Receivable.", [frappe.datetime.str_to_user(d.filters.to_date)]),
				columns: [
					{ key: "party", label: __("Customer"), type: "link", doctype: "Customer" },
					{ key: "total", label: __("Outstanding"), type: "currency", total: true },
					{ key: "not_due", label: __("Not Due"), type: "currency", total: true },
					...aging_cols,
				],
			},
			r.so_fulfillment && {
				key: "so_fulfillment", label: __("SO Fulfillment"), rows: r.so_fulfillment,
				columns: [
					{ key: "name", label: __("Sales Order"), type: "link", doctype: "Sales Order" },
					{ key: "customer", label: __("Customer"), type: "link", doctype: "Customer" },
					{ key: "transaction_date", label: __("Date"), type: "date" },
					{ key: "delivery_date", label: __("Delivery Date"), type: "date" },
					{ key: "amount", label: __("Net Amount"), type: "currency", total: true },
					{ key: "per_delivered", label: __("% Delivered"), type: "percent" },
					{ key: "per_billed", label: __("% Billed"), type: "percent" },
					{ key: "status", label: __("Status"), type: "status", color: status_color },
				],
			},
			{
				key: "returns_cancellations", label: __("Returns & Cancellations"), rows: r.returns_cancellations,
				columns: [
					{ key: "kind", label: __("Type") },
					{ key: "doctype", label: __("Document Type") },
					{ key: "name", label: __("Document"), type: "link", doctype: (row) => row.doctype },
					{ key: "customer", label: __("Customer"), type: "link", doctype: "Customer" },
					{ key: "date", label: __("Date"), type: "date" },
					{ key: "amount", label: __("Net Amount"), type: "currency" },
					{ key: "reference", label: __("Return Against / Amended From") },
					{ key: "status", label: __("Status"), type: "status", color: status_color },
				],
			},
		].filter(Boolean);

		const $nav = this.$pane.find(".bi-subtab-nav").empty();
		const $body = this.$pane.find(".bi-subtab-body");
		const show = (key) => {
			const rep = reports.find((x) => x.key === key) || reports[0];
			$nav.find("a").removeClass("active").filter(`[data-key="${rep.key}"]`).addClass("active");
			new bi_dashboard.Table(d, $body, { columns: rep.columns, rows: rep.rows, title: "sales_" + rep.key, note: rep.note });
			d.set_pref("sales_report", rep.key);
		};
		reports.forEach((rep) => $nav.append(`<li class="nav-item"><a class="nav-link" data-key="${rep.key}">${rep.label}</a></li>`));
		$nav.on("click", "a", (e) => show($(e.currentTarget).data("key")));
		show(d.get_pref("sales_report"));
	}
};

// ============================================================ generic section tab
// spec: { key, method, charts: [{key, title, hint, span}], render(tab, r), summary?(tab, r) -> html, reports(tab, r) -> [...] }
bi_dashboard.SectionTab = class SectionTab {
	constructor(dash, $pane, spec) {
		Object.assign(this, { dash, $pane, spec });
	}

	$c(key) {
		return this.$pane.find(`[data-chart="${key}"] .bi-chart`);
	}

	chart(key, type, data, opts = {}) {
		return bi_dashboard.chart(this.dash, this.$c(key), type, data, opts);
	}

	hide(key) {
		this.$pane.find(`[data-chart="${key}"]`).remove();
	}

	period_range(starts, i) {
		const f = this.dash.filters;
		const start = starts[i] < f.from_date ? f.from_date : starts[i];
		const next = starts[i + 1] ? frappe.datetime.add_days(starts[i + 1], -1) : f.to_date;
		return [start, next > f.to_date ? f.to_date : next];
	}

	list(doctype, date_field, extra) {
		const f = this.dash.filters;
		this.dash.open_route({
			type: "List",
			doctype,
			filters: Object.assign({ company: f.company, docstatus: 1, [date_field]: ["Between", [f.from_date, f.to_date]] }, extra),
		});
	}

	report(name, extra, dates = true) {
		const f = this.dash.filters;
		this.dash.open_route({
			type: "query-report",
			name,
			filters: Object.assign({ company: f.company }, dates ? { from_date: f.from_date, to_date: f.to_date } : {}, extra),
		});
	}

	load(seq, force) {
		const d = this.dash;
		const pref = this.spec.key + "_granularity";
		const gran = d.get_pref(pref) || "";
		this.$pane.html(`
			<div class="bi-section-toolbar"><div class="bi-gran"></div><div class="bi-notes text-muted"></div></div>
			<div class="bi-section-summary"></div>
			<div class="bi-chart-grid">${this.spec.charts
				.map((c) => `<div class="bi-chart-card ${c.span ? "span-2" : ""}" data-chart="${c.key}">
					<div class="bi-chart-title">${c.title}${c.hint ? ` <small class="text-muted">${c.hint}</small>` : ""}</div>
					<div class="bi-chart"><div class="sk sk-chart"></div></div></div>`)
				.join("")}</div>
			<div class="bi-report-block"><ul class="nav bi-subtab-nav"></ul><div class="bi-subtab-body"></div></div>`);
		const gc = this.spec.no_granularity ? null : frappe.ui.form.make_control({
			parent: this.$pane.find(".bi-gran"),
			df: {
				fieldtype: "Select",
				fieldname: "granularity",
				options: [
					{ value: "", label: __("Auto granularity") },
					{ value: "daily", label: __("Daily") },
					{ value: "weekly", label: __("Weekly") },
					{ value: "monthly", label: __("Monthly") },
					{ value: "quarterly", label: __("Quarterly") },
					{ value: "yearly", label: __("Yearly") },
				],
				onchange: () => {
					const v = gc.get_value() || "";
					if (v === this.granularity) return;
					d.set_pref(pref, v);
					this.load(d.seq, false);
				},
			},
			render_input: true,
			only_input: true,
		});
		this.granularity = gran;
		gc?.set_value(gran);

		const filters = Object.assign({}, d.filters, gran && gc ? { granularity: gran } : {});
		d.call(this.spec.method, { filters: JSON.stringify(filters), refresh: force ? 1 : 0 })
			.then((r) => {
				if (seq !== d.seq) return;
				this.data = r;
				d.mark_generated(this.spec.key, r);
				this.$pane.find(".bi-notes").text((r.notes || []).join(" "));
				if (this.spec.summary) this.$pane.find(".bi-section-summary").html(this.spec.summary(this, r));
				this.spec.render(this, r);
				bi_dashboard.render_reports(d, this.$pane, this.spec.reports(this, r), this.spec.key + "_report");
			})
			.catch((e) => {
				if (seq !== d.seq) return;
				console.error(e);
				this.$pane.find(".bi-chart-grid").html(d.error_state(e));
			});
	}
};

bi_dashboard.render_reports = function (dash, $pane, reports, pref_key) {
	reports = reports.filter(Boolean);
	const $nav = $pane.find(".bi-subtab-nav").empty().off("click");
	const $body = $pane.find(".bi-subtab-body");
	const show = (key) => {
		const rep = reports.find((x) => x.key === key) || reports[0];
		if (!rep) return;
		$nav.find("a").removeClass("active").filter(`[data-key="${rep.key}"]`).addClass("active");
		$body.off();
		new bi_dashboard.Table(dash, $body, { columns: rep.columns, rows: rep.rows || [], title: pref_key.replace("_report", "") + "_" + rep.key, note: rep.note });
		dash.set_pref(pref_key, rep.key);
	};
	reports.forEach((rep) => $nav.append(`<li class="nav-item"><a class="nav-link" data-key="${rep.key}">${rep.label}</a></li>`));
	$nav.on("click", "a", (e) => show($(e.currentTarget).data("key")));
	show(dash.get_pref(pref_key));
};

bi_dashboard.status_color = (s) =>
	({
		Completed: "green", OK: "green", "To Receive and Bill": "orange", "To Bill": "orange", "To Receive": "orange",
		"To Deliver and Bill": "orange", "To Deliver": "orange", "Expiring ≤30d": "orange", "Slow-moving": "orange",
		Overdue: "red", Cancelled: "red", Expired: "red", "Non-moving": "red", Closed: "gray", Return: "gray", "No expiry": "gray",
	})[s] || "blue";

bi_dashboard.aging_columns = (aging, party_label, party_doctype) => [
	{ key: "party", label: party_label, type: "link", doctype: party_doctype },
	{ key: "total", label: __("Outstanding"), type: "currency", total: true },
	{ key: "not_due", label: __("Not Due"), type: "currency", total: true },
	...(aging?.buckets || []).map((b, i) => ({ key: `b${i}`, label: b, type: "currency", total: true })),
];

bi_dashboard.sections = {};

// ------------------------------------------------------------ Purchase
bi_dashboard.sections.purchase = {
	key: "purchase",
	method: "purchase.get_purchase_analytics",
	charts: [
		{ key: "trend", title: __("Purchase Trend"), hint: __("click a period to open its invoices"), span: true },
		{ key: "po_vs_pi", title: __("Purchase Orders vs Purchase Invoices") },
		{ key: "returns", title: __("Purchase Returns (Debit Notes)") },
		{ key: "by_supplier", title: __("Top 10 Suppliers") },
		{ key: "by_item", title: __("Top 10 Purchased Items") },
		{ key: "by_item_group", title: __("Purchases by Item Group") },
		{ key: "by_branch", title: __("Purchases by Branch") },
	],
	render(tab, r) {
		const t = r.trend;
		const zero = (data) => __("Net purchases are zero for {0}: purchases are fully offset by returns.", [data.rows.map((x) => frappe.utils.escape_html(x.label)).join(", ")]);
		tab.chart("trend", "axis-mixed", {
			labels: t.labels,
			datasets: [
				{ name: __("Purchases"), chartType: "bar", values: t.gross },
				{ name: __("Returns"), chartType: "bar", values: t.returns.map((v) => -v) },
				{ name: __("Net"), chartType: "line", values: t.net },
				{ name: __("Prior net"), chartType: "line", values: t.previous },
				{ name: __("3-pt avg"), chartType: "line", values: t.moving_avg },
			],
		}, {
			height: 280, series: true,
			colors: [COLORS.violet, COLORS.negative, "#64748B", COLORS.compare, COLORS.accent],
			on_select: (i) => tab.list("Purchase Invoice", "posting_date", { posting_date: ["Between", tab.period_range(t.starts, i)] }),
		});
		if (r.po_vs_pi) {
			tab.chart("po_vs_pi", "bar", {
				labels: r.po_vs_pi.labels,
				datasets: [{ name: __("Purchase Orders"), values: r.po_vs_pi.orders }, { name: __("Purchase Invoices (net)"), values: r.po_vs_pi.invoices }],
			}, { colors: [COLORS.accent, COLORS.violet], series: true });
		} else tab.hide("po_vs_pi");
		tab.chart("returns", "bar", { labels: t.labels, datasets: [{ name: __("Returns"), values: t.returns }] }, {
			colors: [COLORS.negative], series: true,
			on_select: (i) => tab.list("Purchase Invoice", "posting_date", { is_return: 1, posting_date: ["Between", tab.period_range(t.starts, i)] }),
		});
		const bar = (key, data, on) => tab.chart(key, "bar", { labels: data.rows.map((x) => x.label), datasets: [{ name: __("Net Purchases"), values: data.rows.map((x) => x.value) }] },
			{ colors: [COLORS.violet], zero_note: zero(data), on_select: (i) => data.rows[i]?.name && on(data.rows[i].name) });
		bar("by_supplier", r.by_supplier, (n) => tab.list("Purchase Invoice", "posting_date", { supplier: n }));
		bar("by_item", r.by_item, (n) => tab.report("Item-wise Purchase Register", { item_code: n }));
		tab.chart("by_item_group", "donut", { labels: r.by_item_group.rows.map((x) => x.label), datasets: [{ values: r.by_item_group.rows.map((x) => Math.max(x.value, 0)) }] },
			{ height: 260, zero_note: zero(r.by_item_group), on_select: (i) => r.by_item_group.rows[i]?.name && tab.report("Item-wise Purchase Register", { item_group: r.by_item_group.rows[i].name }) });
		if (r.by_branch) bar("by_branch", r.by_branch, (n) => tab.list("Purchase Invoice", "posting_date", { branch: n }));
		else tab.hide("by_branch");
	},
	reports(tab, r) {
		return [
			{ key: "supplier_wise", label: __("Supplier-wise"), rows: r.supplier_wise, columns: [
				{ key: "supplier", label: __("Supplier"), type: "link", doctype: "Supplier" },
				{ key: "supplier_name", label: __("Name") },
				{ key: "supplier_group", label: __("Group") },
				{ key: "invoices", label: __("Invoices"), type: "int", total: true },
				{ key: "gross", label: __("Purchases"), type: "currency", total: true },
				{ key: "returns", label: __("Returns"), type: "currency", total: true },
				{ key: "net", label: __("Net"), type: "currency", total: true },
				{ key: "contribution", label: __("Share"), type: "percent" },
				{ key: "outstanding", label: __("Outstanding"), type: "currency", total: true },
			] },
			{ key: "item_wise", label: __("Item-wise"), rows: r.item_wise, columns: [
				{ key: "item_code", label: __("Item"), type: "link", doctype: "Item" },
				{ key: "item_name", label: __("Item Name") },
				{ key: "item_group", label: __("Item Group") },
				{ key: "qty", label: __("Qty (Stock UOM)"), type: "float", total: true },
				{ key: "avg_rate", label: __("Avg Rate"), type: "currency" },
				{ key: "net", label: __("Net"), type: "currency", total: true },
				{ key: "suppliers", label: __("Suppliers"), type: "int" },
				{ key: "contribution", label: __("Share"), type: "percent" },
			] },
			r.po_fulfillment && { key: "po_fulfillment", label: __("PO Fulfillment"), rows: r.po_fulfillment, columns: [
				{ key: "name", label: __("Purchase Order"), type: "link", doctype: "Purchase Order" },
				{ key: "supplier", label: __("Supplier"), type: "link", doctype: "Supplier" },
				{ key: "transaction_date", label: __("Date"), type: "date" },
				{ key: "schedule_date", label: __("Required By"), type: "date" },
				{ key: "amount", label: __("Net Amount"), type: "currency", total: true },
				{ key: "per_received", label: __("% Received"), type: "percent" },
				{ key: "per_billed", label: __("% Billed"), type: "percent" },
				{ key: "status", label: __("Status"), type: "status", color: bi_dashboard.status_color },
			] },
			r.supplier_aging && { key: "supplier_aging", label: __("Outstanding & Aging"), rows: r.supplier_aging.rows,
				note: __("As on {0}, from the Payment Ledger, aged by due date (negative = advances/debit notes). Total matches Accounts Payable.", [frappe.datetime.str_to_user(tab.dash.filters.to_date)]),
				columns: bi_dashboard.aging_columns(r.supplier_aging, __("Supplier"), "Supplier") },
			{ key: "price_trend", label: __("Purchase Price Trend"), rows: r.price_trend,
				note: __("Rates per stock UOM (net of discounts, before tax) on non-return Purchase Invoices, in posting order."),
				columns: [
					{ key: "item_code", label: __("Item"), type: "link", doctype: "Item" },
					{ key: "purchases", label: __("Lines"), type: "int" },
					{ key: "qty", label: __("Qty"), type: "float" },
					{ key: "first_rate", label: __("First Rate"), type: "currency" },
					{ key: "last_rate", label: __("Last Rate"), type: "currency" },
					{ key: "min_rate", label: __("Min"), type: "currency" },
					{ key: "max_rate", label: __("Max"), type: "currency" },
					{ key: "avg_rate", label: __("Weighted Avg"), type: "currency" },
					{ key: "change", label: __("Change"), type: "percent", signed: -1 },
				] },
			{ key: "returns_cancellations", label: __("Returns & Cancellations"), rows: r.returns_cancellations, columns: [
				{ key: "kind", label: __("Type") },
				{ key: "doctype", label: __("Document Type") },
				{ key: "name", label: __("Document"), type: "link", doctype: (row) => row.doctype },
				{ key: "supplier", label: __("Supplier"), type: "link", doctype: "Supplier" },
				{ key: "date", label: __("Date"), type: "date" },
				{ key: "amount", label: __("Net Amount"), type: "currency" },
				{ key: "reference", label: __("Return Against / Amended From") },
				{ key: "status", label: __("Status"), type: "status", color: bi_dashboard.status_color },
			] },
		];
	},
};

// ------------------------------------------------------------ Inventory
bi_dashboard.sections.inventory = {
	key: "inventory",
	method: "inventory.get_inventory_analytics",
	charts: [
		{ key: "movement", title: __("Stock Movement"), hint: __("inward vs outward value · line: closing stock value · click a period for the Stock Ledger"), span: true },
		{ key: "by_warehouse", title: __("Stock Value by Warehouse") },
		{ key: "by_item_group", title: __("Stock Value by Item Group") },
		{ key: "turnover", title: __("Inventory Turnover by Item (top 10 by issues)") },
		{ key: "aging", title: __("Stock Aging (FIFO, value)") },
	],
	summary(tab, r) {
		const cur = r.currency;
		const ws = r.warehouse_summary || [];
		const sum = (k) => ws.reduce((s, x) => s + (x[k] || 0), 0);
		const cell = (label, v) => `<div class="bi-mini"><div class="text-muted">${label}</div><div class="bi-mini-value">${format_currency(v, cur, 0)}</div></div>`;
		return `<div class="bi-mini-row">${cell(__("Opening Value"), sum("opening_value"))}${cell(__("Inward Value"), sum("in_value"))}${cell(__("Outward Value"), sum("out_value"))}${cell(__("Closing Value"), sum("closing_value"))}</div>`;
	},
	render(tab, r) {
		const m = r.movement;
		tab.chart("movement", "axis-mixed", {
			labels: m.labels,
			datasets: [
				{ name: __("Inward"), chartType: "bar", values: m.inward },
				{ name: __("Outward"), chartType: "bar", values: m.outward },
				{ name: __("Closing value"), chartType: "line", values: m.closing },
			],
		}, {
			height: 280, series: true, colors: [COLORS.positive, COLORS.negative, COLORS.teal],
			on_select: (i) => {
				const [from_date, to_date] = tab.period_range(m.starts, i);
				tab.report("Stock Ledger", { from_date, to_date }, false);
			},
		});
		tab.chart("by_warehouse", "bar", { labels: r.by_warehouse.rows.map((x) => x.label), datasets: [{ name: __("Value"), values: r.by_warehouse.rows.map((x) => x.value) }] },
			{ colors: [COLORS.teal], on_select: (i) => r.by_warehouse.rows[i]?.name && tab.report("Stock Balance", { warehouse: [r.by_warehouse.rows[i].name] }) });
		tab.chart("by_item_group", "donut", { labels: r.by_item_group.rows.map((x) => x.label), datasets: [{ values: r.by_item_group.rows.map((x) => Math.max(x.value, 0)) }] },
			{ height: 260, on_select: (i) => r.by_item_group.rows[i]?.name && tab.report("Stock Balance", { item_group: r.by_item_group.rows[i].name }) });
		const to = (r.turnover || []).filter((x) => x.turnover).slice(0, 10);
		tab.chart("turnover", "bar", { labels: to.map((x) => x.item_code), datasets: [{ name: __("Turnover (×)"), values: to.map((x) => x.turnover) }] },
			{ colors: [COLORS.accent], number: true, on_select: (i) => to[i] && tab.report("Stock Ledger", { item_code: to[i].item_code }) });
		const ag = r.aging;
		tab.chart("aging", "bar", {
			labels: ag.buckets.map((b) => __("{0} days", [b])),
			datasets: [{ name: __("Value"), values: ag.buckets.map((_, i) => ag.rows.reduce((s, x) => s + (x[`b${i}`] || 0), 0)) }],
		}, { colors: ["#6366F1"], series: true });
	},
	reports(tab, r) {
		const vlink = (row) => row.voucher_type;
		return [
			{ key: "warehouse_summary", label: __("Warehouse Summary"), rows: r.warehouse_summary,
				note: __("Opening + Inward − Outward = Closing. Transfers count as inward in the receiving and outward in the issuing warehouse."),
				columns: [
					{ key: "warehouse", label: __("Warehouse"), type: "link", doctype: "Warehouse" },
					{ key: "items", label: __("Items"), type: "int" },
					{ key: "opening_value", label: __("Opening Value"), type: "currency", total: true },
					{ key: "in_value", label: __("Inward Value"), type: "currency", total: true },
					{ key: "out_value", label: __("Outward Value"), type: "currency", total: true },
					{ key: "closing_qty", label: __("Closing Qty"), type: "float", total: true },
					{ key: "closing_value", label: __("Closing Value"), type: "currency", total: true },
				] },
			{ key: "item_summary", label: __("Item Stock & Valuation"), rows: r.item_summary,
				note: __("Per item and warehouse, same basis as Stock Balance."),
				columns: [
					{ key: "item_code", label: __("Item"), type: "link", doctype: "Item" },
					{ key: "warehouse", label: __("Warehouse"), type: "link", doctype: "Warehouse" },
					{ key: "uom", label: __("UOM") },
					{ key: "opening_qty", label: __("Opening Qty"), type: "float", total: true },
					{ key: "in_qty", label: __("In Qty"), type: "float", total: true },
					{ key: "out_qty", label: __("Out Qty"), type: "float", total: true },
					{ key: "closing_qty", label: __("Closing Qty"), type: "float", total: true },
					{ key: "valuation_rate", label: __("Valuation Rate"), type: "currency" },
					{ key: "closing_value", label: __("Closing Value"), type: "currency", total: true },
				] },
			{ key: "turnover", label: __("Turnover"), rows: r.turnover,
				note: __("Estimate: issued value (transfers excluded) ÷ average of opening and closing value; days of stock = period days ÷ turnover."),
				columns: [
					{ key: "item_code", label: __("Item"), type: "link", doctype: "Item" },
					{ key: "opening_value", label: __("Opening Value"), type: "currency", total: true },
					{ key: "closing_value", label: __("Closing Value"), type: "currency", total: true },
					{ key: "issued_value", label: __("Issued Value"), type: "currency", total: true },
					{ key: "turnover", label: __("Turnover (×)"), type: "float" },
					{ key: "days_of_stock", label: __("Days of Stock"), type: "int" },
				] },
			{ key: "aging", label: __("Stock Aging"), rows: r.aging.rows,
				note: __("FIFO: on-hand qty matched to the latest receipts, valued at the current average rate, as on {0}.", [frappe.datetime.str_to_user(r.risk_date)]),
				columns: [
					{ key: "item_code", label: __("Item"), type: "link", doctype: "Item" },
					{ key: "warehouse", label: __("Warehouse"), type: "link", doctype: "Warehouse" },
					{ key: "qty", label: __("Qty"), type: "float", total: true },
					{ key: "value", label: __("Value"), type: "currency", total: true },
					{ key: "age_days", label: __("Oldest (days)"), type: "int" },
					...r.aging.buckets.map((b, i) => ({ key: `b${i}`, label: b, type: "currency", total: true })),
				] },
			{ key: "slow_moving", label: __("Slow / Non-moving"), rows: r.slow_moving,
				note: __("Stock on hand with no outward movement in the last 90 days (non-moving: idle over 180 days), as on {0}.", [frappe.datetime.str_to_user(r.risk_date)]),
				columns: [
					{ key: "item_code", label: __("Item"), type: "link", doctype: "Item" },
					{ key: "warehouse", label: __("Warehouse"), type: "link", doctype: "Warehouse" },
					{ key: "qty", label: __("Qty"), type: "float", total: true },
					{ key: "value", label: __("Value"), type: "currency", total: true },
					{ key: "last_in", label: __("Last Inward"), type: "date" },
					{ key: "last_out", label: __("Last Outward"), type: "date" },
					{ key: "idle_days", label: __("Idle Days"), type: "int" },
					{ key: "category", label: __("Category"), type: "status", color: bi_dashboard.status_color },
				] },
			{ key: "below_reorder", label: __("Below Reorder Level"), rows: r.below_reorder,
				note: __("Live snapshot from Bin: projected qty below the Item's warehouse reorder level."),
				columns: [
					{ key: "item_code", label: __("Item"), type: "link", doctype: "Item" },
					{ key: "warehouse", label: __("Warehouse"), type: "link", doctype: "Warehouse" },
					{ key: "actual_qty", label: __("Actual Qty"), type: "float" },
					{ key: "projected_qty", label: __("Projected Qty"), type: "float" },
					{ key: "reorder_level", label: __("Reorder Level"), type: "float" },
					{ key: "reorder_qty", label: __("Reorder Qty"), type: "float" },
					{ key: "shortfall", label: __("Shortfall"), type: "float", total: true },
				] },
			r.batches && { key: "batches", label: __("Batches"), rows: r.batches, columns: [
				{ key: "batch", label: __("Batch"), type: "link", doctype: "Batch" },
				{ key: "item_code", label: __("Item"), type: "link", doctype: "Item" },
				{ key: "qty", label: __("Qty"), type: "float", total: true },
				{ key: "uom", label: __("UOM") },
				{ key: "manufacturing_date", label: __("Mfg Date"), type: "date" },
				{ key: "expiry_date", label: __("Expiry"), type: "date" },
				{ key: "days_to_expiry", label: __("Days Left"), type: "int" },
				{ key: "status", label: __("Status"), type: "status", color: bi_dashboard.status_color },
			] },
			r.serials && { key: "serials", label: __("Serial Nos"), rows: r.serials, columns: [
				{ key: "item_code", label: __("Item"), type: "link", doctype: "Item" },
				{ key: "item_name", label: __("Item Name") },
				{ key: "warehouse", label: __("Warehouse"), type: "link", doctype: "Warehouse" },
				{ key: "serials", label: __("Active Serial Nos"), type: "int", total: true },
			] },
			{ key: "reconciliations", label: __("Stock Reconciliations"), rows: r.reconciliations, columns: [
				{ key: "name", label: __("Stock Reconciliation"), type: "link", doctype: "Stock Reconciliation" },
				{ key: "posting_date", label: __("Date"), type: "date" },
				{ key: "purpose", label: __("Purpose") },
				{ key: "items", label: __("Items"), type: "int" },
				{ key: "qty_difference", label: __("Qty Difference"), type: "float", total: true },
				{ key: "value_difference", label: __("Value Difference"), type: "currency", total: true },
			] },
			{ key: "ledger", label: __("Stock Movement Ledger"), rows: r.ledger,
				note: __("Latest 500 Stock Ledger Entries in the period; open an entry or its voucher."),
				columns: [
					{ key: "name", label: __("SLE"), type: "link", doctype: "Stock Ledger Entry" },
					{ key: "posting_date", label: __("Date"), type: "date" },
					{ key: "item_code", label: __("Item"), type: "link", doctype: "Item" },
					{ key: "warehouse", label: __("Warehouse"), type: "link", doctype: "Warehouse" },
					{ key: "voucher_no", label: __("Voucher"), type: "link", doctype: vlink },
					{ key: "actual_qty", label: __("Qty Change"), type: "float" },
					{ key: "qty_after_transaction", label: __("Balance Qty"), type: "float" },
					{ key: "valuation_rate", label: __("Valuation Rate"), type: "currency" },
					{ key: "stock_value_difference", label: __("Value Change"), type: "currency", total: true },
				] },
		];
	},
};

// ------------------------------------------------------------ Accounting
bi_dashboard.sections.accounting = {
	key: "accounting",
	method: "accounting.get_accounting_analytics",
	charts: [
		{ key: "pl_trend", title: __("Income vs Expenses"), hint: __("line: net profit · click a period for the General Ledger"), span: true },
		{ key: "profit_trend", title: __("Gross vs Net Profit") },
		{ key: "ar_ap", title: __("Receivables vs Payables (balance)") },
		{ key: "cash_flow", title: __("Cash Flow (Bank & Cash)"), span: true },
		{ key: "revenue_by_account", title: __("Revenue by Account") },
		{ key: "expense_by_account", title: __("Expenses by Account") },
		{ key: "cost_center", title: __("Cost Center Profitability") },
	],
	summary(tab, r) {
		const s = r.balance_sheet.summary;
		const cur = r.currency;
		const ok = Math.abs(s.difference) < 0.01;
		const cell = (label, v, cls = "") => `<div class="bi-mini ${cls}"><div class="text-muted">${label}</div><div class="bi-mini-value">${format_currency(v, cur, 0)}</div></div>`;
		return `<div class="bi-mini-row" title="${__("Balance Sheet as on To Date")}">
			${cell(__("Total Assets"), s.assets)}${cell(__("Total Liabilities"), s.liabilities)}${cell(__("Equity"), s.equity)}
			${cell(__("Provisional Profit / Loss"), s.provisional_profit, s.provisional_profit < 0 ? "neg" : "pos")}
			<div class="bi-mini ${ok ? "pos" : "neg"}"><div class="text-muted">${__("Balance check")}</div><div class="bi-mini-value">${ok ? __("Balanced ✓") : format_currency(s.difference, cur)}</div></div>
		</div>`;
	},
	render(tab, r) {
		const t = r.pl_trend;
		const gl = (i) => {
			const [from_date, to_date] = tab.period_range(t.starts, i);
			tab.report("General Ledger", { from_date, to_date });
		};
		tab.chart("pl_trend", "axis-mixed", {
			labels: t.labels,
			datasets: [
				{ name: __("Income"), chartType: "bar", values: t.income },
				{ name: __("Expenses"), chartType: "bar", values: t.expense },
				{ name: __("Net Profit"), chartType: "line", values: t.net_profit },
			],
		}, { height: 280, series: true, colors: [COLORS.positive, COLORS.negative, "#64748B"], on_select: gl });
		tab.chart("profit_trend", "line", {
			labels: t.labels,
			datasets: [{ name: __("Gross Profit"), values: t.gross_profit }, { name: __("Net Profit"), values: t.net_profit }],
		}, { series: true, colors: [COLORS.primary, COLORS.accent], on_select: gl });
		if (r.ar_ap) {
			tab.chart("ar_ap", "line", {
				labels: r.ar_ap.labels,
				datasets: [{ name: __("Receivables"), values: r.ar_ap.receivable }, { name: __("Payables"), values: r.ar_ap.payable }],
			}, { series: true, colors: [COLORS.primary, COLORS.violet] });
		} else tab.hide("ar_ap");
		const cf = r.cash_flow;
		tab.chart("cash_flow", "axis-mixed", {
			labels: cf.labels,
			datasets: [
				{ name: __("Inflow"), chartType: "bar", values: cf.inflow },
				{ name: __("Outflow"), chartType: "bar", values: cf.outflow },
				{ name: __("Closing balance"), chartType: "line", values: cf.closing },
			],
		}, { height: 260, series: true, colors: [COLORS.positive, COLORS.negative, COLORS.primary] });
		const acc = (key, data, color) => tab.chart(key, "bar", { labels: data.rows.map((x) => x.label), datasets: [{ name: __("Amount"), values: data.rows.map((x) => x.value) }] },
			{ colors: [color], on_select: (i) => data.rows[i]?.name && tab.report("General Ledger", { account: [data.rows[i].name] }) });
		acc("revenue_by_account", r.revenue_by_account, COLORS.positive);
		acc("expense_by_account", r.expense_by_account, COLORS.negative);
		const cc = r.cost_center || [];
		tab.chart("cost_center", "bar", {
			labels: cc.map((x) => x.cost_center),
			datasets: [{ name: __("Income"), values: cc.map((x) => x.income) }, { name: __("Expenses"), values: cc.map((x) => x.expense) }, { name: __("Profit"), values: cc.map((x) => x.profit) }],
		}, { colors: [COLORS.positive, COLORS.negative, COLORS.primary] });
	},
	reports(tab, r) {
		const f = tab.dash.filters;
		return [
			{ key: "profit_and_loss", label: __("Profit & Loss"), rows: r.profit_and_loss,
				note: __("Income and expense accounts for the period (Period Closing Vouchers excluded). Totals match the Profit and Loss Statement."),
				columns: [
					{ key: "account", label: __("Account"), type: "link", doctype: "Account" },
					{ key: "parent_account", label: __("Parent") },
					{ key: "root_type", label: __("Type") },
					{ key: "amount", label: __("Amount"), type: "currency" },
					{ key: "pct_of_income", label: __("% of Income"), type: "percent" },
				] },
			{ key: "balance_sheet", label: __("Balance Sheet"), rows: r.balance_sheet.accounts,
				note: __("Account balances as on {0}; assets as debit, liabilities and equity as credit balances.", [frappe.datetime.str_to_user(f.to_date)]),
				columns: [
					{ key: "account", label: __("Account"), type: "link", doctype: "Account" },
					{ key: "root_type", label: __("Type") },
					{ key: "account_type", label: __("Account Type") },
					{ key: "balance", label: __("Balance"), type: "currency" },
				] },
			{ key: "cash_accounts", label: __("Cash Flow"), rows: r.cash_accounts, columns: [
				{ key: "account", label: __("Bank / Cash Account"), type: "link", doctype: "Account" },
				{ key: "opening", label: __("Opening"), type: "currency", total: true },
				{ key: "inflow", label: __("Inflow"), type: "currency", total: true },
				{ key: "outflow", label: __("Outflow"), type: "currency", total: true },
				{ key: "closing", label: __("Closing"), type: "currency", total: true },
			] },
			{ key: "gl_summary", label: __("GL Summary"), rows: r.gl_summary, columns: [
				{ key: "voucher_type", label: __("Voucher Type") },
				{ key: "vouchers", label: __("Vouchers"), type: "int", total: true },
				{ key: "entries", label: __("GL Entries"), type: "int", total: true },
				{ key: "debit", label: __("Debit"), type: "currency", total: true },
				{ key: "credit", label: __("Credit"), type: "currency", total: true },
			] },
			r.ar_aging && { key: "ar_aging", label: __("AR Aging"), rows: r.ar_aging.rows, columns: bi_dashboard.aging_columns(r.ar_aging, __("Customer"), "Customer") },
			r.ap_aging && { key: "ap_aging", label: __("AP Aging"), rows: r.ap_aging.rows, columns: bi_dashboard.aging_columns(r.ap_aging, __("Supplier"), "Supplier") },
			{ key: "cost_center", label: __("Cost Center Profitability"), rows: r.cost_center, columns: [
				{ key: "cost_center", label: __("Cost Center"), type: "link", doctype: "Cost Center" },
				{ key: "income", label: __("Income"), type: "currency", total: true },
				{ key: "expense", label: __("Expenses"), type: "currency", total: true },
				{ key: "profit", label: __("Profit"), type: "currency", total: true },
				{ key: "margin", label: __("Margin"), type: "percent", signed: 1 },
			] },
		];
	},
};

// ------------------------------------------------------------ Insights (advanced analytics)
bi_dashboard.sections.insights = {
	key: "insights",
	method: "insights.get_insights",
	no_granularity: true,
	charts: [
		{ key: "monthly", title: __("Monthly Net Sales & Moving Averages"), hint: __("last 24 months to To Date · click a month for its invoices"), span: true },
		{ key: "yoy", title: __("Year over Year (last 12 months vs prior 12)") },
		{ key: "forecast", title: __("Sales Forecast — estimate"), hint: __("next 3 months") },
		{ key: "pareto", title: __("Customer Pareto (cumulative % of net sales)") },
		{ key: "margins", title: __("Gross & Net Margin % by Month") },
	],
	summary(tab, r) {
		const fc = r.forecast;
		const esc = frappe.utils.escape_html;
		const pareto = (x, what) =>
			x && x.count
				? __("{0} of {1} {2} ({3}%) make up 80% of net sales.", [x.count_80, x.count, what, x.pct_entities_80])
				: __("No positive net sales for {0} in the period.", [what]);
		return `<div class="bi-insight-banner">
			<div><b>${__("Pareto")}</b> · ${pareto(r.pareto_customers, __("customers"))} ${pareto(r.pareto_items, __("items"))}</div>
			<div><b>${__("Forecast")}</b> · ${fc ? (fc.available ? esc(fc.method) : esc(fc.reason)) : __("Needs Sales Invoice access.")}</div>
			<div class="text-muted">${__("Forecasts and anomaly flags are statistical estimates from ledger history, not commitments.")}</div>
		</div>`;
	},
	render(tab, r) {
		const sm = r.sales_monthly;
		if (sm) {
			tab.chart("monthly", "axis-mixed", {
				labels: r.months,
				datasets: [
					{ name: __("Net Sales"), chartType: "bar", values: sm.values },
					{ name: __("3-month avg"), chartType: "line", values: sm.ma3 },
					{ name: __("6-month avg"), chartType: "line", values: sm.ma6 },
				],
			}, {
				height: 280, series: true, colors: [COLORS.primary, COLORS.accent, COLORS.violet],
				on_select: (i) => {
					const start = r.month_starts[i];
					const end = frappe.datetime.add_days(frappe.datetime.add_months(start, 1), -1);
					tab.list("Sales Invoice", "posting_date", { posting_date: ["Between", [start, end]] });
				},
			});
			const n = sm.values.length;
			tab.chart("yoy", "bar", {
				labels: r.months.slice(n - 12),
				datasets: [
					{ name: __("Last 12 months"), values: sm.values.slice(n - 12) },
					{ name: __("Prior 12 months"), values: sm.values.slice(n - 24, n - 12) },
				],
			}, { colors: [COLORS.primary, COLORS.compare], series: true });
			const fc = r.forecast;
			if (fc.available) {
				const hist = sm.values.slice(n - 12);
				const pad = (arr) => [...hist, ...arr];
				tab.chart("forecast", "axis-mixed", {
					labels: [...r.months.slice(n - 12), ...fc.labels],
					datasets: [
						{ name: __("Actual"), chartType: "bar", values: [...hist, ...fc.values.map(() => 0)] },
						{ name: __("Forecast"), chartType: "line", values: pad(fc.values) },
						{ name: __("Low"), chartType: "line", values: pad(fc.lower) },
						{ name: __("High"), chartType: "line", values: pad(fc.upper) },
					],
				}, { series: true, colors: [COLORS.primary, COLORS.accent, COLORS.compare, COLORS.compare] });
			} else {
				tab.$c("forecast").html(tab.dash.empty_state(__("Not enough history"), frappe.utils.escape_html(fc.reason)));
			}
			const pc = (r.pareto_customers?.rows || []).slice(0, 30);
			tab.chart("pareto", "line", {
				labels: pc.map((x) => x.label),
				datasets: [{ name: __("Cumulative %"), values: pc.map((x) => x.cumulative) }, { name: "80%", values: pc.map(() => 80) }],
			}, { number: true, colors: [COLORS.primary, COLORS.negative], on_select: (i) => pc[i] && tab.list("Sales Invoice", "posting_date", { customer: pc[i].name }) });
		} else {
			["monthly", "yoy", "forecast", "pareto"].forEach((k) =>
				tab.$c(k).html(tab.dash.empty_state(__("No access"), __("Needs read permission on Sales Invoice")))
			);
		}
		if (r.margins) {
			const idx = r.margins.gross_margin.map((v, i) => (v === null ? -1 : i)).filter((i) => i >= 0);
			if (!idx.length) {
				tab.$c("margins").html(tab.dash.empty_state(__("No data"), __("No income booked in the last 24 months.")));
			} else {
				tab.chart("margins", idx.length < 3 ? "bar" : "line", {
					labels: idx.map((i) => r.months[i]),
					datasets: [
						{ name: __("Gross margin %"), values: idx.map((i) => r.margins.gross_margin[i]) },
						{ name: __("Net margin %"), values: idx.map((i) => r.margins.net_margin[i]) },
					],
				}, { number: true, colors: [COLORS.primary, COLORS.accent] });
			}
		} else tab.hide("margins");
	},
	reports(tab, r) {
		const per = r.performers;
		const perf_rows = per
			? [
				...per.top_customers.map((x) => ({ category: __("Top customer"), doctype: "Customer", name: x.name, value: x.value })),
				...per.bottom_customers.map((x) => ({ category: __("Bottom customer"), doctype: "Customer", name: x.name, value: x.value })),
				...per.top_items.map((x) => ({ category: __("Top item"), doctype: "Item", name: x.name, value: x.value })),
				...per.bottom_items.map((x) => ({ category: __("Bottom item"), doctype: "Item", name: x.name, value: x.value })),
				...per.growers.map((x) => ({ category: __("Fastest growing customer"), doctype: "Customer", name: x.name, value: x.current, previous: x.previous, growth: x.growth })),
				...per.decliners.map((x) => ({ category: __("Declining customer"), doctype: "Customer", name: x.name, value: x.current, previous: x.previous, growth: x.growth })),
			]
			: null;
		const sm = r.sales_monthly;
		const monthly = sm
			? r.months.map((m, i) => ({ month: m, value: sm.values[i], mom: sm.mom[i], yoy: sm.yoy[i], ma3: sm.ma3[i], ma6: sm.ma6[i] })).reverse()
			: null;
		const pareto_cols = (label, doctype) => [
			{ key: "name", label, type: "link", doctype },
			{ key: "label", label: __("Name") },
			{ key: "value", label: __("Net Sales"), type: "currency", total: true },
			{ key: "share", label: __("Contribution"), type: "percent" },
			{ key: "cumulative", label: __("Cumulative"), type: "percent" },
			{ key: "class", label: __("Class"), type: "status", color: (v) => (String(v).startsWith("A") ? "green" : "gray") },
		];
		const g = r.growth?.periods || {};
		const d = (p) => (p ? `${frappe.datetime.str_to_user(p[0])} – ${frappe.datetime.str_to_user(p[1])}` : "");
		const hib = (row) => (row.higher_is_better ? 1 : -1);
		return [
			{ key: "growth", label: __("Growth (PoP / YoY)"), rows: r.growth?.rows,
				note: __("Current {0}; previous period {1}; same period last year {2}.", [d(g.cur), d(g.prev), d(g.ly)]),
				columns: [
					{ key: "metric", label: __("Metric") },
					{ key: "current", label: __("Current"), type: "auto" },
					{ key: "previous", label: __("Previous Period"), type: "auto" },
					{ key: "pop", label: __("PoP %"), type: "percent", signed: hib },
					{ key: "last_year", label: __("Last Year"), type: "auto" },
					{ key: "yoy", label: __("YoY %"), type: "percent", signed: hib },
				] },
			monthly && { key: "monthly", label: __("Monthly Trend (MoM / YoY)"), rows: monthly, columns: [
				{ key: "month", label: __("Month") },
				{ key: "value", label: __("Net Sales"), type: "currency", total: true },
				{ key: "mom", label: __("MoM %"), type: "percent", signed: 1 },
				{ key: "yoy", label: __("YoY %"), type: "percent", signed: 1 },
				{ key: "ma3", label: __("3-mo avg"), type: "currency" },
				{ key: "ma6", label: __("6-mo avg"), type: "currency" },
			] },
			r.pareto_customers && { key: "pareto_customers", label: __("Pareto: Customers"), rows: r.pareto_customers.rows, columns: pareto_cols(__("Customer"), "Customer") },
			r.pareto_items && { key: "pareto_items", label: __("Pareto: Items"), rows: r.pareto_items.rows, columns: pareto_cols(__("Item"), "Item") },
			perf_rows && { key: "performers", label: __("Top / Bottom Performers"), rows: perf_rows,
				note: __("Growth compares with the previous period of the same length."),
				columns: [
					{ key: "category", label: __("Category") },
					{ key: "name", label: __("Name"), type: "link", doctype: (row) => row.doctype },
					{ key: "value", label: __("Net Sales"), type: "currency" },
					{ key: "previous", label: __("Previous"), type: "currency" },
					{ key: "growth", label: __("Growth"), type: "percent", signed: 1 },
				] },
			{ key: "anomalies", label: __("Anomalies (estimate)"), rows: r.anomalies,
				note: __("Days whose net sales/purchases deviate by ≥ 2.5 robust z-scores (median/MAD) from the period's active days (needs ≥ 10 active days), and expense accounts ≥ 2.5σ above their prior-12-month monthly average (needs ≥ 3 prior months)."),
				columns: [
					{ key: "metric", label: __("Metric") },
					{ key: "date", label: __("Date"), type: "date" },
					{ key: "direction", label: __("Type"), type: "status", color: (v) => (v === __("Spike") ? "orange" : "blue") },
					{ key: "value", label: __("Value"), type: "currency" },
					{ key: "expected", label: __("Typical"), type: "currency" },
					{ key: "z", label: __("Score"), type: "float" },
				] },
		];
	},
};
