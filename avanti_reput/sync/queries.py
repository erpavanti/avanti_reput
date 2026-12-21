# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Every read this app makes against ERPNext.

All of it is read-only, and all of it is aggregate SQL rather than get_doc in a
loop (plan.md section 5.8). Live volumes: ~18k SO items, 46k Work Orders, 68k
Job Cards, 770k Stock Entry Detail rows, 14k default BOMs.

Two facts about Avanti's data shape drive the joins here, both verified on live
on 19-Dec-2026:

1. Work Orders are raised per production stage, not per finished good. One
   Sales Order line had 63 Work Orders across `Cut-…` (WIP Cutting),
   `Sti-…` (WIP Stitching), `Fin-…` (WIP Finishing) and the `FG-…` item
   itself. Summing produced_qty over all of them would report several times
   the order quantity, so only the Work Orders that produce the line's own
   finished good count towards wo_qty / produced_qty (DP-033/034/073). The
   stage Work Orders still drive the manufacturing dates and the process list.
   This departs from plan.md 4.3 and Avanti confirmed it on 21-Dec-2026;
   see docs/Decisions.md.

2. `custom_hns_so_item_ref` is well filled - 96.9% of Work Orders, 98.4% of
   Job Cards - but only 71.8% of Stock Entry Detail rows, and an amended Sales
   Order renames its item rows, so some refs point at an SO Item that no
   longer exists. Every production query therefore falls back to
   `custom_hns_sales_order_ref` plus the stage items of this line's BOM tree.
