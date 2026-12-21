# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""The only scheduler entry point, and recovery from a dead sync.

hooks.py calls tick() every 15 minutes. It does three things, in order: it
releases a lock left by a run that died, it drains any work still queued, and
otherwise it starts the day's run when the time has come.

Draining comes before the daily guard on purpose. A run only ever processes a
chunk, so a large cycle is finished by successive ticks rather than by one job
that would run for hours and block a deploy. It reads the schedule out of
Reput Settings rather than out of hooks.py, so Avanti can move the sync time,
or stop it altogether, without a deploy.

tick() does nothing at all - no queries, no queue job - unless both
`enabled` and `sync_enabled` are on.

It also clears a dead lock. run_sync() clears `sync_running_since` in a
finally block, but a worker that is killed - a deploy mid-sync, an OOM, a
restart - never reaches it. The lock left behind is not cosmetic: the APIs cap
their high-water mark at `sync_running_since` (plan.md section 6.0), so a
stuck lock means RePut is served nothing newer than the moment that dead run
started, and tick() itself would never start another sync. So a run that has
stopped breathing is declared dead and cleared.
"""

import frappe
from frappe.utils import add_to_date, cint, get_datetime, get_time, getdate, now_datetime

#: How long a run may go without touching its heartbeat before we call it
#: dead. The heartbeat is written after every batch of sync_batch_size lines,
#: which is about two minutes, so silence this long is not a slow run.
#:
#: It was an hour, which proved far too generous: a run killed by a deploy at
#: 23:53 left the queue frozen and the APIs capped until 00:53, with 587 lines
#: still pending and nothing to show for the wait.
STALE_AFTER_MINUTES = 20


def tick():
	settings = frappe.get_cached_doc("Reput Settings")

	if not cint(settings.enabled) or not cint(settings.sync_enabled):
		return

	if not settings.backfill_from_date:
		# No cut-off date set, so there is no defined scope to sync.
		return

	if not settings.sync_running_since:
		close_orphaned_logs()

	if settings.sync_running_since:
		if not clear_stale_lock():
			# A run really is in progress. Leave last_scheduled_run_date
			# alone so this tick comes back in 15 minutes.
			return
		settings = frappe.get_cached_doc("Reput Settings")

	# Work already planned comes first. Draining the queue is not the daily
	# run, so it is not bound by the once-a-day guard: it carries on every
	# 15 minutes until nothing is pending.
	from avanti_reput.sync import queue

	if queue.pending_count():
		if cint(settings.auto_continue) and may_drain_now(settings):
			from avanti_reput.sync import enqueue_continue

			enqueue_continue()
		# Outside the window there is nothing to do but wait. The work stays
		# queued, and the next tick inside the window picks it up where it
		# stopped - no state is lost by pausing, which is the point of
		# keeping the queue on disk rather than in a running job.
		return

	today = getdate()
	if settings.last_scheduled_run_date and getdate(settings.last_scheduled_run_date) >= today:
		# Already started today's run.
		return

	if now_datetime().time() < get_time(settings.sync_time or "02:00:00"):
		# Not time yet.
		return

	# Claim the day before enqueueing, so two workers ticking at the same
	# moment cannot both start a run.
	frappe.db.set_value(
		"Reput Settings", None, "last_scheduled_run_date", today, update_modified=False
	)
	frappe.db.commit()

	from avanti_reput.sync import enqueue_incremental_sync

	enqueue_incremental_sync(sync_type="Incremental")


# ---------------------------------------------------------------------------
# Dead-lock recovery
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# When automatic draining is allowed to carry on
# ---------------------------------------------------------------------------
def in_drain_window(now, window_from=None, window_to=None) -> bool:
	"""Whether the queue may keep draining by itself at `now`.

	Blank either end and the answer is always yes - that is the default, and
	nothing about a small daily cycle needs a window.

	It exists for the backfill. On live that is roughly 18,000 order lines at
	about 2.7 seconds each, so some fourteen hours of continuous querying
	against the same tables the floor is using, on the `long` queue, holding a
	worker for ten minutes at a stretch. Other long jobs are not starved - the
	queue is FIFO and each chunk is a separate job, so anything waiting goes
	first - but they do wait, and the database does not get a quiet moment for
	fourteen hours. A window moves all of that to the night.

	Pure, and it handles a window that crosses midnight, which the useful ones
	all do.
	"""
	if not window_from or not window_to:
		return True

	start = _as_time(window_from)
	end = _as_time(window_to)
	if start is None or end is None or start == end:
		return True

	moment = get_datetime(now).time()
	if start < end:
		return start <= moment < end
	# 22:00 to 06:00: inside means after the start or before the end.
	return moment >= start or moment < end


def _as_time(value):
	try:
		return get_time(value)
	except Exception:
		return None


def drain_window(settings) -> tuple:
	return (
		getattr(settings, "backfill_window_from", None),
		getattr(settings, "backfill_window_to", None),
	)


def may_drain_now(settings) -> bool:
	window_from, window_to = drain_window(settings)
	return in_drain_window(now_datetime(), window_from, window_to)


def lock_silence_minutes(sync_running_since, sync_heartbeat_at, now) -> float | None:
	"""Minutes since the running sync last showed any sign of life.

	None when there is no lock at all. Pure, so it can be tested without a
	database.
	"""
	if not sync_running_since:
		return None

	seen = [get_datetime(sync_running_since)]
	if sync_heartbeat_at:
		seen.append(get_datetime(sync_heartbeat_at))

	return (get_datetime(now) - max(seen)).total_seconds() / 60.0


def is_stale(sync_running_since, sync_heartbeat_at, now, threshold=STALE_AFTER_MINUTES) -> bool:
	silence = lock_silence_minutes(sync_running_since, sync_heartbeat_at, now)
	return silence is not None and silence > threshold


def close_orphaned_logs() -> int:
	"""Finish Sync Log rows left Running when no sync holds the lock.

	The log row and the lock are written in one transaction, so a Running log
	with no lock means the run is gone - or that something cleared the lock
	out from under it. Either way the row is not going to close itself, and a
	list of permanently Running syncs is worse than useless.
	"""
	cutoff = add_to_date(now_datetime(), minutes=-STALE_AFTER_MINUTES)
	orphans = frappe.get_all(
		"Reput Sync Log",
		filters={"status": "Running", "started_on": ("<", cutoff)},
		pluck="name",
	)
	for name in orphans:
		frappe.db.set_value(
			"Reput Sync Log",
			name,
			{
				"status": "Failed",
				"ended_on": now_datetime(),
				"error_details": (
					"Closed by the scheduler: the run was still marked Running "
					"but held no lock, so it was no longer alive. Anything it "
					"had written is kept, and whatever it had not reached is "
					"still queued."
				),
			},
			update_modified=False,
		)
	if orphans:
		frappe.db.commit()
	return len(orphans)


def clear_stale_lock(force: bool = False) -> bool:
	"""Release a lock whose run is dead. Returns True if one was released."""
	settings = frappe.get_single("Reput Settings")
	if not settings.sync_running_since:
		return False

	if not force and not is_stale(
		settings.sync_running_since, settings.sync_heartbeat_at, now_datetime()
	):
		return False

	silence = lock_silence_minutes(
		settings.sync_running_since, settings.sync_heartbeat_at, now_datetime()
	)
	note = (
		f"Lock released after {silence:.0f} minutes without a heartbeat. "
		"The run was killed before it could finish - most often a deploy or a "
		"worker restart mid-sync. Records written before it died are kept; "
		"the rest are picked up by the next run."
	)

	for log in frappe.get_all(
		"Reput Sync Log", filters={"status": "Running"}, pluck="name"
	):
		frappe.db.set_value(
			"Reput Sync Log",
			log,
			{
				"status": "Failed",
				"ended_on": now_datetime(),
				"error_details": note,
			},
			update_modified=False,
		)

	frappe.db.set_value(
		"Reput Settings",
		None,
		{"sync_running_since": None, "sync_heartbeat_at": None},
		update_modified=False,
	)
	frappe.db.commit()
	frappe.clear_cache(doctype="Reput Settings")
	return True
