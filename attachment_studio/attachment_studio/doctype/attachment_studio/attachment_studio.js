// Copyright (c) 2026, Srihari and contributors
// For license information, please see license.txt

// Attachment Studio: one big preview with a filmstrip of files under it, folder tabs and tag
// filters above it, and version history per file. Rendered into the `studio` HTML field in the
// studios' visual language (see public/css/attachment_studio.bundle.css).

const AS_API = "attachment_studio.attachment_studio.doctype.attachment_studio.attachment_studio";
const AS_MAX_UPLOAD = 100 * 1024 * 1024;

frappe.ui.form.on("Attachment Studio", {
	setup(frm) {
		// This form shows its files in its own rail, so the standard form sidebar (assign,
		// attachments, tags, share) is hidden here, and only here: the class is scoped to this
		// DocType's page, see `.as-form-page` in attachment_studio.bundle.css.
		frm.page.hide_sidebar = true;
		frm.page.wrapper.addClass("as-form-page");
	},
	refresh(frm) {
		frm.page.wrapper.addClass("as-form-page");
		frm.__as_view ||= new AttachmentStudioView(frm);
		frm.__as_view.frm = frm;
		frm.__as_view.render();
	},
	title(frm) {
		frm.__as_view?.render_hero();
	},
	reference_doctype(frm) {
		frm.__as_view?.render_hero();
	},
	reference_name(frm) {
		frm.__as_view?.render_hero();
	},
});

// HTML attachments run in a sandbox with scripts on but without `allow-same-origin`, so the page
// gets an opaque origin of its own: its scripts work (tabs, toggles, buttons), but they cannot read
// the desk's cookies, storage or DOM, or call the API as the logged-in user. Popups may open links
// in a normal tab; the page cannot navigate the desk itself, submit forms or show alert dialogs.
const AS_HTML_SANDBOX = "allow-scripts allow-popups allow-popups-to-escape-sandbox";

// A srcdoc page takes its base URL from the page around it, so a link like `#section` would point
// at the desk URL and load the desk inside the sandbox (where it, scriptless, asks to enable
// JavaScript). `<base href="about:srcdoc">` keeps such links inside the attachment. A page that
// sets its own <base> keeps it.
function as_srcdoc(text) {
	if (/<base[\s>]/i.test(text)) return text;
	const base = '<base href="about:srcdoc">';
	for (const tag of [/<head(\s[^>]*)?>/i, /<html(\s[^>]*)?>/i, /<!doctype[^>]*>/i]) {
		const m = tag.exec(text);
		if (m) return text.slice(0, m.index + m[0].length) + base + text.slice(m.index + m[0].length);
	}
	return base + text;
}

const AS_TYPES = {
	Image: { icon: "image", cls: "image" },
	PDF: { icon: "file-text", cls: "pdf" },
	Excel: { icon: "file-spreadsheet", cls: "excel" },
	Word: { icon: "file-text", cls: "word" },
	Video: { icon: "film", cls: "video" },
	Audio: { icon: "music", cls: "audio" },
	HTML: { icon: "code", cls: "html" },
	Text: { icon: "file-text", cls: "text" },
	Other: { icon: "file", cls: "other" },
};

class AttachmentStudioView {
	constructor(frm) {
		this.frm = frm;
		this.folder = "All";
		this.tag = null;
		this.selected = null; // name of the current row of the selected file group
		this.viewing = null; // name of the row being previewed (an older version, or null = current)
		this.zoomed = false;
		this.preview_cache = {};
		this.pending_uploads = [];
		this.bind_keys();
	}

	// ---------------------------------------------------------------- data

	get rows() {
		return this.frm.doc.files || [];
	}

	get current_rows() {
		return this.rows
			.filter((r) => r.is_current)
			.sort((a, b) => (a.idx || 0) - (b.idx || 0));
	}

	group_of(row) {
		const key = this.key(row);
		return this.rows
			.filter((r) => this.key(r) === key)
			.sort((a, b) => (b.version || 0) - (a.version || 0));
	}

	key(row) {
		return `${(row.folder || "General").trim().toLowerCase()}\u0000${(row.file_name || "")
			.trim()
			.toLowerCase()}`;
	}

	tags_of(row) {
		return (row.tags || "")
			.split(",")
			.map((t) => t.trim())
			.filter(Boolean);
	}

