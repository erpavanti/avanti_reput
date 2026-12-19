# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Force-import every doctype of this app, and say what happened.

Reput API Log is still missing on Avanti staging after a migrate in which
v1_3.ensure_doctypes ran and reported success. Twelve of the thirteen
doctypes updated in that same migrate, so the module path and the importer
are plainly working; only this one is not arriving.

v1_3 was conditional - it skipped anything frappe.db.exists() already knew
about, and import_file_by_path() returns quietly when the JSON is not on
disk, so a missing file and a present one looked the same. This does not
guess: it force-imports all thirteen, which is idempotent, and writes an
Error Log entry naming every folder it saw, whether the JSON was there, and
which doctypes exist afterwards. If the file is not on the server, that entry
will say so instead of leaving us to infer it.
"""

import os

import frappe
from frappe.modules.import_file import import_file_by_path


def execute():
	force_sync_doctypes()


def force_sync_doctypes() -> dict:
	base = frappe.get_app_path("avanti_reput", "avanti_reput", "doctype")
	report = {"base": base, "base_exists": os.path.isdir(base), "folders": []}

	if not report["base_exists"]:
		_record(report)
		return report

	for folder in sorted(os.listdir(base)):
		folder_path = os.path.join(base, folder)
		if not os.path.isdir(folder_path) or folder.startswith("_"):
			continue

		json_path = os.path.join(folder_path, f"{folder}.json")
		entry = {
			"folder": folder,
			"files": sorted(os.listdir(folder_path)),
			"json_present": os.path.isfile(json_path),
			"name": None,
			"existed_before": None,
			"exists_after": None,
			"error": None,
		}

		if entry["json_present"]:
			try:
				entry["name"] = frappe.get_file_json(json_path).get("name")
				entry["existed_before"] = bool(frappe.db.exists("DocType", entry["name"]))
				import_file_by_path(json_path, force=True, ignore_version=True)
				entry["exists_after"] = bool(frappe.db.exists("DocType", entry["name"]))
			except Exception as exc:
				entry["error"] = f"{type(exc).__name__}: {exc}"

		report["folders"].append(entry)

	frappe.db.commit()
	frappe.clear_cache()
	_record(report)
	return report


def _record(report: dict):
	missing = [
		e["name"] or e["folder"]
		for e in report.get("folders", [])
		if not e.get("exists_after")
	]
	no_json = [e["folder"] for e in report.get("folders", []) if not e.get("json_present")]

	summary = (
		f"base={report['base']}\n"
		f"base_exists={report['base_exists']}\n"
		f"folders_seen={len(report.get('folders', []))}\n"
		f"folders_without_json={no_json}\n"
		f"doctypes_still_missing={missing}\n\n"
		+ "\n".join(
			f"  {e['folder']}: json={e['json_present']} name={e['name']!r} "
			f"before={e['existed_before']} after={e['exists_after']} "
			f"files={e['files']} error={e['error']}"
			for e in report.get("folders", [])
		)
	)
	try:
		frappe.log_error(title="avanti_reput: doctype force sync", message=summary)
	except Exception:
		pass
