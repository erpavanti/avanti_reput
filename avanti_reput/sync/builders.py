# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Payload builders and the per-item write (plan.md sections 5, 6.1, 6.2, 8).

`build_style_payload()` returns the exact API-2 JSON for one Sales Order line.
The same function is used for hashing, for storing and for the on-request
refresh, so what we store and what we serve can never drift apart.

Fields we have no data for are `None`, never dropped, so RePut's mapping stays
stable (plan.md section 6.2).
"""

import json

import frappe
from frappe.utils import cstr, flt, get_url, getdate, now_datetime

from avanti_reput.sync import parse, queries
from avanti_reput.sync.hashing import data_hash
from avanti_reput.utils.avt import get_avt_code

OUTCOME_RANK = {"unchanged": 0, "frozen": 1, "updated": 2, "created": 3}


# ---------------------------------------------------------------------------
# API 1 payload
# ---------------------------------------------------------------------------
def build_register_payload(ctx: dict, avt_code: str, site_location: str | None) -> dict:
	"""One Sales Order line, as API 1 sends it."""
	return {
		"sales_order": ctx.get("sales_order"),
		"so_item_id": ctx.get("so_item"),
		"so_date": _date(ctx.get("so_date")),
		"delivery_date": _date(ctx.get("delivery_date")),
		"buyer": {"code": ctx.get("customer"), "name": ctx.get("customer_name")},  # DP-017
		"buyer_po_no": ctx.get("buyer_po_no"),  # DP-023
		"buyer_po_date": _date(ctx.get("buyer_po_date")),
		"avt_code": avt_code,  # DP-010
		"item_code": ctx.get("item_code"),
		"item_name": ctx.get("item_name"),  # DP-022
		"customer_item_code": ctx.get("customer_item_code")
		or ctx.get("custom_buyer_item_code"),  # DP-010
		"qty": flt(ctx.get("qty")),  # DP-024
		"uom": ctx.get("stock_uom") or ctx.get("uom"),
		"site_location": site_location,  # DP-027
	}


# ---------------------------------------------------------------------------
# API 2 payload
# ---------------------------------------------------------------------------
def build_style_payload(so_item: str, ctx: dict | None = None) -> dict | None:
	"""The full style record for one Sales Order line, exactly as API 2 sends it."""
	if ctx is None:
		ctx = queries.get_so_item_context([so_item]).get(so_item)
	if not ctx:
		return None

	item_code = ctx.get("item_code")
	sales_order = ctx.get("sales_order")
	avt_code = get_avt_code(ctx)

	work_orders = queries.get_work_orders(so_item, sales_order)
	fg_wos, stage_wos = queries.split_work_orders(work_orders, item_code)

	bom_no, bom_source = _pick_bom(fg_wos, ctx, item_code)
	item_master = queries.get_items([item_code]).get(item_code) or {}
	company = queries.get_company_profile(ctx.get("company"))

	materials = _materials(bom_no)
	processes = _processes(bom_no)
	production = _production(so_item, sales_order, work_orders)
	issues = _material_issues(so_item, sales_order, work_orders)
	suppliers = _suppliers(materials, issues)
	dispatch = _dispatch(so_item)

	site_location = _site_location(work_orders, ctx)
	plant = company.get("plant_addresses") or []

	return {
		"record_id": None,  # filled in by the API
		"avt_code": avt_code,
		"updated_at": None,  # filled in by the API
		"change_type": None,  # filled in by the API
		"record_status": "active",
		"data_as_of": None,  # filled in at write time
		"stale": False,
		"production_status": _production_status(work_orders, fg_wos),
		"order": {
			"sales_order": sales_order,
			"so_item_id": so_item,
			"buyer_po_no": ctx.get("buyer_po_no"),  # DP-023
			"buyer": ctx.get("customer_name") or ctx.get("customer"),  # DP-017
			"order_qty": flt(ctx.get("qty")),  # DP-024/075
			"uom": ctx.get("stock_uom") or ctx.get("uom"),
			"delivery_date": _date(ctx.get("delivery_date")),
		},
		"product": {
			"item_code": item_code,
			"item_name": ctx.get("item_name") or item_master.get("item_name"),  # DP-022
			"description": item_master.get("description"),  # DP-013
			"item_group": item_master.get("item_group"),  # DP-008/011
			"product_division": item_master.get("custom_hns_product_division"),  # DP-009
			"image_url": _absolute(item_master.get("image")),  # DP-012
			"hsn_code": item_master.get("gst_hsn_code"),
			"country_of_origin": item_master.get("country_of_origin"),
			"type_of_packing": ctx.get("custom_type_of_packing")
			or item_master.get("custom_type_of_packing"),  # DP-081
			"master_carton_qty": _float_or_none(
				ctx.get("custom_mc_pack") or item_master.get("master_carton")
			),  # DP-082
			"inner_carton_qty": _float_or_none(
				ctx.get("custom_ic_pack") or item_master.get("inner_carton")
			),  # DP-082
			"no_of_cartons": _float_or_none(ctx.get("custom_no_of_carton")),  # DP-111
		},
		"manufacturer": {
			"legal_name": company.get("company_name"),  # DP-021
			"country": company.get("country"),  # DP-005/176
			"site_location": site_location,  # DP-027
			"plant_address": _address(plant[0]) if plant else None,  # DP-002/004/197
			"plant_addresses": [_address(a) for a in plant],
		},
		"manufacturing": {
			"bom_no": bom_no,
			"bom_source": bom_source,
			"wo_qty": _sum(fg_wos, "qty"),  # DP-073/075
			"produced_qty": _sum(fg_wos, "produced_qty"),  # DP-033/034
			"start_date": _date(_min(work_orders, "actual_start_date")),  # DP-025
			"end_date": _date(_max(work_orders, "actual_end_date")),  # DP-025
		},
		"delivery": {
			# From the order line, which ERPNext maintains, not from summing
			# the dispatch rows below. Avanti confirmed 21-Dec-2026: it is the
			# figure their own reports use. docs/Decisions.md.
			"delivered_qty": flt(ctx.get("delivered_qty")),  # DP-146/147
			"last_delivery_date": _date(dispatch[-1]["date"]) if dispatch else None,
		},
		"materials_per_piece": materials,
		"processes": processes,
		"production": production,
		"material_issues": issues,
		"suppliers": suppliers,
		"dispatch": dispatch,
	}


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------
def _pick_bom(fg_wos, ctx, item_code):
	"""The BOM the materials come from, and where we got it."""
	for wo in reversed(fg_wos):
		if wo.get("bom_no"):
			return wo["bom_no"], "Work Order"

	if ctx.get("bom_no"):
		return ctx["bom_no"], "Default BOM"

	default_bom = queries.get_default_bom(item_code)
	return (default_bom, "Default BOM") if default_bom else (None, None)


def _materials(bom_no):
	rows = []
	for row in queries.get_bom_materials(bom_no):
		category = parse.material_category(row.get("item_group"))
		gsm_min, gsm_max = parse.parse_gsm(row.get("item_name"))
		rows.append(
			{
				"item_code": row.get("item_code"),
				"item_name": row.get("item_name"),
				"item_group": row.get("item_group"),
				"category": category,  # DP-036
				"sub_category": parse.sub_category(row.get("item_name"), category),
				"qty_per_piece": flt(row.get("qty_consumed_per_unit"), 9),  # DP-076/077/089
				"uom": row.get("uom"),
				"composition_text": parse.composition(row.get("item_name"), category),  # DP-067/080
				"gsm_min": gsm_min,  # DP-078
				"gsm_max": gsm_max,
				"description": row.get("description"),  # DP-047/112
			}
		)
	return rows


def _processes(bom_no):
	return [
		{
			"sequence": row.get("sequence"),
			"operation": row.get("operation"),  # DP-032
			"workstation": row.get("workstation"),
			"time_in_mins": _float_or_none(row.get("time_in_mins")),
			"bom_no": row.get("bom_no"),
		}
		for row in queries.get_bom_operations(bom_no)
	]


def _production(so_item, sales_order, work_orders):
	stage_items = sorted({w.get("production_item") for w in work_orders if w.get("production_item")})
	return [
		{
			"operation": row.get("operation"),
			"month": row.get("month"),
			"input_qty": flt(row.get("input_qty")),  # DP-059/063
			"completed_qty": flt(row.get("completed_qty")),  # DP-050/051/060/064/101/110
			"process_loss_qty": flt(row.get("process_loss_qty")),
			"job_cards": int(row.get("job_card_count") or 0),
			"time_mins": flt(row.get("total_time_mins")),  # DP-126
			"working_days": int(row.get("working_days") or 0),  # DP-127
		}
		for row in queries.get_production_by_month(so_item, sales_order, stage_items)
	]


def _material_issues(so_item, sales_order, work_orders):
	wo_names = [w["name"] for w in work_orders]
	rows = []
	for row in queries.get_material_issues_by_month(so_item, sales_order, wo_names):
		category = parse.material_category(row.get("item_group"))
		rows.append(
			{
				"item_code": row.get("item_code"),
				"item_name": row.get("item_name"),
				"category": category,
				"sub_category": parse.sub_category(row.get("item_name"), category),
				"month": row.get("month"),
				"qty": flt(row.get("qty")),  # UOM as stored - never converted
				"uom": row.get("uom"),
			}
		)
	return rows


def _suppliers(materials, issues):
	item_codes = sorted(
		{m["item_code"] for m in materials if m.get("item_code")}
		| {i["item_code"] for i in issues if i.get("item_code")}
	)
	return [
		{
			"item_code": row.get("item_code"),
			"supplier": row.get("supplier"),  # DP-026/084/091
			"supplier_name": row.get("supplier_name"),
			"city": row.get("city"),  # DP-085/092
			"state": row.get("state"),
			"country": row.get("country"),
			"last_receipt_date": _date(row.get("last_receipt_date")),
		}
		for row in queries.get_last_suppliers(item_codes)
	]


def _dispatch(so_item):
	return [
		{
			"delivery_note": row.get("delivery_note"),
			"date": _date(row.get("posting_date")),
			"qty": flt(row.get("qty")),  # DP-147
			"uom": row.get("uom"),
			"mode_of_transport": row.get("mode_of_transport"),  # DP-141
			"ship_to_city": row.get("ship_to_city"),  # DP-143
			"ship_to_state": row.get("ship_to_state"),
			"ship_to_country": row.get("ship_to_country"),
		}
		for row in queries.get_dispatch(so_item)
	]


def _production_status(work_orders, fg_wos):
	if not work_orders:
		return "Not Started"
	if fg_wos and all(w.get("status") in ("Completed", "Closed") for w in fg_wos):
		return "Completed"
	return "In Progress"


def _site_location(work_orders, ctx):
	"""DP-027. The first Work Order that names one, else the order line's own."""
	for wo in work_orders:
		if wo.get("site_location"):
			return wo["site_location"]
	return ctx.get("hns_site_location")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _date(value):
	if not value:
		return None
	return cstr(value)[:10]


