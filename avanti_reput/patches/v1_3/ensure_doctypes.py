# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Create any of this app's doctypes the site is missing.

Reput API Log never got created on Avanti staging. Twelve of the thirteen
doctypes synced and that one did not, and later migrates skipped it because
Frappe had nothing to compare against. The result was quiet: every API call
answered correctly but none of them could be logged, because the insert
targeted a doctype that was not there - and Frappe, finding no DocType record,
looked for the controller under `frappe.core` and raised ImportError. The
except around the log write turned that into a swallowed error instead of a
failed request, so nothing surfaced until the log was read.

Full request and response logging is a requirement of this integration
(plan.md section 4.4), not a nicety, so this re-imports anything missing
rather than leaving it to chance.
"""

import os

import frappe
from frappe.modules.import_file import import_file_by_path


def execute():
	ensure_doctypes()


def ensure_doctypes() -> list[str]:
	"""Import the JSON for every doctype of ours that the site lacks."""
	base = frappe.get_app_path("avanti_reput", "avanti_reput", "doctype")
	if not os.path.isdir(base):
		return []

	created = []
	for folder in sorted(os.listdir(base)):
		path = os.path.join(base, folder, f"{folder}.json")
		if not os.path.isfile(path):
			continue

		name = frappe.get_file_json(path).get("name")
		if not name or frappe.db.exists("DocType", name):
			continue

		import_file_by_path(path, force=True, ignore_version=True)
		created.append(name)

	if created:
		frappe.db.commit()
		frappe.clear_cache()
	return created
