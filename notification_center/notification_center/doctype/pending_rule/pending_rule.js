// Copyright (c) 2026, Srihari and contributors
// For license information, please see license.txt

const NC_RULE = "notification_center.notification_center.doctype.pending_rule.pending_rule";

frappe.ui.form.on("Pending Rule", {
	setup(frm) {
		frm.set_query("document_type", () => ({
			filters: { istable: 0, issingle: 0, is_virtual: 0 },
		}));
		// only the states the DocType's workflows define
		// (a Table MultiSelect takes its query on the field itself, not on the child link)
		frm.set_query("workflow_states", () => ({
			filters: { name: ["in", frm.nc_fields?.workflow?.states || []] },
		}));
	},

	refresh(frm) {
		frm.trigger("load_fields");
		frm.add_custom_button(__("Preview matches"), () => frm.trigger("preview"));
		if (!frm.is_new() && frm.doc.enabled) {
			frm.add_custom_button(__("Run now"), () => frm.trigger("run_now"), __("Actions"));
		}
		if (!frm.is_new()) {
			frm.add_custom_button(
				__("Open alerts"),
				() => frappe.set_route("List", "Pending Alert", { rule: frm.doc.name, status: "Open" }),
				__("Actions")
			);
		}
		frm.add_custom_button(
			__("Notification Center"),
			() => frappe.set_route("notification-center"),
			__("Actions")
		);
	},

	document_type(frm) {
		frm.nc_fields = null;
		frm.set_value("date_field", null);
		frm.set_value("user_field", null);
		frm.set_value("workflow_states", []);
		frm.set_value("notify_state_approvers", 0);
		frm.clear_table("conditions");
		frm.refresh_field("conditions");
		frm.clear_table("follow_ups");
		frm.refresh_field("follow_ups");
		frm.trigger("load_fields");
	},

	workflow_states(frm) {
		frm.trigger("sync_workflow_status");
	},

	sync_workflow_status(frm) {
		// review states are drafts and the approved one is submitted: let the states decide
		const has_states = (frm.doc.workflow_states || []).length > 0;
		frm.set_df_property("document_status", "read_only", has_states || !frm.nc_fields?.is_submittable ? 1 : 0);
		if (has_states && frm.nc_fields?.is_submittable && frm.doc.document_status !== "Draft or Submitted") {
			frm.set_value("document_status", "Draft or Submitted");
		}
	},

	workflow_preset(frm) {
		const wf = frm.nc_fields?.workflow;
		if (!wf?.review_states?.length) return;
		frm.set_value(
			"workflow_states",
			wf.review_states.map((state) => ({ state }))
		);
		frm.set_value("start_from", "On Entering Workflow State");
		frm.set_value("notify_state_approvers", 1);
		frm.trigger("sync_workflow_status");
		if (!frm.doc.rule_name) {
			frm.set_value("rule_name", __("{0} waiting for approval", [__(frm.doc.document_type)]));
		}
		frappe.show_alert({
			message: __("Watching {0}; the approvers of each state are notified.", [wf.review_states.join(", ")]),
			indicator: "green",
		});
	},

	load_fields(frm) {
		const dt = frm.doc.document_type;
		frm.toggle_display("preset", false);
		if (!dt) return;
		frappe.xcall(`${NC_RULE}.get_field_options`, { doctype: dt }).then((r) => {
			if (frm.doc.document_type !== dt) return;
			frm.nc_fields = r;
			const opt = (f) => ({ label: `${f.label} (${f.fieldname})`, value: f.fieldname });

			frm.set_df_property("date_field", "options", [""].concat(r.date_fields.map(opt)));
			frm.set_df_property("user_field", "options", [""].concat(r.user_fields.map(opt)));
			frm.fields_dict.conditions.grid.update_docfield_property(
				"field",
				"options",
				[""].concat(r.fields.map(opt))
			);
			frm.refresh_field("conditions");
			frm.fields_dict.follow_ups.grid.update_docfield_property(
				"link",
				"options",
				[""].concat((r.follow_ups || []).map((f) => ({ label: f.label, value: f.value })))
			);
			frm.refresh_field("follow_ups");
			frm.toggle_display("followup_section", (r.follow_ups || []).length > 0);
			frm.trigger("render_summary");

			if (!r.is_submittable) {
				if (frm.doc.document_status !== "Draft") frm.set_value("document_status", "Draft");
				if (frm.doc.start_from === "On Submit") frm.set_value("start_from", "On Creation");
			}
			const wf = r.workflow || {};
			const has_wf = (wf.workflows || []).length > 0;
			frm.set_df_property("document_status", "read_only", r.is_submittable ? 0 : 1);
			frm.set_df_property(
				"start_from",
				"options",
				(r.is_submittable ? ["On Submit"] : [])
					.concat(["On Creation", "On Last Update"])
					.concat(has_wf ? ["On Entering Workflow State"] : [])
					.concat(["From a Date Field"])
			);
			frm.toggle_display("workflow_section", has_wf);
			frm.toggle_display("workflow_preset", has_wf && (wf.review_states || []).length > 0);
			if (has_wf) {
				const active = wf.workflows.filter((w) => w.is_active).map((w) => w.name);
				frm.set_df_property(
					"workflow_section",
					"description",
					active.length
						? __("Workflow in force: {0}. Pending while the document sits in any chosen state.", [active.join(", ")])
						: __("No workflow is active on {0} right now ({1} inactive). Rules still read the stored states.", [
								__(dt),
								wf.workflows.map((w) => w.name).join(", "),
						  ])
				);
				frm.set_df_property(
					"workflow_preset",
					"label",
					__("Use review states: {0}", [(wf.review_states || []).join(", ")])
				);
			}
			frm.trigger("sync_workflow_status");

			frm.toggle_display("preset", !!r.preset);
			if (r.preset) {
				frm.set_df_property(
					"preset",
					"label",
					__("Apply preset: {0}", [__(r.preset.rule_name)])
				);
			}
		});
	},

	preset(frm) {
		const p = frm.nc_fields?.preset;
		if (!p) return;
		const apply = () => {
			if (!frm.doc.rule_name || frm.is_new()) frm.set_value("rule_name", p.rule_name);
			frm.set_value("description", p.description || "");
			frm.set_value("start_from", p.start_from);
			frm.set_value("date_field", p.date_field || null);
			frm.set_value("wait_value", p.wait_value);
			frm.set_value("wait_unit", p.wait_unit);
			frm.set_value("notify_owner", p.notify_owner || 0);
			frm.clear_table("conditions");
			(p.conditions || []).forEach((c) => frm.add_child("conditions", c));
			frm.refresh_field("conditions");
			frm.clear_table("follow_ups");
			(p.follow_ups || []).forEach((link) => frm.add_child("follow_ups", { link, followup_status: "Submitted" }));
			frm.refresh_field("follow_ups");
			frm.trigger("render_summary");
			if (p.roles?.length) {
				frm.set_value(
					"roles",
					p.roles.map((role) => ({ role }))
				);
			}
			frappe.show_alert({ message: __("Preset applied. Review and save."), indicator: "green" });
		};
		if ((frm.doc.conditions || []).length) {
			frappe.confirm(__("Replace the current conditions with the preset?"), apply);
		} else {
			apply();
		}
	},

	conditions_on_form_rendered(frm) {
		frm.trigger("render_summary");
	},

	render_summary(frm) {
		// "Pending while (status = A or status = B) and Delivered % = 0, until a Delivery Note exists"
		const $w = frm.fields_dict.condition_summary?.$wrapper;
		if (!$w) return;
		const esc = frappe.utils.escape_html;
		const label = (fieldname) => {
			const f = (frm.nc_fields?.fields || []).find((x) => x.fieldname === fieldname);
			return f ? f.label : fieldname;
		};
		const one = (c) =>
			["is set", "is not set"].includes(c.condition)
				? `<b>${esc(label(c.field))}</b> ${esc(c.condition)}`
				: `<b>${esc(label(c.field))}</b> ${esc(c.condition)} <code>${esc(c.value || "")}</code>`;
		const rows = (frm.doc.conditions || []).filter((c) => c.field);
		const plain = rows.filter((c) => !cint(c.or_group)).map(one);
		const groups = {};
		rows.filter((c) => cint(c.or_group)).forEach((c) => (groups[cint(c.or_group)] ||= []).push(one(c)));
		const parts = plain.concat(
			Object.keys(groups)
				.sort((a, b) => a - b)
				.map((k) => (groups[k].length > 1 ? `(${groups[k].join(` <i>${__("or")}</i> `)})` : groups[k][0]))
		);
		const followups = (frm.doc.follow_ups || [])
			.filter((f) => f.link)
			.map((f) => `<b>${esc(__(f.link.split("::")[0]))}</b>`);
		if (!parts.length && !followups.length) {
			$w.html("");
			return;
		}
		const until = followups.length ? `, ${__("until a {0} exists", [followups.join(` ${__("or")} `)])}` : "";
		const what = parts.length ? parts.join(` <i>${__("and")}</i> `) : __("in the chosen status");
		$w.html(`<div class="text-muted small" style="margin:-4px 0 12px;padding:8px 10px;border-radius:8px;background:var(--subtle-fg)">${__("Pending while")} ${what}${until}.</div>`);
	},

	preview(frm) {
		if (!frm.doc.document_type) {
			frappe.msgprint(__("Choose a Document Type first."));
			return;
		}
		frappe
			.xcall(`${NC_RULE}.preview`, { rule: frm.doc })
			.then((r) => show_preview(frm, r));
	},

	run_now(frm) {
		const go = () =>
			frappe.xcall(`${NC_RULE}.run_now`, { rule: frm.doc.name }).then((r) => {
				frappe.show_alert(
					{
						message: __("{0} notification(s) sent · {1} open alert(s)", [
							r.notifications,
							r.open_alerts,
						]),
						indicator: r.notifications ? "green" : "blue",
					},
					6
				);
			});
		frm.is_dirty() ? frm.save().then(go) : go();
	},
});

