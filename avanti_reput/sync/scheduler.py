# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""The only scheduler entry point.

hooks.py calls tick() every 15 minutes. It reads the schedule out of
Reput Settings rather than out of hooks.py, so Avanti can move the sync time,
or stop it altogether, without a deploy.

tick() does nothing at all - no queries, no queue job - unless both
`enabled` and `sync_enabled` are on.
"""

import frappe
from frappe.utils import cint, get_datetime, get_time, getdate, now_datetime


def tick():
	settings = frappe.get_cached_doc("Reput Settings")

	if not cint(settings.enabled) or not cint(settings.sync_enabled):
		return

	if not settings.backfill_from_date:
		# No cut-off date set, so there is no defined scope to sync.
		return

	today = getdate()
	if settings.last_scheduled_run_date and getdate(settings.last_scheduled_run_date) >= today:
		# Already started today's run.
		return

	if now_datetime().time() < get_time(settings.sync_time or "02:00:00"):
		# Not time yet.
		return

	if settings.sync_running_since:
		# A run is still going. Leave last_scheduled_run_date alone so this
		# tick comes back in 15 minutes.
		return

	# Claim the day before enqueueing, so two workers ticking at the same
	# moment cannot both start a run.
	frappe.db.set_value(
		"Reput Settings", None, "last_scheduled_run_date", today, update_modified=False
	)
	frappe.db.commit()

	from avanti_reput.sync import enqueue_incremental_sync

	enqueue_incremental_sync(sync_type="Incremental")