def _absolute(path):
	return get_url(path) if path else None


def _float_or_none(value):
	return flt(value) if value not in (None, "") else None


def _positive_or_none(value):
	"""0 from a Float column means the value was never parsed."""
	return flt(value) if flt(value) else None


def _sum(rows, field):
	return flt(sum(flt(r.get(field)) for r in rows)) if rows else 0.0


def _min(rows, field):
	values = [r.get(field) for r in rows if r.get(field)]
	return min(values) if values else None


def _max(rows, field):
	values = [r.get(field) for r in rows if r.get(field)]
	return max(values) if values else None


def _address(row):
	if not row:
		return None
	return {
		"line1": row.get("address_line1"),
		"line2": row.get("address_line2"),
		"city": row.get("city"),
		"state": row.get("state"),
		"pincode": row.get("pincode"),
		"country": row.get("country"),
	}


# ---------------------------------------------------------------------------
# Writing the two records (plan.md section 5.3)
# ---------------------------------------------------------------------------
def sync_so_item(so_item: str, settings=None) -> str:
	"""Build both records for one Sales Order line and write what changed.

	Returns "created", "updated", "unchanged" or "frozen".

	`updated_at` is stamped at write time, never at job start time, so a row
	written by a running sync always sorts after `sync_running_since` and is
	picked up by RePut's next call rather than lost (plan.md section 6.0).
	"""
	settings = settings or frappe.get_cached_doc("Reput Settings")

	ctx = queries.get_so_item_context([so_item]).get(so_item)
	if not ctx or ctx.get("so_docstatus") == 2:
		# Cancelled, or the line was dropped by an amendment.
		return _cancel(so_item)

	avt_code = get_avt_code(ctx)
	style_payload = build_style_payload(so_item, ctx)
	site_location = style_payload["manufacturer"]["site_location"]
	register_payload = build_register_payload(ctx, avt_code, site_location)

	style_outcome, style_name = _upsert_style(so_item, ctx, avt_code, style_payload)
	register_outcome = _upsert_register(
		so_item, ctx, avt_code, site_location, register_payload, style_name
	)

	outcome = max((style_outcome, register_outcome), key=lambda o: OUTCOME_RANK[o])

	if _freeze_if_done(so_item, ctx, settings, style_name):
		return "frozen"
	return outcome


