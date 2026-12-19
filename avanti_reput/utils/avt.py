# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""The AVT code: single source of truth.

RePut organises every data point against the "AVT code" - the style /
finished-good code. What that maps to in Avanti ERP is still an open point
(plan.md section 13-1), so it is a setting, and every code path in this app
reads the AVT code through get_avt_code() and nothing else.

DP-010.
"""

import frappe
from frappe.utils import cstr

SOURCE_ITEM_CODE = "Item Code"
SOURCE_CUSTOMER_ITEM_CODE = "Customer Item Code (SO Item)"
SOURCE_BUYER_ITEM_CODE = "Buyer Item Code (custom_buyer_item_code)"

#: Setting value -> the Sales Order Item field it reads.
SOURCE_FIELD = {
	SOURCE_ITEM_CODE: "item_code",
	SOURCE_CUSTOMER_ITEM_CODE: "customer_item_code",
	SOURCE_BUYER_ITEM_CODE: "custom_buyer_item_code",
}

#: Every Sales Order Item field this module may read, so queries can select
#: them all up front instead of going back to the database per row.
READ_FIELDS = ("item_code", "customer_item_code", "custom_buyer_item_code")


def get_avt_code_source() -> str:
	source = frappe.db.get_single_value("Reput Settings", "avt_code_source")
	return source if source in SOURCE_FIELD else SOURCE_ITEM_CODE


def get_avt_code(so_item, source: str | None = None) -> str:
	"""Return the AVT code for one Sales Order Item.

	`so_item` is anything with the fields on it: a dict, a frappe._dict from a
	query, or a Sales Order Item document.

	If the configured source is blank on this line - buyer codes are not
	entered on every order - this falls back to the Avanti item code, so the
	AVT code is never empty. RePut would otherwise receive an unusable key.
	"""
	source = source or get_avt_code_source()
	fieldname = SOURCE_FIELD.get(source, "item_code")

	value = cstr(_get(so_item, fieldname)).strip()
	if value:
		return value

	return cstr(_get(so_item, "item_code")).strip()


def _get(row, fieldname):
	if isinstance(row, dict):
		return row.get(fieldname)
	return getattr(row, fieldname, None)
