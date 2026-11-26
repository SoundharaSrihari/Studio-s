// Notification Studio: one inbox for everything the desk tells you (assignments, mentions,
// shares, alerts) plus the pending-document alerts from Pending Rules, which can be claimed
// ("I'm on it") or snoozed by anyone they were sent to.

const NC_API = "notification_center.api";

frappe.pages["notification-studio"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Notification Studio"),
		single_column: true,
	});
	wrapper.nc = new NotificationStudio(page);
	// the bell popup asks for a tab (e.g. "pending") through route options
	frappe.pages["notification-studio"].nc_apply_route_options = () => wrapper.nc?.apply_route_options();
};

frappe.pages["notification-studio"].on_page_show = function (wrapper) {
	if (!wrapper.nc?.apply_route_options()) wrapper.nc?.refresh();
};

class NotificationStudio {
	constructor(page) {
		this.page = page;
		this.tab = "all";
		this.unread_only = false;
		this.scope = "mine";
		this.items = [];
		this.start = 0;
		this.counts = {};
		this.range = { key: "any", from: null, to: null, label: __("Any time") };
		this.is_manager = frappe.user.has_role("System Manager");
		this.make();
		this.bind();
		this.refresh();
		frappe.realtime.on("notification", () => this.refresh({ quiet: true }));
		// an alert was resolved (its document was processed): drop it from the board and feed
		frappe.realtime.on("nc_alerts_changed", () => this.refresh({ quiet: true }));
	}

	// ---------------------------------------------------------------- layout

	make() {
		const tabs = [
			["all", __("All"), "inbox"],
			["pending", __("Pending"), "alarm-clock"],
			["resolved", __("Resolved"), "circle-check"],
			["assigned", __("Assigned"), "user-plus"],
			["mentions", __("Mentions"), "at-sign"],
			["other", __("Other"), "bell"],
		];
		this.$root = $(`
			<div class="nc-root">
				<header class="nc-hero">
					<div class="nc-hero-text">
						<span class="nc-eyebrow">${__("Notification Studio")}</span>
						<h2 class="nc-hero-title">${__("Inbox")}</h2>
						<div class="nc-hero-sub"></div>
					</div>
					<div class="nc-hero-actions">
						<button type="button" class="nc-btn nc-btn-ghost nc-refresh" data-act="refresh" title="${__("Refresh")}">
							${frappe.utils.icon("refresh-cw", "sm")}<span>${__("Refresh")}</span>
						</button>
						<button type="button" class="nc-btn nc-btn-ghost" data-act="read-all">
							${frappe.utils.icon("check-check", "sm")}<span>${__("Mark all read")}</span>
						</button>
						${
							this.is_manager
								? `<button type="button" class="nc-btn nc-btn-light" data-act="rules">
									${frappe.utils.icon("sliders-horizontal", "sm")}<span>${__("Rules")}</span>
								</button>`
								: ""
						}
					</div>
				</header>

				<div class="nc-toolbar">
					<nav class="nc-tabs" role="tablist">
						${tabs
							.map(
								([key, label, icon]) => `
							<button type="button" role="tab" class="nc-tab" data-tab="${key}">
								${frappe.utils.icon(icon, "sm")}<span>${label}</span>
								<span class="nc-tab-count" data-count="${key}"></span>
							</button>`
							)
							.join("")}
					</nav>
					<div class="nc-toolbar-right">
						<div class="nc-date">
							<button type="button" class="nc-date-btn" aria-haspopup="menu">
								${frappe.utils.icon("calendar", "sm")}
								<span class="nc-date-label">${__("Any time")}</span>
								${frappe.utils.icon("chevron-down", "xs")}
							</button>
							<button type="button" class="nc-date-clear" title="${__("Clear date filter")}">
								${frappe.utils.icon("x", "xs")}
							</button>
						</div>
						<label class="nc-switch">
							<input type="checkbox" class="nc-unread-only">
							<span class="nc-switch-track"></span>
							<span>${__("Unread only")}</span>
						</label>
					</div>
				</div>
				<div class="nc-grid">
					<section class="nc-main">
						<div class="nc-card nc-feed-card">
							<div class="nc-feed"></div>
							<button type="button" class="nc-more">${__("Load more")}</button>
						</div>
					</section>

					<aside class="nc-side">
						<div class="nc-card nc-board-card">
							<div class="nc-side-head">
								<div>
									<h4>${frappe.utils.icon("alarm-clock", "sm")} ${__("Needs attention")}</h4>
									<p>${__("Documents waiting longer than their rule allows.")}</p>
								</div>
								${
									this.is_manager
										? `<div class="nc-scope" role="radiogroup">
											<button type="button" data-scope="mine" class="active">${__("Mine")}</button>
											<button type="button" data-scope="all">${__("Everyone")}</button>
										</div>`
										: ""
								}
							</div>
							<div class="nc-board"></div>
						</div>
					</aside>
				</div>
			</div>
		`).appendTo(this.page.main);

		this.$feed = this.$root.find(".nc-feed");
		this.$board = this.$root.find(".nc-board");
		this.$more = this.$root.find(".nc-more");
		this.set_tab(this.tab, false);
	}

