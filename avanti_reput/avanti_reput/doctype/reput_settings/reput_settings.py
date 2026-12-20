# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

#: plan.md section 4.1 - carbon-reporting audits look back over a full
#: reporting year, so logs are never kept for less than this.
MIN_LOG_RETENTION_DAYS = 400

MANAGER_ROLES = ("Reput Integration Manager", "System Manager")

#: Fields the running sync owns. They are read-only on the form, but a save
#: still posts them back exactly as they were when the page was loaded - so a
#: form opened before a sync started would write NULL over a live lock the
#: moment someone saved an unrelated setting. These are restored from the
#: database on every save; only the sync itself writes them, through db_set,
#: which does not pass through validate().
RUNTIME_FIELDS = (
	"sync_running_since",
	"sync_heartbeat_at",
	"last_successful_sync",
	"last_scheduled_run_date",
	"pending_watermark_to",
)


class ReputSettings(Document):
	def keep_runtime_fields(self):
		keep_runtime_fields_for(self)

	def validate(self):
		self.keep_runtime_fields()
		self.log_retention_days = max(
			cint(self.log_retention_days) or 730, MIN_LOG_RETENTION_DAYS
		)
		if cint(self.sync_batch_size) < 1:
			self.sync_batch_size = 50
		if cint(self.chunk_size) < 1:
			self.chunk_size = 300
		if cint(self.max_run_minutes) < 1:
			self.max_run_minutes = 10
		if cint(self.api_max_page_size) < 1:
			self.api_max_page_size = 500
		if cint(self.freeze_after_days) < 0:
			self.freeze_after_days = 30
		if cint(self.refresh_on_request_hours) < 0:
			self.refresh_on_request_hours = 24

		if cint(self.enabled) and not self.backfill_from_date:
			frappe.throw(
				_("Set <b>Pick Data From Date</b> before enabling the integration. "
				  "It is the cut-off: only Sales Orders dated on or after it are ever picked up.")
			)


def keep_runtime_fields_for(doc):
	"""Put the sync's own fields back to whatever is in the database."""
	stored = frappe.db.get_singles_dict("Reput Settings")
	for fieldname in RUNTIME_FIELDS:
		doc.set(fieldname, stored.get(fieldname) or None)


def get_settings():
	"""The one way the rest of the app reads settings."""
	return frappe.get_cached_doc("Reput Settings")


def is_enabled() -> bool:
	return bool(cint(frappe.db.get_single_value("Reput Settings", "enabled")))


def check_manager():
	roles = set(frappe.get_roles())
	if not roles.intersection(MANAGER_ROLES):
		frappe.throw(_("Not permitted"), frappe.PermissionError)


@frappe.whitelist()
def enqueue_sync():
	"""Settings button: Sync Now."""
	check_manager()
	if not is_enabled():
		frappe.throw(_("The RePut integration is disabled. Tick <b>Enabled</b> first."))

	from avanti_reput.sync import enqueue_incremental_sync

	enqueue_incremental_sync(sync_type="Incremental")
	return _("Sync queued. Watch it in Reput Sync Log.")


@frappe.whitelist()
def enqueue_full_rebuild():
	"""Settings button: Full Rebuild. System Manager only, per plan.md section 4.1."""
	if "System Manager" not in frappe.get_roles():
		frappe.throw(_("Only a System Manager can run a full rebuild."), frappe.PermissionError)
	if not is_enabled():
		frappe.throw(_("The RePut integration is disabled. Tick <b>Enabled</b> first."))

	from avanti_reput.sync import enqueue_full_rebuild as _enqueue

	_enqueue()
	return _("Full rebuild queued. Watch it in Reput Sync Log.")


@frappe.whitelist()
def clear_stuck_sync():
	"""Settings button: release a lock left behind by a run that was killed.

	A killed worker never runs run_sync's finally block, so sync_running_since
	stays set. That is not cosmetic: the APIs cap their high-water mark at it
	(plan.md section 6.0), so RePut would be served nothing newer than the
	moment the dead run started, and the scheduler would never start another
	sync. The tick clears a stale lock by itself within 15 minutes; this is
	for when you do not want to wait.
	"""
	check_manager()

	from avanti_reput.sync.scheduler import clear_stale_lock

	if clear_stale_lock(force=True):
		return _("Lock released. The next sync can start, and the APIs are serving normally again.")
	return _("No sync lock is set. Nothing to clear.")


@frappe.whitelist()
def repair_doctypes():
	"""Settings button: put back any doctype of this app the site is missing.

	A migrate re-imports a doctype only when its JSON has changed, so a row
	that disappears for any other reason stays gone however many times the
	app is deployed. Reput API Log was missing for days that way, and the
	only symptom was that no API call was ever logged - the endpoints kept
	answering 200. This is the one-click way out; it imports only what is
	absent, so it is safe to press at any time.
	"""
	check_manager()

	from avanti_reput.patches.v1_5.restore_missing_doctypes import restore_missing_doctypes

	restored = restore_missing_doctypes()
	if restored:
		return _("Restored: {0}.").format(", ".join(restored))
	return _("Every doctype is present. Nothing to repair.")


@frappe.whitelist()
def queue_status() -> dict:
	"""How much work is done and how much is still waiting."""
	check_manager()

	from avanti_reput.sync import queue

	counts = queue.counts()
	total = sum(counts.values())
	return {
		"pending": counts[queue.PENDING],
		"done": counts[queue.DONE],
		"failed": counts[queue.FAILED],
		"total": total,
		"percent": round(100.0 * (total - counts[queue.PENDING]) / total, 1) if total else 100.0,
	}


@frappe.whitelist()
def continue_sync():
	"""Settings button: drain the next chunk now, without planning new work."""
	check_manager()
	if not is_enabled():
		frappe.throw(_("The RePut integration is disabled. Tick <b>Enabled</b> first."))

	from avanti_reput.sync import enqueue_continue, queue

	pending = queue.pending_count()
	if not pending:
		return _("Nothing is pending.")

	enqueue_continue()
	return _("Queued. {0} lines still to process.").format(pending)


@frappe.whitelist()
def requeue_failed():
	"""Settings button: put failed lines back in the queue."""
	check_manager()

	from avanti_reput.sync import queue

	count = queue.requeue_failed()
	return _("{0} failed lines put back in the queue.").format(count)


@frappe.whitelist()
def clear_queue():
	"""Settings button: throw the queue away. System Manager only."""
	if "System Manager" not in frappe.get_roles():
		frappe.throw(_("Only a System Manager can clear the queue."), frappe.PermissionError)

	from avanti_reput.sync import queue

	count = queue.clear()
	return _("{0} queue rows removed. Nothing in the registers is touched.").format(count)
