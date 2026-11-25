// Workflow Studio: build an ERPNext Workflow from ordered stages + responsible roles.
// The rules themselves are compiled server-side (workflow_studio.workflow_builder), so the
// preview shown here is exactly what gets written.

const WS_API = "workflow_studio.workflow_builder";

frappe.pages["workflow-studio"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Workflow Studio"),
		single_column: true,
	});
	wrapper.workflow_studio = new WorkflowStudio(page, wrapper);
};

frappe.pages["workflow-studio"].on_page_show = function (wrapper) {
	const name = frappe.get_route()[1];
	const studio = wrapper.workflow_studio;
	if (studio && name && name !== studio.state.original_name) {
		studio.ready.then(() => studio.open(decodeURIComponent(name)));
	}
};

class WorkflowStudio {
	constructor(page, wrapper) {
		this.page = page;
		this.wrapper = wrapper;
		this.boot = null;
		this.preview = null;
		this.preview_seq = 0;
		this.uid = 0;
		this.dirty = false;
		this.state = this.blank_state();

		this.make_layout();
		this.setup_actions();
		this.ready = this.load_boot().then(() => {
			const name = frappe.get_route()[1];
			if (name) return this.open(decodeURIComponent(name));
			this.render_all();
		});
	}

	// ---------------------------------------------------------------- state

	blank_state() {
		return {
			workflow_name: "",
			original_name: null,
			name_touched: false,
			document_type: "",
			is_submittable: null,
			is_active: 1,
			allow_rejection: 1,
			allow_cancellation: 1,
			active_workflows: [],
			suggested_name: "",
			simplified: false,
			fields: [],
			priority: 0,
			conditions: [],
			stages: [
				this.new_stage("Draft"),
				this.new_stage("Manager Review"),
				this.new_stage("Approved"),
			],
		};
	}

	new_stage(name = "", role = "") {
		return { id: `s${++this.uid}`, name, role };
	}

	new_condition(field = "", condition = "=", value = "") {
		return { id: `c${++this.uid}`, field, condition, value };
	}

	config() {
		const s = this.state;
		return {
			workflow_name: s.workflow_name.trim(),
			original_name: s.original_name,
			document_type: s.document_type,
			is_active: s.is_active,
			allow_rejection: s.allow_rejection,
			allow_cancellation: s.is_submittable ? s.allow_cancellation : 0,
			priority: cint(s.priority),
			conditions: s.conditions.map((c) => ({
				field: c.field,
				condition: c.condition,
				value: String(c.value ?? "").trim(),
			})),
			stages: s.stages.map((st) => ({ name: st.name.trim(), role: st.role.trim() })),
		};
	}

	// Mirrors Workflow.set_active: an active catch-all retires the other catch-alls only.
	retired_workflows() {
		const s = this.state;
		if (!s.is_active || s.conditions.length) return [];
		return s.active_workflows.filter((w) => !w.conditions.length);
	}

	set_dirty(dirty = true) {
		this.dirty = dirty;
		this.update_indicator();
	}

	// ---------------------------------------------------------------- data

	load_boot() {
		return frappe.xcall(`${WS_API}.get_bootstrap`).then((boot) => {
			this.boot = boot;
			this.doctype_map = Object.fromEntries(boot.doctypes.map((d) => [d.name, d]));
			this.role_set = new Set(boot.roles);
			this.state_styles = Object.fromEntries(boot.states.map((s) => [s.name, s.style]));
			this.render_workflow_menu();
		});
	}

	open(name) {
		return frappe.xcall(`${WS_API}.load_workflow`, { name }).then((r) => {
			const c = r.config;
			this.state = Object.assign(this.blank_state(), {
				workflow_name: c.workflow_name,
				original_name: c.original_name,
				name_touched: true,
				document_type: c.document_type,
				is_submittable: r.is_submittable,
				is_active: c.is_active,
				allow_rejection: c.allow_rejection,
				allow_cancellation: r.is_submittable ? c.allow_cancellation || 0 : 1,
				simplified: r.simplified,
				priority: c.priority || 0,
				conditions: (c.conditions || []).map((d) => this.new_condition(d.field, d.condition, d.value)),
				stages: c.stages.map((s) => this.new_stage(s.name, s.role)),
			});
			this.render_all();
			this.refresh_doctype_info();
			this.set_dirty(false);
			this.sync_route();
		});
	}

	new_workflow() {
		const reset = () => {
			this.state = this.blank_state();
			this.render_all();
			this.set_dirty(false);
			this.sync_route();
			this.$name.trigger("focus");
		};
		if (this.dirty) {
			frappe.confirm(__("Discard unsaved changes?"), reset);
		} else {
			reset();
		}
	}

	refresh_doctype_info() {
		const dt = this.state.document_type;
		if (!dt) return;
		frappe
			.xcall(`${WS_API}.get_doctype_info`, {
				doctype: dt,
				workflow_name: this.state.original_name,
			})
			.then((info) => {
				if (info.doctype !== this.state.document_type) return;
				this.state.is_submittable = info.is_submittable;
				this.state.active_workflows = info.active_workflows;
				this.state.suggested_name = info.suggested_name;
				this.state.fields = info.fields;
				this.render_conditions();
				if (!this.state.name_touched) {
					this.state.workflow_name = info.suggested_name;
					this.$name.val(info.suggested_name);
					this.flash(this.$name.closest(".ws-field"));
				}
				this.render_header_meta();
				this.render_toggles();
				this.schedule_preview();
			});
	}

	schedule_preview() {
		clearTimeout(this.preview_timer);
		this.$flow.addClass("ws-pending");
		this.preview_timer = setTimeout(() => this.run_preview(), 220);
	}

	run_preview() {
		const seq = ++this.preview_seq;
		const config = this.config();
		if (!config.document_type) {
			this.preview = null;
			this.render_preview({ ok: false, errors: [__("Choose a target DocType to see the flow.")] });
			return;
		}
		frappe
			.xcall(`${WS_API}.preview_workflow`, { config })
			.then((r) => {
				if (seq !== this.preview_seq) return;
				this.preview = r.ok ? r : null;
				this.render_preview(r);
			})
			.catch(() => seq === this.preview_seq && this.$flow.removeClass("ws-pending"));
	}

