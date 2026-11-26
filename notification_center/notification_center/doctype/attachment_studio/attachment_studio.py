# Copyright (c) 2026, Srihari and contributors
# For license information, please see license.txt

"""Attachment Studio: a set of files of any format, previewed in the form.

Files are uploaded with Frappe's own uploader and attached to the record; each one becomes an
**Attachment Studio File** row. Rows are grouped by (folder, file name): uploading a file whose
name already exists in that folder adds a new *version* of it, and exactly one version of each
group is current. Excel, CSV and Word files are turned into a preview on the server with the
libraries Frappe already depends on (openpyxl, xlrd, python-docx); every other type is previewed
by the browser itself.
"""

from __future__ import annotations

import csv
import html
import io
import os

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, now_datetime

TYPE_BY_EXTENSION = {
	**dict.fromkeys(("png", "jpg", "jpeg", "gif", "webp", "bmp", "svg", "avif", "ico"), "Image"),
	"pdf": "PDF",
	**dict.fromkeys(("mp4", "webm", "ogv", "mov", "m4v"), "Video"),
	**dict.fromkeys(("mp3", "wav", "ogg", "oga", "m4a", "aac", "flac", "weba"), "Audio"),
	**dict.fromkeys(("xlsx", "xlsm", "xls", "csv"), "Excel"),
	**dict.fromkeys(("docx", "doc"), "Word"),
	**dict.fromkeys(("html", "htm"), "HTML"),
	**dict.fromkeys(("txt", "md", "json", "xml", "log"), "Text"),
}

DEFAULT_FOLDER = "General"
MAX_SHEETS = 5
MAX_ROWS = 200
MAX_COLS = 30
MAX_DOC_BLOCKS = 2000


