# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""The doctype definitions have to match what Frappe will go looking for.

This exists because of a bug that cost a night. "Reput API Log" had a
controller class called ReputApiLog, built by capitalising each word of the
folder name. Frappe does not do that: it takes the doctype name and removes
the spaces, so it wanted ReputAPILog. The lookup failed, Frappe raised
ImportError, and remove_orphan_doctypes() - which deletes any DocType whose
controller will not import - removed the doctype on every migrate. It was
created and deleted on each deploy, and the only symptom was that no API call
could be logged.

Nothing about that was visible from the outside, so it is a test now.
"""

import ast
import json
import pathlib
import unittest

DOCTYPE_DIR = pathlib.Path(__file__).parent.parent / "avanti_reput" / "doctype"


def doctype_files():
	for folder in sorted(DOCTYPE_DIR.iterdir()):
		if not folder.is_dir() or folder.name.startswith("_"):
			continue
		path = folder / f"{folder.name}.json"
		if path.is_file():
			yield folder, json.loads(path.read_text())


class TestControllerClassNames(unittest.TestCase):
	def test_every_controller_defines_the_class_frappe_looks_for(self):
		for folder, meta in doctype_files():
			with self.subTest(doctype=meta["name"]):
				# frappe/model/base_document.py: import_controller()
				expected = meta["name"].replace(" ", "").replace("-", "")
				controller = folder / f"{folder.name}.py"
				self.assertTrue(controller.is_file(), f"{meta['name']} has no controller")

				classes = [
					node.name
					for node in ast.parse(controller.read_text()).body
					if isinstance(node, ast.ClassDef)
				]
				self.assertIn(
					expected,
					classes,
					f"{meta['name']}: Frappe will look for {expected!r}, found {classes}. "
					"A mismatch makes remove_orphan_doctypes() delete the doctype.",
				)

	def test_the_acronym_case_specifically(self):
		# The one that bit us: capitalising each word gives ReputApiLog.
		# Frappe wants ReputAPILog.
		self.assertEqual("Reput API Log".replace(" ", ""), "ReputAPILog")


class TestDoctypeJson(unittest.TestCase):
	def test_field_order_matches_fields(self):
		for folder, meta in doctype_files():
			with self.subTest(doctype=meta["name"]):
				self.assertEqual(
					set(meta["field_order"]),
					{f["fieldname"] for f in meta["fields"]},
					f"{meta['name']}: field_order and fields disagree",
				)

	def test_no_duplicate_fieldnames(self):
		for folder, meta in doctype_files():
			with self.subTest(doctype=meta["name"]):
				names = [f["fieldname"] for f in meta["fields"]]
				self.assertEqual(len(names), len(set(names)), f"{meta['name']}: duplicate fieldname")

	def test_every_doctype_is_in_our_module(self):
		for folder, meta in doctype_files():
			with self.subTest(doctype=meta["name"]):
				self.assertEqual(meta["module"], "Avanti Reput")

	def test_folder_name_matches_doctype_name(self):
		for folder, meta in doctype_files():
			with self.subTest(doctype=meta["name"]):
				scrubbed = meta["name"].replace(" ", "_").replace("-", "_").lower()
				self.assertEqual(folder.name, scrubbed)


class TestApiLogDatetimeColumns(unittest.TestCase):
	"""Every Datetime column of Reput API Log must be written as a datetime.

	The envelope carries offset-aware ISO 8601, which is what RePut gets and
	what a Datetime column refuses: MariaDB answers *Incorrect datetime value
	'...+05:30'*, the insert dies, and the log row, the share rows and the
	share state all go with it - while the caller still gets 200 and its
	records. Only paged calls carry a mark, so lookups and errors logged
	perfectly and the gap read as quiet traffic, not a broken write.
	"""

	def _log_field_dicts(self):
		"""Every dict literal in logging.py that builds a Reput API Log row."""
		tree = ast.parse(
			(pathlib.Path(__file__).parent.parent / "api" / "logging.py").read_text()
		)
		found = []
		for node in ast.walk(tree):
			if not isinstance(node, ast.Dict):
				continue
			for key, value in zip(node.keys, node.values):
				if (
					isinstance(key, ast.Constant)
					and key.value == "doctype"
					and isinstance(value, ast.Constant)
					and value.value == "Reput API Log"
				):
					found.append(node)
		return found

	def test_there_are_writers_to_check(self):
		# A test that silently checks nothing is worse than no test.
		self.assertTrue(self._log_field_dicts(), "no Reput API Log writer found")

	def test_every_datetime_field_goes_through_as_datetime(self):
		datetime_fields = {
			field["fieldname"]
			for field in json.loads(
				(DOCTYPE_DIR / "reput_api_log" / "reput_api_log.json").read_text()
			)["fields"]
			if field["fieldtype"] == "Datetime"
		}
		self.assertTrue(datetime_fields)

		for node in self._log_field_dicts():
			for key, value in zip(node.keys, node.values):
				if not isinstance(key, ast.Constant) or key.value not in datetime_fields:
					continue
				wrapped = (
					isinstance(value, ast.Call)
					and getattr(value.func, "id", None) == "_as_datetime"
				)
				self.assertTrue(
					wrapped,
					f"{key.value} is written as {ast.unparse(value)}, "
					"not through _as_datetime()",
				)


if __name__ == "__main__":
	unittest.main()