	save() {
		const config = this.config();
		const go = () => {
			this.$save_btn.addClass("ws-saving").prop("disabled", true);
			frappe
				.xcall(`${WS_API}.save_workflow`, { config })
				.then((r) => {
					this.state.original_name = r.name;
					this.state.workflow_name = r.name;
					this.state.name_touched = true;
					this.state.simplified = false;
					this.boot.workflows = r.workflows;
					this.render_workflow_menu();
					this.set_dirty(false);
					this.sync_route();
					this.$save_btn.removeClass("ws-saving").addClass("ws-saved");
					setTimeout(() => this.$save_btn.removeClass("ws-saved"), 1600);

					const notes = [];
					if (r.created.states.length)
						notes.push(__("created states: {0}", [r.created.states.join(", ")]));
					if (r.created.actions.length)
						notes.push(__("created actions: {0}", [r.created.actions.join(", ")]));
					if (r.deactivated.length)
						notes.push(__("deactivated: {0}", [r.deactivated.join(", ")]));
					frappe.show_alert(
						{
							message:
								__("{0} saved", [frappe.utils.escape_html(r.name)]) +
								(notes.length
									? ` <span class="text-muted">(${frappe.utils.escape_html(notes.join("; "))})</span>`
									: ""),
							indicator: "green",
						},
						6
					);
					// new masters now exist; refresh autocomplete sources quietly
					this.load_boot().then(() => this.refresh_doctype_info());
				})
				.catch(() => {})
				.finally(() => this.$save_btn.removeClass("ws-saving").prop("disabled", false));
		};

		const others = this.retired_workflows().map((w) => w.name);
		if (this.state.simplified) {
			frappe.confirm(
				__(
					"This workflow has rules Workflow Studio cannot represent (conditions on single transitions, or custom transitions). Saving will replace them with the generated rules. Continue?"
				),
				go
			);
		} else if (others.length) {
			frappe.confirm(
				__("Publishing will deactivate {0} on {1}. Continue?", [
					others.map((n) => `<b>${frappe.utils.escape_html(n)}</b>`).join(", "),
					`<b>${frappe.utils.escape_html(this.state.document_type)}</b>`,
				]),
				go
			);
		} else {
			go();
		}
	}

	sync_route() {
		const name = this.state.original_name;
		const route = name ? `workflow-studio/${encodeURIComponent(name)}` : "workflow-studio";
		if (frappe.get_route_str() !== route) {
			frappe.route_flags.replace_route = true;
			frappe.set_route(route);
		}
	}

	// ---------------------------------------------------------------- layout

	setup_actions() {
		this.$save_btn = this.page.set_primary_action(__("Save"), () => this.save(), "check");
		this.$save_btn.addClass("ws-save-btn");
		this.page.add_inner_button(__("New Workflow"), () => this.new_workflow());
		this.page.add_menu_item(__("Open in Workflow form"), () => {
			if (this.state.original_name) frappe.set_route("Form", "Workflow", this.state.original_name);
			else frappe.show_alert(__("Save the workflow first"));
		});
		$(window).on("beforeunload.workflow_studio", () => (this.dirty ? true : undefined));
	}

	update_indicator() {
		if (this.dirty) this.page.set_indicator(__("Not Saved"), "orange");
		else if (!this.state.original_name) this.page.clear_indicator();
		else if (this.state.is_active) this.page.set_indicator(__("Active"), "green");
		else this.page.set_indicator(__("Draft"), "gray");
		this.render_hero();
	}

	render_hero() {
		if (!this.$root) return;
		const s = this.state;
		const esc = frappe.utils.escape_html;
		const name = (s.workflow_name || "").trim();
		this.$root
			.find(".ws-hero-title")
			.toggleClass("ws-untitled", !name)
			.text(name || __("Untitled workflow"));

		const n = s.conditions.length;
		const tags = [
			s.document_type
				? `<span class="ws-hero-tag">${frappe.utils.icon("file", "xs")}<b>${esc(__(s.document_type))}</b></span>`
				: `<span class="ws-hero-tag">${__("No DocType yet")}</span>`,
			`<span class="ws-hero-tag"><b>${s.stages.length}</b> ${__("stages")}</span>`,
			`<span class="ws-hero-tag">${
				n ? `<b>${n}</b> ${n === 1 ? __("condition") : __("conditions")} · P${cint(s.priority)}` : __("All documents")
			}</span>`,
			s.is_active
				? `<span class="ws-hero-tag ws-tag-live"><span class="ws-dot ws-dot-on"></span>${__("Active")}</span>`
				: `<span class="ws-hero-tag"><span class="ws-dot"></span>${__("Draft")}</span>`,
		];
		if (this.dirty) tags.push(`<span class="ws-hero-tag ws-tag-dirty">${__("Unsaved changes")}</span>`);
		this.$root.find(".ws-hero-sub").html(tags.join(""));
	}