	get folders() {
		const counts = {};
		this.current_rows.forEach((r) => {
			const f = r.folder || "General";
			counts[f] = (counts[f] || 0) + 1;
		});
		return Object.keys(counts)
			.sort((a, b) => a.localeCompare(b))
			.map((name) => ({ name, count: counts[name] }));
	}

	get all_tags() {
		const seen = new Map();
		this.current_rows.forEach((r) =>
			this.tags_of(r).forEach((t) => seen.has(t.toLowerCase()) || seen.set(t.toLowerCase(), t))
		);
		return [...seen.values()].sort((a, b) => a.localeCompare(b));
	}

	get visible() {
		return this.current_rows.filter(
			(r) =>
				(this.folder === "All" || (r.folder || "General") === this.folder) &&
				(!this.tag || this.tags_of(r).some((t) => t.toLowerCase() === this.tag.toLowerCase()))
		);
	}

	get selected_row() {
		const visible = this.visible;
		let row = visible.find((r) => r.name === this.selected);
		if (!row) {
			row = visible[0];
			this.selected = row?.name || null;
			this.viewing = null;
		}
		return row;
	}

	get shown_row() {
		const row = this.selected_row;
		if (!row) return null;
		return (this.viewing && this.rows.find((r) => r.name === this.viewing)) || row;
	}

	// ---------------------------------------------------------------- render

	render() {
		const $wrapper = this.frm.fields_dict.studio.$wrapper;
		if (!this.$root || !$.contains(document, this.$root[0]) || !$wrapper.find(this.$root).length) {
			this.$root = $(`<div class="as-root"></div>`).appendTo($wrapper.empty());
			this.bind_root();
		}
		this.$root.html(`
			<header class="as-hero"></header>
			<div class="as-dropzone"><div class="as-body"></div></div>
		`);
		this.render_hero();
		this.render_body();
	}

	render_hero() {
		if (!this.$root) return;
		const doc = this.frm.doc;
		const esc = frappe.utils.escape_html;
		const rows = this.current_rows;
		const size = rows.reduce((s, r) => s + (r.file_size || 0), 0);
		const versions = this.rows.length - rows.length;
		const linked =
			doc.reference_doctype && doc.reference_name
				? `<a class="as-pill" href="/desk/${frappe.router.slug(doc.reference_doctype)}/${encodeURIComponent(
						doc.reference_name
				  )}">${frappe.utils.icon("link", "xs")}${esc(__(doc.reference_doctype))} · <b>${esc(
						doc.reference_name
				  )}</b></a>`
				: "";
		const can_add = !doc.__islocal && this.frm.perm[0]?.write;

		this.$root.find(".as-hero").html(`
			<div class="as-hero-text">
				<span class="as-eyebrow">${__("Attachment Studio")}</span>
				<h2 class="as-hero-title">${esc(doc.title || __("New attachment set"))}</h2>
				<div class="as-hero-sub">
					<span class="as-pill"><b>${rows.length}</b> ${rows.length === 1 ? __("file") : __("files")}</span>
					<span class="as-pill"><b>${this.format_size(size)}</b></span>
					${
						versions
							? `<span class="as-pill">${frappe.utils.icon("history", "xs")}<b>${versions}</b> ${__(
									"older versions"
							  )}</span>`
							: ""
					}
					${linked}
				</div>
			</div>
			<div class="as-hero-actions">
				${
					rows.length
						? `<button type="button" class="as-btn as-btn-ghost" data-act="download-all">
								${frappe.utils.icon("download", "sm")}<span>${__("Download all")}</span>
						   </button>`
						: ""
				}
				${
					can_add
						? `<button type="button" class="as-btn as-btn-light" data-act="add">
								${frappe.utils.icon("upload", "sm")}<span>${__("Add files")}</span>
						   </button>`
						: ""
				}
			</div>
		`);
	}

