# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Put back any doctype of this app that is not on the site.

Reput API Log was deleted on every migrate for as long as its controller
class was named ReputApiLog - get_controller() looks for the doctype name
with the spaces taken out, so the import failed, and remove_orphan_doctypes()
removes every DocType whose controller raises ImportError. 9c76ffb fixed the
class, and the deploy that carried it did stop the deleting.

It did not bring the doctype back. A migrate re-imports a doctype's JSON only
when the JSON has changed, and this one had not: the file was already in step
with a row that no longer existed. Nothing on a healthy migrate looks for a
doctype that is simply absent, so the site stayed one short and every API call
went on failing to log, quietly, with a 200 to the caller.

v1_3 and v1_4 would both have covered this, but a patch runs once and both had
already run - under the old class name, which is why they did not stick. This
one restores only what is missing, so it is safe whenever it runs, and it is
the last one needed: nothing deletes these doctypes any more.
"""

import os

import frappe
from frappe.modules.import_file import import_file_by_path


def execute():
	restored = restore_missing_doctypes()
	if restored:
		print(f"avanti_reput: restored {', '.join(restored)}")


def restore_missing_doctypes() -> list[str]:
	"""Import the JSON of every doctype of this app the site does not have."""
	base = frappe.get_app_path("avanti_reput", "avanti_reput", "doctype")
	if not os.path.isdir(base):
		return []

	restored = []
	for folder in sorted(os.listdir(base)):
		json_path = os.path.join(base, folder, f"{folder}.json")
		if folder.startswith("_") or not os.path.isfile(json_path):
			continue

		name = frappe.get_file_json(json_path).get("name")
		if not name or frappe.db.exists("DocType", name):
			continue

		import_file_by_path(json_path, force=True, ignore_version=True)
		restored.append(name)

	if restored:
		frappe.db.commit()
		frappe.clear_cache()
	return restored