	make_layout() {
		this.$root = $(`
			<div class="ws-root">
				<header class="ws-hero">
					<div class="ws-hero-text">
						<span class="ws-eyebrow">${__("Workflow Studio")}</span>
						<h2 class="ws-hero-title"></h2>
						<div class="ws-hero-sub"></div>
					</div>
					<div class="ws-open">
						<span class="ws-open-label">${__("Open a workflow")}</span>
						<div class="ws-open-combo"></div>
					</div>
				</header>
				<div class="ws-grid">
					<div class="ws-builder">
						<div class="ws-section">
						<div class="ws-section-head">
							<div>
								<h4>${__("Basics")}</h4>
								<p>${__("The DocType this workflow drives, its name, and whether it is live.")}</p>
							</div>
						</div>
						<section class="ws-card ws-header-card">
							<div class="ws-field">
								<label>${__("Target DocType")}</label>
								<div class="ws-doctype-combo"></div>
								<div class="ws-doctype-meta"></div>
							</div>
							<div class="ws-field">
								<label>${__("Workflow Name")}</label>
								<div class="ws-name-wrap">
									<input class="ws-input ws-name" placeholder="${__("e.g. Purchase Order Approval")}" maxlength="140">
									<button class="ws-suggest" type="button" title="${__("Use suggested name")}">
										${frappe.utils.icon("sparkles", "sm")}
									</button>
								</div>
							</div>
							<div class="ws-field ws-field-status">
								<label>${__("Status")}</label>
								<div class="ws-segment" role="radiogroup">
									<button type="button" data-value="0">${__("Draft")}</button>
									<button type="button" data-value="1">${__("Active")}</button>
									<span class="ws-segment-thumb"></span>
								</div>
							</div>
						</section>
						</div>

						<section class="ws-section ws-scope">
							<div class="ws-section-head">
								<div>
									<h4>${__("Applies to")}</h4>
									<p>${__(
										"Leave empty to govern every document. Add conditions to govern only matching documents; other workflows on the DocType then stay active."
									)}</p>
								</div>
								<span class="ws-count ws-scope-count"></span>
							</div>
							<div class="ws-card ws-scope-card">
								<div class="ws-conditions"></div>
								<div class="ws-scope-foot">
									<button type="button" class="ws-add-condition">
										${frappe.utils.icon("plus", "sm")} <span>${__("Add condition")}</span>
									</button>
									<label class="ws-priority" title="${__("Workflows with a higher priority are matched first.")}">
										<span>${__("Priority")}</span>
										<input type="number" step="1" class="ws-input ws-priority-input" value="0">
									</label>
								</div>
							</div>
						</section>

						<section class="ws-section">
							<div class="ws-section-head">
								<div>
									<h4>${__("Stages")}</h4>
									<p>${__(
										"In order. Each role moves the document out of its stage; the last role owns the approved document."
									)}</p>
								</div>
								<span class="ws-count ws-stage-count"></span>
							</div>
							<div class="ws-stages"></div>
							<button type="button" class="ws-add-stage">
								${frappe.utils.icon("plus", "sm")} <span>${__("Add stage")}</span>
							</button>
						</section>

						<section class="ws-section">
							<div class="ws-section-head">
								<div>
									<h4>${__("Options")}</h4>
									<p>${__("Extra paths the generated rules add around the main line.")}</p>
								</div>
							</div>
							<div class="ws-toggles"></div>
						</section>
					</div>

					<aside class="ws-preview">
						<div class="ws-card ws-preview-card">
							<div class="ws-section-head">
								<div>
									<h4>${__("Live Flow")}</h4>
									<p>${__("Generated from your stages as you type.")}</p>
								</div>
							</div>
							<div class="ws-errors"></div>
							<div class="ws-notes"></div>
							<div class="ws-flow"></div>
						</div>
						<details class="ws-card ws-rules">
							<summary>
								<span>${__("Generated Backend Rules")}</span>
								<span class="ws-rules-count"></span>
								${frappe.utils.icon("chevron-down", "sm")}
							</summary>
							<div class="ws-rules-body"></div>
						</details>
					</aside>
				</div>
			</div>
		`).appendTo(this.page.main);

		this.$name = this.$root.find(".ws-name");
		this.$stages = this.$root.find(".ws-stages");
		this.$flow = this.$root.find(".ws-flow");

		this.doctype_combo = new WSCombo({
			$parent: this.$root.find(".ws-doctype-combo"),
			placeholder: __("Search DocTypes…"),
			source: () => this.boot.doctypes,
			item_label: (d) => d.name,
			item_html: (d) => `
				<span class="ws-opt-main">${frappe.utils.escape_html(d.name)}</span>
				<span class="ws-opt-side">
					<span class="ws-opt-module">${frappe.utils.escape_html(d.module || "")}</span>
					${d.is_submittable ? `<span class="ws-pill ws-pill-blue">${__("Submittable")}</span>` : ""}
				</span>`,
			strict: true,
			on_select: (d) => {
				if (d.name === this.state.document_type) return;
				this.state.document_type = d.name;
				this.state.is_submittable = d.is_submittable;
				this.state.active_workflows = [];
				// conditions name fields of the old DocType; they cannot carry over
				this.state.fields = [];
				this.state.conditions = [];
				this.render_conditions();
				this.render_header_meta();
				this.render_toggles();
				this.refresh_doctype_info();
				this.set_dirty();
			},
		});

		this.open_combo = new WSCombo({
			$parent: this.$root.find(".ws-open-combo"),
			placeholder: __("New workflow — or search existing…"),
			source: () => this.boot.workflows,
			item_label: (w) => w.name,
			item_html: (w) => `
				<span class="ws-opt-main">${frappe.utils.escape_html(w.name)}</span>
				<span class="ws-opt-side">
					${w.conditional ? `<span class="ws-pill">${__("Conditional")}</span>` : ""}
					<span class="ws-opt-module">${frappe.utils.escape_html(w.document_type)}</span>
					<span class="ws-dot ${w.is_active ? "ws-dot-on" : ""}"></span>
				</span>`,
			strict: true,
			on_select: (w) => {
				const go = () => this.open(w.name);
				if (this.dirty) frappe.confirm(__("Discard unsaved changes?"), go, () => this.render_workflow_menu());
				else go();
			},
		});

		this.$name.on("input", () => {
			this.state.workflow_name = this.$name.val();
			this.state.name_touched = !!this.$name.val();
			this.render_name_suggest();
			this.set_dirty();
		});
		this.$root.find(".ws-suggest").on("click", () => {
			if (!this.state.suggested_name) return;
			this.state.workflow_name = this.state.suggested_name;
			this.state.name_touched = false;
			this.$name.val(this.state.suggested_name);
			this.flash(this.$name.closest(".ws-field"));
			this.render_name_suggest();
			this.set_dirty();
		});

		this.$root.find(".ws-segment").on("click", "button", (e) => {
			this.state.is_active = cint($(e.currentTarget).attr("data-value"));
			this.render_segment();
			this.render_header_meta();
			this.set_dirty();
			this.schedule_preview();
		});

		this.$root.find(".ws-add-stage").on("click", () => this.add_stage());

		this.setup_stage_events();
		this.setup_condition_events();
	}

	// ---------------------------------------------------------------- conditions