	bind() {
		this.$root.on("click", ".nc-tab", (e) => this.set_tab($(e.currentTarget).attr("data-tab")));
		this.$root.find(".nc-unread-only").on("change", (e) => {
			this.unread_only = e.target.checked;
			this.load_feed();
		});
		this.$root.on("click", "[data-act='read-all']", () => this.mark_all_read());
		this.$root.on("click", "[data-act='refresh']", () => this.manual_refresh());
		this.$root.on("click", "[data-act='rules']", () => frappe.set_route("List", "Pending Rule"));
		this.$more.on("click", () => this.load_feed({ append: true }));
		this.$root.on("click", ".nc-date-btn", (e) => this.date_menu($(e.currentTarget)));
		this.$root.on("click", ".nc-date-clear", () => this.set_range("any"));

		this.$root.on("click", ".nc-scope button", (e) => {
			this.scope = $(e.currentTarget).attr("data-scope");
			this.$root.find(".nc-scope button").each((_, b) =>
				$(b).toggleClass("active", $(b).attr("data-scope") === this.scope)
			);
			this.load_board();
		});

		// feed item: open (marks read), toggle read
		this.$feed.on("click", ".nc-item", (e) => {
			if ($(e.target).closest("button, a").length) return;
			this.open_item($(e.currentTarget).attr("data-name"));
		});
		this.$feed.on("click", "[data-act='toggle-read']", (e) => {
			e.stopPropagation();
			this.toggle_read($(e.currentTarget).closest(".nc-item").attr("data-name"));
		});
		this.$feed.on("click", "[data-act='open']", (e) => {
			e.preventDefault();
			this.open_item($(e.currentTarget).closest(".nc-item").attr("data-name"));
		});

		// alert actions, in the board and on pending feed items
		this.$root.on("click", "[data-alert-act]", (e) => {
			e.stopPropagation();
			const $b = $(e.currentTarget);
			this.alert_action($b.attr("data-alert"), $b.attr("data-alert-act"), $b);
		});
	}

	apply_route_options() {
		const tab = frappe.route_options?.tab;
		if (!tab) return false;
		frappe.route_options = null;
		this.set_tab(tab);
		this.load_board();
		return true;
	}

	set_tab(tab, load = true) {
		this.tab = tab;
		this.$root.find(".nc-tab").each((_, b) => {
			const on = $(b).attr("data-tab") === tab;
			$(b).toggleClass("active", on).attr("aria-selected", on ? "true" : "false");
		});
		if (load) this.load_feed();
	}

	// ---------------------------------------------------------------- data

	refresh({ quiet = false } = {}) {
		return Promise.all([this.load_feed({ quiet }), this.load_board()]);
	}

	manual_refresh() {
		const $btn = this.$root.find(".nc-refresh");
		if ($btn.hasClass("nc-spinning")) return;
		$btn.addClass("nc-spinning").prop("disabled", true);
		const started = Date.now();
		this.refresh()
			.then(() => frappe.show_alert({ message: __("Up to date"), indicator: "green" }, 2))
			.finally(() =>
				// keep the spin visible long enough to register
				setTimeout(() => $btn.removeClass("nc-spinning").prop("disabled", false), Math.max(0, 450 - (Date.now() - started)))
			);
	}

