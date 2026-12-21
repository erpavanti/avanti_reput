# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Sync job orchestration (plan.md section 5).

A run has two phases. It **plans** - works out which Sales Order lines need
building and writes them to Reput Sync Queue - and then it **drains** that
queue, a chunk at a time, within a wall-clock budget. When the budget or the
chunk is used up it stops and leaves the rest pending; the scheduler picks the
work up again on its next tick, or you press Continue Sync.

Three things fall out of that, all of which we wanted:

* no single job runs for hours, so a backfill never stands in the way of a
  deploy on Frappe Cloud;
* an interrupted run loses only the chunk it was on, because everything else
  is still queued;
* what has been synced and what is still pending is a list view, not a guess.

`last_successful_sync` only moves once the queue is empty. A cycle that is
half done leaves the watermark where it was, so no change is ever skipped.
"""

import json
import time

import frappe
from frappe.utils import cint, get_datetime, now_datetime

from avanti_reput.sync import queue

QUEUE = "long"
TIMEOUT = 2 * 60 * 60
INCREMENTAL_JOB_ID = "avanti_reput::sync"

#: A chunk that chains into the next one cannot use the same job id. Frappe's
#: deduplicate refuses to queue a job whose id is QUEUED or STARTED, and the
#: job doing the chaining is itself STARTED under that id - so every
#: enqueue_continue() from inside a run was silently dropped and the backfill
#: fell back to the 15-minute tick, idling a third of every cycle. Which is
#: exactly what the chain was added to stop. Correctness never rested on the
#: job id anyway: `sync_running_since` is the lock, and run_sync() now checks
#: it, so two ids cannot mean two runs.
CONTINUE_JOB_ID = "avanti_reput::sync::continue"

#: Above this share of failures the run is Partial and alert_emails are told.
PARTIAL_THRESHOLD = 0.05

#: Cycles that own the watermark. On Request work never moves it.
WATERMARKED = ("Incremental", "Full Rebuild", "Backfill")


# ---------------------------------------------------------------------------
# Enqueueing
# ---------------------------------------------------------------------------
def enqueue_incremental_sync(sync_type: str = "Incremental", **kwargs):
	"""Queue a sync. Deduplicated, so two never run at once."""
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


def enqueue_continue():
	"""Drain more of the queue without planning new work."""
	return frappe.enqueue(
		"avanti_reput.sync.run_sync",
		queue=QUEUE,
		timeout=TIMEOUT,
		job_id=CONTINUE_JOB_ID,
		deduplicate=True,
		sync_type="Incremental",
		continue_only=True,
	)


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

	    bench --site <site> execute avanti_reput.sync.backfill --kwargs "{'from_date': '2026-04-01'}"

	This only plans the work. It is drained in chunks like everything else.
	"""
	return enqueue_incremental_sync(sync_type="Backfill", from_date=from_date)


