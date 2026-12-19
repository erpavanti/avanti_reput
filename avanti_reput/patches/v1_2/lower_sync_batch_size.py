# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Bring sync_batch_size down from the old default of 200 to 50.

The batch commit is also the moment the Sync Queue rows flip to Done, so at
200 a run showed no progress for the first eight minutes and then moved in one
jump. At 50 the queue updates about every two minutes, which is what makes
"what is synced, what is pending" worth looking at. Shorter transactions are
easier on a live site too.

Only a site still sitting on the old default is changed. Any other value was
chosen deliberately and is left alone.
"""

import frappe
from frappe.utils import cint

OLD_DEFAULT = 200
NEW_DEFAULT = 50


def execute():
	current = cint(frappe.db.get_single_value("Reput Settings", "sync_batch_size"))
	if current != OLD_DEFAULT:
		return

	frappe.db.set_value(
		"Reput Settings", None, "sync_batch_size", NEW_DEFAULT, update_modified=False
	)
	frappe.db.commit()
	frappe.clear_cache(doctype="Reput Settings")