	setup_condition_events() {
		this.$conditions = this.$root.find(".ws-conditions");
		this.$priority = this.$root.find(".ws-priority-input");

		this.$root.find(".ws-add-condition").on("click", () => {
			if (!this.state.document_type) {
				frappe.show_alert({ message: __("Choose a target DocType first"), indicator: "orange" });
				return;
			}
			if (this.state.conditions.length >= 10) {
				frappe.show_alert({ message: __("A workflow can have at most 10 conditions"), indicator: "orange" });
				return;
			}
			const cond = this.new_condition();
			this.state.conditions.push(cond);
			this.render_conditions();
			this.$conditions.find(`[data-id="${cond.id}"] .ws-cond-field input`).trigger("focus");
			this.conditions_changed();
		});

		this.$conditions.on("click", "[data-act='remove-cond']", (e) => {
			const id = $(e.currentTarget).closest(".ws-cond").attr("data-id");
			this.state.conditions = this.state.conditions.filter((c) => c.id !== id);
			this.render_conditions();
			this.conditions_changed();
		});

		this.$priority.on("input", () => {
			this.state.priority = cint(this.$priority.val());
			this.conditions_changed();
		});
	}

	conditions_changed() {
		this.render_scope_count();
		this.render_header_meta();
		this.set_dirty();
		this.schedule_preview();
	}

	field_meta(fieldname) {
		return this.state.fields.find((f) => f.fieldname === fieldname);
	}

	field_label(f) {
		return `${f.label} (${f.fieldname})`;
	}

	operators_for(fieldtype, current) {
		const all = this.boot.operators || ["=", "!=", ">", "<", ">=", "<="];
		const ordered = ["Int", "Float", "Currency", "Percent", "Date", "Datetime", "Time"].includes(fieldtype);
		const ops = ordered || !fieldtype ? all : ["=", "!="];
		return current && !ops.includes(current) ? [...ops, current] : ops;
	}

	render_scope_count() {
		const n = this.state.conditions.length;
		this.$root
			.find(".ws-scope-count")
			.text(n ? __("{0} condition(s) · priority {1}", [n, cint(this.state.priority)]) : __("All documents"));
	}

	render_conditions() {
		if (!this.$conditions) return;
		const s = this.state;
		this.$priority.val(cint(s.priority));
		this.render_scope_count();
		this.$conditions.empty();

		if (!s.conditions.length) {
			const what = s.document_type
				? __("Every {0}", [frappe.utils.escape_html(__(s.document_type))])
				: __("Every document of the target DocType");
			this.$conditions.html(`
				<div class="ws-cond-empty">
					${frappe.utils.icon("funnel", "sm")}
					<span><b>${what}</b> · ${__("no conditions")}</span>
				</div>`);
			return;
		}
		s.conditions.forEach((c, i) => this.$conditions.append(this.make_condition_row(c, i)));
	}

	make_condition_row(cond, i) {
		const $row = $(`
			<div class="ws-cond" data-id="${cond.id}">
				<span class="ws-cond-join">${i === 0 ? __("Where") : __("and")}</span>
				<div class="ws-cond-field"></div>
				<select class="ws-input ws-cond-op" aria-label="${__("Operator")}"></select>
				<div class="ws-cond-value"></div>
				<button type="button" class="ws-cond-remove" data-act="remove-cond" title="${__("Remove condition")}">
					${frappe.utils.icon("x", "sm")}
				</button>
			</div>`);

		const df = this.field_meta(cond.field);
		new WSCombo({
			$parent: $row.find(".ws-cond-field"),
			placeholder: __("Field"),
			value: df ? this.field_label(df) : cond.field,
			source: () => this.state.fields,
			item_label: (f) => this.field_label(f),
			item_html: (f) => `
				<span class="ws-opt-main">${frappe.utils.escape_html(f.label)}</span>
				<span class="ws-opt-side">
					<span class="ws-opt-module">${frappe.utils.escape_html(f.fieldname)}</span>
					<span class="ws-pill">${frappe.utils.escape_html(f.fieldtype)}</span>
				</span>`,
			strict: true,
			on_select: (f) => {
				if (f.fieldname === cond.field) return;
				cond.field = f.fieldname;
				if (f.fieldtype === "Check") cond.value = "1";
				else if (f.fieldtype === "Select") cond.value = f.options.includes(cond.value) ? cond.value : "";
				else cond.value = "";
				if (!this.operators_for(f.fieldtype).includes(cond.condition)) cond.condition = "=";
				this.render_condition_op($row, cond);
				this.render_condition_value($row, cond);
				this.conditions_changed();
			},
		});

		$row.find(".ws-cond-op").on("change", (e) => {
			cond.condition = e.target.value;
			this.conditions_changed();
		});

		this.render_condition_op($row, cond);
		this.render_condition_value($row, cond);
		return $row;
	}

	render_condition_op($row, cond) {
		const df = this.field_meta(cond.field);
		const labels = {
			"=": __("equals"),
			"!=": __("is not"),
			">": __("greater than"),
			"<": __("less than"),
			">=": __("at least"),
			"<=": __("at most"),
		};
		$row.find(".ws-cond-op").html(
			this.operators_for(df?.fieldtype, cond.condition)
				.map(
					(op) =>
						`<option value="${op}" ${op === cond.condition ? "selected" : ""}>${op}  ${labels[op] || ""}</option>`
				)
				.join("")
		);
	}

	render_condition_value($row, cond) {
		const df = this.field_meta(cond.field);
		const $slot = $row.find(".ws-cond-value").empty();
		const set = (v) => {
			cond.value = v;
			this.conditions_changed();
		};
		const type = df?.fieldtype;

		if (type === "Select" && df.options.length) {
			new WSCombo({
				$parent: $slot,
				placeholder: __("Value"),
				value: cond.value,
				source: () => df.options.map((o) => ({ name: o })),
				item_label: (o) => o.name,
				item_html: (o) => `<span class="ws-opt-main">${frappe.utils.escape_html(o.name)}</span>`,
				strict: true,
				on_input: set,
			});
			return;
		}
		if (type === "Check") {
			const $sel = $(`<select class="ws-input">
				<option value="1">${__("Yes (checked)")}</option>
				<option value="0">${__("No (unchecked)")}</option>
			</select>`).appendTo($slot);
			$sel.val(cond.value === "0" ? "0" : "1").on("change", (e) => set(e.target.value));
			return;
		}
		if (type === "Link" && df.link) {
			const combo = new WSCombo({
				$parent: $slot,
				placeholder: __("{0}…", [__(df.link)]),
				value: cond.value,
				source: () => (this.link_cache?.[df.link] || []).map((name) => ({ name })),
				item_label: (o) => o.name,
				item_html: (o) => `<span class="ws-opt-main">${frappe.utils.escape_html(o.name)}</span>`,
				on_input: set,
			});
			this.load_link_values(df.link).then(() => {
				if (combo.$input.is(":focus")) combo.show(combo.$input.val());
			});
			return;
		}

		const input_type =
			{ Int: "number", Float: "number", Currency: "number", Percent: "number", Date: "date" }[type] ||
			"text";
		const placeholder = type === "Datetime" ? "YYYY-MM-DD HH:MM:SS" : __("Value");
		$(`<input class="ws-input" type="${input_type}" ${input_type === "number" ? 'step="any"' : ""}
			placeholder="${placeholder}" autocomplete="off">`)
			.val(cond.value)
			.appendTo($slot)
			.on("input", (e) => set(e.target.value));
	}

