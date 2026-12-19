# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Install-time setup for avanti_reput.

Everything here is safe to run again, and the patch in
avanti_reput.patches.v1_0.fix_roles_and_sync_time runs the same functions, so
a site installed before these fixes gets them on the next migrate.
"""

import frappe
from frappe.utils import get_time

from avanti_reput.patches.v1_4.force_sync_doctypes import force_sync_doctypes

#: The two roles the integration needs. Frappe usually creates them itself
#: while the doctypes are synced, because they are named in the doctype
#: permissions; this is only for the case where it has not.
#:
#: desk_access is deliberately left at Frappe's default of 1. plan.md section 7
#: asks for a System User with no desk login, and that is a property of the
#: user, not of the role: Role.on_update turns every holder of a role into a
#: Website User the moment desk_access goes to 0, which is the opposite of
#: what the plan asks for. The RePut user is kept out of the desk by never
#: giving it a password - it authenticates with an API key and secret.
ROLE_NAMES = ("Reput API", "Reput Integration Manager")

# (updated_at, name) keyset paging, per plan.md section 6.0.
INDEXES = (
	("Reput Order Register", ["updated_at", "name"], "reput_ror_updated_at_name"),
	("Reput Style Data", ["updated_at", "name"], "reput_rsd_updated_at_name"),
)

DEFAULT_SYNC_TIME = "02:00:00"


def after_install():
	force_sync_doctypes()
	create_roles()
	create_indexes()
	set_default_sync_time()
	frappe.db.commit()


def create_roles():
	for name in ROLE_NAMES:
		if frappe.db.exists("Role", name):
			continue
		frappe.get_doc(
			{"doctype": "Role", "role_name": name, "is_custom": 1}
		).insert(ignore_permissions=True)


def create_indexes():
	for doctype, columns, index_name in INDEXES:
		if not frappe.db.table_exists(doctype):
			continue
		# add_index is a no-op when the index is already there.
		frappe.db.add_index(doctype, columns, index_name=index_name)


def set_default_sync_time():
	"""Put the daily sync back to 02:00, where the declared default cannot.

	frappe/model/create_new.py sets every Time field to nowtime() when a
	document is created, unconditionally and whatever default the field
	declares. So Reput Settings.sync_time comes out as the moment the app was
	installed. This only touches a site where the sync has never run, so a
	time Avanti chose themselves is never overwritten.
	"""
	settings = frappe.get_single("Reput Settings")
	if settings.enabled or settings.last_scheduled_run_date or settings.last_successful_sync:
		return
	if get_time(settings.sync_time or "00:00:00") == get_time(DEFAULT_SYNC_TIME):
		return

	frappe.db.set_value(
		"Reput Settings", None, "sync_time", DEFAULT_SYNC_TIME, update_modified=False
	)
