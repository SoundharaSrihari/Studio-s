# Copyright (c) 2026, Srihari and Contributors
# See license.txt

import io

import frappe
from frappe.tests import IntegrationTestCase

from notification_center.notification_center.doctype.attachment_studio import attachment_studio as api
from notification_center.notification_center.doctype.attachment_studio.attachment_studio import (
	file_type_of,
)



class IntegrationTestAttachmentStudio(IntegrationTestCase):
	def setUp(self):
		self.studio = frappe.get_doc({"doctype": "Attachment Studio", "title": "Site visit pack"}).insert()

	def attach(self, file_name: str, content: bytes) -> str:
		file = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": file_name,
				"content": content,
				"attached_to_doctype": "Attachment Studio",
				"attached_to_name": self.studio.name,
				"is_private": 1,
			}
		).insert()
		return file.name

	def ref(self, file_name: str, content: bytes) -> dict:
		"""An upload as the client sends it: the File record plus the name the user picked."""
		return {"file": self.attach(file_name, content), "original_name": file_name}

	def rows(self, doc: dict) -> list[dict]:
		return sorted(doc["files"], key=lambda r: r["idx"])

	def test_file_types(self):
		cases = {
			"a.PNG": "Image",
			"a.jpeg": "Image",
			"a.pdf": "PDF",
			"a.mp4": "Video",
			"a.mp3": "Audio",
			"a.xlsx": "Excel",
			"a.csv": "Excel",
			"a.docx": "Word",
			"a.html": "HTML",
			"a.txt": "Text",
			"a.zip": "Other",
			"noext": "Other",
		}
		for name, expected in cases.items():
			self.assertEqual(file_type_of(name), expected, name)

	def test_same_name_in_same_folder_becomes_a_new_version(self):
		doc = api.add_files(self.studio.name, [self.ref("report.txt", b"first")], folder="Reports", tags="draft")
		doc = api.add_files(self.studio.name, [self.ref("report.txt", b"second")], folder="Reports")

		rows = self.rows(doc)
		self.assertEqual([r["version"] for r in rows], [1, 2])
		self.assertEqual([r["is_current"] for r in rows], [0, 1])
		self.assertEqual(rows[1]["tags"], "draft", "a new version keeps the file's tags")
		self.assertEqual(rows[1]["file_type"], "Text")
		self.assertEqual(doc["file_count"], 1)

	def test_suffixed_storage_name_still_versions_by_uploaded_name(self):
		# Frappe stores a clashing upload as e.g. `budget1a2b3c.txt`; the row keeps the name
		# the user uploaded, and that is what groups versions.
		api.add_files(self.studio.name, [self.ref("budget.txt", b"one")])
		doc = api.add_files(self.studio.name, [self.ref("budget.txt", b"two")])
		rows = self.rows(doc)
		self.assertNotEqual(rows[1]["file"].rsplit("/", 1)[-1], "budget.txt")
		self.assertEqual([r["file_name"] for r in rows], ["budget.txt", "budget.txt"])
		self.assertEqual([r["version"] for r in rows], [1, 2])

	def test_original_name_with_another_extension_is_ignored(self):
		doc = api.add_files(self.studio.name, [{"file": self.attach("a.txt", b"x"), "original_name": "../evil.html"}])
		self.assertTrue(doc["files"][0]["file_name"].endswith(".txt"))

	def test_same_name_in_another_folder_is_a_separate_file(self):
		api.add_files(self.studio.name, [self.ref("photo.png", b"a")], folder="Photos")
		doc = api.add_files(self.studio.name, [self.ref("photo.png", b"b")], folder="Archive")
		self.assertEqual([r["version"] for r in self.rows(doc)], [1, 1])
		self.assertEqual(doc["file_count"], 2)

	def test_adding_the_same_file_twice_is_ignored(self):
		file = self.attach("notes.txt", b"x")
		api.add_files(self.studio.name, [file])
		doc = api.add_files(self.studio.name, [file])
		self.assertEqual(len(doc["files"]), 1)

	def test_only_files_attached_to_this_record_can_be_added(self):
		other = frappe.get_doc({"doctype": "Attachment Studio", "title": "Other"}).insert()
		stray = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": "stray.txt",
				"content": b"x",
				"attached_to_doctype": "Attachment Studio",
				"attached_to_name": other.name,
			}
		).insert()
		with self.assertRaises(frappe.ValidationError):
			api.add_files(self.studio.name, [stray.name])

	def test_restore_an_older_version(self):
		api.add_files(self.studio.name, [self.ref("plan.txt", b"v1")])
		doc = api.add_files(self.studio.name, [self.ref("plan.txt", b"v2")])
		v1 = self.rows(doc)[0]
		doc = api.set_current(self.studio.name, v1["name"])
		self.assertEqual([r["is_current"] for r in self.rows(doc)], [1, 0])

	def test_move_folder_and_tags_moves_every_version(self):
		api.add_files(self.studio.name, [self.ref("plan.txt", b"v1")])
		doc = api.add_files(self.studio.name, [self.ref("plan.txt", b"v2")])
		doc = api.update_file(self.studio.name, self.rows(doc)[1]["name"], folder="Final", tags="#signed, site, signed")
		for row in doc["files"]:
			self.assertEqual(row["folder"], "Final")
			self.assertEqual(row["tags"], "signed, site")

	def test_move_refuses_a_folder_that_already_has_that_name(self):
		api.add_files(self.studio.name, [self.ref("plan.txt", b"a")], folder="A")
		doc = api.add_files(self.studio.name, [self.ref("plan.txt", b"b")], folder="B")
		with self.assertRaises(frappe.ValidationError):
			api.update_file(self.studio.name, self.rows(doc)[0]["name"], folder="B")

	def test_remove_one_version_then_all(self):
		f1 = self.ref("plan.txt", b"v1")
		api.add_files(self.studio.name, [f1])
		f2 = self.ref("plan.txt", b"v2")
		doc = api.add_files(self.studio.name, [f2])
		f1, f2 = f1["file"], f2["file"]

		doc = api.remove_file(self.studio.name, self.rows(doc)[1]["name"])
		rows = self.rows(doc)
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["is_current"], 1, "the remaining version becomes current")
		self.assertFalse(frappe.db.exists("File", f2))

		doc = api.remove_file(self.studio.name, rows[0]["name"], all_versions=True)
		self.assertEqual(doc["files"], [])
		self.assertFalse(frappe.db.exists("File", f1))

	def test_preview_xlsx(self):
		from openpyxl import Workbook

		wb = Workbook()
		ws = wb.active
		ws.title = "Points"
		ws.append(["Point", "Length", "Width"])
		ws.append(["A", 12.4, 8])
		wb.create_sheet("Empty")
		buf = io.BytesIO()
		wb.save(buf)

		doc = api.add_files(self.studio.name, [self.ref("m.xlsx", buf.getvalue())])
		preview = api.get_preview(self.studio.name, doc["files"][0]["name"])
		self.assertEqual(preview["kind"], "sheets")
		self.assertEqual(preview["sheets"][0]["name"], "Points")
		self.assertEqual(preview["sheets"][0]["rows"], [["Point", "Length", "Width"], ["A", "12.4", "8"]])
		self.assertEqual(preview["sheets"][1]["rows"], [])

	def test_preview_csv(self):
		doc = api.add_files(self.studio.name, [self.ref("m.csv", b"a;b\n1;2\n")])
		preview = api.get_preview(self.studio.name, doc["files"][0]["name"])
		self.assertEqual(preview["sheets"][0]["rows"], [["a", "b"], ["1", "2"]])

	def test_preview_docx_is_escaped(self):
		from docx import Document

		d = Document()
		d.add_heading("Site report", level=1)
		p = d.add_paragraph("Bold <script>alert(1)</script> part")
		p.runs[0].bold = True
		d.add_paragraph("first point", style="List Bullet")
		table = d.add_table(rows=2, cols=2)
		table.cell(0, 0).text = "Head"
		table.cell(1, 1).text = "<b>cell</b>"
		buf = io.BytesIO()
		d.save(buf)

		doc = api.add_files(self.studio.name, [self.ref("r.docx", buf.getvalue())])
		preview = api.get_preview(self.studio.name, doc["files"][0]["name"])
		html = preview["html"]
		self.assertEqual(preview["kind"], "html")
		self.assertIn("<h1>Site report</h1>", html)
		self.assertIn("<strong>Bold &lt;script&gt;alert(1)&lt;/script&gt; part</strong>", html)
		self.assertIn("<ul><li>first point</li></ul>", html)
		self.assertIn("&lt;b&gt;cell&lt;/b&gt;", html)
		self.assertNotIn("<script>", html)

	def test_preview_refuses_unsupported_types(self):
		doc = api.add_files(self.studio.name, [self.ref("a.zip", b"PK")])
		with self.assertRaises(frappe.ValidationError):
			api.get_preview(self.studio.name, doc["files"][0]["name"])
