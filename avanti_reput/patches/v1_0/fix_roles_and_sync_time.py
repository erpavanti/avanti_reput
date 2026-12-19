# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Correct what the first install got wrong.

frappe/model/create_new.py forces every Time field to nowtime() when a
document is created, ignoring the field's declared default, so
Reput Settings.sync_time ended up as the install time instead of 02:00.

Also makes sure the roles exist and re-asserts the (updated_at, name)
indexes, both of which are free when they are already there.
"""

from avanti_reput.install import create_indexes, create_roles, set_default_sync_time


def execute():
	create_roles()
	create_indexes()
	set_default_sync_time()
