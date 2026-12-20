# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""plan.md 13-1: the AVT code, and the three things that can silently break it.

RePut organises every data point against this code. If it comes out wrong,
nothing errors - the data just lands under the wrong key, and nobody finds out
from a log.
"""

import json
import pathlib
import unittest

from avanti_reput.utils import avt

SETTINGS_JSON = (
	pathlib.Path(__file__).parent.parent
	/ "avanti_reput" / "doctype" / "reput_settings" / "reput_settings.json"
)
QUERIES_PY = pathlib.Path(__file__).parent.parent / "sync" / "queries.py"


def _avt_code_source_field():
	meta = json.loads(SETTINGS_JSON.read_text())
	return next(f for f in meta["fields"] if f["fieldname"] == "avt_code_source")


class TestGetAvtCode(unittest.TestCase):
	def _row(self, **overrides):
		row = {
			"item_code": "FG-HG-001321",
			"custom_old_item_code": "WA05",
			"customer_item_code": "CUST-9",
			"custom_buyer_item_code": "BUY-9",
		}
		row.update(overrides)
		return row

	def test_reads_the_old_item_code(self):
		self.assertEqual(
			avt.get_avt_code(self._row(), avt.SOURCE_OLD_ITEM_CODE), "WA05"
		)

	def test_a_style_code_is_shared_by_its_variants(self):
		# The whole point: one AVT code, many item codes. Not a collision.
		colours = [
			self._row(item_code="FG-HG-001321"),
			self._row(item_code="FG-HG-001249"),
			self._row(item_code="FG-HG-001248"),
		]
		codes = {avt.get_avt_code(r, avt.SOURCE_OLD_ITEM_CODE) for r in colours}
		self.assertEqual(codes, {"WA05"})

	def test_blank_falls_back_to_the_item_code(self):
		# About one FG item in ten has no old code. An empty AVT code would be
		# an unusable key, so the item code stands in.
		for blank in ("", "   ", None):
			self.assertEqual(
				avt.get_avt_code(
					self._row(custom_old_item_code=blank), avt.SOURCE_OLD_ITEM_CODE
				),
				"FG-HG-001321",
			)

	def test_a_missing_key_falls_back_too(self):
		# The Item join is a LEFT one, so a line whose Item is gone arrives
		# without the key at all, not merely with it empty.
		row = {"item_code": "FG-HG-001321"}
		self.assertEqual(
			avt.get_avt_code(row, avt.SOURCE_OLD_ITEM_CODE), "FG-HG-001321"
		)

	def test_surrounding_space_is_dropped(self):
		self.assertEqual(
			avt.get_avt_code(
				self._row(custom_old_item_code="  WA05  "), avt.SOURCE_OLD_ITEM_CODE
			),
			"WA05",
		)

	def test_the_other_sources_still_work(self):
		row = self._row()
		self.assertEqual(avt.get_avt_code(row, avt.SOURCE_ITEM_CODE), "FG-HG-001321")
		self.assertEqual(avt.get_avt_code(row, avt.SOURCE_CUSTOMER_ITEM_CODE), "CUST-9")
		self.assertEqual(avt.get_avt_code(row, avt.SOURCE_BUYER_ITEM_CODE), "BUY-9")

	def test_an_unknown_source_does_not_blow_up(self):
		self.assertEqual(avt.get_avt_code(self._row(), "something else"), "WA05")

	def test_an_object_works_as_well_as_a_dict(self):
		class Row:
			item_code = "FG-HG-001321"
			custom_old_item_code = "WA05"

		self.assertEqual(avt.get_avt_code(Row(), avt.SOURCE_OLD_ITEM_CODE), "WA05")


class TestSourcesAgreeWithTheRestOfTheApp(unittest.TestCase):
	"""The setting, the query and SOURCE_FIELD have to stay in step.

	Each of these drifting apart fails the same quiet way: get_avt_code() finds
	nothing under the configured field and falls back to the item code, so every
	record goes out keyed correctly-looking and wrong.
	"""

	def test_every_source_is_offered_in_the_setting(self):
		offered = set(_avt_code_source_field()["options"].split(chr(10)))
		self.assertEqual(offered, set(avt.SOURCE_FIELD), "setting and avt.py disagree")

	def test_the_setting_defaults_to_the_old_item_code(self):
		self.assertEqual(
			_avt_code_source_field()["default"], avt.SOURCE_OLD_ITEM_CODE
		)

	def test_the_context_query_selects_every_source_field(self):
		sql = QUERIES_PY.read_text()
		start = sql.index("def get_so_item_context")
		end = sql.index("def ", start + 10)
		context_query = sql[start:end]
		for fieldname in avt.SOURCE_FIELD.values():
			self.assertIn(
				fieldname,
				context_query,
				f"{fieldname} is a configurable AVT source but the context "
				"query never selects it, so choosing it would silently fall "
				"back to the item code",
			)

	def test_read_fields_covers_every_source(self):
		self.assertEqual(set(avt.READ_FIELDS), set(avt.SOURCE_FIELD.values()))


if __name__ == "__main__":
	unittest.main()
