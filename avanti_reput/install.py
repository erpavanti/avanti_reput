# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Install-time setup for avanti_reput.

Everything here is safe to run again, and the patch in
avanti_reput.patches.v1_0.fix_roles_and_sync_time runs the same functions, so
a site that was installed before these fixes gets them on the next migrate.
"""

import frappe

#: desk_access 0 for the API role: the RePut user is an integration account and
#: must not be able to open the desk (plan.md section 7).
ROLES = (
	{
		"name": "Reput API",
		"desk_access": 0,
		"description": "The RePut API user. Read-only on the two register doctypes, nothing else.",
	},
	{
		"name": "Reput Integration Manager",
		"desk_access": 1,
		"description": "Auriga / Avanti admins. Settings, logs and the sync buttons.",
	},
)

# (updated_at, name) keyset paging, per plan.md section 6.0.
INDEXES = (
	("Reput Order Register", ["updated_at", "name"], "reput_ror_updated_at_name"),
	("Reput Style Data", ["updated_at", "name"], "reput_rsd_updated_at_name"),
)

DEFAULT_SYNC_TIME = "02:00:00"


def after_install():
	create_roles()
	create_indexes()
	set_default_sync_time()
	frappe.db.commit()


def create_roles():
	"""Create the two roles, or correct them if they already exist.

	Frappe auto-creates any role named in a DocType's permissions while the
	doctypes are being synced, which happens before after_install runs. Those
	auto-created roles come with desk_access on, so this has to correct them
	rather than skip them.
	"""
	for role in ROLES:
		if frappe.db.exists("Role", role["name"]):
			existing = frappe.get_doc("Role", role["name"])
			if (
				existing.desk_access == role["desk_access"]
				and existing.description == role["description"]
			):
				continue
			existing.desk_access = role["desk_access"]
			existing.description = role["description"]
			existing.save(ignore_permissions=True)
			continue

		frappe.get_doc(
			{
				"doctype": "Role",
				"role_name": role["name"],
				"desk_access": role["desk_access"],
				"is_custom": 1,
				"description": role["description"],
			}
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
	if frappe.utils.get_time(settings.sync_time or "00:00:00") == frappe.utils.get_time(
		DEFAULT_SYNC_TIME
	):
		return

	frappe.db.set_value(
		"Reput Settings", None, "sync_time", DEFAULT_SYNC_TIME, update_modified=False
	)