	render_body() {
		const $body = this.$root.find(".as-body");
		const doc = this.frm.doc;

		if (doc.__islocal) {
			$body.html(
				this.empty_html(
					__("Save to start adding files"),
					__("Give this set a title and save it. Then drop images, PDFs, spreadsheets, Word files, video or audio here.")
				)
			);
			return;
		}
		if (!this.current_rows.length) {
			$body.html(
				this.empty_html(
					__("Add your first files"),
					__("Drop files anywhere on this panel, or use Add files. Any format, up to {0} each.", [
						this.format_size(AS_MAX_UPLOAD),
					]),
					true
				)
			);
			return;
		}

		$body.html(`
			<div class="as-toolbar">
				<nav class="as-tabs" role="tablist" aria-label="${__("Folders")}"></nav>
				<div class="as-tags"></div>
			</div>
			<div class="as-layout">
				<section class="as-card as-viewer"></section>
				<aside class="as-card as-rail" aria-label="${__("Files")}">
					<div class="as-rail-head">
						<span>${__("Files")}</span>
						<span class="as-count as-rail-count"></span>
						${
							this.frm.perm[0]?.write
								? `<button type="button" class="as-icon-btn as-rail-add" data-act="add"
										title="${__("Add files")}">${frappe.utils.icon("plus", "sm")}</button>`
								: ""
						}
					</div>
					<div class="as-strip" role="listbox" aria-label="${__("Files")}"></div>
				</aside>
			</div>
		`);
		this.render_filters();
		this.render_viewer();
		this.render_strip();
	}

	empty_html(title, text, can_add) {
		const writable = this.frm.perm[0]?.write;
		return `
			<div class="as-empty">
				<span class="as-type">${frappe.utils.icon("paperclip", "lg")}</span>
				<h4>${title}</h4>
				<p>${text}</p>
				${
					can_add && writable
						? `<button type="button" class="as-btn as-btn-primary" data-act="add">
								${frappe.utils.icon("upload", "sm")}<span>${__("Add files")}</span>
						   </button>`
						: ""
				}
			</div>`;
	}

	render_filters() {
		const esc = frappe.utils.escape_html;
		const folders = this.folders;
		if (this.folder !== "All" && !folders.some((f) => f.name === this.folder)) this.folder = "All";
		const tags = this.all_tags;
		if (this.tag && !tags.some((t) => t.toLowerCase() === this.tag.toLowerCase())) this.tag = null;

		const tab = (name, label, count) => `
			<button type="button" role="tab" class="as-tab ${this.folder === name ? "active" : ""}"
				data-folder="${esc(name)}" aria-selected="${this.folder === name}">
				${frappe.utils.icon(name === "All" ? "layers" : "folder", "sm")}<span>${esc(label)}</span>
				<span class="as-count">${count}</span>
			</button>`;
		this.$root
			.find(".as-tabs")
			.html(
				tab("All", __("All"), this.current_rows.length) +
					folders.map((f) => tab(f.name, f.name, f.count)).join("")
			);

		this.$root.find(".as-tags").html(
			tags.length
				? frappe.utils.icon("tag", "sm") +
						tags
							.map(
								(t) => `<button type="button" class="as-tag ${
									this.tag && this.tag.toLowerCase() === t.toLowerCase() ? "active" : ""
								}" data-tag="${esc(t)}">#${esc(t)}</button>`
							)
							.join("")
				: ""
		);
	}

