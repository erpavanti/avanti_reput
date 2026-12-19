# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Give the chunking settings their declared defaults on an existing site.

A field's `default` is applied when a document is created, not when the field
is added later. Reput Settings is a Single that already existed, so
chunk_size, max_run_minutes and auto_continue arrived as 0 rather than 300,
10 and 1.

chunk_size and max_run_minutes are harmless at 0 because the code falls back
to its own defaults, but auto_continue at 0 is not: the scheduler would stop
draining the queue by itself and wait for someone to press Continue Sync.

This runs once. A value Avanti sets afterwards is theirs and is never touched
again.
"""

import frappe
from frappe.utils import cint

DEFAULTS = {
	"chunk_size": 300,
	"max_run_minutes": 10,
	"auto_continue": 1,
}


def execute():
	settings = frappe.get_single("Reput Settings")

	updates = {
		field: value
		for field, value in DEFAULTS.items()
		if not cint(settings.get(field))
	}
	if not updates:
		return

	frappe.db.set_value("Reput Settings", None, updates, update_modified=False)
	frappe.db.commit()
	frappe.clear_cache(doctype="Reput Settings")