def _upsert_register(so_item, ctx, avt_code, site_location, payload, style_name):
	digest = data_hash(payload)
	existing = frappe.db.get_value(
		"Reput Order Register",
		{"so_item": so_item},
		["name", "data_hash", "record_status"],
		as_dict=True,
	)

	values = {
		"sales_order": ctx.get("sales_order"),
		"so_item": so_item,
		"so_date": ctx.get("so_date"),
		"delivery_date": ctx.get("delivery_date"),
		"customer": ctx.get("customer"),
		"customer_name": ctx.get("customer_name"),
		"buyer_po_no": ctx.get("buyer_po_no"),
		"buyer_po_date": ctx.get("buyer_po_date"),
		"item_code": ctx.get("item_code"),
		"item_name": ctx.get("item_name"),
		"avt_code": avt_code,
		"customer_item_code": payload.get("customer_item_code"),
		"qty": flt(ctx.get("qty")),
		"uom": payload.get("uom"),
		"site_location": site_location,
		"style_data": style_name,
		"record_status": "Active",
		"data_hash": digest,
	}

	if not existing:
		doc = frappe.get_doc({"doctype": "Reput Order Register", **values})
		doc.updated_at = now_datetime()
		doc.share_state = "Not Shared"
		doc.insert(ignore_permissions=True)
		return "created"

	if existing.data_hash == digest and existing.record_status == "Active":
		return "unchanged"

	doc = frappe.get_doc("Reput Order Register", existing.name)
	doc.update(values)
	doc.updated_at = now_datetime()
	doc.share_state = _share_state(doc)
	doc.save(ignore_permissions=True)
	return "updated"


