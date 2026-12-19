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


class ReputSettings(Document):
	def validate(self):
		self.log_retention_days = max(
			cint(self.log_retention_days) or 730, MIN_LOG_RETENTION_DAYS
		)
		if cint(self.sync_batch_size) < 1:
			self.sync_batch_size = 200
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