	load_feed({ append = false, quiet = false } = {}) {
		const start = append ? this.items.length : 0;
		if (!append && !quiet) this.$feed.addClass("nc-loading");
		const seq = (this.feed_seq = (this.feed_seq || 0) + 1);
		return frappe
			.xcall(`${NC_API}.get_feed`, {
				tab: this.tab,
				unread_only: this.unread_only ? 1 : 0,
				from_date: this.range.from,
				to_date: this.range.to,
				start,
				limit: 30,
			})
			.then((r) => {
				if (seq !== this.feed_seq) return;
				this.items = append ? this.items.concat(r.items) : r.items;
				this.has_more = r.has_more;
				this.set_counts(r.counts);
				this.render_feed();
			})
			.finally(() => this.$feed.removeClass("nc-loading"));
	}

	load_board() {
		return frappe.xcall(`${NC_API}.get_pending`, { scope: this.scope }).then((r) => {
			this.alerts = r.alerts;
			this.render_board();
		});
	}

	set_counts(counts) {
		this.counts = counts || {};
		Object.entries(this.counts).forEach(([k, v]) =>
			this.$root
				.find(`[data-count="${k}"]`)
				.text(v > 99 ? "99+" : v || "")
				.toggleClass("nc-show", !!v)
		);
		const unread = this.counts.all || 0;
		const open = this.counts.open_alerts || 0;
		this.$root.find(".nc-hero-sub").html(
			[
				`<span class="nc-tag ${unread ? "nc-tag-on" : ""}"><b>${unread}</b> ${__("unread")}</span>`,
				`<span class="nc-tag ${open ? "nc-tag-warn" : ""}"><b>${open}</b> ${__("pending for you")}</span>`,
			].join("")
		);
		window.notification_center?.refresh();
	}

	// ---------------------------------------------------------------- feed

	render_feed() {
		if (!this.items.length) {
			const msg = {
				all: __("You're all caught up."),
				pending: __("No pending-document alerts."),
				resolved: __("No resolved alerts yet."),
				assigned: __("Nothing has been assigned to you."),
				mentions: __("No one has mentioned you."),
				other: __("Nothing else to show."),
			}[this.tab];
			this.$feed.html(`
				<div class="nc-empty">
					<div class="nc-empty-icon">${frappe.utils.icon("bell-check", "lg")}</div>
					<div class="nc-empty-title">${msg}</div>
					<div class="nc-empty-sub">${
						this.range.key !== "any"
							? __("Nothing in {0}. Try a wider date range.", [this.range.label.toLowerCase()])
							: this.unread_only
							? __("Turn off “Unread only” to see older notifications.")
							: ""
					}</div>
				</div>`);
			this.$more.hide();
			return;
		}

		let html = "";
		let last_group = null;
		for (const item of this.items) {
			const group = this.day_group(item.creation);
			if (group !== last_group) {
				html += `<div class="nc-day">${group}</div>`;
				last_group = group;
			}
			html += this.item_html(item);
		}
		this.$feed.html(html);
		this.$more.toggle(!!this.has_more);
	}

	day_group(ts) {
		const d = frappe.datetime.str_to_obj(ts);
		const today = frappe.datetime.str_to_obj(frappe.datetime.get_today());
		const days = Math.floor((today - new Date(d.getFullYear(), d.getMonth(), d.getDate())) / 86400000);
		if (days <= 0) return __("Today");
		if (days === 1) return __("Yesterday");
		if (days < 7) return __("This week");
		if (days < 31) return __("This month");
		return __("Older");
	}