def _upsert_style(so_item, ctx, avt_code, payload):
	digest = data_hash(payload)
	existing = frappe.db.get_value(
		"Reput Style Data",
		{"so_item": so_item},
		["name", "data_hash", "record_status"],
		as_dict=True,
	)
	now = now_datetime()

	if existing and existing.data_hash == digest and existing.record_status == "Active":
		# Nothing changed. Move data_as_of only, without touching updated_at,
		# rewriting children, or creating a Version.
		frappe.db.set_value(
			"Reput Style Data", existing.name, "data_as_of", now, update_modified=False
		)
		return "unchanged", existing.name

	doc = (
		frappe.get_doc("Reput Style Data", existing.name)
		if existing
		else frappe.new_doc("Reput Style Data")
	)

	product = payload["product"]
	manufacturer = payload["manufacturer"]
	manufacturing = payload["manufacturing"]
	delivery = payload["delivery"]

	doc.update(
		{
			"avt_code": avt_code,
			"item_code": ctx.get("item_code"),
			"item_name": product.get("item_name"),
			"sales_order": ctx.get("sales_order"),
			"so_item": so_item,
			"buyer_po_no": ctx.get("buyer_po_no"),
			"customer": ctx.get("customer"),
			"item_group": product.get("item_group"),
			"product_division": product.get("product_division"),
			"description": product.get("description"),
			"image_url": product.get("image_url"),
			"hsn_code": product.get("hsn_code"),
			"country_of_origin": product.get("country_of_origin"),
			"type_of_packing": product.get("type_of_packing"),
			"master_carton_qty": product.get("master_carton_qty"),
			"inner_carton_qty": product.get("inner_carton_qty"),
			"no_of_cartons": product.get("no_of_cartons"),
			"order_qty": payload["order"].get("order_qty"),
			"uom": payload["order"].get("uom"),
			"delivery_date": payload["order"].get("delivery_date"),
			"manufacturer_legal_name": manufacturer.get("legal_name"),
			"manufacturer_country": manufacturer.get("country"),
			"site_location": manufacturer.get("site_location"),
			"plant_addresses": json.dumps(manufacturer.get("plant_addresses") or [], default=str),
			"bom_no": manufacturing.get("bom_no"),
			"bom_source": manufacturing.get("bom_source"),
			"wo_qty": manufacturing.get("wo_qty"),
			"produced_qty": manufacturing.get("produced_qty"),
			"manufacturing_start": manufacturing.get("start_date"),
			"manufacturing_end": manufacturing.get("end_date"),
			"production_status": payload.get("production_status"),
			"delivered_qty": delivery.get("delivered_qty"),
			"last_delivery_date": delivery.get("last_delivery_date"),
			"record_status": "Active",
			"data_as_of": now,
			"data_hash": digest,
		}
	)

	_set_children(doc, payload)

	doc.updated_at = now
	if existing:
		doc.share_state = _share_state(doc)
		doc.save(ignore_permissions=True)
		return "updated", doc.name

	doc.share_state = "Not Shared"
	doc.insert(ignore_permissions=True)
	return "created", doc.name


