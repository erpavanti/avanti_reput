# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Correct what the first install got wrong.

1. Frappe auto-creates the roles named in a DocType's permissions while the
   doctypes are synced, which is before after_install runs, and gives them
   desk access. `Reput API` is an integration account and must not be able to
   open the desk (plan.md section 7).

2. frappe/model/create_new.py forces every Time field to nowtime() when a
   document is created, ignoring the field's declared default, so
   Reput Settings.sync_time ended up as the install time instead of 02:00.

3. Re-asserts the (updated_at, name) indexes, which is free when they exist.
"""

from avanti_reput.install import create_indexes, create_roles, set_default_sync_time


def execute():
	create_roles()
	create_indexes()
	set_default_sync_time()