	item_html(item) {
		const esc = frappe.utils.escape_html;
		const kind = {
			Pending: "pending",
			Assignment: "assigned",
			Mention: "mention",
			Share: "share",
			"Energy Point": "points",
			Alert: "alert",
		}[item.type] || "other";
		const alert = item.alert;
		// A Pending notification whose alert is no longer open (resolved, or deleted with its
		// document) is labelled by what it is now, not by its notification type.
		const resolved = kind === "pending" && item.source_name && !(alert && alert.status === "Open");
		const badge = resolved ? "resolved" : kind;
		const icon = {
			resolved: "circle-check",
			pending: "alarm-clock",
			assigned: "user-plus",
			mention: "at-sign",
			share: "share-2",
			points: "star",
			alert: "bell",
			other: "bell",
		}[badge];
		const avatar = item.from_user
			? frappe.avatar(item.from_user, "avatar-medium")
			: `<span class="nc-type-icon nc-type-${badge}">${frappe.utils.icon(icon, "sm")}</span>`;
		const doc =
			item.document_type && item.document_name
				? `<a class="nc-doc" href="${this.item_link(item)}" data-act="open">
					${esc(__(item.document_type))} · ${esc(item.document_name)}</a>`
				: "";
		let alert_html = "";
		if (alert && alert.status === "Open") {
			alert_html = `<div class="nc-item-alert">${this.alert_chips(alert)}${this.alert_buttons(alert)}</div>`;
		}
		return `
			<article class="nc-item ${item.read ? "" : "nc-unread"} nc-kind-${badge}" data-name="${esc(item.name)}">
				<div class="nc-item-avatar">${avatar}</div>
				<div class="nc-item-body">
					<div class="nc-item-title">${this.safe_html(item.subject || item.title || "")}</div>
					${item.email_content ? `<div class="nc-item-desc">${this.safe_html(item.email_content)}</div>` : ""}
					<div class="nc-item-meta">
						<span class="nc-type nc-type-${badge}">${
							resolved ? __("Resolved") : esc(__(item.type || "Notification"))
						}</span>
						${doc}
						<span class="nc-time" title="${esc(frappe.datetime.str_to_user(item.creation))}">${frappe.datetime.prettyDate(item.creation)}</span>
					</div>
					${alert_html}
				</div>
				<button type="button" class="nc-read-toggle" data-act="toggle-read"
					title="${item.read ? __("Mark as unread") : __("Mark as read")}">
					<span class="nc-read-dot"></span>
				</button>
			</article>`;
	}

	item_link(item) {
		if (item.link) return item.link;
		return frappe.utils.get_form_link(item.document_type, item.document_name);
	}

	// Notification subjects carry a little HTML (bold names). Keep text and emphasis only.
	safe_html(html) {
		const tpl = document.createElement("template");
		tpl.innerHTML = html;
		const walk = (node) =>
			[...node.childNodes]
				.map((n) => {
					if (n.nodeType === Node.TEXT_NODE) return frappe.utils.escape_html(n.textContent);
					if (n.nodeType !== Node.ELEMENT_NODE) return "";
					const inner = walk(n);
					return ["B", "STRONG", "EM", "I"].includes(n.tagName) ? `<b>${inner}</b>` : inner;
				})
				.join("");
		return walk(tpl.content);
	}

	open_item(name) {
		const item = this.items.find((i) => i.name === name);
		if (!item) return;
		if (!item.read) this.mark_read([name]);
		if (item.document_type && item.document_name && !item.link) {
			frappe.set_route("Form", item.document_type, item.document_name);
		} else if (item.link) {
			window.location.href = item.link;
		}
	}

	toggle_read(name) {
		const item = this.items.find((i) => i.name === name);
		if (!item) return;
		if (item.read) {
			frappe.xcall(`${NC_API}.mark_unread`, { name }).then((counts) => {
				item.read = 0;
				this.set_counts(counts);
				this.render_feed();
			});
		} else {
			this.mark_read([name]);
		}
	}

	mark_read(names) {
		return frappe.xcall(`${NC_API}.mark_read`, { names }).then((counts) => {
			this.items.forEach((i) => names.includes(i.name) && (i.read = 1));
			this.set_counts(counts);
			if (this.unread_only) this.items = this.items.filter((i) => !i.read);
			this.render_feed();
		});
	}

	mark_all_read() {
		const label = this.tab === "all" ? __("all notifications") : this.$root.find(".nc-tab.active span").first().text();
		frappe.xcall(`${NC_API}.mark_read`, { tab: this.tab, from_date: this.range.from, to_date: this.range.to }).then((counts) => {
			this.items.forEach((i) => (i.read = 1));
			if (this.unread_only) this.items = [];
			this.set_counts(counts);
			this.render_feed();
			const period = this.range.key === "any" ? "" : ` (${this.range.label.toLowerCase()})`;
			frappe.show_alert({ message: __("Marked {0} as read", [label + period]), indicator: "green" });
		});
	}

	// ---------------------------------------------------------------- date filter

	presets() {
		const dt = frappe.datetime;
		const today = dt.get_today();
		const month_start = dt.month_start();
		const last_month_start = dt.add_months(month_start, -1);
		return [
			["today", __("Today"), today, today],
			["yesterday", __("Yesterday"), dt.add_days(today, -1), dt.add_days(today, -1)],
			["7d", __("Last 7 days"), dt.add_days(today, -6), today],
			["30d", __("Last 30 days"), dt.add_days(today, -29), today],
			["month", __("This month"), month_start, today],
			["last_month", __("Last month"), last_month_start, dt.add_days(month_start, -1)],
		];
	}