def _set_children(doc, payload):
	doc.set(
		"materials",
		[
			{
				"item_code": r["item_code"],
				"item_name": r["item_name"],
				"item_group": r["item_group"],
				"material_category": r["category"],
				"sub_category": r["sub_category"],
				"qty_per_piece": r["qty_per_piece"],
				"uom": r["uom"],
				"composition_text": r["composition_text"],
				"gsm_min": r["gsm_min"],
				"gsm_max": r["gsm_max"],
				"description": r["description"],
			}
			for r in payload["materials_per_piece"]
		],
	)
	doc.set(
		"processes",
		[
			{
				"sequence": r["sequence"],
				"operation": r["operation"],
				"workstation": r["workstation"],
				"time_in_mins": r["time_in_mins"],
				"bom_no": r["bom_no"],
			}
			for r in payload["processes"]
		],
	)
	doc.set(
		"production",
		[
			{
				"operation": r["operation"],
				"month": r["month"],
				"input_qty": r["input_qty"],
				"completed_qty": r["completed_qty"],
				"process_loss_qty": r["process_loss_qty"],
				"job_card_count": r["job_cards"],
				"total_time_mins": r["time_mins"],
				"working_days": r["working_days"],
			}
			for r in payload["production"]
		],
	)
	doc.set(
		"material_issues",
		[
			{
				"item_code": r["item_code"],
				"item_name": r["item_name"],
				"material_category": r["category"],
				"sub_category": r["sub_category"],
				"month": r["month"],
				"qty": r["qty"],
				"uom": r["uom"],
			}
			for r in payload["material_issues"]
		],
	)
	doc.set(
		"suppliers",
		[
			{
				"item_code": r["item_code"],
				"supplier": r["supplier"],
				"supplier_name": r["supplier_name"],
				"city": r["city"],
				"state": r["state"],
				"country": r["country"],
				"last_receipt_date": r["last_receipt_date"],
			}
			for r in payload["suppliers"]
		],
	)
	doc.set(
		"dispatch",
		[
			{
				"delivery_note": r["delivery_note"],
				"posting_date": r["date"],
				"qty": r["qty"],
				"uom": r["uom"],
				"mode_of_transport": r["mode_of_transport"],
				"ship_to_city": r["ship_to_city"],
				"ship_to_state": r["ship_to_state"],
				"ship_to_country": r["ship_to_country"],
			}
			for r in payload["dispatch"]
		],
	)


