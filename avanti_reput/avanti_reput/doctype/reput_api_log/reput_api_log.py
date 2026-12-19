# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt

import gzip
import json

import frappe
from frappe import _
from frappe.model.document import Document


class ReputAPILog(Document):
	"""Controller for "Reput API Log".

	The class name has to be the doctype name with the spaces taken out,
	exactly - frappe/model/base_document.py does
	`doctype.replace(" ", "").replace("-", "")` and getattr()s that off the
	module. "ReputApiLog" is not "ReputAPILog", and the difference is not
	cosmetic: when the lookup fails Frappe raises ImportError, and
	remove_orphan_doctypes() deletes every DocType whose controller raises
	ImportError. This doctype was being created on each migrate and deleted
	again moments later, which is why no API call could ever be logged.
	"""

	pass


@frappe.whitelist()
def get_response_body(request_id: str) -> dict:
	"""The exact JSON we sent for one call, decompressed for viewing."""
	frappe.has_permission("Reput API Log", "read", throw=True)

	log = frappe.db.get_value(
		"Reput API Log",
		{"request_id": request_id},
		["name", "response_body", "response_file", "response_hash"],
		as_dict=True,
	)
	if not log:
		frappe.throw(_("No API log for request {0}").format(request_id))

	body = log.response_body
	if not body and log.response_file:
		file_doc = frappe.get_doc("File", {"file_url": log.response_file})
		body = gzip.decompress(file_doc.get_content(encodings=[])).decode("utf-8")

	if body:
		try:
			body = json.dumps(json.loads(body), indent=2, ensure_ascii=False)
		except ValueError:
			pass

	return {"body": body or _("No stored response."), "response_hash": log.response_hash}
