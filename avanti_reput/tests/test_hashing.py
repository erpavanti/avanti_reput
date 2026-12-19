# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""plan.md section 10: the data hash is stable, and only real changes move it."""

import unittest

from avanti_reput.sync import hashing


class TestDataHash(unittest.TestCase):
	def test_key_order_does_not_matter(self):
		a = {"avt_code": "AVT-1", "order_qty": 3024, "uom": "Pcs"}
		b = {"uom": "Pcs", "avt_code": "AVT-1", "order_qty": 3024}
		self.assertEqual(hashing.data_hash(a), hashing.data_hash(b))

	def test_nested_key_order_does_not_matter(self):
		a = {"order": {"qty": 1, "uom": "Pcs"}, "materials": [{"x": 1, "y": 2}]}
		b = {"materials": [{"y": 2, "x": 1}], "order": {"uom": "Pcs", "qty": 1}}
		self.assertEqual(hashing.data_hash(a), hashing.data_hash(b))

	def test_changed_qty_changes_the_hash(self):
		a = {"avt_code": "AVT-1", "order_qty": 3024}
		b = {"avt_code": "AVT-1", "order_qty": 3025}
		self.assertNotEqual(hashing.data_hash(a), hashing.data_hash(b))

	def test_list_order_does_matter(self):
		# Child rows are built in a defined order; a reordering is a real change.
		a = {"materials": [{"item_code": "A"}, {"item_code": "B"}]}
		b = {"materials": [{"item_code": "B"}, {"item_code": "A"}]}
		self.assertNotEqual(hashing.data_hash(a), hashing.data_hash(b))

	def test_volatile_fields_are_excluded(self):
		a = {"avt_code": "AVT-1", "data_as_of": "2026-12-19 02:00:00", "stale": False}
		b = {"avt_code": "AVT-1", "data_as_of": "2026-12-20 02:00:00", "stale": True}
		self.assertEqual(hashing.data_hash(a), hashing.data_hash(b))

	def test_share_fields_are_excluded(self):
		a = {"avt_code": "AVT-1", "share_count": 1, "last_shared_on": "2026-12-19 09:00:00"}
		b = {"avt_code": "AVT-1", "share_count": 9, "last_shared_on": "2026-12-25 09:00:00"}
		self.assertEqual(hashing.data_hash(a), hashing.data_hash(b))

	def test_volatile_fields_are_excluded_inside_children(self):
		a = {"rows": [{"qty": 1, "updated_at": "2026-12-19 02:00:00"}]}
		b = {"rows": [{"qty": 1, "updated_at": "2027-01-01 02:00:00"}]}
		self.assertEqual(hashing.data_hash(a), hashing.data_hash(b))

	def test_none_and_missing_differ(self):
		# Fields we have no data for are sent as null, never dropped
		# (plan.md section 6.2), so the two must not hash alike.
		self.assertNotEqual(hashing.data_hash({"a": 1, "b": None}), hashing.data_hash({"a": 1}))

	def test_hash_is_hex_sha256(self):
		digest = hashing.data_hash({"a": 1})
		self.assertEqual(len(digest), 64)
		int(digest, 16)

	def test_response_hash_matches_bytes_sent(self):
		body = '{"request_id":"abc","count":0}'
		self.assertEqual(hashing.response_hash(body), hashing.response_hash(body))
		self.assertNotEqual(hashing.response_hash(body), hashing.response_hash(body + " "))


if __name__ == "__main__":
	unittest.main()
