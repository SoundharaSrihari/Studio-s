// Notification Studio bell: a compact icon in the header of every desk page, left of the
// page's own buttons. Shows unread notifications and open pending alerts. Clicking it opens a
// small popup with the latest notifications; the bell inside the popup (or its footer link)
// opens the full Notification Studio page. Counts refresh on Frappe's realtime events.
(function () {
	const API = "notification_center.api";
	const ROUTE = "notification-studio";
	const state = { unread: 0, pending: 0, loaded: false, timer: null, scheduled: false };

	function bell_html() {
		return `
			<button type="button" class="nc-bell" aria-label="${__("Notifications")}" title="${__("Notifications")}">
				<svg class="icon icon-sm nc-bell-icon" aria-hidden="true"><use href="#icon-bell"></use></svg>
				<span class="nc-badge" aria-live="polite"></span>
				<span class="nc-pending-dot" title=""></span>
			</button>`;
	}

	function route_str() {
		// throws until the router has resolved its first route
		try {
			return frappe.get_route_str() || "";
		} catch (e) {
			return "";
		}
	}

	function mount() {
		state.scheduled = false;
		for (const head of document.querySelectorAll(".page-head")) {
			const slot = head.querySelector(".standard-items-section");
			if (!slot || slot.querySelector(".nc-bell")) continue;
			const $b = $(bell_html());
			$b.on("click", (e) => {
				e.stopPropagation();
				toggle_popup($b);
			});
			slot.prepend($b.get(0));
			paint($b);
		}
		mark_active();
	}

	function schedule_mount() {
		if (state.scheduled) return;
		state.scheduled = true;
		requestAnimationFrame(mount);
	}

	function mark_active() {
		const on = route_str() === ROUTE;
		document.querySelectorAll(".nc-bell").forEach((b) => b.classList.toggle("nc-active", on));
	}

	function paint($scope) {
		const $bells = $scope || $(".nc-bell");
		const n = state.unread;
		$bells.find(".nc-badge").text(n > 99 ? "99+" : n || "").toggleClass("nc-show", n > 0);
		$bells.toggleClass("nc-has-unread", n > 0);
		$bells
			.find(".nc-pending-dot")
			.toggleClass("nc-show", state.pending > 0)
			.attr("title", state.pending ? __("{0} pending alert(s)", [state.pending]) : "");
		$bells.attr(
			"title",
			[
				n ? __("{0} unread", [n]) : __("No unread notifications"),
				state.pending ? __("{0} pending", [state.pending]) : "",
			]
				.filter(Boolean)
				.join(" · ")
		);
	}

	function refresh() {
		clearTimeout(state.timer);
		state.timer = setTimeout(() => {
			frappe
				.xcall(`${API}.get_counts`)
				.then((r) => {
					const grew = state.loaded && r.unread > state.unread;
					state.unread = r.unread;
					state.pending = r.pending;
					state.loaded = true;
					paint();
					if (grew) ring();
					$(document).trigger("nc:counts", [r]);
				})
				.catch(() => {});
		}, 150);
	}

	// ---------------------------------------------------------------- popup

	const pop = { $el: null, $anchor: null, items: [] };

	function icon(name, size = "sm") {
		return `<svg class="icon icon-${size}" aria-hidden="true"><use href="#icon-${name}"></use></svg>`;
	}

	function toggle_popup($anchor) {
		if (pop.$el && pop.$anchor && pop.$anchor.get(0) === $anchor.get(0)) return close_popup();
		open_popup($anchor);
	}

	function open_popup($anchor) {
		close_popup(true);
		pop.$anchor = $anchor;
		$anchor.addClass("nc-open").attr("aria-expanded", "true");
		pop.$el = $(`
			<div class="nc-pop" role="dialog" aria-label="${__("Notifications")}">
				<div class="nc-pop-head">
					<button type="button" class="nc-bell nc-pop-bell" title="${__("Open Notification Studio")}"
						aria-label="${__("Open Notification Studio")}">
						<svg class="icon icon-sm nc-bell-icon" aria-hidden="true"><use href="#icon-bell"></use></svg>
						<span class="nc-badge"></span>
						<span class="nc-pending-dot"></span>
					</button>
					<div class="nc-pop-title">
						<b>${__("Notifications")}</b>
						<span class="nc-pop-sub"></span>
					</div>
					<button type="button" class="nc-pop-readall" title="${__("Mark all as read")}">
						${icon("check-check")}
					</button>
				</div>
				<button type="button" class="nc-pop-pending"></button>
				<div class="nc-pop-list">
					<div class="nc-pop-loading"><span></span><span></span><span></span></div>
				</div>
				<button type="button" class="nc-pop-foot">
					<span>${__("Open Notification Studio")}</span>${icon("arrow-right", "xs")}
				</button>
			</div>`).appendTo(document.body);

		place_popup();
		paint_popup_counts();
		requestAnimationFrame(() => pop.$el && pop.$el.addClass("nc-pop-in"));

		pop.$el.on("click", ".nc-pop-bell, .nc-pop-foot", () => go_center());
		pop.$el.on("click", ".nc-pop-pending", () => go_center("pending"));
		pop.$el.on("click", ".nc-pop-readall", () => mark_all_read());
		pop.$el.on("click keydown", ".nc-pop-item", (e) => {
			if (e.type === "keydown" && e.key !== "Enter") return;
			open_item($(e.currentTarget).attr("data-name"));
		});
		pop.$el.on("click", ".nc-pop-dot", (e) => {
			e.stopPropagation();
			const name = $(e.currentTarget).closest(".nc-pop-item").attr("data-name");
			const item = pop.items.find((i) => i.name === name);
			if (item && !item.read) mark_read([name]);
		});

		$(document).on("mousedown.ncpop", (e) => {
			if (!$(e.target).closest(".nc-pop, .nc-bell.nc-open").length) close_popup();
		});
		$(document).on("keydown.ncpop", (e) => e.key === "Escape" && close_popup());
		$(window).on("resize.ncpop", () => place_popup());
		load_popup();
	}

	function close_popup(instant = false) {
		if (!pop.$el) return;
		const $el = pop.$el;
		pop.$el = null;
		pop.$anchor?.removeClass("nc-open").attr("aria-expanded", "false");
		pop.$anchor = null;
		$(document).off(".ncpop");
		$(window).off(".ncpop");
		if (instant) return $el.remove();
		$el.removeClass("nc-pop-in");
		setTimeout(() => $el.remove(), 160);
	}

	function place_popup() {
		if (!pop.$el || !pop.$anchor) return;
		const r = pop.$anchor.get(0).getBoundingClientRect();
		const width = Math.min(380, window.innerWidth - 24);
		const left = Math.max(12, Math.min(r.right - width + 8, window.innerWidth - width - 12));
		pop.$el.css({ top: r.bottom + 10, left, width });
		// the little arrow points at the bell
		pop.$el.get(0).style.setProperty("--nc-arrow-x", `${Math.round(r.left + r.width / 2 - left)}px`);
	}

	function load_popup() {
		return frappe
			.xcall(`${API}.get_feed`, { tab: "all", limit: 8 })
			.then((r) => {
				if (!pop.$el) return;
				pop.items = r.items;
				apply_counts(r.counts);
			})
			.catch(() => {
				pop.$el?.find(".nc-pop-list").html(`<div class="nc-pop-empty">${__("Could not load notifications.")}</div>`);
			});
	}

	function paint_popup_counts() {
		if (!pop.$el) return;
		const n = state.unread;
		const p = state.pending;
		pop.$el.find(".nc-pop-sub").text(n ? __("{0} unread", [n]) : __("All caught up"));
		pop.$el.find(".nc-pop-readall").prop("disabled", !n);
		pop.$el
			.find(".nc-pop-pending")
			.toggle(p > 0)
			.html(
				`${icon("alarm-clock")}
				<span>${p === 1 ? __("1 document needs your attention") : __("{0} documents need your attention", [p])}</span>
				${icon("chevron-right", "xs")}`
			);
		paint(pop.$el.find(".nc-pop-bell"));
	}

	function render_popup_items() {
		if (!pop.$el) return;
		const $list = pop.$el.find(".nc-pop-list");
		if (!pop.items.length) {
			$list.html(`<div class="nc-pop-empty">${icon("bell-check", "md")}<span>${__("You're all caught up.")}</span></div>`);
			return;
		}
		const esc = frappe.utils.escape_html;
		$list.html(
			pop.items
				.map((item) => {
					const pending = item.type === "Pending";
					const avatar = item.from_user
						? frappe.avatar(item.from_user, "avatar-small")
						: `<span class="nc-pop-type ${pending ? "nc-pop-type-pending" : ""}">${icon(pending ? "alarm-clock" : "bell")}</span>`;
					const resolved = pending && item.alert && item.alert.status !== "Open";
					return `
					<div class="nc-pop-item ${item.read ? "" : "nc-pop-unread"}" data-name="${esc(item.name)}" role="button" tabindex="0">
						<div class="nc-pop-avatar">${avatar}</div>
						<div class="nc-pop-body">
							<div class="nc-pop-text">${safe_html(item.subject || item.title || "")}</div>
							<div class="nc-pop-meta">
								${item.document_type ? `<span>${esc(__(item.document_type))} · ${esc(item.document_name || "")}</span>` : ""}
								<span>${frappe.datetime.prettyDate(item.creation)}</span>
								${resolved ? `<span class="nc-pop-ok">${__("Resolved")}</span>` : ""}
							</div>
						</div>
						<span class="nc-pop-dot" title="${item.read ? "" : __("Mark as read")}"></span>
					</div>`;
				})
				.join("")
		);
	}

	// notification subjects carry a little HTML (bold names): keep text and emphasis only
	function safe_html(html) {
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

	function open_item(name) {
		const item = pop.items.find((i) => i.name === name);
		if (!item) return;
		if (!item.read) mark_read([name]);
		close_popup();
		if (item.document_type && item.document_name && !item.link) {
			frappe.set_route("Form", item.document_type, item.document_name);
		} else if (item.link) {
			window.location.href = item.link;
		}
	}

	function mark_read(names) {
		return frappe.xcall(`${API}.mark_read`, { names }).then((counts) => {
			pop.items.forEach((i) => names.includes(i.name) && (i.read = 1));
			apply_counts(counts);
		});
	}

	function mark_all_read() {
		return frappe.xcall(`${API}.mark_read`, { tab: "all" }).then((counts) => {
			pop.items.forEach((i) => (i.read = 1));
			apply_counts(counts);
		});
	}

	function apply_counts(counts) {
		state.unread = counts.all;
		state.pending = counts.open_alerts;
		state.loaded = true;
		paint();
		paint_popup_counts();
		render_popup_items();
		$(document).trigger("nc:counts", [{ unread: counts.all, pending: counts.open_alerts }]);
	}

	function go_center(tab) {
		close_popup();
		if (tab) frappe.route_options = { tab };
		if (route_str() === ROUTE) {
			frappe.pages[ROUTE]?.nc_apply_route_options?.();
		} else {
			frappe.set_route(ROUTE);
		}
	}

	function ring() {
		document.querySelectorAll(".nc-bell").forEach((b) => {
			b.classList.remove("nc-ring");
			void b.offsetWidth;
			b.classList.add("nc-ring");
		});
	}

	function init() {
		if (!frappe.session || frappe.session.user === "Guest") return;
		window.notification_center = { refresh, state };
		mount();
		refresh();
		frappe.router?.on("change", () => {
			close_popup(true);
			schedule_mount();
			setTimeout(mount, 300);
		});
		// pages build their headers lazily; catch them as they appear
		new MutationObserver(() => schedule_mount()).observe(document.body, { childList: true, subtree: true });
		frappe.realtime?.on("notification", () => {
			refresh();
			if (pop.$el) load_popup();
		});
		frappe.realtime?.on("nc_alerts_changed", refresh);
		// core's own panel marks things read; stay in step when the tab comes back
		document.addEventListener("visibilitychange", () => !document.hidden && refresh());
	}

	if (window.frappe?.boot?.user) {
		$(document).on("app_ready", init);
	}
})();
