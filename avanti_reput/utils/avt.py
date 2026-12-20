# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""The AVT code: single source of truth.

RePut organises every data point against the "AVT code" - the style /
finished-good code. Avanti settled plan.md section 13-1 on 20 Dec 2026: it is
Item.custom_old_item_code, labelled "Old Item code" on the Item form. It stays
a setting all the same, and every code path in this app reads the AVT code
through get_avt_code() and nothing else.

It is a STYLE code, not a variant code, and that is the point: on live, 35
finished-good items - one Silicone Matt in its colours and sizes - all carry
WA05. Several item codes sharing one AVT code is correct, not a fault. Each
record is still keyed by Sales Order line, so record_id stays unique and
RePut's upserts are unaffected; only the grouping changes.

About one FG item in ten has it blank (473 of 4,554 on live, Dec 2026), and
those fall back to the Avanti item code rather than going out empty.

DP-010.
"""

import frappe
from frappe.utils import cstr

SOURCE_OLD_ITEM_CODE = "Old Item Code (Item.custom_old_item_code)"
SOURCE_ITEM_CODE = "Item Code"
SOURCE_CUSTOMER_ITEM_CODE = "Customer Item Code (SO Item)"
SOURCE_BUYER_ITEM_CODE = "Buyer Item Code (custom_buyer_item_code)"

#: Setting value -> the field it reads off a Sales Order line's context row.
#:
#: custom_old_item_code is the odd one out: it lives on Item, not on Sales
#: Order Item, and get_so_item_context() joins it in under that name. Avanti
#: confirmed on 20 Dec 2026 that it is where the AVT code is kept.
SOURCE_FIELD = {
	SOURCE_OLD_ITEM_CODE: "custom_old_item_code",
	SOURCE_ITEM_CODE: "item_code",
	SOURCE_CUSTOMER_ITEM_CODE: "customer_item_code",
	SOURCE_BUYER_ITEM_CODE: "custom_buyer_item_code",
}

#: Every field this module may read, so queries select them up front instead
#: of going back to the database per row.
READ_FIELDS = (
	"item_code", "customer_item_code", "custom_buyer_item_code",
	"custom_old_item_code",  # from Item, joined in
)


def get_avt_code_source() -> str:
	source = frappe.db.get_single_value("Reput Settings", "avt_code_source")
	return source if source in SOURCE_FIELD else SOURCE_OLD_ITEM_CODE


def get_avt_code(so_item, source: str | None = None) -> str:
	"""Return the AVT code for one Sales Order Item.

	`so_item` is anything with the fields on it: a dict, a frappe._dict from a
	query, or a Sales Order Item document.

	If the configured source is blank on this line - buyer codes are not
	entered on every order - this falls back to the Avanti item code, so the
	AVT code is never empty. RePut would otherwise receive an unusable key.
	"""
	source = source or get_avt_code_source()
	fieldname = SOURCE_FIELD.get(source, SOURCE_FIELD[SOURCE_OLD_ITEM_CODE])

	value = cstr(_get(so_item, fieldname)).strip()
	if value:
		return value

	return cstr(_get(so_item, "item_code")).strip()


def _get(row, fieldname):
	if isinstance(row, dict):
		return row.get(fieldname)
	return getattr(row, fieldname, None)
