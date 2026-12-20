# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Run the unit tests from inside the site.

Frappe Cloud gives no bench shell, so `bench run-tests --app avanti_reput` is
not available on Avanti's staging or live sites. This runs exactly the same
assertions through a whitelisted method, so the suite can be exercised from
the Reput Settings form, or from any client that can call a method.

It is the same code `bench run-tests` would load - the three modules under
avanti_reput/tests - not a copy, so the two can never drift apart.
"""

import io
import time
import unittest

import frappe
from frappe import _

TEST_MODULES = (
	"avanti_reput.tests.test_parse",
	"avanti_reput.tests.test_hashing",
	"avanti_reput.tests.test_api_paging",
	"avanti_reput.tests.test_scheduler",
	"avanti_reput.tests.test_doctypes",
	"avanti_reput.tests.test_avt",
)

MANAGER_ROLES = ("Reput Integration Manager", "System Manager")


@frappe.whitelist()
def run_self_check(module: str | None = None) -> dict:
	"""Run the test suite and report what passed.

	`module` optionally narrows it to one of TEST_MODULES.
	"""
	if not set(frappe.get_roles()).intersection(MANAGER_ROLES):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	# One test sets Reput Settings.sync_running_since and clears it again.
	# If a sync were running, that cleanup would lift the cap the APIs rely on
	# for their high-water mark, so refuse rather than risk it.
	if frappe.db.get_single_value("Reput Settings", "sync_running_since"):
		frappe.throw(
			_("A sync is running. Wait for it to finish, then run the self check again.")
		)

	modules = [module] if module else list(TEST_MODULES)
	for name in modules:
		if name not in TEST_MODULES:
			frappe.throw(_("Unknown test module {0}").format(name))

	loader = unittest.TestLoader()
	suite = unittest.TestSuite()
	load_errors = []
	for name in modules:
		try:
			suite.addTests(loader.loadTestsFromName(name))
		except Exception as exc:
			load_errors.append({"test": name, "message": f"could not load: {exc}"})

	stream = io.StringIO()
	started = time.perf_counter()
	result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
	duration_ms = int((time.perf_counter() - started) * 1000)

	failures = [{"test": str(t), "message": _first_line(m)} for t, m in result.failures]
	errors = [{"test": str(t), "message": _first_line(m)} for t, m in result.errors]
	errors.extend(load_errors)

	total = result.testsRun
	failed = len(failures) + len(errors)

	return {
		"ok": failed == 0 and not load_errors,
		"total": total,
		"passed": total - len(result.failures) - len(result.errors),
		"failed": failed,
		"skipped": len(result.skipped),
		"duration_ms": duration_ms,
		"modules": modules,
		"failures": failures,
		"errors": errors,
		"output": stream.getvalue()[-20000:],
	}


def _first_line(traceback_text: str) -> str:
	"""The assertion message, without the whole traceback."""
	lines = [ln for ln in (traceback_text or "").strip().splitlines() if ln.strip()]
	return lines[-1] if lines else ""