	set_range(key, from = null, to = null) {
		const fmt = (d) => frappe.datetime.str_to_user(d);
		if (key === "any") {
			this.range = { key, from: null, to: null, label: __("Any time") };
		} else if (key === "custom") {
			const label = from && to ? (from === to ? fmt(from) : `${fmt(from)} – ${fmt(to)}`) : from ? __("From {0}", [fmt(from)]) : __("Until {0}", [fmt(to)]);
			this.range = { key, from, to, label };
		} else {
			const p = this.presets().find((x) => x[0] === key);
			this.range = { key, from: p[2], to: p[3], label: p[1] };
		}
		this.$root.find(".nc-date-label").text(this.range.label);
		this.$root.find(".nc-date").toggleClass("nc-date-active", key !== "any");
		this.load_feed();
	}

	date_menu($btn) {
		$(".nc-date-menu").remove();
		const r = this.range;
		const $menu = $(`
			<div class="nc-snooze-menu nc-date-menu" role="menu">
				<div class="nc-snooze-head">${__("Show notifications from")}</div>
				<button type="button" data-range="any" class="${r.key === "any" ? "nc-on" : ""}">${__("Any time")}</button>
				${this.presets()
					.map(([key, label]) => `<button type="button" data-range="${key}" class="${r.key === key ? "nc-on" : ""}">${label}</button>`)
					.join("")}
				<div class="nc-date-custom">
					<div class="nc-snooze-head">${__("Custom range")}</div>
					<label>${__("From")}<input type="date" class="nc-from" value="${r.key === "custom" ? r.from || "" : ""}"></label>
					<label>${__("To")}<input type="date" class="nc-to" value="${r.key === "custom" ? r.to || "" : ""}"></label>
					<button type="button" class="nc-date-apply">${__("Apply")}</button>
				</div>
			</div>`).appendTo(document.body);
		const rect = $btn.get(0).getBoundingClientRect();
		const width = 240;
		$menu.css({
			top: rect.bottom + window.scrollY + 6,
			left: Math.max(16, Math.min(rect.right + window.scrollX - width, window.innerWidth - width - 16)),
			width,
		});
		$menu.on("click", "[data-range]", (e) => {
			$menu.remove();
			this.set_range($(e.currentTarget).attr("data-range"));
		});
		$menu.on("click", ".nc-date-apply", () => {
			let from = $menu.find(".nc-from").val() || null;
			let to = $menu.find(".nc-to").val() || null;
			if (!from && !to) return;
			if (from && to && from > to) [from, to] = [to, from];
			$menu.remove();
			this.set_range("custom", from, to);
		});
		setTimeout(() =>
			$(document).on("mousedown.ncdate", (e) => {
				if (!$(e.target).closest(".nc-date-menu, .nc-date-btn").length) {
					$menu.remove();
					$(document).off("mousedown.ncdate");
				}
			})
		);
	}

	// ---------------------------------------------------------------- pending board

	render_board() {
		const alerts = this.alerts || [];
		if (!alerts.length) {
			this.$board.html(`
				<div class="nc-board-empty">
					${frappe.utils.icon("check-check", "md")}
					<span>${__("Nothing is waiting on you.")}</span>
				</div>`);
			return;
		}
		const esc = frappe.utils.escape_html;
		this.$board.html(
			alerts
				.map(
					(a) => `
				<div class="nc-alert ${a.escalated ? "nc-alert-escalated" : ""} ${a.snoozed ? "nc-alert-snoozed" : ""}" data-alert="${esc(a.name)}">
					<div class="nc-alert-top">
						<a class="nc-alert-doc" href="${frappe.utils.get_form_link(a.reference_doctype, a.reference_name)}">
							<span class="nc-alert-dt">${esc(__(a.reference_doctype))}</span>
							<span class="nc-alert-name">${esc(a.title || a.reference_name)}</span>
							${a.title && a.title !== a.reference_name ? `<span class="nc-alert-id">${esc(a.reference_name)}</span>` : ""}
						</a>
						<span class="nc-overdue" title="${__("Pending for {0}", [esc(a.pending_for)])}">
							${a.overdue_by ? __("{0} overdue", [esc(a.overdue_by)]) : __("due now")}
						</span>
					</div>
					<div class="nc-alert-rule">
						${a.workflow_state ? `<span class="nc-state">${esc(__(a.workflow_state))}</span>` : ""}
						${frappe.utils.icon("sliders-horizontal", "xs")} ${esc(a.rule)}
					</div>
					${this.alert_chips(a)}
					${this.alert_buttons(a)}
				</div>`
				)
				.join("")
		);
	}