def _share_state(doc):
	"""plan.md section 9. Monitoring only - it never drives either API."""
	if not doc.get("last_shared_updated_at"):
		return "Not Shared"
	if doc.get("updated_at") and doc.updated_at > doc.last_shared_updated_at:
		return "Changed After Share"
	return "Shared"


def _cancel(so_item) -> str:
	"""plan.md section 5.4. Never delete: RePut must see the cancellation."""
	changed = False
	now = now_datetime()

	for doctype in ("Reput Order Register", "Reput Style Data"):
		row = frappe.db.get_value(
			doctype, {"so_item": so_item}, ["name", "record_status"], as_dict=True
		)
		if not row or row.record_status == "Cancelled":
			continue
		frappe.db.set_value(
			doctype,
			row.name,
			{"record_status": "Cancelled", "updated_at": now},
			update_modified=False,
		)
		changed = True

	return "updated" if changed else "unchanged"


def _freeze_if_done(so_item, ctx, settings, style_name) -> bool:
	"""plan.md section 5.5. Frozen records are still served, just not rebuilt."""
	freeze_after = int(settings.freeze_after_days or 30)
	fully_delivered = flt(ctx.get("per_delivered")) >= 100 or ctx.get("so_status") in (
		"Closed",
		"Completed",
	)
	if not fully_delivered:
		return False

	last_delivery = frappe.db.get_value(
		"Reput Style Data", style_name, "last_delivery_date"
	)
	if not last_delivery:
		return False

	from frappe.utils import date_diff

	if date_diff(getdate(), getdate(last_delivery)) <= freeze_after:
		return False

	for doctype in ("Reput Order Register", "Reput Style Data"):
		name = frappe.db.get_value(doctype, {"so_item": so_item}, "name")
		if name:
			# No updated_at bump: freezing is not a data change.
			frappe.db.set_value(
				doctype, name, "record_status", "Frozen", update_modified=False
			)
	return True