	load_link_values(doctype) {
		this.link_cache = this.link_cache || {};
		if (this.link_cache[doctype]) return Promise.resolve();
		return frappe.db
			.get_list(doctype, { fields: ["name"], limit: 500, order_by: "name asc" })
			.then((rows) => (this.link_cache[doctype] = rows.map((r) => r.name)))
			.catch(() => (this.link_cache[doctype] = []));
	}

	describe_condition(c) {
		const df = this.field_meta(c.field);
		const label = df ? df.label : c.field;
		let value = c.value;
		if (df?.fieldtype === "Check") value = cint(c.value) ? __("Yes") : __("No");
		return `${label} ${c.condition} ${value}`;
	}

	// ---------------------------------------------------------------- stages

	setup_stage_events() {
		this.$stages.on("click", "[data-act]", (e) => {
			const $card = $(e.currentTarget).closest(".ws-stage");
			const id = $card.attr("data-id");
			const act = $(e.currentTarget).attr("data-act");
			if (act === "up") this.move_stage(id, -1);
			if (act === "down") this.move_stage(id, 1);
			if (act === "remove") this.remove_stage(id, $card);
		});

		if (window.Sortable) {
			this.sortable = Sortable.create(this.$stages.get(0), {
				handle: ".ws-handle",
				animation: 180,
				easing: "cubic-bezier(.2,.8,.2,1)",
				ghostClass: "ws-ghost",
				chosenClass: "ws-chosen",
				onEnd: (evt) => {
					if (evt.oldIndex === evt.newIndex) return;
					const [moved] = this.state.stages.splice(evt.oldIndex, 1);
					this.state.stages.splice(evt.newIndex, 0, moved);
					this.refresh_stage_positions();
					this.stage_changed();
				},
			});
		}
	}

	add_stage() {
		if (this.state.stages.length >= 20) {
			frappe.show_alert({ message: __("A workflow can have at most 20 stages"), indicator: "orange" });
			return;
		}
		const stage = this.new_stage();
		// Insert before the final stage: new stages are almost always another review step.
		const at = Math.max(this.state.stages.length - 1, 0);
		this.state.stages.splice(at, 0, stage);
		const $card = this.make_stage_card(stage);
		$card.addClass("ws-enter");
		const $before = this.$stages.children().eq(at);
		$before.length ? $card.insertBefore($before) : $card.appendTo(this.$stages);
		requestAnimationFrame(() => requestAnimationFrame(() => $card.removeClass("ws-enter")));
		this.refresh_stage_positions();
		$card.find(".ws-stage-name input").trigger("focus");
		this.stage_changed();
	}

	remove_stage(id, $card) {
		if (this.state.stages.length <= 2) {
			frappe.show_alert({ message: __("A workflow needs at least two stages"), indicator: "orange" });
			this.shake($card);
			return;
		}
		this.state.stages = this.state.stages.filter((s) => s.id !== id);
		$card.css("height", $card.outerHeight()).addClass("ws-leave");
		setTimeout(() => {
			$card.remove();
			this.refresh_stage_positions();
		}, 260);
		this.stage_changed();
	}

	move_stage(id, delta) {
		const stages = this.state.stages;
		const from = stages.findIndex((s) => s.id === id);
		const to = from + delta;
		if (to < 0 || to >= stages.length) return;
		const first = this.measure();
		[stages[from], stages[to]] = [stages[to], stages[from]];
		const $cards = this.$stages.children();
		const $a = $cards.eq(from);
		const $b = $cards.eq(to);
		delta < 0 ? $a.insertBefore($b) : $a.insertAfter($b);
		this.flip(first);
		this.refresh_stage_positions();
		this.stage_changed();
	}

	measure() {
		const map = new Map();
		this.$stages.children().each((_, el) => map.set(el, el.getBoundingClientRect().top));
		return map;
	}

	flip(first) {
		this.$stages.children().each((_, el) => {
			const before = first.get(el);
			if (before === undefined) return;
			const dy = before - el.getBoundingClientRect().top;
			if (!dy) return;
			el.animate(
				[{ transform: `translateY(${dy}px)` }, { transform: "translateY(0)" }],
				{ duration: 260, easing: "cubic-bezier(.2,.8,.2,1)" }
			);
		});
	}

	stage_changed() {
		this.$root.find(".ws-stage-count").text(__("{0} stages", [this.state.stages.length]));
		this.set_dirty();
		this.schedule_preview();
	}

	render_stages() {
		this.$stages.empty();
		this.state.stages.forEach((s) => this.$stages.append(this.make_stage_card(s)));
		this.refresh_stage_positions();
		this.$root.find(".ws-stage-count").text(__("{0} stages", [this.state.stages.length]));
	}

	refresh_stage_positions() {
		const n = this.state.stages.length;
		this.$stages.children(":not(.ws-leave)").each((i, el) => {
			const kind = i === 0 ? "initial" : i === n - 1 ? "final" : "review";
			const label = { initial: __("Start"), review: __("Review"), final: __("Final") }[kind];
			$(el)
				.attr("data-kind", kind)
				.find(".ws-index")
				.text(i + 1)
				.end()
				.find(".ws-kind")
				.text(label)
				.end()
				.find('[data-act="up"]')
				.prop("disabled", i === 0)
				.end()
				.find('[data-act="down"]')
				.prop("disabled", i === n - 1)
				.end()
				.find(".ws-role-label")
				.text(kind === "final" ? __("Owner (edits / cancels)") : __("Responsible role"));
		});
	}

