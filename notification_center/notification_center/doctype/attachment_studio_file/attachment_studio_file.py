# Copyright (c) 2026, Srihari and contributors
# For license information, please see license.txt

# import frappe
from frappe.model.document import Document


class AttachmentStudioFile(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		extension: DF.Data | None
		file: DF.Attach
		file_doc: DF.Link | None
		file_name: DF.Data | None
		file_size: DF.Int
		file_type: DF.Data | None
		folder: DF.Data | None
		is_current: DF.Check
		parent: DF.Data
		parentfield: DF.Data
		parenttype: DF.Data
		tags: DF.Data | None
		uploaded_by: DF.Link | None
		uploaded_on: DF.Datetime | None
		version: DF.Int
	# end: auto-generated types

	_DOCTYPE_NAME = "Attachment Studio File"