frappe.ui.form.on("Pending Rule Condition", {
	condition(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (["is set", "is not set"].includes(row.condition)) {
			frappe.model.set_value(cdt, cdn, "value", "");
		}
		frm.trigger("render_summary");
	},
	field: (frm) => frm.trigger("render_summary"),
	value: (frm) => frm.trigger("render_summary"),
	or_group: (frm) => frm.trigger("render_summary"),
	conditions_remove: (frm) => frm.trigger("render_summary"),
});

frappe.ui.form.on("Pending Rule Follow Up", {
	link: (frm) => frm.trigger("render_summary"),
	follow_ups_remove: (frm) => frm.trigger("render_summary"),
});

function show_preview(frm, r) {
	const esc = frappe.utils.escape_html;
	const fmt = (d) => (d ? frappe.datetime.str_to_user(d) : "");
	const rows = r.rows
		.map(
			(row) => `<tr>
				<td><a href="${frappe.utils.get_form_link(frm.doc.document_type, row.name)}" target="_blank">${esc(row.name)}</a>
					${row.title && row.title !== row.name ? `<div class="text-muted small">${esc(row.title)}</div>` : ""}</td>
				<td>${row.workflow_state ? `<span class="indicator-pill orange">${esc(__(row.workflow_state))}</span>` : "—"}</td>
				<td>${fmt(row.clock_started_on)}</td>
				<td>${fmt(row.due_on)}</td>
				<td>${row.overdue_by ? `<span class="text-danger">${esc(row.overdue_by)}</span>` : "—"}</td>
				<td>${esc(row.state)}</td>
				<td class="small">${row.recipients.map(esc).join("<br>") || "—"}</td>
			</tr>`
		)
		.join("");
	const d = new frappe.ui.Dialog({
		title: __("Preview: {0}", [frm.doc.rule_name || frm.doc.document_type]),
		size: "extra-large",
		fields: [{ fieldtype: "HTML", fieldname: "body" }],
	});
	d.fields_dict.body.$wrapper.html(`
		<p>${__("{0} document(s) match the conditions now; {1} are overdue.", [r.matching, r.overdue])}
		${r.followed_up ? `<br><span class="text-success">${__("{0} more already have a follow-up document and are not pending.", [r.followed_up])}</span>` : ""}
		${r.capped ? `<br><span class="text-warning">${__("Only the first {0} were checked.", [r.matching])}</span>` : ""}
		<br><span class="text-muted small">${__("Nothing is sent from this preview.")}</span></p>
		${
			r.rows.length
				? `<div style="max-height:60vh;overflow:auto"><table class="table table-sm table-bordered">
					<thead><tr><th>${__("Document")}</th><th>${__("State")}</th><th>${__("Clock started")}</th><th>${__("Due")}</th>
					<th>${__("Overdue by")}</th><th>${__("What happens")}</th><th>${__("Recipients")}</th></tr></thead>
					<tbody>${rows}</tbody></table></div>`
				: `<div class="text-muted">${__("No documents match right now.")}</div>`
		}`);
	d.show();
}