	make_stage_card(stage) {
		const $card = $(`
			<div class="ws-stage" data-id="${stage.id}">
				<div class="ws-stage-rail">
					<span class="ws-handle" title="${__("Drag to reorder")}">${frappe.utils.icon("grip-vertical", "sm")}</span>
					<span class="ws-index"></span>
				</div>
				<div class="ws-stage-body">
					<div class="ws-stage-top">
						<span class="ws-kind"></span>
						<div class="ws-stage-tools">
							<button type="button" data-act="up" title="${__("Move up")}">${frappe.utils.icon("chevron-up", "sm")}</button>
							<button type="button" data-act="down" title="${__("Move down")}">${frappe.utils.icon("chevron-down", "sm")}</button>
							<button type="button" data-act="remove" class="ws-remove" title="${__("Remove stage")}">${frappe.utils.icon("delete", "sm")}</button>
						</div>
					</div>
					<div class="ws-stage-fields">
						<div class="ws-stage-name">
							<label>${__("Stage name")}</label>
						</div>
						<div class="ws-stage-role">
							<label class="ws-role-label">${__("Responsible role")}</label>
						</div>
					</div>
				</div>
			</div>
		`);

		const reserved = [this.boot.reserved.rejected, this.boot.reserved.cancelled].map((r) =>
			r.toLowerCase()
		);
		new WSCombo({
			$parent: $card.find(".ws-stage-name"),
			placeholder: __("e.g. Finance Approval"),
			value: stage.name,
			source: () =>
				this.boot.states.filter((s) => !reserved.includes(s.name.toLowerCase())),
			item_label: (s) => s.name,
			item_html: (s) =>
				`<span class="ws-opt-main">${frappe.utils.escape_html(s.name)}</span>
				 <span class="ws-opt-side"><span class="ws-swatch ws-style-${(s.style || "default").toLowerCase()}"></span></span>`,
			on_input: (v) => {
				stage.name = v;
				this.set_dirty();
				this.schedule_preview();
			},
		});
		new WSCombo({
			$parent: $card.find(".ws-stage-role"),
			placeholder: __("Pick a role"),
			value: stage.role,
			source: () => this.boot.roles.map((r) => ({ name: r })),
			item_label: (r) => r.name,
			item_html: (r) => `<span class="ws-opt-main">${frappe.utils.escape_html(r.name)}</span>`,
			strict: true,
			on_input: (v) => {
				stage.role = v;
				this.set_dirty();
				this.schedule_preview();
			},
		});
		return $card;
	}

	// ---------------------------------------------------------------- header

	render_all() {
		const s = this.state;
		this.doctype_combo.set_value(s.document_type);
		this.$name.val(s.workflow_name);
		this.render_workflow_menu();
		this.render_header_meta();
		this.render_segment();
		this.render_name_suggest();
		this.render_stages();
		this.render_conditions();
		this.render_toggles();
		this.update_indicator();
		this.schedule_preview();
	}

	render_workflow_menu() {
		if (this.open_combo) this.open_combo.set_value(this.state?.original_name || "");
	}

	render_segment() {
		const $seg = this.$root.find(".ws-segment");
		$seg.attr("data-value", this.state.is_active ? "1" : "0");
		$seg.find("button").each((_, b) =>
			$(b).toggleClass("active", cint($(b).attr("data-value")) === this.state.is_active)
		);
	}

	render_name_suggest() {
		const s = this.state;
		this.$root
			.find(".ws-suggest")
			.toggleClass("visible", !!s.suggested_name && s.workflow_name !== s.suggested_name && !s.original_name);
	}

	render_header_meta() {
		const s = this.state;
		const $meta = this.$root.find(".ws-doctype-meta");
		if (!s.document_type) {
			$meta.html(`<span class="text-muted">${__("Workflows apply to one DocType.")}</span>`);
			return;
		}
		const pills = [
			s.is_submittable
				? `<span class="ws-pill ws-pill-blue">${__("Submittable")} · docstatus 0 → 1 → 2</span>`
				: `<span class="ws-pill">${__("Not submittable")} · docstatus 0 only</span>`,
		];
		const esc = frappe.utils.escape_html;
		const others = s.active_workflows;
		const retired = this.retired_workflows();
		const alongside = others.filter((w) => !retired.includes(w));
		if (retired.length) {
			pills.push(
				`<span class="ws-pill ws-pill-orange">${__("Publishing deactivates {0}", [
					esc(retired.map((w) => w.name).join(", ")),
				])}</span>`
			);
		}
		if (alongside.length) {
			pills.push(
				`<span class="ws-pill" title="${esc(
					alongside.map((w) => `${w.name} (${__("priority")} ${w.priority})`).join(", ")
				)}">${
					s.is_active
						? __("Runs alongside {0}", [esc(alongside.map((w) => w.name).join(", "))])
						: __("Active now: {0}", [esc(alongside.map((w) => w.name).join(", "))])
				}</span>`
			);
		}
		$meta.html(pills.join(""));
		this.render_name_suggest();
		this.render_hero();
	}

	render_toggles() {
		const s = this.state;
		const $t = this.$root.find(".ws-toggles");
		const toggles = [
			{
				key: "allow_rejection",
				title: __("Allow Rejection / Send Back"),
				desc: __("Review stages can reject to Rejected; the first role can reopen it."),
				show: true,
			},
			{
				key: "allow_cancellation",
				title: __("Allow Cancellation after Approval"),
				desc: __("The final role can cancel the submitted document (docstatus 2)."),
				show: !!s.is_submittable,
			},
		];
		$t.html(
			toggles
				.map(
					(t) => `
				<label class="ws-toggle ${t.show ? "" : "ws-hidden"}" data-key="${t.key}">
					<span class="ws-toggle-text">
						<span class="ws-toggle-title">${t.title}</span>
						<span class="ws-toggle-desc">${t.desc}</span>
					</span>
					<input type="checkbox" ${s[t.key] ? "checked" : ""}>
					<span class="ws-switch"></span>
				</label>`
				)
				.join("")
		);
		$t.find("input").on("change", (e) => {
			const key = $(e.target).closest(".ws-toggle").attr("data-key");
			this.state[key] = e.target.checked ? 1 : 0;
			this.set_dirty();
			this.schedule_preview();
		});
	}

