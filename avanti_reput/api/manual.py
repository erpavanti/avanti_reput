# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Manual sync from the Sales Order form.

The button is a client script (hooks.doctype_js). Nothing here writes to the
Sales Order; it only reads it and queues this app's own sync job.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate


@frappe.whitelist()
def get_sales_order_sync_state(sales_order: str) -> dict:
	"""What the Sales Order form needs to decide whether to show the button."""
	frappe.has_permission("Sales Order", "read", doc=sales_order, throw=True)

	settings = frappe.get_cached_doc("Reput Settings")
	so = frappe.db.get_value(
		"Sales Order",
		sales_order,
		["docstatus", "transaction_date", "per_delivered", "status"],
		as_dict=True,
	)
	if not so:
		return {"enabled": False}

	in_scope = bool(
		settings.backfill_from_date
		and so.transaction_date
		and getdate(so.transaction_date) >= getdate(settings.backfill_from_date)
	)
	rows = frappe.db.count("Reput Order Register", {"sales_order": sales_order})
	last_updated_at = None
	if rows:
		last_updated_at = frappe.db.get_value(
			"Reput Order Register",
			{"sales_order": sales_order},
			"updated_at",
			order_by="updated_at desc",
		)

	return {
		"enabled": bool(cint(settings.enabled)),
		"in_register": rows > 0,
		"rows": rows,
		"last_updated_at": last_updated_at,
		"in_scope": in_scope,
		"pick_data_from_date": settings.backfill_from_date,
		"fully_delivered": flt(so.per_delivered) >= 100,
		"can_sync": bool(frappe.has_permission("Sales Order", "read", doc=sales_order)),
	}


@frappe.whitelist()
def sync_sales_order(sales_order: str) -> str:
	"""Button: queue this Sales Order for RePut."""
	frappe.has_permission("Sales Order", "read", doc=sales_order, throw=True)

	settings = frappe.get_cached_doc("Reput Settings")
	if not cint(settings.enabled):
		frappe.throw(_("The RePut integration is disabled in Reput Settings."))

	so = frappe.db.get_value(
		"Sales Order", sales_order, ["docstatus", "transaction_date", "per_delivered"], as_dict=True
	)
	if not so or so.docstatus != 1:
		frappe.throw(_("Only a submitted Sales Order can be synced to RePut."))

	if settings.backfill_from_date and getdate(so.transaction_date) < getdate(
		settings.backfill_from_date
	):
		frappe.throw(
			_("This order is dated {0}, before the RePut cut-off of {1}.").format(
				frappe.format(so.transaction_date, "Date"),
				frappe.format(settings.backfill_from_date, "Date"),
			)
		)

	from avanti_reput.sync import enqueue_sales_order

	enqueue_sales_order(sales_order)
	return _("Queued for RePut. It will appear in the Reput Order Register shortly.")