"""

import frappe
from frappe.utils import cstr, flt

#: Stock Entry purpose that means "issued to production" (DP-037, DP-049…).
ISSUE_PURPOSE = "Material Transfer for Manufacture"

#: How deep to walk sub-assembly BOMs when collecting operations.
MAX_BOM_DEPTH = 6


def _has_field(doctype: str, fieldname: str) -> bool:
	"""Guard for fields that come from an optional app (india_compliance)."""
	try:
		return bool(frappe.get_meta(doctype).has_field(fieldname))
	except Exception:
		return False


# ---------------------------------------------------------------------------
# Sales Order lines
# ---------------------------------------------------------------------------
def get_so_item_context(so_items: list[str]) -> dict[str, dict]:
	"""The Sales Order / Sales Order Item fields both payloads are built from."""
	if not so_items:
		return {}

	rows = frappe.db.sql(
		"""
		SELECT
			soi.name                AS so_item,
			soi.parent              AS sales_order,
			soi.item_code, soi.item_name, soi.qty, soi.stock_uom, soi.uom,
			soi.delivered_qty, soi.delivery_date,
			soi.customer_item_code, soi.custom_buyer_item_code,
			soi.custom_type_of_packing, soi.custom_mc_pack, soi.custom_ic_pack,
			soi.custom_no_of_carton, soi.hns_site_location, soi.bom_no,
			so.transaction_date     AS so_date,
			so.po_no                AS buyer_po_no,
			so.po_date              AS buyer_po_date,
			so.customer, so.customer_name, so.company,
			so.status               AS so_status,
			so.docstatus            AS so_docstatus,
			so.per_delivered,
			-- The AVT code lives on Item, not on the order line (avt.py).
			-- LEFT, because a line must still build if its Item is gone.
			i.custom_old_item_code
		FROM `tabSales Order Item` soi
		INNER JOIN `tabSales Order` so ON so.name = soi.parent
		LEFT JOIN `tabItem` i ON i.name = soi.item_code
		WHERE soi.name IN %(so_items)s
		""",
		{"so_items": so_items},
		as_dict=True,
	)
	return {r.so_item: r for r in rows}


# ---------------------------------------------------------------------------
# Work Orders
# ---------------------------------------------------------------------------
def get_work_orders(so_item: str, sales_order: str | None = None) -> list[dict]:
	"""Submitted Work Orders for one Sales Order line.

	Matched on `custom_hns_so_item_ref`. When that returns nothing - the ref is
	blank, or the Sales Order was amended and the row was renamed - fall back
	to `custom_hns_sales_order_ref`.
	"""
	rows = frappe.db.sql(
		"""
		SELECT name, production_item, item_name, bom_no, qty, produced_qty,
			actual_start_date, actual_end_date, status,
			custom_hns_site_location AS site_location
		FROM `tabWork Order`
		WHERE docstatus = 1 AND custom_hns_so_item_ref = %(so_item)s
		ORDER BY creation
		""",
		{"so_item": so_item},
		as_dict=True,
	)
	if rows or not sales_order:
		return rows

	return frappe.db.sql(
		"""
		SELECT name, production_item, item_name, bom_no, qty, produced_qty,
			actual_start_date, actual_end_date, status,
			custom_hns_site_location AS site_location
		FROM `tabWork Order`
		WHERE docstatus = 1
			AND custom_hns_sales_order_ref = %(sales_order)s
			AND (custom_hns_so_item_ref IS NULL OR custom_hns_so_item_ref = '')
		ORDER BY creation
		""",
		{"sales_order": sales_order},
		as_dict=True,
	)


def split_work_orders(work_orders: list[dict], item_code: str) -> tuple[list[dict], list[dict]]:
	"""(finished-good Work Orders, stage Work Orders) for this line's item.

	Only the first group counts towards quantities - see this module's
	docstring.
	"""
	fg = [w for w in work_orders if w.get("production_item") == item_code]
	stage = [w for w in work_orders if w.get("production_item") != item_code]
	return fg, stage


# ---------------------------------------------------------------------------
# BOM
# ---------------------------------------------------------------------------
def get_bom_materials(bom_no: str) -> list[dict]:
	"""Raw material per piece from the exploded BOM.

	BOM Explosion Item flattens the WIP sub-assemblies (`Cut-…`, `Sti-…`,
	`Fin-…`) down to real raw materials, which is what RePut wants.

	DP-035/036/047/053/067/076/077/078/080/087/088/089/112.
	"""
	if not bom_no:
		return []

	return frappe.db.sql(
		"""
		SELECT
			bei.item_code, bei.item_name, bei.stock_uom AS uom,
			bei.qty_consumed_per_unit, bei.stock_qty,
			i.item_group, i.description
		FROM `tabBOM Explosion Item` bei
		LEFT JOIN `tabItem` i ON i.name = bei.item_code
		WHERE bei.parent = %(bom)s AND bei.parenttype = 'BOM'
		ORDER BY i.item_group, bei.item_code
		""",
		{"bom": bom_no},
		as_dict=True,
	)


def get_bom_operations(bom_no: str) -> list[dict]:
	"""BOM operations, walking sub-assembly BOMs too. DP-032."""
	if not bom_no:
		return []

	seen: set[str] = set()
	operations: list[dict] = []
	frontier = [bom_no]
	depth = 0

	while frontier and depth < MAX_BOM_DEPTH:
		batch = [b for b in frontier if b and b not in seen]
		seen.update(batch)
		if not batch:
			break

		operations.extend(
			frappe.db.sql(
				"""
				SELECT bo.parent AS bom_no, bo.idx AS sequence, bo.operation,
					bo.workstation, bo.time_in_mins
				FROM `tabBOM Operation` bo
				WHERE bo.parent IN %(boms)s AND bo.parenttype = 'BOM'
				ORDER BY bo.parent, bo.idx
				""",
				{"boms": batch},
				as_dict=True,
			)
		)

		frontier = frappe.db.sql_list(
			"""
			SELECT DISTINCT bi.bom_no
			FROM `tabBOM Item` bi
			WHERE bi.parent IN %(boms)s AND bi.parenttype = 'BOM'
				AND bi.bom_no IS NOT NULL AND bi.bom_no != ''
			""",
			{"boms": batch},
		)
		depth += 1

	return operations


def get_default_bom(item_code: str) -> str | None:
	return frappe.db.get_value(
		"BOM", {"item": item_code, "is_active": 1, "is_default": 1, "docstatus": 1}, "name"
	)


# ---------------------------------------------------------------------------
# Job Cards -> production by operation by month
# ---------------------------------------------------------------------------
def get_production_by_month(
	so_item: str, sales_order: str | None = None, stage_items: list[str] | None = None
) -> list[dict]:
	"""Job Card quantities per operation per month.

	DP-050/051/056/059/060/063/064/070/072/101/110/126/127/128.
	"""
	select = """
		SELECT
			jc.operation,
			DATE_FORMAT(jc.posting_date, '%%Y-%%m')      AS month,
			SUM(jc.for_quantity)                        AS input_qty,
			SUM(jc.total_completed_qty)                 AS completed_qty,
			SUM(jc.process_loss_qty)                    AS process_loss_qty,
			COUNT(DISTINCT jc.name)                     AS job_card_count,
			SUM(jc.total_time_in_mins)                  AS total_time_mins,
			COUNT(DISTINCT jc.posting_date)             AS working_days
		FROM `tabJob Card` jc
		WHERE jc.docstatus = 1
	"""
	tail = """
		GROUP BY jc.operation, DATE_FORMAT(jc.posting_date, '%%Y-%%m')
		ORDER BY 2, 1
	"""

	rows = frappe.db.sql(
		select + " AND jc.custom_hns_so_item_ref = %(so_item)s" + tail,
		{"so_item": so_item},
		as_dict=True,
	)
	if rows:
		return rows

	if sales_order and stage_items:
		return frappe.db.sql(
			select
			+ """ AND jc.custom_hns_sales_order_ref = %(sales_order)s
				AND jc.production_item IN %(stage_items)s"""
			+ tail,
			{"sales_order": sales_order, "stage_items": stage_items},
			as_dict=True,
		)
	return []


# ---------------------------------------------------------------------------
# Stock Entries -> material issued to production by month
# ---------------------------------------------------------------------------
def get_material_issues_by_month(
	so_item: str, sales_order: str | None = None, work_orders: list[str] | None = None
) -> list[dict]:
	"""Material issued to production, per item per month, in the UOM as stored.

	The sheet is explicit that thread and tape sit in mixed UOMs (Box / Cone /
	Meter / Pcs / Kg) and must not be converted here, so the grouping keys
	include the UOM.

	DP-037/048/049/052/054/058/062/069/071/103/104/105/106/108/109/113.
	"""
	select = """
		SELECT
			sed.item_code, sed.item_name,
			i.item_group,
			DATE_FORMAT(se.posting_date, '%%Y-%%m') AS month,
			SUM(sed.qty)                            AS qty,
			sed.uom
		FROM `tabStock Entry Detail` sed
		INNER JOIN `tabStock Entry` se ON se.name = sed.parent
		LEFT JOIN `tabItem` i ON i.name = sed.item_code
		WHERE se.docstatus = 1 AND se.purpose = %(purpose)s
	"""
	tail = """
		GROUP BY sed.item_code, sed.item_name, i.item_group,
			DATE_FORMAT(se.posting_date, '%%Y-%%m'), sed.uom
		ORDER BY 4, 1
	"""

	rows = frappe.db.sql(
		select + " AND sed.custom_hns_so_item_ref = %(so_item)s" + tail,
		{"so_item": so_item, "purpose": ISSUE_PURPOSE},
		as_dict=True,
	)
	if rows:
		return rows

	# 28% of Stock Entry Detail rows carry no so_item_ref. Those entries are
	# still reachable through the Work Order they were raised against.
	if work_orders:
		rows = frappe.db.sql(
			select + " AND se.work_order IN %(work_orders)s" + tail,
			{"work_orders": work_orders, "purpose": ISSUE_PURPOSE},
			as_dict=True,
		)
		if rows:
			return rows

	if sales_order:
		return frappe.db.sql(
			select
			+ """ AND sed.custom_hns_sales_order_ref = %(sales_order)s
				AND (sed.custom_hns_so_item_ref IS NULL OR sed.custom_hns_so_item_ref = '')"""
			+ tail,
			{"sales_order": sales_order, "purpose": ISSUE_PURPOSE},
			as_dict=True,
		)
	return []


# ---------------------------------------------------------------------------
# Suppliers
# ---------------------------------------------------------------------------
def get_last_suppliers(item_codes: list[str]) -> list[dict]:
	"""The most recent submitted Purchase Receipt per item, with its supplier.

	DP-026/084/085/091/092.
	"""
	if not item_codes:
		return []

	rows = frappe.db.sql(
		"""
		SELECT item_code, supplier, supplier_name, last_receipt_date
		FROM (
			SELECT
				pri.item_code,
				pr.supplier,
				pr.supplier_name,
				pr.posting_date AS last_receipt_date,
				ROW_NUMBER() OVER (
					PARTITION BY pri.item_code ORDER BY pr.posting_date DESC, pr.name DESC
				) AS rn
			FROM `tabPurchase Receipt Item` pri
			INNER JOIN `tabPurchase Receipt` pr ON pr.name = pri.parent
			WHERE pr.docstatus = 1 AND pri.item_code IN %(items)s
		) ranked
		WHERE rn = 1
		""",
		{"items": item_codes},
		as_dict=True,
	)

	suppliers = [r.supplier for r in rows if r.supplier]
	locations = get_supplier_locations(suppliers)
	for row in rows:
		row.update(locations.get(row.supplier) or {"city": None, "state": None, "country": None})
	return rows


def get_supplier_locations(suppliers: list[str]) -> dict[str, dict]:
	"""Primary address per supplier, via Dynamic Link. DP-085, DP-092."""
	if not suppliers:
		return {}

	rows = frappe.db.sql(
		"""
		SELECT dl.link_name AS supplier, a.city, a.state, a.country,
			a.is_primary_address
		FROM `tabDynamic Link` dl
		INNER JOIN `tabAddress` a ON a.name = dl.parent
		WHERE dl.parenttype = 'Address' AND dl.link_doctype = 'Supplier'
			AND dl.link_name IN %(suppliers)s
		ORDER BY dl.link_name, a.is_primary_address DESC, a.modified DESC
		""",
		{"suppliers": suppliers},
		as_dict=True,
	)

	out: dict[str, dict] = {}
	for row in rows:
		out.setdefault(
			row.supplier, {"city": row.city, "state": row.state, "country": row.country}
		)
	return out


# ---------------------------------------------------------------------------
# Delivery Notes
# ---------------------------------------------------------------------------
def get_dispatch(so_item: str) -> list[dict]:
	"""Deliveries against this order line. DP-141/142/143/146/147/149."""
	mode_column = (
		"dn.mode_of_transport" if _has_field("Delivery Note", "mode_of_transport") else "NULL"
	)

	rows = frappe.db.sql(
		f"""
		SELECT
			dni.parent AS delivery_note, dn.posting_date, dni.qty, dni.uom,
			{mode_column} AS mode_of_transport,
			dn.shipping_address_name
		FROM `tabDelivery Note Item` dni
		INNER JOIN `tabDelivery Note` dn ON dn.name = dni.parent
		WHERE dn.docstatus = 1 AND dni.so_detail = %(so_item)s
		ORDER BY dn.posting_date, dni.parent
		""",
		{"so_item": so_item},
		as_dict=True,
	)

	addresses = get_addresses([r.shipping_address_name for r in rows if r.shipping_address_name])
	for row in rows:
		address = addresses.get(row.shipping_address_name) or {}
		row["ship_to_city"] = address.get("city")
		row["ship_to_state"] = address.get("state")
		row["ship_to_country"] = address.get("country")
	return rows


def get_addresses(names: list[str]) -> dict[str, dict]:
	names = [n for n in set(names) if n]
	if not names:
		return {}

	rows = frappe.db.sql(
		"""
		SELECT name, address_line1, address_line2, city, state, pincode, country
		FROM `tabAddress`
		WHERE name IN %(names)s
		""",
		{"names": names},
		as_dict=True,
	)
	return {r.name: r for r in rows}


# ---------------------------------------------------------------------------
# Company / plant
# ---------------------------------------------------------------------------
def get_company_profile(company: str) -> dict:
	"""Legal name, country and plant addresses. DP-002/004/005/021/176/197."""
	if not company:
		return {}

	profile = (
		frappe.db.get_value("Company", company, ["company_name", "country"], as_dict=True) or {}
	)
	profile["plant_addresses"] = frappe.db.sql(
		"""
		SELECT a.name, a.address_title, a.address_line1, a.address_line2,
			a.city, a.state, a.pincode, a.country
		FROM `tabAddress` a
		INNER JOIN `tabDynamic Link` dl ON dl.parent = a.name AND dl.parenttype = 'Address'
		WHERE a.is_your_company_address = 1
			AND dl.link_doctype = 'Company' AND dl.link_name = %(company)s
		ORDER BY a.name
		""",
		{"company": company},
		as_dict=True,
	)
	return profile


# ---------------------------------------------------------------------------
# Item master
# ---------------------------------------------------------------------------
def get_items(item_codes: list[str]) -> dict[str, dict]:
	item_codes = [i for i in set(item_codes) if i]
	if not item_codes:
		return {}

	rows = frappe.db.sql(
		"""
		SELECT name, item_name, item_group, description, image, stock_uom,
			custom_hns_product_division, gst_hsn_code, country_of_origin,
			master_carton, inner_carton, custom_type_of_packing
		FROM `tabItem`
		WHERE name IN %(items)s
		""",
		{"items": item_codes},
		as_dict=True,
	)
	return {r.name: r for r in rows}