	// ---------------------------------------------------------------- preview

	render_preview(r) {
		this.$flow.removeClass("ws-pending");
		const $errors = this.$root.find(".ws-errors");
		const $notes = this.$root.find(".ws-notes");
		const esc = frappe.utils.escape_html;

		$errors.html(
			(r.errors || [])
				.map((e) => `<div class="ws-error">${frappe.utils.icon("circle-alert", "sm")}<span>${e}</span></div>`)
				.join("")
		);
		this.$save_btn.prop("disabled", !r.ok);

		if (!r.ok) {
			$notes.empty();
			this.$flow.addClass("ws-dim");
			this.render_rules(null);
			return;
		}
		this.$flow.removeClass("ws-dim");

		const notes = [];
		if (this.state.simplified)
			notes.push(
				`<div class="ws-note ws-note-warn">${__(
					"Loaded workflow has rules this builder simplifies; saving rewrites them."
				)}</div>`
			);
		if (this.state.allow_rejection && !r.rejection_applied)
			notes.push(
				`<div class="ws-note">${__("Add a review stage between first and last to enable rejection.")}</div>`
			);
		if (r.masters.states.length || r.masters.actions.length)
			notes.push(
				`<div class="ws-note">${__("Will create")}: ${[...r.masters.states, ...r.masters.actions]
					.map((m) => `<span class="ws-chip">${esc(m)}</span>`)
					.join(" ")}</div>`
			);
		if (r.deactivates.length)
			notes.push(
				`<div class="ws-note ws-note-warn">${__("Will deactivate")}: ${r.deactivates
					.map((w) => `<span class="ws-chip">${esc(w.name)}</span>`)
					.join(" ")}</div>`
			);
		$notes.html(notes.join(""));

		this.render_flow(r);
		this.render_rules(r);
	}

	render_flow(r) {
		const esc = frappe.utils.escape_html;
		const states = Object.fromEntries(r.states.map((s) => [s.state, s]));
		const main = r.states.filter((s) => ["initial", "review", "final"].includes(s.kind));
		const forward = r.transitions.filter((t) => t.kind === "forward");
		const rejects = new Set(r.transitions.filter((t) => t.kind === "reject").map((t) => t.state));
		const reopen = r.transitions.find((t) => t.kind === "reopen");
		const cancel = r.transitions.find((t) => t.kind === "cancel");
		const prev_keys = this.flow_keys || new Set();
		const keys = new Set();
		const doctype = esc(__(this.state.document_type));
		const scope = r.conditions.length
			? `<div class="ws-scope-chip">
					${frappe.utils.icon("funnel", "xs")}
					<span>${__("Governs {0} where", [doctype])}
					${r.conditions
						.map((c) => `<b>${esc(this.describe_condition(c))}</b>`)
						.join(` ${__("and")} `)}</span>
					<span class="ws-scope-priority">${__("priority")} ${r.priority}</span>
				</div>`
			: `<div class="ws-scope-chip ws-scope-all">
					${frappe.utils.icon("funnel", "xs")}
					<span>${__("Governs every {0}", [doctype])}</span>
				</div>`;

		const node = (s, extra = "") => {
			const key = `${s.kind}:${s.state}`;
			keys.add(key);
			const fresh = prev_keys.size && !prev_keys.has(key) ? "ws-pop" : "";
			const ds = { 0: __("Draft"), 1: __("Submitted"), 2: __("Cancelled") }[s.doc_status];
			return `
				<div class="ws-node ws-node-${s.kind} ${fresh} ${extra}">
					<div class="ws-node-title">${esc(s.state)}</div>
					<div class="ws-node-meta">
						<span class="ws-ds ws-ds-${s.doc_status}">${s.doc_status} · ${ds}</span>
					</div>
					<div class="ws-node-role">${frappe.utils.icon("users", "xs")} ${esc(s.allow_edit)}</div>
					${rejects.has(s.state) ? `<div class="ws-node-branch">${__("can reject")}</div>` : ""}
				</div>`;
		};
		const edge = (t, cls = "") => `
			<div class="ws-edge ${cls}">
				<span class="ws-edge-line"></span>
				<span class="ws-edge-label">
					<b>${esc(t.action)}</b>
					<small>${esc(t.allowed)}${t.allow_self_approval ? "" : ` · ${__("no self-approval")}`}</small>
				</span>
			</div>`;

		let html = `${scope}<div class="ws-lane">`;
		main.forEach((s, i) => {
			html += node(s);
			if (forward[i]) html += edge(forward[i]);
		});
		html += `</div>`;

		const branches = [];
		if (states.Rejected && r.rejection_applied) {
			branches.push(`
				<div class="ws-branch ws-branch-reject">
					<div class="ws-branch-label">${__("Reject")} <small>${__("from review stages")}</small></div>
					${node(states.Rejected)}
					${reopen ? edge(reopen, "ws-edge-back") : ""}
					<div class="ws-branch-target">↺ ${esc(reopen?.next_state || "")}</div>
				</div>`);
		}
		if (cancel) {
			branches.push(`
				<div class="ws-branch ws-branch-cancel">
					<div class="ws-branch-label">${esc(cancel.state)}</div>
					${edge(cancel, "ws-edge-cancel")}
					${node(states[cancel.next_state])}
				</div>`);
		}
		if (branches.length) html += `<div class="ws-branches">${branches.join("")}</div>`;

		this.$flow.html(html);
		this.flow_keys = keys;
	}

