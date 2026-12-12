import frappe
from frappe.model.document import Document


class BISavedFilter(Document):
	"""A named set of BI Dashboard filters; private to its owner unless shared."""

	def validate(self):
		if self.is_default and self.owner and self.owner != frappe.session.user:
			self.is_default = 0
