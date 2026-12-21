# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""One call that says why the APIs are answering what they answer.

On 20 Dec 2026 staging served both endpoints 200 with count 0 for every
`since` a client could send, while the data sat there in full. Everything
that is normally worth looking at - the sync log, the queue, the row counts -
said the integration was healthy, because it was: the only broken thing was
the high-water mark, and nothing showed it.

So this shows it, along with the two values that decide it and the identity
of the build that computed them. It is read-only, and it is for us, not for
RePut: the manager role only, and no part of the API contract.
"""

import hashlib
import inspect

import frappe
from frappe.utils import cint, now_datetime

from avanti_reput.avanti_reput.doctype.reput_settings.reput_settings import check_manager
from avanti_reput.utils.dt import to_iso

ORDER_DOCTYPE = "Reput Order Register"
STYLE_DOCTYPE = "Reput Style Data"

DOCTYPES = (
	"Reput Settings",
	"Reput Order Register",
	"Reput Style Data",
	"Reput API Log",
	"Reput Share Log",
	"Reput Sync Log",
	"Reput Sync Queue",
)


@frappe.whitelist()
def status() -> dict:
	"""Everything needed to tell a healthy empty page from a broken one."""
	check_manager()

	from avanti_reput.api import v1

	now = now_datetime()
	raw_lock = v1.stored_sync_lock()
	cast_lock = frappe.db.get_single_value("Reput Settings", "sync_running_since")
	mark = v1._high_water_mark()

	return {
		"now": to_iso(now),
		"build": _build(),
		"high_water_mark": {
			# What the endpoints will actually serve up to. If this is not a
			# few seconds behind "now", nothing newer than it goes out.
			"value": to_iso(mark),
			"trails_now_by_seconds": round((now - mark).total_seconds(), 3),
			"looks_sane": (now - mark).total_seconds() < 600,
			# The lock, read both ways. They are allowed to differ: the cast
			# one is what frappe.db.get_single_value() makes of the raw one,
			# and for a NULL Datetime that is "now", not nothing.
			"lock_raw": repr(raw_lock),
			"lock_cast": repr(cast_lock),
			"lock_used": to_iso(v1.usable_lock(raw_lock)),
		},
		"registers": {
			"orders": _register(ORDER_DOCTYPE),
			"styles": _register(STYLE_DOCTYPE),
		},
		"avt_code": _avt_code(),
		"doctypes_missing": [
			name for name in DOCTYPES if not frappe.db.exists("DocType", name)
		],
		"queue": _queue(),
		"draining": _draining(),
	}


def _build() -> dict:
	"""Which copy of the code is answering. Settles "did my deploy land?"."""
	from avanti_reput.api import v1

	try:
		source = inspect.getsource(v1)
		digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:12]
	except OSError:
		digest = None

	return {
		"app_version": frappe.get_attr("avanti_reput.__version__"),
		"api_v1_sha": digest,
		"frappe_version": frappe.__version__,
	}


def _avt_code() -> dict:
	"""Whether the registers were built with the AVT source now configured.

	Changing the source changes nothing in ERPNext, so an incremental sync -
	which only revisits lines whose source documents moved - will not notice.
	Existing records keep whatever code they were built with until each line
	happens to change for some other reason. A full rebuild is what applies it,
	and until it runs the registers and the setting quietly disagree.

	`records_falling_back` counts rows whose avt_code is just the item code.
	Expect a small number of those even after a rebuild - about one finished
	good in ten has no old code on file - but if it is nearly all of them, the
	rebuild has not been run.
	"""
	from avanti_reput.utils.avt import get_avt_code_source

	if not frappe.db.exists("DocType", ORDER_DOCTYPE):
		return {"source": get_avt_code_source(), "registers_built": False}

	total = frappe.db.count(ORDER_DOCTYPE)
	same = frappe.db.sql(
		f"SELECT COUNT(*) FROM `tab{ORDER_DOCTYPE}` WHERE avt_code = item_code"
	)[0][0]
	return {
		"source": get_avt_code_source(),
		"records": total,
		"records_falling_back": same,
		"rebuild_looks_needed": bool(total) and same == total,
	}


def _draining() -> dict:
	"""Whether the queue is allowed to keep draining right now, and why not."""
	from avanti_reput.sync import scheduler

	settings = frappe.get_cached_doc("Reput Settings")
	window_from, window_to = scheduler.drain_window(settings)
	allowed = scheduler.may_drain_now(settings)
	return {
		"window_from": str(window_from) if window_from else None,
		"window_to": str(window_to) if window_to else None,
		"allowed_now": allowed,
		"auto_continue": bool(cint(settings.auto_continue)),
		# Pending work and no draining is a normal state inside a window, and
		# a stuck backfill outside one. The two look identical otherwise.
		"note": None if allowed else "outside the drain window; work stays queued",
	}


def _register(doctype: str) -> dict:
	if not frappe.db.exists("DocType", doctype):
		return {"exists": False}

	newest = frappe.db.sql(
		f"SELECT MAX(updated_at) FROM `tab{doctype}`"  # nosemgrep - fixed names
	)[0][0]
	return {
		"exists": True,
		"rows": frappe.db.count(doctype),
		"newest_updated_at": to_iso(newest),
		"shared": frappe.db.count(doctype, {"share_state": "Shared"}),
	}


def _queue() -> dict:
	if not frappe.db.exists("DocType", "Reput Sync Queue"):
		return {"exists": False}

	from avanti_reput.sync import queue

	counts = queue.counts()
	return {
		"exists": True,
		"pending": counts[queue.PENDING],
		"done": counts[queue.DONE],
		"failed": counts[queue.FAILED],
	}
