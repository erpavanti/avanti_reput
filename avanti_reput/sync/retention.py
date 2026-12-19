# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Log retention (plan.md section 4.4, "Log retention").

API logs, share logs and the stored response files are kept for
Reput Settings.log_retention_days, never less than 400 days. Nothing else in
this app deletes a log.
"""

import frappe
from frappe.utils import add_days, cint, now_datetime

BATCH = 500


def purge_expired_logs():
	retention = cint(frappe.db.get_single_value("Reput Settings", "log_retention_days")) or 730
	retention = max(retention, 400)
	cutoff = add_days(now_datetime(), -retention)

	expired = frappe.get_all(
		"Reput API Log",
		filters={"called_at": ("<", cutoff)},
		pluck="name",
		limit=BATCH,
		order_by="called_at asc",
	)
	if not expired:
		return

	# Stored response files first, then the share-log rows that point at the
	# API log, then the API log itself.
	for file_name in frappe.get_all(
		"File",
		filters={"attached_to_doctype": "Reput API Log", "attached_to_name": ("in", expired)},
		pluck="name",
	):
		try:
			frappe.delete_doc("File", file_name, force=True, ignore_permissions=True, delete_permanently=True)
		except Exception:
			frappe.log_error(title="avanti_reput: could not delete response file")

	frappe.db.delete("Reput Share Log", {"request_id": ("in", expired)})
	frappe.db.delete("Reput API Log", {"name": ("in", expired)})
	frappe.db.commit()
