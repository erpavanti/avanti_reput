# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Install-time setup for avanti_reput.

Creates the two roles the integration needs and the composite indexes the
"changed since" queries rely on. Safe to run again: everything here checks
before it writes.
"""

import frappe

ROLES = (
	("Reput API", "The RePut API user. Read-only on the two register doctypes, nothing else."),
	("Reput Integration Manager", "Auriga / Avanti admins. Settings, logs and the sync buttons."),
)

# (updated_at, name) keyset paging, per plan.md section 6.0.
INDEXES = (
	("Reput Order Register", ["updated_at", "name"], "reput_ror_updated_at_name"),
	("Reput Style Data", ["updated_at", "name"], "reput_rsd_updated_at_name"),
)


def after_install():
	create_roles()
	create_indexes()
	frappe.db.commit()


def create_roles():
	for name, description in ROLES:
		if frappe.db.exists("Role", name):
			continue
		frappe.get_doc(
			{
				"doctype": "Role",
				"role_name": name,
				"desk_access": 1 if name == "Reput Integration Manager" else 0,
				"is_custom": 1,
				"description": description,
			}
		).insert(ignore_permissions=True)


def create_indexes():
	for doctype, columns, index_name in INDEXES:
		table = f"tab{doctype}"
		if not frappe.db.table_exists(doctype):
			continue
		existing = frappe.db.sql(
			"""SELECT 1 FROM information_schema.statistics
			WHERE table_schema = DATABASE() AND table_name = %s AND index_name = %s
			LIMIT 1""",
			(table, index_name),
		)
		if existing:
			continue
		frappe.db.add_index(doctype, columns, index_name=index_name)
