# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Point the AVT code at Item.custom_old_item_code.

plan.md section 13-1 asked what RePut's AVT code maps to in Avanti. Until now
the setting defaulted to the Avanti item code, which was a placeholder: it kept
the field populated while the question was open. Avanti answered it on 20 Dec
2026 - it is Item.custom_old_item_code, "Old Item code" on the Item form.

Changing the default in the doctype JSON does nothing to a site that already
has a value stored, so this moves it. Only from the old placeholder: if anyone
has deliberately chosen another source, that is a decision, and a patch has no
business overruling it.
"""

import frappe

from avanti_reput.utils.avt import SOURCE_ITEM_CODE, SOURCE_OLD_ITEM_CODE


def execute():
	current = frappe.db.get_single_value("Reput Settings", "avt_code_source")
	if current and current != SOURCE_ITEM_CODE:
		return

	frappe.db.set_value(
		"Reput Settings", None, "avt_code_source", SOURCE_OLD_ITEM_CODE,
		update_modified=False,
	)
	frappe.db.commit()
	frappe.clear_cache(doctype="Reput Settings")
	print(
		f"avanti_reput: AVT code source set to {SOURCE_OLD_ITEM_CODE}. "
		"Run a FULL REBUILD to apply it - an incremental sync only revisits "
		"lines whose source documents changed, and a setting is not one, so "
		"records already built keep their old avt_code until then. "
		"Settings > Tools > Diagnostics reports whether it is still needed."
	)