	render_rules(r) {
		const $body = this.$root.find(".ws-rules-body");
		const $count = this.$root.find(".ws-rules-count");
		if (!r) {
			$count.text("");
			$body.html(`<div class="text-muted ws-rules-empty">${__("Fix the issues above to see the rules.")}</div>`);
			return;
		}
		const esc = frappe.utils.escape_html;
		$count.text(__("{0} states · {1} transitions", [r.states.length, r.transitions.length]));
		$body.html(`
			<div class="ws-table-wrap">
				<table class="ws-table">
					<thead><tr><th>#</th><th>${__("State")}</th><th>doc_status</th><th>${__("Allow Edit")}</th><th>${__("Style")}</th></tr></thead>
					<tbody>${r.states
						.map(
							(s, i) => `<tr>
								<td>${i + 1}</td><td>${esc(s.state)}</td>
								<td><span class="ws-ds ws-ds-${s.doc_status}">${s.doc_status}</span></td>
								<td>${esc(s.allow_edit)}</td>
								<td><span class="ws-swatch ws-style-${(this.state_styles[s.state] || r.styles[s.state] || "").toLowerCase()}"></span> ${esc(this.state_styles[s.state] || r.styles[s.state] || "")}</td>
							</tr>`
						)
						.join("")}</tbody>
				</table>
			</div>
			<div class="ws-table-wrap">
				<table class="ws-table">
					<thead><tr><th>#</th><th>${__("State")}</th><th>${__("Action")}</th><th>${__("Next State")}</th><th>${__("Allowed")}</th><th>${__("Self-approval")}</th></tr></thead>
					<tbody>${r.transitions
						.map(
							(t, i) => `<tr class="ws-tr-${t.kind}">
								<td>${i + 1}</td><td>${esc(t.state)}</td><td><b>${esc(t.action)}</b></td>
								<td>${esc(t.next_state)}</td><td>${esc(t.allowed)}</td>
								<td>${t.allow_self_approval ? "1" : "0"}</td>
							</tr>`
						)
						.join("")}</tbody>
				</table>
			</div>
		`);
	}

	// ---------------------------------------------------------------- fx

	flash($el) {
		$el.removeClass("ws-flash");
		void $el.get(0)?.offsetWidth;
		$el.addClass("ws-flash");
	}

	shake($el) {
		$el.removeClass("ws-shake");
		void $el.get(0)?.offsetWidth;
		$el.addClass("ws-shake");
	}
}

// A small accessible combobox: free text or strict pick from a list, keyboard navigable.
class WSCombo {
	constructor(opts) {
		this.opts = Object.assign({ limit: 40, strict: false }, opts);
		this.active = -1;
		this.items = [];
		this.$wrap = $(`
			<div class="ws-combo">
				<input class="ws-input" autocomplete="off" spellcheck="false" placeholder="${frappe.utils.escape_html(
					opts.placeholder || ""
				)}">
				<div class="ws-combo-list" role="listbox"></div>
			</div>`).appendTo(opts.$parent);
		this.$input = this.$wrap.find("input");
		this.$list = this.$wrap.find(".ws-combo-list");
		this.set_value(opts.value || "");
		this.last_valid = opts.value || "";
		this.bind();
	}

	set_value(v) {
		this.$input.val(v || "");
		this.last_valid = v || "";
		this.$wrap.toggleClass("ws-invalid", false);
	}

	bind() {
		this.$input.on("focus", () => {
			this.$input.trigger("select");
			this.show("");
		});
		this.$input.on("input", () => {
			this.show(this.$input.val());
			if (this.opts.on_input && !this.opts.strict) this.opts.on_input(this.$input.val());
		});
		this.$input.on("keydown", (e) => {
			if (e.key === "ArrowDown" || e.key === "ArrowUp") {
				e.preventDefault();
				if (!this.$wrap.hasClass("open")) this.show(this.$input.val());
				const n = this.items.length;
				if (!n) return;
				this.active = (this.active + (e.key === "ArrowDown" ? 1 : -1) + n) % n;
				this.highlight();
			} else if (e.key === "Enter") {
				if (this.$wrap.hasClass("open") && this.items[this.active]) {
					e.preventDefault();
					this.pick(this.items[this.active]);
				}
			} else if (e.key === "Escape") {
				this.hide();
			}
		});
		this.$input.on("blur", () => setTimeout(() => this.commit(), 120));
		this.$list.on("mousedown", ".ws-opt", (e) => {
			e.preventDefault();
			this.pick(this.items[cint($(e.currentTarget).attr("data-i"))]);
		});
	}

	commit() {
		this.hide();
		const v = this.$input.val().trim();
		if (!this.opts.strict) return;
		const match = this.opts.source().find((it) => this.opts.item_label(it).toLowerCase() === v.toLowerCase());
		if (match) {
			if (this.opts.item_label(match) !== this.last_valid) this.pick(match);
			else this.$input.val(this.last_valid);
		} else if (!v) {
			this.$input.val(this.last_valid);
		} else {
			this.$wrap.addClass("ws-invalid");
			setTimeout(() => {
				this.$input.val(this.last_valid);
				this.$wrap.removeClass("ws-invalid");
			}, 700);
		}
	}

	pick(item) {
		const label = this.opts.item_label(item);
		this.$input.val(label);
		this.last_valid = label;
		this.$wrap.removeClass("ws-invalid");
		this.hide();
		if (this.opts.on_select) this.opts.on_select(item);
		if (this.opts.on_input) this.opts.on_input(label);
	}

	show(q) {
		q = (q || "").trim().toLowerCase();
		const all = this.opts.source() || [];
		const scored = [];
		for (const it of all) {
			const label = this.opts.item_label(it).toLowerCase();
			const idx = q ? label.indexOf(q) : 0;
			if (idx === -1) continue;
			scored.push([idx === 0 ? 0 : 1, label.length, it]);
		}
		scored.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
		this.items = scored.slice(0, this.opts.limit).map((s) => s[2]);
		this.active = this.items.length ? 0 : -1;
		if (!this.items.length) {
			this.$list.html(
				`<div class="ws-opt-empty">${
					this.opts.strict ? __("No matches") : __("New — will be created on save")
				}</div>`
			);
		} else {
			this.$list.html(
				this.items
					.map((it, i) => `<div class="ws-opt" role="option" data-i="${i}">${this.opts.item_html(it)}</div>`)
					.join("")
			);
		}
		this.highlight();
		this.$wrap.addClass("open");
	}

	highlight() {
		const $opts = this.$list.find(".ws-opt").removeClass("active");
		const $a = $opts.eq(this.active).addClass("active");
		if ($a.length) $a.get(0).scrollIntoView({ block: "nearest" });
	}

	hide() {
		this.$wrap.removeClass("open");
	}
}