# ---------------------------------------------------------------------------
# Serving: stored record -> API 2 payload
# ---------------------------------------------------------------------------
def style_record_to_payload(doc, stale: bool = False) -> dict:
	"""Turn a stored Reput Style Data record back into the API-2 shape.

	The APIs read only the register tables (plan.md sections 1 and 7), never
	live ERPNext tables, so this is the serving path. It mirrors
	build_style_payload() section for section.
	"""
	from avanti_reput.utils.dt import to_iso

	try:
		plant_addresses = json.loads(doc.plant_addresses or "[]")
	except ValueError:
		plant_addresses = []

	return {
		"record_id": doc.name,
		"avt_code": doc.avt_code,
		"updated_at": to_iso(doc.updated_at),
		"change_type": None,  # set by the API from the share register
		"record_status": (doc.record_status or "Active").lower(),
		"data_as_of": to_iso(doc.data_as_of),
		"stale": bool(stale),
		"production_status": doc.production_status,
		"order": {
			"sales_order": doc.sales_order,
			"so_item_id": doc.so_item,
			"buyer_po_no": doc.buyer_po_no,
			"buyer": doc.customer,
			"order_qty": _float_or_none(doc.order_qty),
			"uom": doc.uom,
			"delivery_date": _date(doc.delivery_date),
		},
		"product": {
			"item_code": doc.item_code,
			"item_name": doc.item_name,
			"description": doc.description,
			"item_group": doc.item_group,
			"product_division": doc.product_division,
			"image_url": doc.image_url,
			"hsn_code": doc.hsn_code,
			"country_of_origin": doc.country_of_origin,
			"type_of_packing": doc.type_of_packing,
			"master_carton_qty": _float_or_none(doc.master_carton_qty),
			"inner_carton_qty": _float_or_none(doc.inner_carton_qty),
			"no_of_cartons": _float_or_none(doc.no_of_cartons),
		},
		"manufacturer": {
			"legal_name": doc.manufacturer_legal_name,
			"country": doc.manufacturer_country,
			"site_location": doc.site_location,
			"plant_address": plant_addresses[0] if plant_addresses else None,
			"plant_addresses": plant_addresses,
		},
		"manufacturing": {
			"bom_no": doc.bom_no,
			"bom_source": doc.bom_source or None,
			"wo_qty": _float_or_none(doc.wo_qty),
			"produced_qty": _float_or_none(doc.produced_qty),
			"start_date": _date(doc.manufacturing_start),
			"end_date": _date(doc.manufacturing_end),
		},
		"delivery": {
			"delivered_qty": _float_or_none(doc.delivered_qty),
			"last_delivery_date": _date(doc.last_delivery_date),
		},
		"materials_per_piece": [
			{
				"item_code": r.item_code,
				"item_name": r.item_name,
				"item_group": r.item_group,
				"category": r.material_category,
				"sub_category": r.sub_category,
				"qty_per_piece": _float_or_none(r.qty_per_piece),
				"uom": r.uom,
				"composition_text": r.composition_text,
				# A Float column stores a missing GSM as 0. Nothing weighs
				# 0 g/m2, so 0 means "not in the item name" and must be sent
				# as null, never as a number (plan.md section 6.2).
				"gsm_min": _positive_or_none(r.gsm_min),
				"gsm_max": _positive_or_none(r.gsm_max),
				"description": r.description,
			}
			for r in doc.materials
		],
		"processes": [
			{
				"sequence": r.sequence,
				"operation": r.operation,
				"workstation": r.workstation,
				"time_in_mins": _float_or_none(r.time_in_mins),
				"bom_no": r.bom_no,
			}
			for r in doc.processes
		],
		"production": [
			{
				"operation": r.operation,
				"month": r.month,
				"input_qty": _float_or_none(r.input_qty),
				"completed_qty": _float_or_none(r.completed_qty),
				"process_loss_qty": _float_or_none(r.process_loss_qty),
				"job_cards": r.job_card_count,
				"time_mins": _float_or_none(r.total_time_mins),
				"working_days": r.working_days,
			}
			for r in doc.production
		],
		"material_issues": [
			{
				"item_code": r.item_code,
				"item_name": r.item_name,
				"category": r.material_category,
				"sub_category": r.sub_category,
				"month": r.month,
				"qty": _float_or_none(r.qty),
				"uom": r.uom,
			}
			for r in doc.material_issues
		],
		"suppliers": [
			{
				"item_code": r.item_code,
				"supplier": r.supplier,
				"supplier_name": r.supplier_name,
				"city": r.city,
				"state": r.state,
				"country": r.country,
				"last_receipt_date": _date(r.last_receipt_date),
			}
			for r in doc.suppliers
		],
		"dispatch": [
			{
				"delivery_note": r.delivery_note,
				"date": _date(r.posting_date),
				"qty": _float_or_none(r.qty),
				"uom": r.uom,
				"mode_of_transport": r.mode_of_transport,
				"ship_to_city": r.ship_to_city,
				"ship_to_state": r.ship_to_state,
				"ship_to_country": r.ship_to_country,
			}
			for r in doc.dispatch
		],
	}
