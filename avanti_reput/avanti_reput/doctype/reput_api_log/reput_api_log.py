# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt

import gzip
import json

import frappe
from frappe import _
from frappe.model.document import Document


class ReputApiLog(Document):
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