	alert_chips(a) {
		const esc = frappe.utils.escape_html;
		const chips = [];
		if (a.claimed_by)
			chips.push(
				`<span class="nc-chip nc-chip-claim">${frappe.utils.icon("hand", "xs")} ${
					a.is_mine ? __("You're on it") : __("{0} is on it", [esc(a.claimed_by_name)])
				}</span>`
			);
		if (a.snoozed)
			chips.push(
				`<span class="nc-chip">${frappe.utils.icon("bell-off", "xs")} ${__("Snoozed until {0}", [
					frappe.datetime.str_to_user(a.snoozed_until),
				])}</span>`
			);
		if (a.escalated) chips.push(`<span class="nc-chip nc-chip-esc">${__("Escalated")}</span>`);
		if (a.reminders_sent > 1)
			chips.push(`<span class="nc-chip">${__("{0} reminders", [a.reminders_sent])}</span>`);
		return chips.length ? `<div class="nc-chips">${chips.join("")}</div>` : "";
	}

	alert_buttons(a) {
		const esc = frappe.utils.escape_html;
		const name = esc(a.name);
		const claim = a.claimed_by
			? a.is_mine || this.is_manager
				? `<button type="button" class="nc-mini" data-alert="${name}" data-alert-act="release">${__("Release")}</button>`
				: ""
			: `<button type="button" class="nc-mini nc-mini-primary" data-alert="${name}" data-alert-act="claim">
				${frappe.utils.icon("hand", "xs")} ${__("I'm on it")}</button>`;
		const snooze = a.snoozed
			? `<button type="button" class="nc-mini" data-alert="${name}" data-alert-act="wake">${__("Wake up")}</button>`
			: `<button type="button" class="nc-mini" data-alert="${name}" data-alert-act="snooze">
				${frappe.utils.icon("bell-off", "xs")} ${__("Snooze")}</button>`;
		return `<div class="nc-alert-actions">${claim}${snooze}</div>`;
	}

	alert_action(alert, act, $btn) {
		const done = () => {
			this.load_board();
			this.load_feed({ quiet: true });
		};
		if (act === "claim") return frappe.xcall(`${NC_API}.claim`, { alert }).then(done);
		if (act === "release") return frappe.xcall(`${NC_API}.release`, { alert }).then(done);
		if (act === "wake") return frappe.xcall(`${NC_API}.snooze`, { alert, hours: 0 }).then(done);
		if (act === "snooze") return this.snooze_menu(alert, $btn, done);
	}

	snooze_menu(alert, $btn, done) {
		$(".nc-snooze-menu").remove();
		const until_tomorrow = () => {
			const now = new Date();
			const t = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1, 9, 0, 0);
			return (t - now) / 3600000;
		};
		const options = [
			[__("1 hour"), 1],
			[__("4 hours"), 4],
			[__("Tomorrow 9 AM"), until_tomorrow()],
			[__("3 days"), 72],
			[__("1 week"), 168],
		];
		const $menu = $(`
			<div class="nc-snooze-menu" role="menu">
				<div class="nc-snooze-head">${__("Pause reminders for everyone")}</div>
				${options
					.map(([label, h]) => `<button type="button" role="menuitem" data-h="${h}">${label}</button>`)
					.join("")}
			</div>`).appendTo(document.body);
		const r = $btn.get(0).getBoundingClientRect();
		const width = 220;
		$menu.css({
			top: r.bottom + window.scrollY + 6,
			left: Math.max(16, Math.min(r.left + window.scrollX, window.innerWidth - width - 16)),
		});
		$menu.on("click", "button", (e) => {
			const hours = parseFloat($(e.currentTarget).attr("data-h"));
			$menu.remove();
			frappe.xcall(`${NC_API}.snooze`, { alert, hours }).then(done);
		});
		setTimeout(() =>
			$(document).one("click.ncsnooze", (e) => {
				if (!$(e.target).closest(".nc-snooze-menu").length) $menu.remove();
			})
		);
	}
}