def _already_running() -> bool:
	"""True when a live sync holds the lock. A dead one does not count."""
	from avanti_reput.sync.scheduler import is_stale

	stored = frappe.db.get_singles_dict("Reput Settings")
	lock = stored.get("sync_running_since")
	if not lock:
		return False
	return not is_stale(lock, stored.get("sync_heartbeat_at"), now_datetime())


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------
def run_sync(
	sync_type: str = "Incremental",
	sales_order: str | None = None,
	from_date=None,
	continue_only: bool = False,
):
	settings = frappe.get_single("Reput Settings")
	if not cint(settings.enabled):
		return

	if _already_running():
		# Two job ids now reach this function, so the lock has to mean
		# something. Read raw: frappe.db.get_single_value() casts a NULL
		# Datetime through get_datetime(None), which answers *now*, and a
		# lock that is always set is a sync that never runs.
		return

	started = now_datetime()
	chunk_size = cint(settings.chunk_size) or 300
	budget_seconds = (cint(settings.max_run_minutes) or 10) * 60
	batch_size = cint(settings.sync_batch_size) or 200
	watermarked = sync_type in WATERMARKED and not sales_order

	log = frappe.get_doc(
		{
			"doctype": "Reput Sync Log",
			"sync_type": sync_type,
			"status": "Running",
			"started_on": started,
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
	watermark_from = watermark_to = None

	try:
		# -- plan ---------------------------------------------------------
		planned: list[str] | None = None
		if not continue_only:
			watermark_to = started
			watermark_from = _watermark_from(settings, sync_type, from_date)
			so_items = _collect_so_items(
				settings, sync_type, watermark_from, watermark_to, sales_order
			)
			queue.plan(so_items, sync_type)
			if sales_order:
				# Drain only this order's lines, not the queue at large.
				planned = so_items
			if watermarked:
				frappe.db.set_value(
					"Reput Settings",
					None,
					"pending_watermark_to",
					watermark_to,
					update_modified=False,
				)
				frappe.db.commit()
		elif watermarked:
			watermark_to = settings.pending_watermark_to

		# -- drain one chunk ----------------------------------------------
		deadline = time.monotonic() + budget_seconds
		todo = queue.take(chunk_size, only=planned)
		done_in_batch = 0

		for so_item in todo:
			if time.monotonic() > deadline:
				break

			savepoint = f"reput_{frappe.generate_hash(length=8)}"
			frappe.db.savepoint(savepoint)
			try:
				outcome = _build_one(so_item, settings)
				frappe.db.release_savepoint(savepoint)
				queue.mark_done(so_item, outcome)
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
				queue.mark_failed(so_item, str(exc))
				counts["records_failed"] += 1
				errors.append(f"{so_item}: {exc}")
				frappe.log_error(title=f"avanti_reput sync: {so_item}")

			counts["so_items_scanned"] += 1
			done_in_batch += 1
			if done_in_batch >= batch_size:
				frappe.db.commit()
				frappe.db.set_value(
					"Reput Settings",
					None,
					"sync_heartbeat_at",
					now_datetime(),
					update_modified=False,
				)
				frappe.db.commit()
				done_in_batch = 0

		frappe.db.commit()

		failed_share = (
			counts["records_failed"] / counts["so_items_scanned"]
			if counts["so_items_scanned"]
			else 0
		)
		status = "Partial" if failed_share > PARTIAL_THRESHOLD else "Success"

		# -- close the cycle, but only when the queue is empty -------------
		pending = queue.pending_count()
		if pending == 0 and watermarked and watermark_to:
			frappe.db.set_value(
				"Reput Settings",
				None,
				{"last_successful_sync": watermark_to, "pending_watermark_to": None},
				update_modified=False,
			)

	except Exception as exc:
		status = "Failed"
		errors.append(str(exc))
		frappe.db.rollback()
		frappe.log_error(title="avanti_reput sync failed")

	finally:
		# Nothing in here may raise. If it did, sync_running_since would stay
		# set and the APIs would be capped until the heartbeat recovery
		# noticed an hour later.
		try:
			pending = queue.pending_count()
		except Exception:
			pending = 0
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
				"watermark_from": watermark_from,
				"watermark_to": watermark_to,
				"records_pending": pending,
				"error_details": "\n".join(errors[:500]) or None,
				**counts,
			},
			update_modified=False,
		)
		frappe.db.commit()

	if status in ("Partial", "Failed"):
		_alert(settings, log.name, status, counts, errors)

	# Chain straight into the next chunk rather than waiting for the tick.
	# Each job is still bounded by chunk_size and max_run_minutes, so this
	# shortens a backfill without making any single job longer - the tick
	# alone left the queue idle for a third of every cycle. Never after a
	# failure, or a run that cannot make progress would spin.
	#
	# The drain window stops the chain, not the work: whatever is left stays
	# queued and the first tick inside the window carries on from there. That
	# is what makes a fourteen-hour backfill something you can confine to the
	# night instead of something that runs through a working day.
	from avanti_reput.sync.scheduler import may_drain_now

	if (
		pending
		and status != "Failed"
		and not sales_order
		and cint(frappe.db.get_single_value("Reput Settings", "auto_continue"))
		and may_drain_now(frappe.get_cached_doc("Reput Settings"))
	):
		enqueue_continue()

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

	return detect.find_affected_so_items(watermark_from, watermark_to, settings)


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
