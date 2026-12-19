# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Sync job orchestration (plan.md section 5).

Everything that writes to the register tables goes through run_sync(). It owns
the Sync Log row, the `sync_running_since` marker the APIs depend on for their
high-water mark (plan.md section 6.0), and the watermark advance.

The per-item build - detection, queries, payload building, hashing - lands in
phase 3. This module's contract with it is deliberately small:

    detect.find_affected_so_items(watermark_from, watermark_to, settings) -> list[str]
    builders.sync_so_item(so_item, settings) -> "created" | "updated" | "unchanged" | "frozen"
"""

import json

import frappe
from frappe.utils import add_to_date, cint, get_datetime, now_datetime

QUEUE = "long"
TIMEOUT = 4 * 60 * 60
INCREMENTAL_JOB_ID = "avanti_reput::sync"

#: Above this share of failures the run is Partial and alert_emails are told.
PARTIAL_THRESHOLD = 0.05


# ---------------------------------------------------------------------------
# Enqueueing
# ---------------------------------------------------------------------------
def enqueue_incremental_sync(sync_type: str = "Incremental", **kwargs):
	"""Queue the daily sync. Deduplicated, so two never run at once."""
	return frappe.enqueue(
		"avanti_reput.sync.run_sync",
		queue=QUEUE,
		timeout=TIMEOUT,
		job_id=INCREMENTAL_JOB_ID,
		deduplicate=True,
		sync_type=sync_type,
		**kwargs,
	)


def enqueue_full_rebuild():
	return enqueue_incremental_sync(sync_type="Full Rebuild")


def enqueue_sales_order(sales_order: str):
	"""Queue one Sales Order, from the button on the Sales Order form."""
	return frappe.enqueue(
		"avanti_reput.sync.run_sync",
		queue=QUEUE,
		timeout=30 * 60,
		job_id=f"avanti_reput::so::{sales_order}",
		deduplicate=True,
		sync_type="On Request",
		sales_order=sales_order,
	)


def backfill(from_date=None):
	"""One-time backfill, from bench console or the Settings button.

	    bench --site <site> execute avanti_reput.sync.backfill --kwargs "{'from_date': '2025-04-01'}"
	"""
	return enqueue_incremental_sync(sync_type="Backfill", from_date=from_date)


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------
def run_sync(sync_type: str = "Incremental", sales_order: str | None = None, from_date=None):
	settings = frappe.get_single("Reput Settings")

	if not cint(settings.enabled):
		return

	started = now_datetime()
	watermark_to = started
	watermark_from = _watermark_from(settings, sync_type, from_date)

	log = frappe.get_doc(
		{
			"doctype": "Reput Sync Log",
			"sync_type": sync_type,
			"status": "Running",
			"started_on": started,
			"watermark_from": watermark_from,
			"watermark_to": watermark_to,
		}
	).insert(ignore_permissions=True)
	frappe.db.set_value(
		"Reput Settings",
		None,
		{"sync_running_since": started, "sync_heartbeat_at": started},
		update_modified=False,
	)
	frappe.db.commit()

	counts = {
		"so_items_scanned": 0,
		"records_created": 0,
		"records_updated": 0,
		"records_unchanged": 0,
		"records_frozen": 0,
		"records_failed": 0,
	}
	errors: list[str] = []
	status = "Failed"

	try:
		so_items = _collect_so_items(settings, sync_type, watermark_from, watermark_to, sales_order)
		counts["so_items_scanned"] = len(so_items)

		batch_size = cint(settings.sync_batch_size) or 200
		for start in range(0, len(so_items), batch_size):
			for so_item in so_items[start : start + batch_size]:
				# A savepoint per item: one bad line is undone on its own,
				# instead of taking the rest of its batch down with it.
				savepoint = f"reput_{frappe.generate_hash(length=8)}"
				frappe.db.savepoint(savepoint)
				try:
					outcome = _build_one(so_item, settings)
					frappe.db.release_savepoint(savepoint)
					key = {
						"created": "records_created",
						"updated": "records_updated",
						"unchanged": "records_unchanged",
						"frozen": "records_frozen",
					}.get(outcome)
					if key:
						counts[key] += 1
				except Exception as exc:
					frappe.db.rollback(save_point=savepoint)
					counts["records_failed"] += 1
					errors.append(f"{so_item}: {exc}")
					frappe.log_error(title=f"avanti_reput sync: {so_item}")
			frappe.db.commit()
			# Proof of life. A run that dies - a killed worker, a deploy
			# mid-sync - never reaches its finally block, so this is how the
			# scheduler tells a dead lock from a slow one.
			frappe.db.set_value(
				"Reput Settings", None, "sync_heartbeat_at", now_datetime(), update_modified=False
			)
			frappe.db.commit()

		failed_share = (
			counts["records_failed"] / counts["so_items_scanned"]
			if counts["so_items_scanned"]
			else 0
		)
		status = "Partial" if failed_share > PARTIAL_THRESHOLD else "Success"

		# Failed items are retried next run.
		retry = [e.split(":", 1)[0] for e in errors]
		frappe.db.set_value(
			"Reput Settings", None, "retry_so_items", json.dumps(retry), update_modified=False
		)

		# Only a run that got to the end moves the watermark.
		if sync_type in ("Incremental", "Full Rebuild", "Backfill"):
			frappe.db.set_value(
				"Reput Settings", None, "last_successful_sync", watermark_to, update_modified=False
			)

	except Exception as exc:
		status = "Failed"
		errors.append(str(exc))
		frappe.db.rollback()
		frappe.log_error(title="avanti_reput sync failed")

	finally:
		ended = now_datetime()
		frappe.db.set_value(
			"Reput Settings",
			None,
			{"sync_running_since": None, "sync_heartbeat_at": None},
			update_modified=False,
		)
		log.db_set(
			{
				"status": status,
				"ended_on": ended,
				"duration_s": int((ended - started).total_seconds()),
				"error_details": "\n".join(errors[:500]) or None,
				**counts,
			},
			update_modified=False,
		)
		frappe.db.commit()

	if status in ("Partial", "Failed"):
		_alert(settings, log.name, status, counts, errors)

	return log.name


def _watermark_from(settings, sync_type, from_date):
	if sync_type in ("Full Rebuild", "Backfill") or not settings.last_successful_sync:
		# The cut-off from Settings: nothing dated before it is ever picked up,
		# including on the very first scheduled run.
		base = from_date or settings.backfill_from_date
		return get_datetime(f"{base} 00:00:00") if base else get_datetime("1970-01-01 00:00:00")
	return get_datetime(settings.last_successful_sync)


def _collect_so_items(settings, sync_type, watermark_from, watermark_to, sales_order):
	from avanti_reput.sync import detect

	if sales_order:
		return detect.so_items_of_sales_order(sales_order, settings)

	if sync_type in ("Full Rebuild", "Backfill"):
		return detect.all_in_scope_so_items(settings)

	affected = detect.find_affected_so_items(watermark_from, watermark_to, settings)

	# Anything that failed last time gets another go.
	retry = settings.retry_so_items
	if retry:
		try:
			affected = list(dict.fromkeys(list(affected) + json.loads(retry)))
		except ValueError:
			pass
	return affected


def _build_one(so_item, settings):
	from avanti_reput.sync import builders

	return builders.sync_so_item(so_item, settings)


def _alert(settings, log_name, status, counts, errors):
	recipients = [e.strip() for e in (settings.alert_emails or "").splitlines() if e.strip()]
	if not recipients:
		return
	try:
		frappe.sendmail(
			recipients=recipients,
			subject=f"RePut sync {status.lower()} - {log_name}",
			message=(
				f"<p>The RePut sync finished with status <b>{status}</b>.</p>"
				f"<p>Scanned {counts['so_items_scanned']}, failed {counts['records_failed']}.</p>"
				f"<pre>{frappe.utils.escape_html(chr(10).join(errors[:50]))}</pre>"
				f"<p>Sync Log: {log_name}</p>"
			),
			now=True,
		)
	except Exception:
		frappe.log_error(title="avanti_reput: could not send sync alert")
