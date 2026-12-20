# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""The two endpoints RePut pulls from (plan.md section 6).

    GET  /api/method/avanti_reput.api.v1.get_changed_orders
    POST /api/method/avanti_reput.api.v1.get_changed_style_details

Both are timestamp-based "changed since" pulls with keyset cursor paging.
Neither reads a live ERPNext table: they query only this app's two register
doctypes, which the sync job fills.

Calls are read-only and idempotent. They never change what the next call
returns - they only write the API log and the share register.
"""

import base64
import binascii
import json
import time
from datetime import datetime, timedelta

import frappe
from frappe.rate_limiter import rate_limit
from frappe.utils import cint, get_datetime, now_datetime

from avanti_reput.api.logging import ApiCall, client_ip
from avanti_reput.sync import builders
from avanti_reput.utils.dt import EPOCH, from_iso, to_iso

ROLE = "Reput API"

#: plan.md section 6.0 - the high-water mark trails "now" far enough to cover
#: writes that are not committed yet.
HWM_LAG_SECONDS = 5

DEFAULT_PAGE_SIZE_ORDERS = 200
DEFAULT_PAGE_SIZE_STYLES = 50

#: Mode B is not paged. More matches than this and RePut must narrow it down.
#:
#: 50 was set when the AVT code was the item code, one record per order line.
#: It is a style code now (avt.py), so one code covers every colour and size:
#: WA05 alone is 35 finished-good items on live, each with its own order lines.
#: A cap that one ordinary style blows through is not a guard, it is an outage.
#: These records are large - roughly 9 KB each - so the cap still matters;
#: Mode B is for ad-hoc lookups, and Mode A is the way to read in bulk.
MAX_AVT_LOOKUP = 200

#: On-request refresh gives up rather than hold the connection (plan.md 5).
REFRESH_BUDGET_SECONDS = 20

ORDER_DOCTYPE = "Reput Order Register"
STYLE_DOCTYPE = "Reput Style Data"


class ReputApiError(Exception):
	def __init__(self, status: int, code: str, message: str):
		self.status = status
		self.code = code
		self.message = message
		super().__init__(message)


# ---------------------------------------------------------------------------
# API 1
# ---------------------------------------------------------------------------
@frappe.whitelist(allow_guest=True, methods=["GET"])
@rate_limit(limit=120, seconds=60)
def get_changed_orders(since=None, cursor=None, page_size=None):
	"""Sales Order lines new, changed or cancelled after `since`. DP-010/023/024."""
	with ApiCall("get_changed_orders") as call:
		try:
			settings = _guard(call)
			limit = _page_size(page_size, DEFAULT_PAGE_SIZE_ORDERS, _max_page_size(settings))
			rows, has_more, since_dt, hwm, next_cursor = _page(
				ORDER_DOCTYPE, since, cursor, limit, call
			)

			data, meta = [], []
			for row in rows:
				change_type = _change_type(row)
				data.append(
					{
						"record_id": row.name,
						"updated_at": to_iso(row.updated_at),
						"change_type": change_type,
						"record_status": (row.record_status or "Active").lower(),
						"sales_order": row.sales_order,
						"so_item_id": row.so_item,
						"so_date": _d(row.so_date),
						"delivery_date": _d(row.delivery_date),
						"buyer": {"code": row.customer, "name": row.customer_name},
						"buyer_po_no": row.buyer_po_no,
						"buyer_po_date": _d(row.buyer_po_date),
						"avt_code": row.avt_code,
						"item_code": row.item_code,
						"item_name": row.item_name,
						"customer_item_code": row.customer_item_code,
						"qty": row.qty,
						"uom": row.uom,
					}
				)
				meta.append(_meta(row, change_type))

			call.set_records(meta, ORDER_DOCTYPE)
			return call.respond(
				_envelope(since_dt, hwm, data, has_more, next_cursor)
			)

		except ReputApiError as exc:
			return call.fail(exc.status, exc.code, exc.message)
		except Exception:
			return call.fail(
				500, "SERVER_ERROR", "Unexpected error.", frappe.get_traceback()
			)


# ---------------------------------------------------------------------------
# API 2
# ---------------------------------------------------------------------------
@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=120, seconds=60)
def get_changed_style_details(**kwargs):
	"""Full style detail: Mode A "changed since", Mode B lookup by AVT code."""
	with ApiCall("get_changed_style_details") as call:
		try:
			settings = _guard(call)
			body = _body(kwargs)

			if body.get("avt_code"):
				return _avt_lookup(call, body, settings)

			limit = _page_size(
				body.get("page_size"),
				DEFAULT_PAGE_SIZE_STYLES,
				max(1, _max_page_size(settings) // 10),
			)
			rows, has_more, since_dt, hwm, next_cursor = _page(
				STYLE_DOCTYPE, body.get("since"), body.get("cursor"), limit, call
			)

			data, meta = [], []
			for row in rows:
				doc = frappe.get_doc(STYLE_DOCTYPE, row.name)
				payload = builders.style_record_to_payload(doc)
				payload["change_type"] = _change_type(row)
				data.append(payload)
				meta.append(_meta(row, payload["change_type"]))

			call.set_records(meta, STYLE_DOCTYPE)
			return call.respond(_envelope(since_dt, hwm, data, has_more, next_cursor))

		except ReputApiError as exc:
			return call.fail(exc.status, exc.code, exc.message)
		except Exception:
			return call.fail(
				500, "SERVER_ERROR", "Unexpected error.", frappe.get_traceback()
			)


def _avt_lookup(call, body, settings):
	"""Mode B. Not paged; paging fields come back null (plan.md section 6.2)."""
	call.api_mode = "avt_lookup"
	avt_code = str(body["avt_code"]).strip()

	filters = {"avt_code": avt_code}
	if body.get("sales_order"):
		filters["sales_order"] = body["sales_order"]
	if body.get("so_item_id"):
		filters["so_item"] = body["so_item_id"]

	names = frappe.get_all(
		STYLE_DOCTYPE,
		filters=filters,
		pluck="name",
		order_by="updated_at desc",
		limit=MAX_AVT_LOOKUP + 1,
	)
	if not names:
		raise ReputApiError(404, "NOT_FOUND", f"No record for avt_code {avt_code}.")
	if len(names) > MAX_AVT_LOOKUP:
		raise ReputApiError(
			400,
			"INVALID_PARAMS",
			f"More than {MAX_AVT_LOOKUP} records match avt_code {avt_code}. "
			"An AVT code is a style, so it covers every colour and size of it. "
			"Add sales_order to narrow it down, or use Mode A to read in bulk.",
		)

	stale_names = _refresh_if_stale(names, settings)

	data, meta = [], []
	for name in names:
		doc = frappe.get_doc(STYLE_DOCTYPE, name)
		payload = builders.style_record_to_payload(doc, stale=name in stale_names)
		payload["change_type"] = _change_type(doc)
		data.append(payload)
		meta.append(_meta(doc, payload["change_type"]))

	call.set_records(meta, STYLE_DOCTYPE)
	return call.respond(
		{
			"request_id": None,
			"since": None,
			"high_water_mark": None,
			"count": len(data),
			"has_more": False,
			"next_cursor": None,
			"next_since": None,
			"data": data,
		}
	)


def _refresh_if_stale(names, settings) -> set:
	"""Rebuild records older than refresh_on_request_hours, within a budget."""
	hours = cint(settings.refresh_on_request_hours) or 24
	cutoff = now_datetime() - timedelta(hours=hours)
	started = time.perf_counter()
	stale = set()

	for name in names:
		row = frappe.db.get_value(
			STYLE_DOCTYPE, name, ["so_item", "data_as_of", "record_status"], as_dict=True
		)
		if not row or row.record_status == "Frozen":
			continue
		if row.data_as_of and get_datetime(row.data_as_of) > cutoff:
			continue

		if time.perf_counter() - started > REFRESH_BUDGET_SECONDS:
			stale.add(name)
			continue
		try:
			builders.sync_so_item(row.so_item, settings)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"avanti_reput: on-request refresh failed for {name}")
			stale.add(name)

	return stale


# ---------------------------------------------------------------------------
# Paging (plan.md section 6.0)
# ---------------------------------------------------------------------------
#: No lock can predate the app. A "lock" older than this is not a sync that
#: is running - it is a NULL that something turned into a datetime on the way
#: out of the database, or a stray value. The difference matters: a lock caps
#: the high-water mark, and a mark capped at an impossible moment makes the
#: window (since, H] empty for every `since` RePut can send. Both endpoints
#: then answer 200 with count 0, for ever, and look perfectly healthy doing
#: it. That is exactly what staging served on 20 Dec 2026.
LOCK_NOT_BEFORE = datetime(2024, 1, 1)


def usable_lock(value, not_before=LOCK_NOT_BEFORE):
	"""`value` as a running sync's start time, or None if it cannot be one.

	Only the lower bound is checked. A lock in the future caps nothing - the
	mark is already behind it - so there is no reason to second-guess it, and
	every reason not to throw away a real lock.
	"""
	if not value:
		return None
	try:
		lock = get_datetime(value)
	except (ValueError, TypeError, OverflowError):
		return None
	if not isinstance(lock, datetime) or lock < not_before:
		return None
	return lock


def high_water_mark(now, sync_running_since=None):
	"""H = now - 5s, and never past a running sync's start.

	Pure, and deliberately so: this one rule decides whether a row can be
	lost, and it should be testable without a site.
	"""
	hwm = get_datetime(now) - timedelta(seconds=HWM_LAG_SECONDS)
	lock = usable_lock(sync_running_since)
	if lock:
		hwm = min(hwm, lock)
	return hwm


def stored_sync_lock():
	"""`sync_running_since` exactly as it sits in the database.

	Deliberately not frappe.db.get_single_value(): that casts what it reads
	through cast_fieldtype(), and for a Datetime that is get_datetime(value),
	which answers *now* when the value is NULL. A lock that reads as "now"
	whenever no sync is running is not a lock at all, and every mark it caps
	is capped wrongly. get_singles_dict() hands back the raw column.
	"""
	return frappe.db.get_singles_dict("Reput Settings").get("sync_running_since")


def _high_water_mark():
	return high_water_mark(now_datetime(), stored_sync_lock())


def _page(doctype, since_raw, cursor_raw, limit, call):
	"""One page of rows, newest-last, with the cursor for the next one."""
	if cursor_raw:
		cursor = _decode_cursor(cursor_raw, doctype)
		since_dt = from_iso(cursor["u"])
		after_name = cursor["n"]
		hwm = from_iso(cursor["h"])
		call.api_mode = "cursor_page"
	else:
		since_dt = _parse_since(since_raw)
		after_name = None
		hwm = _high_water_mark()
		call.api_mode = "changed_since"

	if hwm < since_dt:
		# A sync started before RePut's saved watermark. Nothing to send yet.
		hwm = since_dt

	if after_name:
		where = """((updated_at > %(since)s)
			OR (updated_at = %(since)s AND name > %(after)s))
			AND updated_at <= %(hwm)s"""
	else:
		where = "updated_at > %(since)s AND updated_at <= %(hwm)s"

	rows = frappe.db.sql(
		f"""
		SELECT {_COLUMNS[doctype]}
		FROM `tab{doctype}`
		WHERE {where}
		ORDER BY updated_at ASC, name ASC
		LIMIT %(limit)s
		""",
		{"since": since_dt, "hwm": hwm, "after": after_name, "limit": limit + 1},
		as_dict=True,
	)

	has_more = len(rows) > limit
	rows = rows[:limit]

	next_cursor = None
	if has_more and rows:
		last = rows[-1]
		next_cursor = _encode_cursor(last.updated_at, last.name, hwm, doctype)

	return rows, has_more, since_dt, hwm, next_cursor


_COLUMNS = {
	ORDER_DOCTYPE: """name, updated_at, record_status, sales_order, so_item, so_date,
		delivery_date, customer, customer_name, buyer_po_no, buyer_po_date, avt_code,
		item_code, item_name, customer_item_code, qty, uom, data_hash,
		last_shared_updated_at""",
	STYLE_DOCTYPE: """name, updated_at, record_status, avt_code, sales_order, so_item,
		data_hash, last_shared_updated_at""",
}


def _encode_cursor(updated_at, name, hwm, doctype) -> str:
	raw = json.dumps(
		{"u": to_iso(updated_at), "n": name, "h": to_iso(hwm), "d": doctype},
		separators=(",", ":"),
	)
	return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str, doctype: str) -> dict:
	try:
		padded = cursor + "=" * (-len(cursor) % 4)
		data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
		if data.get("d") != doctype:
			raise ValueError("cursor belongs to the other endpoint")
		from_iso(data["u"])
		from_iso(data["h"])
		if not data.get("n"):
			raise ValueError("cursor has no row")
		return data
	except (ValueError, KeyError, TypeError, binascii.Error) as exc:
		raise ReputApiError(400, "INVALID_PARAMS", f"Bad or expired cursor: {exc}") from exc


def _envelope(since_dt, hwm, data, has_more, next_cursor):
	return {
		"request_id": None,  # filled in by ApiCall.respond
		"since": to_iso(since_dt),
		"high_water_mark": to_iso(hwm),
		"count": len(data),
		"has_more": has_more,
		"next_cursor": next_cursor,
		# Only after the last page. RePut saves this and sends it as the next
		# `since`; they must use ours, never their own clock.
		"next_since": None if has_more else to_iso(hwm),
		"data": data,
	}


# ---------------------------------------------------------------------------
# Guards
# ---------------------------------------------------------------------------
def _guard(call):
	if frappe.session.user in ("Guest", None):
		raise ReputApiError(401, "UNAUTHORIZED", "Missing or invalid API token.")

	roles = set(frappe.get_roles())
	if ROLE not in roles and "System Manager" not in roles:
		raise ReputApiError(403, "FORBIDDEN", f"User lacks the {ROLE} role.")

	settings = frappe.get_cached_doc("Reput Settings")

	allowed = [ip.strip() for ip in (settings.allowed_ips or "").splitlines() if ip.strip()]
	if allowed and client_ip() not in allowed:
		raise ReputApiError(403, "FORBIDDEN", "Caller IP is not whitelisted.")

	if not cint(settings.enabled):
		raise ReputApiError(503, "DISABLED", "The RePut integration is disabled.")

	return settings


def _max_page_size(settings) -> int:
	return cint(settings.api_max_page_size) or 500


def _page_size(value, default: int, maximum: int) -> int:
	if value in (None, ""):
		return default
	try:
		size = int(value)
	except (TypeError, ValueError):
		raise ReputApiError(400, "INVALID_PARAMS", "page_size must be a whole number.")
	if size < 1:
		raise ReputApiError(400, "INVALID_PARAMS", "page_size must be at least 1.")
	if size > maximum:
		raise ReputApiError(
			400, "INVALID_PARAMS", f"page_size must not be more than {maximum}."
		)
	return size


def _parse_since(value):
	if value in (None, ""):
		return EPOCH
	try:
		return from_iso(value)
	except ValueError as exc:
		raise ReputApiError(
			400,
			"INVALID_PARAMS",
			"since must be ISO 8601, e.g. 2026-12-18T02:30:00.000000+05:30.",
		) from exc


def _body(kwargs) -> dict:
	"""POST body, whether it arrived as JSON or as form fields."""
	body = {}
	request = getattr(frappe.local, "request", None)
	if request is not None and request.data:
		try:
			parsed = json.loads(request.data)
			if isinstance(parsed, dict):
				body.update(parsed)
		except ValueError as exc:
			raise ReputApiError(400, "INVALID_PARAMS", "Body is not valid JSON.") from exc

	body.update({k: v for k, v in kwargs.items() if k != "cmd"})
	return body


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _change_type(row) -> str:
	"""Informational only. RePut should always upsert by record_id."""
	if (row.get("record_status") if isinstance(row, dict) else row.record_status) == "Cancelled":
		return "cancelled"
	shared = row.get("last_shared_updated_at") if isinstance(row, dict) else row.last_shared_updated_at
	return "updated" if shared else "new"


def _meta(row, change_type) -> dict:
	"""What the share register needs. Never part of the response body."""
	get = row.get if isinstance(row, dict) else (lambda k: getattr(row, k, None))
	return {
		"record_id": get("name"),
		"updated_at": get("updated_at"),
		"change_type": change_type,
		"avt_code": get("avt_code"),
		"_data_hash": get("data_hash"),
		"_sales_order": get("sales_order"),
		"_so_item": get("so_item"),
	}


def _d(value):
	return str(value)[:10] if value else None
