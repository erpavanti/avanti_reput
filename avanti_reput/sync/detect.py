# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Which Sales Order lines does this run have to rebuild? (plan.md section 5.2)

Scope is decided in one place, `_scope_sql`, so the daily run, the backfill and
the Sales Order button all agree on what is in and what is out:

* dated on or after `Reput Settings.backfill_from_date` - the cut-off;
* with `only_open_orders` on, not yet fully delivered. A line already in the
  register stays in scope even once it is delivered, so its last delivery and
  the freeze still land; what is left out is lines that were already complete
  when the cut-off was set, and those are never picked up at all. Avanti
  confirmed that trade-off on 21-Dec-2026; see docs/Decisions.md;
* never `Frozen`.
"""

import frappe
from frappe.utils import cint


def _scope_sql(settings, extra_where: str = "") -> tuple[str, dict]:
	params = {"from_date": settings.backfill_from_date or "1970-01-01"}

	open_clause = ""
	if cint(settings.only_open_orders):
		open_clause = """
			AND (
				so.docstatus = 2
				OR soi.delivered_qty < soi.qty
				OR EXISTS (
					SELECT 1 FROM `tabReput Order Register` r WHERE r.so_item = soi.name
				)
			)
		"""

	sql = f"""
		SELECT soi.name
		FROM `tabSales Order Item` soi
		INNER JOIN `tabSales Order` so ON so.name = soi.parent
		WHERE so.docstatus IN (1, 2)
			AND so.transaction_date >= %(from_date)s
			{open_clause}
			AND NOT EXISTS (
				SELECT 1 FROM `tabReput Order Register` f
				WHERE f.so_item = soi.name AND f.record_status = 'Frozen'
			)
			{extra_where}
	"""
	return sql, params


def all_in_scope_so_items(settings) -> list[str]:
	"""Every line in scope. Used by Full Rebuild and Backfill."""
	sql, params = _scope_sql(settings)
	return frappe.db.sql_list(sql, params)


def so_items_of_sales_order(sales_order: str, settings) -> list[str]:
	"""The lines of one Sales Order, for the button on the Sales Order form."""
	sql, params = _scope_sql(settings, extra_where="AND soi.parent = %(sales_order)s")
	params["sales_order"] = sales_order
	return frappe.db.sql_list(sql, params)


def find_affected_so_items(watermark_from, watermark_to, settings) -> list[str]:
	"""Lines touched by anything that changed in (watermark_from, watermark_to]."""
	window = {"wm_from": watermark_from, "wm_to": watermark_to}
	candidates: set[str] = set()
	sales_orders: set[str] = set()

	# 1. The order itself.
	candidates.update(
		frappe.db.sql_list(
			"""
			SELECT soi.name FROM `tabSales Order Item` soi
			INNER JOIN `tabSales Order` so ON so.name = soi.parent
			WHERE so.modified > %(wm_from)s AND so.modified <= %(wm_to)s
			""",
			window,
		)
	)
	candidates.update(
		frappe.db.sql_list(
			"""
			SELECT name FROM `tabSales Order Item`
			WHERE modified > %(wm_from)s AND modified <= %(wm_to)s
			""",
			window,
		)
	)

	# 2. Production and stock documents, by their HNS refs.
	for table, so_item_ref, so_ref in (
		("tabWork Order", "custom_hns_so_item_ref", "custom_hns_sales_order_ref"),
		("tabJob Card", "custom_hns_so_item_ref", "custom_hns_sales_order_ref"),
	):
		rows = frappe.db.sql(
			f"""
			SELECT `{so_item_ref}` AS so_item, `{so_ref}` AS sales_order
			FROM `{table}`
			WHERE modified > %(wm_from)s AND modified <= %(wm_to)s
			""",
			window,
			as_dict=True,
		)
		candidates.update(r.so_item for r in rows if r.so_item)
		sales_orders.update(r.sales_order for r in rows if r.sales_order)

	stock_rows = frappe.db.sql(
		"""
		SELECT sed.custom_hns_so_item_ref AS so_item,
			sed.custom_hns_sales_order_ref AS sales_order
		FROM `tabStock Entry Detail` sed
		INNER JOIN `tabStock Entry` se ON se.name = sed.parent
		WHERE se.modified > %(wm_from)s AND se.modified <= %(wm_to)s
		""",
		window,
		as_dict=True,
	)
	candidates.update(r.so_item for r in stock_rows if r.so_item)
	sales_orders.update(r.sales_order for r in stock_rows if r.sales_order)

	# 3. Deliveries.
	candidates.update(
		frappe.db.sql_list(
			"""
			SELECT dni.so_detail
			FROM `tabDelivery Note Item` dni
			INNER JOIN `tabDelivery Note` dn ON dn.name = dni.parent
			WHERE dn.modified > %(wm_from)s AND dn.modified <= %(wm_to)s
				AND dni.so_detail IS NOT NULL AND dni.so_detail != ''
			""",
			window,
		)
	)

	# 4. A changed BOM rebuilds every line that was built from it.
	candidates.update(
		frappe.db.sql_list(
			"""
			SELECT sd.so_item
			FROM `tabReput Style Data` sd
			INNER JOIN `tabBOM` b ON b.name = sd.bom_no
			WHERE b.modified > %(wm_from)s AND b.modified <= %(wm_to)s
			""",
			window,
		)
	)

	# 5. A changed Item master, but only for items we already serve.
	candidates.update(
		frappe.db.sql_list(
			"""
			SELECT r.so_item
			FROM `tabReput Order Register` r
			INNER JOIN `tabItem` i ON i.name = r.item_code
			WHERE i.modified > %(wm_from)s AND i.modified <= %(wm_to)s
			""",
			window,
		)
	)

	# An amended Sales Order renames its item rows, so a production document's
	# so_item_ref can point at a line that no longer exists. Pull in the
	# order's current lines as well.
	if sales_orders:
		candidates.update(
			frappe.db.sql_list(
				"""
				SELECT name FROM `tabSales Order Item` WHERE parent IN %(sales_orders)s
				""",
				{"sales_orders": list(sales_orders)},
			)
		)

	candidates.discard(None)
	if not candidates:
		return []

	# Everything above is a candidate. Scope decides what actually gets built.
	sql, params = _scope_sql(settings, extra_where="AND soi.name IN %(candidates)s")
	params["candidates"] = list(candidates)
	return frappe.db.sql_list(sql, params)
