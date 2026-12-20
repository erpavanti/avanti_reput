# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Full request / response logging (plan.md sections 4.4 and 4.4a).

Every call RePut makes gets a Reput API Log row - successful, failed or
rejected - and every record in a response gets a Reput Share Log row, so
"what did RePut receive for AVT code X, and when?" is answerable without
opening a stored response file.

The stored body is the exact bytes we sent. `ApiCall.respond()` serialises the
payload itself and hands the identical string to both the HTTP response and
the log, so the two can never disagree; `response_hash` is the sha256 of that
string.

One gap worth naming: a request carrying a *malformed* token is rejected by
Frappe's own auth layer before any code here runs. `after_request` catches
those and writes the log row from the outgoing response instead.
"""

import gzip
import json
import time
import uuid

import frappe
from frappe.utils import cint, now_datetime
from frappe.utils.response import json_handler

#: Responses smaller than this are also kept inline, for quick viewing.
INLINE_LIMIT_BYTES = 64 * 1024

#: Headers and params that must never reach the log.
SECRET_KEYS = {"authorization", "token", "api_key", "api_secret", "password", "pwd", "secret"}


def _serialise(payload) -> str:
	"""Exactly what frappe.utils.response.as_json will put on the wire."""
	return json.dumps(payload, default=json_handler, separators=(",", ":"))


class ApiCall:
	"""Context manager around one RePut API call."""

	def __init__(self, endpoint: str):
		self.request_id = str(uuid.uuid4())
		self.endpoint = endpoint
		self.called_at = now_datetime()
		self._clock = time.perf_counter()

		self.api_mode = None
		self.http_status = 200
		self.success = False
		self.error_code = None
		self.error_message = None
		self.traceback = None
		self.body = None
		self.records = []
		self.record_doctype = None
		self.paging = {}
		self.params = _request_params()

	def __enter__(self):
		frappe.local.reput_api_logged = False
		return self

	def __exit__(self, exc_type, exc, tb):
		# Written in __exit__ so that no call - not even one that blew up -
		# leaves without a log row.
		try:
			self._write()
		except Exception:
			frappe.log_error(title="avanti_reput: could not write API log")
		return False

	# -- responding ------------------------------------------------------
	def respond(self, payload: dict, status: int = 200):
		payload["request_id"] = self.request_id
		body = _serialise(payload)

		self.body = body
		self.http_status = status
		self.success = 200 <= status < 300
		self.paging = {
			"high_water_mark": payload.get("high_water_mark"),
			"next_since": payload.get("next_since"),
			"next_cursor": payload.get("next_cursor"),
			"has_more": payload.get("has_more"),
		}

		frappe.local.message_log = []
		frappe.local.debug_log = []
		frappe.local.error_log = []
		frappe.local.response.clear()
		frappe.local.response.update(payload)
		if status != 200:
			frappe.local.response["http_status_code"] = status
		return None

	def fail(self, status: int, error_code: str, message: str, traceback: str | None = None):
		self.error_code = error_code
		self.error_message = message
		self.traceback = traceback
		return self.respond(
			{"request_id": self.request_id, "error_code": error_code, "message": message},
			status=status,
		)

	# -- bookkeeping -----------------------------------------------------
	def set_records(self, records: list[dict], record_doctype: str):
		"""`records` are the dicts as sent, each with record_id and updated_at."""
		self.records = records
		self.record_doctype = record_doctype

	def _write(self):
		from avanti_reput.sync.hashing import response_hash

		duration = int((time.perf_counter() - self._clock) * 1000)
		body = self.body or ""
		size_kb = len(body.encode("utf-8")) / 1024

		log = frappe.get_doc(
			{
				"doctype": "Reput API Log",
				"request_id": self.request_id,
				"called_at": _as_datetime(self.called_at),
				"responded_at": _as_datetime(now_datetime()),
				"duration_ms": duration,
				"endpoint": self.endpoint,
				"api_mode": self.api_mode,
				"http_method": frappe.local.request.method if frappe.local.request else None,
				"api_user": frappe.session.user,
				"api_key_masked": _masked_key(),
				"remote_ip": client_ip(),
				"user_agent": _header("User-Agent"),
				"request_params": json.dumps(self.params, default=str)[:140000],
				"since_param": _as_datetime(self.params.get("since")),
				"cursor_param": self.params.get("cursor"),
				"avt_code_param": self.params.get("avt_code"),
				"sales_order_param": self.params.get("sales_order"),
				"page_size": cint(self.params.get("page_size")) or None,
				"http_status": self.http_status,
				"success": 1 if self.success else 0,
				"error_code": self.error_code,
				"error_message": self.error_message,
				"records_returned": len(self.records),
				"high_water_mark": _as_datetime(self.paging.get("high_water_mark")),
				"next_since": _as_datetime(self.paging.get("next_since")),
				"next_cursor": self.paging.get("next_cursor"),
				"has_more": 1 if self.paging.get("has_more") else 0,
				"returned_record_ids": json.dumps(
					[
						{"record_id": r.get("record_id"), "updated_at": r.get("updated_at")}
						for r in self.records
					],
					default=str,
				),
				"response_hash": response_hash(body) if body else None,
				"response_size_kb": round(size_kb, 3),
				"response_body": body if len(body.encode("utf-8")) <= INLINE_LIMIT_BYTES else None,
				"traceback": self.traceback,
			}
		)
		log.flags.ignore_permissions = True
		log.insert(ignore_permissions=True)

		if body and cint(frappe.db.get_single_value("Reput Settings", "store_response_body")):
			_store_body(log.name, self.request_id, body)

		if self.records:
			# The share log's request_id is a Link to this row, so it carries
			# the log's name. The uuid we gave RePut is on the log itself.
			write_share_logs(log.name, self.endpoint, self.record_doctype, self.records)

		frappe.local.reput_api_logged = True
		frappe.db.commit()


def _store_body(log_name: str, request_id: str, body: str):
	"""The exact response, gzipped, as a private File on the log row."""
	try:
		month = now_datetime().strftime("%Y-%m")
		attachment = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": f"reput_api_log_{month}_{request_id}.json.gz",
				"is_private": 1,
				"content": gzip.compress(body.encode("utf-8")),
				"attached_to_doctype": "Reput API Log",
				"attached_to_name": log_name,
				"attached_to_field": "response_file",
			}
		).insert(ignore_permissions=True)

		# attached_to_field does not fill the field on insert. Frappe only
		# writes it back when a file's privacy changes later on, so a file
		# created private - which this always is - leaves response_file empty
		# and the row looks as though the body was never kept. It was: the
		# attachment is there. Point the field at it.
		frappe.db.set_value(
			"Reput API Log",
			log_name,
			"response_file",
			attachment.file_url,
			update_modified=False,
		)
	except Exception:
		frappe.log_error(title="avanti_reput: could not store response body")


def write_share_logs(api_log_name, endpoint, record_doctype, records):
	"""One Share Log row per record sent, and the share bookkeeping on it.

	Bookkeeping never affects what the next call returns (plan.md section 6.0):
	selection is on `updated_at` alone.
	"""
	now = now_datetime()
	fields = [
		"name", "creation", "modified", "modified_by", "owner", "docstatus", "idx",
		"shared_on", "request_id", "endpoint", "change_type_sent", "record_doctype",
		"record_name", "record_updated_at", "data_hash", "avt_code", "sales_order", "so_item",
	]
	values = [
		(
			frappe.generate_hash(length=12), now, now, "Administrator", "Administrator", 0, 0,
			now, api_log_name, endpoint, r.get("change_type"), record_doctype,
			r.get("record_id"), r.get("updated_at"), r.get("_data_hash"),
			r.get("avt_code"), r.get("_sales_order"), r.get("_so_item"),
		)
		for r in records
	]
	frappe.db.bulk_insert("Reput Share Log", fields=fields, values=values)

	names = [r.get("record_id") for r in records if r.get("record_id")]
	if not names:
		return

	frappe.db.sql(
		f"""
		UPDATE `tab{record_doctype}`
		SET first_shared_on = COALESCE(first_shared_on, %(now)s),
			last_shared_on = %(now)s,
			last_shared_updated_at = updated_at,
			share_count = COALESCE(share_count, 0) + 1,
			share_state = 'Shared'
		WHERE name IN %(names)s
		""",
		{"now": now, "names": names},
	)


# ---------------------------------------------------------------------------
# Request helpers
# ---------------------------------------------------------------------------
def _request_params() -> dict:
	"""The full query string / body as received, with every secret stripped."""
	params = {}
	request = getattr(frappe.local, "request", None)
	if not request:
		return params

	try:
		params.update({k: v for k, v in request.args.items() if k.lower() not in SECRET_KEYS})
	except Exception:
		pass

	try:
		if request.data:
			body = json.loads(request.data)
			if isinstance(body, dict):
				params.update({k: v for k, v in body.items() if k.lower() not in SECRET_KEYS})
	except Exception:
		pass

	params.pop("cmd", None)
	return params


def _as_datetime(value):
	"""A value a Datetime column will accept, or None.

	Every Datetime field of Reput API Log goes through here, and that is not
	belt and braces. The envelope carries offset-aware ISO 8601, because that
	is what RePut is sent - and MariaDB rejects "+05:30" outright: *Incorrect
	datetime value ... for column high_water_mark*. The insert fails, the whole
	log row goes with it, and so do the share rows and the share state, while
	the caller still gets its 200 and its records. Only the calls that page
	carry a mark, so avt_code lookups and errors logged perfectly and the hole
	looked like no traffic rather than a broken write.

	A malformed value must not stop the log row either, so anything we cannot
	read becomes None.
	"""
	if not value:
		return None
	try:
		from avanti_reput.utils.dt import from_iso

		return from_iso(value)
	except Exception:
		return None


def _header(name: str):
	request = getattr(frappe.local, "request", None)
	return request.headers.get(name) if request else None


def _masked_key() -> str | None:
	"""First four characters of the API key. Never the secret."""
	auth = _header("Authorization") or ""
	if not auth.lower().startswith("token "):
		return None
	key = auth[6:].split(":")[0].strip()
	return f"{key[:4]}..." if key else None


def client_ip() -> str | None:
	request = getattr(frappe.local, "request", None)
	if not request:
		return None
	forwarded = request.headers.get("X-Forwarded-For")
	if forwarded:
		return forwarded.split(",")[0].strip()
	return request.remote_addr


# ---------------------------------------------------------------------------
# after_request: the calls that never reached our code
# ---------------------------------------------------------------------------
ENDPOINT_PATHS = ("avanti_reput.api.v1.get_changed_orders", "avanti_reput.api.v1.get_changed_style_details")


def log_rejected_call(response=None, request=None):
	"""Log a call Frappe rejected before the endpoint ran (bad token, 429)."""
	if getattr(frappe.local, "reput_api_logged", False):
		return
	if not request:
		return

	target = f"{request.path}?{request.query_string.decode(errors='ignore')}"
	endpoint = next((e for e in ENDPOINT_PATHS if e in target), None)
	if not endpoint:
		return

	status = getattr(response, "status_code", 500)
	if 200 <= status < 300:
		return

	try:
		frappe.get_doc(
			{
				"doctype": "Reput API Log",
				"request_id": str(uuid.uuid4()),
				"called_at": _as_datetime(now_datetime()),
				"responded_at": _as_datetime(now_datetime()),
				"endpoint": endpoint.rsplit(".", 1)[-1],
				"http_method": request.method,
				"api_user": frappe.session.user if frappe.session else None,
				"api_key_masked": _masked_key(),
				"remote_ip": client_ip(),
				"user_agent": _header("User-Agent"),
				"request_params": json.dumps(_request_params(), default=str)[:140000],
				"http_status": status,
				"success": 0,
				"error_code": {401: "UNAUTHORIZED", 403: "FORBIDDEN", 429: "RATE_LIMITED"}.get(
					status, "SERVER_ERROR"
				),
				"error_message": "Rejected by Frappe before the endpoint ran.",
				"records_returned": 0,
			}
		).insert(ignore_permissions=True)
		frappe.db.commit()
	except Exception:
		pass