class AttachmentStudio(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF
		from notification_center.notification_center.doctype.attachment_studio_file.attachment_studio_file import AttachmentStudioFile

		description: DF.SmallText | None
		file_count: DF.Int
		files: DF.Table[AttachmentStudioFile]
		reference_doctype: DF.Link | None
		reference_name: DF.DynamicLink | None
		title: DF.Data
	# end: auto-generated types

	_DOCTYPE_NAME = "Attachment Studio"

	def validate(self):
		for row in self.files:
			fill_row_metadata(row)
		self.ensure_one_current_per_group()
		self.file_count = sum(1 for row in self.files if row.is_current)

	def ensure_one_current_per_group(self):
		for rows in self.groups().values():
			current = [r for r in rows if r.is_current]
			if len(current) == 1:
				continue
			keep = max(current or rows, key=lambda r: cint(r.version))
			for r in rows:
				r.is_current = 1 if r is keep else 0

	def groups(self) -> dict[tuple[str, str], list]:
		out: dict[tuple[str, str], list] = {}
		for row in self.files:
			out.setdefault(group_key(row.folder, row.file_name), []).append(row)
		return out

	def group_of(self, row) -> list:
		key = group_key(row.folder, row.file_name)
		return [r for r in self.files if group_key(r.folder, r.file_name) == key]

	def get_row(self, row_name: str):
		row = next((r for r in self.files if r.name == row_name), None)
		if not row:
			frappe.throw(_("File {0} is not part of {1}").format(row_name, self.name), frappe.DoesNotExistError)
		return row


# --------------------------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------------------------


def group_key(folder: str | None, file_name: str | None) -> tuple[str, str]:
	return ((folder or DEFAULT_FOLDER).strip().lower(), (file_name or "").strip().lower())


def extension_of(file_name: str | None) -> str:
	return os.path.splitext(file_name or "")[1].lstrip(".").lower()


def file_type_of(file_name: str | None) -> str:
	return TYPE_BY_EXTENSION.get(extension_of(file_name), "Other")


def clean_tags(tags: str | list | None) -> str:
	if isinstance(tags, list):
		items = tags
	else:
		items = (tags or "").split(",")
	seen = []
	for tag in items:
		tag = cstr_strip(tag).lstrip("#")
		if tag and tag.lower() not in (t.lower() for t in seen):
			seen.append(tag)
	return ", ".join(seen)


def cstr_strip(value) -> str:
	return str(value or "").strip()


def fill_row_metadata(row) -> None:
	"""Fill a row's read-only details from its File record (or its URL when there is none)."""
	if row.file and not row.file_doc:
		row.file_doc = frappe.db.get_value(
			"File",
			{"file_url": row.file, "attached_to_doctype": "Attachment Studio", "attached_to_name": row.parent},
			"name",
		)
	if row.file_doc:
		file = frappe.db.get_value(
			"File", row.file_doc, ["file_name", "file_size", "owner", "creation"], as_dict=True
		)
		if file:
			row.file_name = row.file_name or file.file_name
			row.file_size = row.file_size or file.file_size
			row.uploaded_by = row.uploaded_by or file.owner
			row.uploaded_on = row.uploaded_on or file.creation
	row.file_name = row.file_name or os.path.basename(row.file or "")
	row.extension = extension_of(row.file_name)
	row.file_type = file_type_of(row.file_name)
	row.folder = cstr_strip(row.folder) or DEFAULT_FOLDER
	row.tags = clean_tags(row.tags)
	row.version = cint(row.version) or 1
	row.uploaded_by = row.uploaded_by or frappe.session.user
	row.uploaded_on = row.uploaded_on or now_datetime()


def load_for_write(name: str) -> AttachmentStudio:
	doc = frappe.get_doc("Attachment Studio", name)
	doc.check_permission("write")
	return doc


def respond(doc: AttachmentStudio) -> dict:
	return doc.as_dict()


# --------------------------------------------------------------------------------------------
# Endpoints
# --------------------------------------------------------------------------------------------


@frappe.whitelist()
def add_files(name: str, files: list | str, folder: str | None = None, tags: str | None = None) -> dict:
	"""Add uploaded files (File records attached to this record) as rows.

	`files` is a list of File names or file URLs, or of `{"file": <name or URL>, "original_name":
	<name as uploaded>}`. The original name matters: when a file name is already taken on disk,
	Frappe stores the upload under a suffixed name (`report.pdf` → `report1a2b3c.pdf`), so only
	the name the user uploaded tells two versions of one file apart. A file whose name already
	exists in the folder becomes the next version of it.
	"""
	doc = load_for_write(name)
	files = frappe.parse_json(files) if isinstance(files, str) else files
	folder = cstr_strip(folder) or DEFAULT_FOLDER
	known = {r.file_doc for r in doc.files if r.file_doc}

	for entry in files or []:
		ref, original_name = entry, None
		if isinstance(entry, dict):
			ref, original_name = entry.get("file"), entry.get("original_name")
		ref_field = "file_url" if str(ref).startswith("/") else "name"
		file = frappe.db.get_value(
			"File",
			{"attached_to_doctype": "Attachment Studio", "attached_to_name": doc.name, ref_field: ref},
			["name", "file_url", "file_name", "file_size", "owner", "creation"],
			as_dict=True,
		)
		if not file:
			frappe.throw(_("{0} is not attached to {1}").format(ref, doc.name))
		if file.name in known:
			continue

		display_name = os.path.basename(cstr_strip(original_name).replace("\\", "/")) or file.file_name
		if extension_of(display_name) != extension_of(file.file_name):
			display_name = file.file_name
		key = group_key(folder, display_name)
		siblings = [r for r in doc.files if group_key(r.folder, r.file_name) == key]
		for sibling in siblings:
			sibling.is_current = 0

		doc.append(
			"files",
			{
				"file": file.file_url,
				"file_doc": file.name,
				"file_name": display_name,
				"file_size": file.file_size,
				"folder": folder,
				"tags": clean_tags(tags) or (siblings[-1].tags if siblings else ""),
				"version": max((cint(r.version) for r in siblings), default=0) + 1,
				"is_current": 1,
				"uploaded_by": file.owner,
				"uploaded_on": file.creation,
			},
		)
		known.add(file.name)

	doc.save()
	return respond(doc)


@frappe.whitelist()
def set_current(name: str, row: str) -> dict:
	"""Make an older version the current one (restore)."""
	doc = load_for_write(name)
	target = doc.get_row(row)
	for r in doc.group_of(target):
		r.is_current = 1 if r is target else 0
	doc.save()
	return respond(doc)


@frappe.whitelist()
def update_file(name: str, row: str, folder: str | None = None, tags: str | None = None) -> dict:
	"""Move a file (all its versions) to another folder and/or change its tags."""
	doc = load_for_write(name)
	target = doc.get_row(row)
	group = doc.group_of(target)
	new_folder = cstr_strip(folder) or target.folder

	clash = [
		r
		for r in doc.files
		if r not in group and group_key(r.folder, r.file_name) == group_key(new_folder, target.file_name)
	]
	if clash:
		frappe.throw(_("{0} already has a file named {1}").format(new_folder, target.file_name))

	for r in group:
		r.folder = new_folder
		if tags is not None:
			r.tags = clean_tags(tags)
	doc.save()
	return respond(doc)


@frappe.whitelist()
def remove_file(name: str, row: str, all_versions: bool = False) -> dict:
	"""Remove one version, or the whole file with every version, and delete its File records."""
	doc = load_for_write(name)
	target = doc.get_row(row)
	doomed = doc.group_of(target) if cint(all_versions) else [target]
	file_docs = {r.file_doc for r in doomed if r.file_doc}

	doc.set("files", [r for r in doc.files if r not in doomed])
	doc.save()

	still_used = {r.file_doc for r in doc.files}
	for file_name in file_docs - still_used:
		if frappe.db.get_value("File", file_name, "attached_to_name") == doc.name:
			frappe.delete_doc("File", file_name, ignore_permissions=True)
	return respond(doc)


@frappe.whitelist()
def get_preview(name: str, row: str) -> dict:
	"""Server-side preview for spreadsheets and Word files.

	Returns `{"kind": "sheets", "sheets": [{name, rows, truncated}]}` or
	`{"kind": "html", "html": ..., "notes": [...]}`. All text is escaped here or on the client.
	"""
	doc = frappe.get_doc("Attachment Studio", name)
	doc.check_permission("read")
	target = doc.get_row(row)
	if not target.file_doc:
		frappe.throw(_("This file has no stored content to preview"))

	content = frappe.get_doc("File", target.file_doc).get_content()
	if isinstance(content, str):
		content = content.encode()
	ext = target.extension or extension_of(target.file_name)

	if ext in ("xlsx", "xlsm"):
		return {"kind": "sheets", "sheets": xlsx_sheets(content)}
	if ext == "xls":
		return {"kind": "sheets", "sheets": xls_sheets(content)}
	if ext == "csv":
		return {"kind": "sheets", "sheets": csv_sheets(content)}
	if ext == "docx":
		return docx_html(content)
	frappe.throw(_("No preview is available for .{0} files. Download it to open.").format(ext))


# --------------------------------------------------------------------------------------------
# Converters
# --------------------------------------------------------------------------------------------


def _cell(value) -> str:
	if value is None:
		return ""
	if isinstance(value, float) and value.is_integer():
		return str(int(value))
	return str(value)


def _sheet(name: str, rows_iter) -> dict:
	"""At most MAX_ROWS x MAX_COLS cells as strings, with empty trailing rows and columns dropped."""
	rows, truncated = [], False
	for i, row in enumerate(rows_iter):
		if i >= MAX_ROWS:
			truncated = True
			break
		row = list(row)
		truncated = truncated or len(row) > MAX_COLS
		rows.append([_cell(v) for v in row[:MAX_COLS]])
	while rows and not any(rows[-1]):
		rows.pop()
	width = max((i + 1 for r in rows for i, v in enumerate(r) if v), default=0)
	return {"name": name, "rows": [r[:width] for r in rows], "truncated": truncated}


def xlsx_sheets(content: bytes) -> list[dict]:
	from openpyxl import load_workbook

	wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
	try:
		return [_sheet(ws.title, ws.iter_rows(values_only=True)) for ws in wb.worksheets[:MAX_SHEETS]]
	finally:
		wb.close()


def xls_sheets(content: bytes) -> list[dict]:
	import xlrd

	book = xlrd.open_workbook(file_contents=content)
	return [
		_sheet(sheet.name, (sheet.row_values(i) for i in range(sheet.nrows)))
		for sheet in book.sheets()[:MAX_SHEETS]
	]


def csv_sheets(content: bytes) -> list[dict]:
	text = content.decode("utf-8-sig", errors="replace")
	try:
		dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
	except csv.Error:
		dialect = csv.excel
	return [_sheet("CSV", csv.reader(io.StringIO(text), dialect))]


def docx_html(content: bytes) -> dict:
	"""Turn a .docx into simple, safe HTML: headings, paragraphs, lists, bold/italic/underline and
	tables, in document order. Every piece of text is escaped; nothing from the file is passed
	through as markup."""
	from docx import Document as DocxDocument
	from docx.table import Table
	from docx.text.paragraph import Paragraph

	document = DocxDocument(io.BytesIO(content))
	parts: list[str] = []
	notes: list[str] = []
	in_list = False

	def runs_html(paragraph) -> str:
		out = []
		for run in paragraph.runs:
			text = html.escape(run.text or "")
			if not text:
				continue
			if run.bold:
				text = f"<strong>{text}</strong>"
			if run.italic:
				text = f"<em>{text}</em>"
			if run.underline:
				text = f"<u>{text}</u>"
			out.append(text)
		return "".join(out) or html.escape(paragraph.text or "")

	body = document.element.body
	for i, child in enumerate(body.iterchildren()):
		if i >= MAX_DOC_BLOCKS:
			notes.append(_("The document is long; only the beginning is shown."))
			break
		tag = child.tag.rsplit("}", 1)[-1]
		if tag == "p":
			paragraph = Paragraph(child, document)
			style = (paragraph.style.name if paragraph.style is not None else "") or ""
			inner = runs_html(paragraph)
			is_list = style.lower().startswith("list") or child.find(
				".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}numPr"
			) is not None
			if is_list:
				if not in_list:
					parts.append("<ul>")
					in_list = True
				parts.append(f"<li>{inner}</li>")
				continue
			if in_list:
				parts.append("</ul>")
				in_list = False
			if child.findall(".//{http://schemas.openxmlformats.org/drawingml/2006/main}blip"):
				if _("Images inside the document are not shown in the preview.") not in notes:
					notes.append(_("Images inside the document are not shown in the preview."))
			if not inner.strip():
				continue
			if style == "Title":
				parts.append(f"<h1>{inner}</h1>")
			elif style.startswith("Heading"):
				level = min(max(cint(style.rsplit(" ", 1)[-1]) or 2, 1), 6)
				parts.append(f"<h{level}>{inner}</h{level}>")
			else:
				parts.append(f"<p>{inner}</p>")
		elif tag == "tbl":
			if in_list:
				parts.append("</ul>")
				in_list = False
			table = Table(child, document)
			rows = []
			for r_index, tr in enumerate(table.rows):
				if r_index >= MAX_ROWS:
					break
				cell_tag = "th" if r_index == 0 else "td"
				cells = "".join(
					f"<{cell_tag}>{html.escape(cell.text or '')}</{cell_tag}>" for cell in tr.cells[:MAX_COLS]
				)
				rows.append(f"<tr>{cells}</tr>")
			parts.append(f"<table>{''.join(rows)}</table>")
	if in_list:
		parts.append("</ul>")

	return {"kind": "html", "html": "".join(parts), "notes": notes}