	render_viewer() {
		const $viewer = this.$root.find(".as-viewer");
		const row = this.selected_row;
		if (!row) {
			$viewer.html(
				`<div class="as-fallback"><p>${__("No files match this folder and tag.")}</p></div>`
			);
			return;
		}
		const shown = this.shown_row;
		const esc = frappe.utils.escape_html;
		const type = AS_TYPES[shown.file_type] || AS_TYPES.Other;
		const group = this.group_of(row);
		const visible = this.visible;
		const index = visible.findIndex((r) => r.name === row.name);
		const writable = this.frm.perm[0]?.write;
		const old = shown.name !== row.name;

		$viewer.html(`
			<div class="as-viewer-head">
				<span class="as-type as-t-${type.cls}">${frappe.utils.icon(type.icon, "md")}</span>
				<div class="as-name-wrap">
					<div class="as-name" title="${esc(shown.file_name)}">${esc(shown.file_name)}</div>
					<div class="as-meta">
						<span>${frappe.utils.icon("folder", "xs")} ${esc(shown.folder || "General")}</span>
						<span>${esc(__(shown.file_type || "Other"))}</span>
						<span>${this.format_size(shown.file_size)}</span>
						<span>${esc(frappe.user.full_name(shown.uploaded_by))} · ${
							// comment_when returns Frappe's own timestamp markup from a date value
							frappe.datetime.comment_when(shown.uploaded_on, true)
						}</span>
						${this.tags_of(shown)
							.map((t) => `<span class="as-mini-tag">#${esc(t)}</span>`)
							.join("")}
						${old ? `<span class="as-badge-old">${__("Older version")}</span>` : ""}
					</div>
				</div>
				<div class="as-head-actions">
					<button type="button" class="as-version-btn" data-act="versions" aria-haspopup="menu">
						${frappe.utils.icon("history", "sm")}
						<span>v${shown.version || 1}${old ? "" : ` · ${__("current")}`}</span>
						${group.length > 1 ? frappe.utils.icon("chevron-down", "xs") : ""}
					</button>
					${
						shown.file_type === "Image"
							? `<button type="button" class="as-icon-btn" data-act="zoom" title="${__(
									"Zoom"
							  )}">${frappe.utils.icon(this.zoomed ? "zoom-out" : "zoom-in", "sm")}</button>`
							: ""
					}
					<button type="button" class="as-icon-btn" data-act="open" title="${__("Open in new tab")}">
						${frappe.utils.icon("external-link", "sm")}</button>
					<button type="button" class="as-icon-btn" data-act="download" title="${__("Download")}">
						${frappe.utils.icon("download", "sm")}</button>
					${
						writable
							? `<button type="button" class="as-icon-btn" data-act="edit" title="${__(
									"Folder and tags"
							  )}">${frappe.utils.icon("pencil", "sm")}</button>
							   <button type="button" class="as-icon-btn danger" data-act="delete" title="${__(
									"Delete"
							   )}">${frappe.utils.icon("trash-2", "sm")}</button>`
							: ""
					}
				</div>
			</div>
			<div class="as-versions" hidden></div>
			<div class="as-stage">
				<button type="button" class="as-nav" data-act="prev" aria-label="${__("Previous file")}"
					${index <= 0 ? "disabled" : ""}>${frappe.utils.icon("chevron-left", "md")}</button>
				<div class="as-preview"></div>
				<button type="button" class="as-nav" data-act="next" aria-label="${__("Next file")}"
					${index >= visible.length - 1 ? "disabled" : ""}>${frappe.utils.icon("chevron-right", "md")}</button>
			</div>
		`);
		this.render_preview(shown);
	}

	render_versions() {
		const row = this.selected_row;
		const $panel = this.$root.find(".as-versions");
		if (!row) return;
		const esc = frappe.utils.escape_html;
		const shown = this.shown_row;
		const writable = this.frm.perm[0]?.write;
		$panel.html(
			this.group_of(row)
				.map(
					(v) => `
				<div class="as-version ${v.name === shown.name ? "viewing" : ""}" data-row="${v.name}" role="menuitem">
					${frappe.utils.icon("file", "sm")}
					<b>v${v.version || 1}</b>
					<span class="as-v-when">${esc(frappe.datetime.str_to_user(v.uploaded_on))} · ${esc(
						frappe.user.full_name(v.uploaded_by)
					)} · ${this.format_size(v.file_size)}</span>
					${
						v.is_current
							? `<span class="as-v-current">${__("Current")}</span>`
							: writable
							? `<button type="button" class="as-v-restore" data-restore="${v.name}">${__(
									"Restore"
							  )}</button>`
							: ""
					}
				</div>`
				)
				.join("")
		);
	}

	render_strip() {
		const esc = frappe.utils.escape_html;
		const row = this.selected_row;
		const writable = this.frm.perm[0]?.write;
		const visible = this.visible;
		const $strip = this.$root.find(".as-strip");
		this.$root.find(".as-rail-count").text(visible.length);
		$strip.html(
			visible
				.map((r) => {
					const type = AS_TYPES[r.file_type] || AS_TYPES.Other;
					const versions = this.group_of(r).length;
					const art =
						r.file_type === "Image"
							? `<img src="${esc(r.file)}" alt="" loading="lazy">`
							: frappe.utils.icon(type.icon, "md");
					const active = row && r.name === row.name;
					return `
					<button type="button" class="as-thumb ${active ? "active" : ""}"
						data-row="${r.name}" role="option" aria-selected="${active}" title="${esc(r.file_name)}">
						<span class="as-thumb-art as-t-${type.cls}">${art}</span>
						<span class="as-thumb-text">
							<span class="as-thumb-name">${esc(r.file_name)}</span>
							<span class="as-thumb-meta">
								<span class="as-thumb-ext">${esc(r.extension || type.cls)}</span>
								<span>${this.format_size(r.file_size)}</span>
								${versions > 1 ? `<span class="as-thumb-v">v${r.version}</span>` : ""}
							</span>
						</span>
					</button>`;
				})
				.join("") +
				(writable
					? `<button type="button" class="as-thumb as-thumb-add" data-act="add">
							${frappe.utils.icon("upload", "sm")}<span>${__("Add or drop files")}</span></button>`
					: "")
		);
		// keep the selected file in view inside the rail, without scrolling the page
		const el = $strip.find(".as-thumb.active")[0];
		const strip = $strip[0];
		if (el && strip.scrollHeight > strip.clientHeight) {
			const top = el.offsetTop - strip.offsetTop;
			if (top < strip.scrollTop || top + el.offsetHeight > strip.scrollTop + strip.clientHeight) {
				strip.scrollTop = top - strip.clientHeight / 2 + el.offsetHeight / 2;
			}
		}
	}

	// ---------------------------------------------------------------- previews

	render_preview(row) {
		const $p = this.$root.find(".as-preview");
		const esc = frappe.utils.escape_html;
		const url = esc(row.file);

		switch (row.file_type) {
			case "Image":
				$p.html(
					`<div class="as-img-box ${this.zoomed ? "zoomed" : ""}"><img src="${url}" alt="${esc(
						row.file_name
					)}"></div>`
				);
				return;
			case "PDF":
				$p.html(`<iframe class="as-frame" src="${url}#view=FitH" title="${esc(row.file_name)}"></iframe>`);
				return;
			case "Video":
				$p.html(`<video class="as-video" src="${url}" controls preload="metadata"></video>`);
				return;
			case "Audio":
				$p.html(`
					<div class="as-audio">
						<span class="as-audio-art">${frappe.utils.icon("music", "xl")}</span>
						<audio src="${url}" controls preload="metadata"></audio>
					</div>`);
				return;
			case "HTML":
				this.with_text(row, $p, (text) => {
					const frame = $(
						`<iframe class="as-frame" sandbox="${AS_HTML_SANDBOX}" title="${esc(row.file_name)}"></iframe>`
					);
					frame.attr("srcdoc", as_srcdoc(text));
					$p.empty().append(frame);
				});
				return;
			case "Text":
				this.with_text(row, $p, (text) => {
					$p.html(`<div class="as-doc"><pre>${esc(text)}</pre></div>`);
				});
				return;
			case "Excel":
			case "Word":
				if (["xlsx", "xlsm", "xls", "csv", "docx"].includes(row.extension)) {
					this.with_server_preview(row, $p);
					return;
				}
		}
		this.render_fallback(row, $p);
	}

	render_fallback(row, $p, message) {
		const type = AS_TYPES[row.file_type] || AS_TYPES.Other;
		$p.html(`
			<div class="as-fallback">
				<span class="as-type as-t-${type.cls}">${frappe.utils.icon(type.icon, "xl")}</span>
				<p>${
					message ||
					__("There's no preview for .{0} files.", [frappe.utils.escape_html(row.extension || "")])
				}</p>
				<button type="button" class="as-btn as-btn-plain" data-act="download">
					${frappe.utils.icon("download", "sm")}<span>${__("Download")}</span></button>
			</div>`);
	}

	loading($p) {
		$p.html(`<div class="as-spinner" role="status" aria-label="${__("Loading")}"></div>`);
	}

	// Opening /files/x.html directly would run the attachment's scripts on the desk's origin, as
	// the logged-in user. Instead the new tab gets a script-free page that holds the attachment in
	// the same sandbox as the preview. The tab is opened at once, inside the click, so popup
	// blockers allow it, and pointed at that page once the file has loaded.
	open_html(row) {
		const win = window.open("", "_blank");
		if (!win) return;
		win.opener = null;
		const esc = frappe.utils.escape_html;
		const show = (text) => {
			const page = `<!DOCTYPE html><html><head><meta charset="utf-8"><title>${esc(row.file_name)}</title>
				<style>html,body{margin:0;height:100%}iframe{display:block;border:0;width:100%;height:100%}</style>
				</head><body><iframe sandbox="${AS_HTML_SANDBOX}" title="${esc(row.file_name)}"
				srcdoc="${esc(as_srcdoc(text))}"></iframe></body></html>`;
			const url = URL.createObjectURL(new Blob([page], { type: "text/html" }));
			win.location.replace(url);
			setTimeout(() => URL.revokeObjectURL(url), 60 * 1000);
		};
		// Fetched whole, not from the preview cache, which keeps only the first 500 kB.
		fetch(row.file, { credentials: "same-origin" })
			.then((res) => {
				if (!res.ok) throw new Error(res.statusText);
				return res.text();
			})
			.then(show)
			.catch(() => {
				win.close();
				frappe.show_alert({ message: __("This file couldn't be loaded."), indicator: "red" });
			});
	}

	with_text(row, $p, done) {
		const key = `text:${row.name}`;
		if (this.preview_cache[key] !== undefined) return done(this.preview_cache[key]);
		this.loading($p);
		fetch(row.file, { credentials: "same-origin" })
			.then((res) => {
				if (!res.ok) throw new Error(res.statusText);
				return res.text();
			})
			.then((text) => {
				text = text.length > 500000 ? text.slice(0, 500000) : text;
				this.preview_cache[key] = text;
				if (this.shown_row?.name === row.name) done(text);
			})
			.catch(() => this.render_fallback(row, $p, __("This file couldn't be loaded.")));
	}

	with_server_preview(row, $p) {
		const key = `server:${row.name}`;
		const draw = (data) => (data.kind === "sheets" ? this.draw_sheets(data, $p) : this.draw_doc(data, $p));
		if (this.preview_cache[key]) return draw(this.preview_cache[key]);
		this.loading($p);
		frappe
			.xcall(`${AS_API}.get_preview`, { name: this.frm.doc.name, row: row.name })
			.then((data) => {
				this.preview_cache[key] = data;
				if (this.shown_row?.name === row.name) draw(data);
			})
			.catch(() => this.render_fallback(row, $p, __("This file couldn't be previewed.")));
	}

	draw_doc(data, $p) {
		const notes = (data.notes || [])
			.map((n) => `<div class="as-note">${frappe.utils.escape_html(n)}</div>`)
			.join("");
		// The server builds this HTML from escaped text only (see `docx_html`).
		$p.html(`<div class="as-doc">${data.html || `<p class="as-note">${__("This document is empty.")}</p>`}${notes}</div>`);
	}

	draw_sheets(data, $p, active = 0) {
		const esc = frappe.utils.escape_html;
		const sheets = data.sheets || [];
		const sheet = sheets[active];
		if (!sheet || !sheet.rows.length) {
			$p.html(`<div class="as-fallback"><p>${__("This sheet is empty.")}</p></div>`);
			return;
		}
		const width = Math.max(...sheet.rows.map((r) => r.length));
		const [head, ...body] = sheet.rows;
		const cells = (r, tag) =>
			Array.from({ length: width }, (_, i) => `<${tag}>${esc(r[i] ?? "")}</${tag}>`).join("");
		$p.html(`
			<div class="as-sheet">
				${
					sheets.length > 1
						? `<div class="as-sheet-tabs as-tabs">${sheets
								.map(
									(s, i) => `<button type="button" class="as-tab ${
										i === active ? "active" : ""
									}" data-sheet="${i}">${esc(s.name)}</button>`
								)
								.join("")}</div>`
						: ""
				}
				<div class="as-sheet-scroll">
					<table>
						<thead><tr><th class="as-rownum">#</th>${cells(head, "th")}</tr></thead>
						<tbody>${body
							.map((r, i) => `<tr><td class="as-rownum">${i + 2}</td>${cells(r, "td")}</tr>`)
							.join("")}</tbody>
					</table>
				</div>
				${sheet.truncated ? `<div class="as-note">${__("Showing the first rows and columns only. Download the file to see everything.")}</div>` : ""}
			</div>`);
		$p.find("[data-sheet]").on("click", (e) =>
			this.draw_sheets(data, $p, Number(e.currentTarget.dataset.sheet))
		);
	}

	// ---------------------------------------------------------------- events

	bind_root() {
		const $root = this.$root;
		$root.on("click", "[data-act]", (e) => {
			e.preventDefault();
			this.act(e.currentTarget.dataset.act, e);
		});
		$root.on("click", "[data-folder]", (e) => {
			this.folder = e.currentTarget.dataset.folder;
			this.viewing = null;
			this.render_body();
		});
		$root.on("click", "[data-tag]", (e) => {
			const tag = e.currentTarget.dataset.tag;
			this.tag = this.tag && this.tag.toLowerCase() === tag.toLowerCase() ? null : tag;
			this.viewing = null;
			this.render_body();
		});
		$root.on("click", ".as-thumb[data-row]", (e) => this.select(e.currentTarget.dataset.row));
		$root.on("click", ".as-version[data-row]", (e) => {
			if ($(e.target).closest("[data-restore]").length) return;
			const name = e.currentTarget.dataset.row;
			const row = this.rows.find((r) => r.name === name);
			this.viewing = row?.is_current ? null : name;
			this.render_viewer();
		});
		$root.on("click", "[data-restore]", (e) => {
			e.stopPropagation();
			this.call("set_current", { row: e.currentTarget.dataset.restore }).then(() => {
				this.viewing = null;
				frappe.show_alert({ message: __("Version restored"), indicator: "green" });
			});
		});
		$root.on("click", ".as-img-box img", () => this.act("zoom"));

		// Drag and drop anywhere on the panel opens the uploader with the dropped files.
		let depth = 0;
		$root.on("dragenter", (e) => {
			if (!this.can_upload() || !this.has_files(e)) return;
			depth++;
			$root.addClass("as-dragging");
		});
		$root.on("dragleave", () => {
			depth = Math.max(0, depth - 1);
			if (!depth) $root.removeClass("as-dragging");
		});
		$root.on("dragover", (e) => {
			if (this.can_upload() && this.has_files(e)) e.preventDefault();
		});
		$root.on("drop", (e) => {
			depth = 0;
			$root.removeClass("as-dragging");
			if (!this.can_upload() || !this.has_files(e)) return;
			e.preventDefault();
			this.upload(Array.from(e.originalEvent.dataTransfer.files));
		});

		$(document).on("click.as-versions", (e) => {
			if (!$(e.target).closest(".as-versions, [data-act='versions']").length) {
				this.$root?.find(".as-versions").prop("hidden", true);
			}
		});
	}

	bind_keys() {
		$(document).on("keydown.attachment-studio", (e) => {
			if (!this.$root || !this.$root.is(":visible") || cur_frm !== this.frm) return;
			if ($(e.target).is("input, textarea, select, [contenteditable], .ql-editor")) return;
			if (e.key === "ArrowLeft" || e.key === "ArrowUp") this.step(-1);
			else if (e.key === "ArrowRight" || e.key === "ArrowDown") this.step(1);
			else return;
			e.preventDefault();
		});
	}

	has_files(e) {
		return Array.from(e.originalEvent?.dataTransfer?.types || []).includes("Files");
	}

	can_upload() {
		return !this.frm.doc.__islocal && this.frm.perm[0]?.write;
	}

	act(action) {
		const row = this.shown_row;
		switch (action) {
			case "add":
				return this.upload();
			case "download-all":
				return this.download_all();
			case "prev":
				return this.step(-1);
			case "next":
				return this.step(1);
			case "zoom":
				this.zoomed = !this.zoomed;
				return this.render_viewer();
			case "versions": {
				const $panel = this.$root.find(".as-versions");
				if (this.group_of(this.selected_row).length < 2) return;
				this.render_versions();
				$panel.prop("hidden", !$panel.prop("hidden"));
				return;
			}
			case "open":
				if (row?.file_type === "HTML") return this.open_html(row);
				return row && window.open(row.file, "_blank", "noopener");
			case "download":
				return row && this.download(row);
			case "edit":
				return row && this.edit(row);
			case "delete":
				return row && this.remove(row);
		}
	}

	select(name) {
		if (name === this.selected) return;
		this.selected = name;
		this.viewing = null;
		this.zoomed = false;
		this.render_viewer();
		this.render_strip();
	}

	step(delta) {
		const visible = this.visible;
		const i = visible.findIndex((r) => r.name === this.selected_row?.name);
		const next = visible[i + delta];
		if (next) this.select(next.name);
	}

	// ---------------------------------------------------------------- actions

	call(method, args = {}) {
		return frappe
			.xcall(`${AS_API}.${method}`, { name: this.frm.doc.name, ...args })
			.then((doc) => {
				frappe.model.sync(doc);
				this.frm.refresh();
				return doc;
			});
	}

	upload(files) {
		const folder = this.folder === "All" ? "General" : this.folder;
		const uploader = new frappe.ui.FileUploader({
			doctype: this.frm.doctype,
			docname: this.frm.docname,
			frm: this.frm,
			files,
			folder: "Home/Attachments",
			allow_multiple: true,
			dialog_title: folder === "General" ? __("Add files") : __("Add files to {0}", [folder]),
			restrictions: { max_file_size: AS_MAX_UPLOAD },
			on_success: (file_doc) => {
				if (!file_doc?.name) return;
				// Frappe stores a clashing name with a suffix (report.pdf → report1a2b3c.pdf); the
				// name as uploaded is what makes a re-upload the next version of the same file.
				const picked = (uploader.uploader?.files || []).find((f) => f.doc?.name === file_doc.name);
				// The uploader reports each file on its own. Collect them and add them in one save,
				// so several files at once never race each other on the same record.
				this.pending_uploads.push({ file: file_doc.name, original_name: picked?.name || file_doc.file_name });
				clearTimeout(this.upload_timer);
				this.upload_timer = setTimeout(() => this.flush_uploads(folder), 400);
			},
		});
	}

	flush_uploads(folder) {
		const files = this.pending_uploads.splice(0);
		if (!files.length) return;
		const names = files.map((f) => f.file);
		this.call("add_files", { files, folder }).then((doc) => {
			const added = (doc.files || []).filter((r) => names.includes(r.file_doc) && r.is_current);
			if (added.length) this.selected = added[added.length - 1].name;
			this.render();
		});
	}

	download(row) {
		const a = document.createElement("a");
		a.href = row.file;
		a.download = row.file_name || "";
		document.body.appendChild(a);
		a.click();
		a.remove();
	}

	download_all() {
		const files = this.visible.map((r) => r.file_doc).filter(Boolean);
		if (!files.length) return;
		open_url_post("/api/method/frappe.core.api.file.zip_files", { files: JSON.stringify(files) });
	}

	edit(row) {
		const folders = [...new Set(["General", ...this.folders.map((f) => f.name)])];
		const d = new frappe.ui.Dialog({
			title: __("Folder and tags"),
			fields: [
				{
					fieldname: "folder",
					fieldtype: "Autocomplete",
					label: __("Folder"),
					options: folders,
					default: row.folder || "General",
					description: __("Pick a folder or type a new one. All versions of this file move together."),
					reqd: 1,
				},
				{
					fieldname: "tags",
					fieldtype: "Data",
					label: __("Tags"),
					default: row.tags || "",
					description: __("Separate tags with commas, e.g. signed, site"),
				},
			],
			primary_action_label: __("Save"),
			primary_action: (values) => {
				this.call("update_file", { row: row.name, folder: values.folder, tags: values.tags || "" }).then(
					() => {
						d.hide();
						if (this.folder !== "All") this.folder = values.folder;
						this.render();
					}
				);
			},
		});
		d.show();
	}

	remove(row) {
		const group = this.group_of(row);
		const esc = frappe.utils.escape_html;
		if (group.length < 2) {
			frappe.confirm(
				__("Delete {0}? This can't be undone.", [`<b>${esc(row.file_name)}</b>`]),
				() => this.call("remove_file", { row: row.name, all_versions: 1 }).then(() => this.render())
			);
			return;
		}
		const d = new frappe.ui.Dialog({
			title: __("Delete {0}", [esc(row.file_name)]),
			fields: [
				{
					fieldname: "scope",
					fieldtype: "Select",
					label: __("What to delete"),
					options: [
						{ value: "one", label: __("Only version {0}", [row.version]) },
						{ value: "all", label: __("All {0} versions", [group.length]) },
					],
					default: "one",
				},
			],
			primary_action_label: __("Delete"),
			primary_action: ({ scope }) => {
				this.call("remove_file", { row: row.name, all_versions: scope === "all" ? 1 : 0 }).then(() => {
					d.hide();
					this.viewing = null;
					this.render();
				});
			},
		});
		d.get_primary_btn().removeClass("btn-primary").addClass("btn-danger");
		d.show();
	}

	// ---------------------------------------------------------------- utils

	format_size(bytes) {
		bytes = Number(bytes) || 0;
		if (bytes < 1024) return `${bytes} B`;
		const units = ["KB", "MB", "GB"];
		let i = -1;
		do {
			bytes /= 1024;
			i++;
		} while (bytes >= 1024 && i < units.length - 1);
		return `${bytes >= 10 ? Math.round(bytes) : bytes.toFixed(1)} ${units[i]}`;
	}
}
