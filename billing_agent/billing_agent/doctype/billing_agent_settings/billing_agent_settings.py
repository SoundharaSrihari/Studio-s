# Copyright (c) 2026, Srihari and contributors
# For license information, please see license.txt

# import frappe
from frappe.model.document import Document


class BillingAgentSettings(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		company: DF.Link
		default_mode_of_payment: DF.Link | None
		max_invoice_total: DF.Currency
		selling_price_list: DF.Link
	# end: auto-generated types

	_DOCTYPE_NAME = "Billing Agent Settings"
