# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""plan.md section 10: cursor encode/decode and the high-water-mark rule.

Run with: bench --site <site> run-tests --app avanti_reput
"""

import unittest
from datetime import datetime, timedelta

import frappe
from frappe.utils import now_datetime

from avanti_reput.api import v1
from avanti_reput.utils.dt import EPOCH, from_iso, to_iso


class TestCursor(unittest.TestCase):
	def test_round_trip(self):
		updated_at = datetime(2026, 12, 19, 2, 4, 51, 418201)
		hwm = datetime(2026, 12, 19, 9, 15, 4, 112233)

		cursor = v1._encode_cursor(updated_at, "RSD-00123", hwm, v1.STYLE_DOCTYPE)
		decoded = v1._decode_cursor(cursor, v1.STYLE_DOCTYPE)

		self.assertEqual(decoded["n"], "RSD-00123")
		self.assertEqual(from_iso(decoded["u"]), updated_at)
		self.assertEqual(from_iso(decoded["h"]), hwm)

	def test_cursor_is_url_safe_and_unpadded(self):
		cursor = v1._encode_cursor(now_datetime(), "ROR-00001", now_datetime(), v1.ORDER_DOCTYPE)
		self.assertNotIn("=", cursor)
		self.assertNotIn("+", cursor)
		self.assertNotIn("/", cursor)

	def test_cursor_of_the_other_endpoint_is_rejected(self):
		cursor = v1._encode_cursor(now_datetime(), "ROR-1", now_datetime(), v1.ORDER_DOCTYPE)
		with self.assertRaises(v1.ReputApiError) as caught:
			v1._decode_cursor(cursor, v1.STYLE_DOCTYPE)
		self.assertEqual(caught.exception.status, 400)
		self.assertEqual(caught.exception.code, "INVALID_PARAMS")

	def test_garbage_cursor_is_rejected(self):
		for bad in ("not-base64!!", "", "eyJ4IjoxfQ"):
			with self.assertRaises(v1.ReputApiError):
				v1._decode_cursor(bad, v1.ORDER_DOCTYPE)


class TestSince(unittest.TestCase):
	def test_missing_since_is_the_epoch(self):
		self.assertEqual(v1._parse_since(None), EPOCH)
		self.assertEqual(v1._parse_since(""), EPOCH)

	def test_offset_aware_since_is_converted_to_site_time(self):
		self.assertIsInstance(v1._parse_since("2026-12-18T02:30:00.000000+05:30"), datetime)

	def test_zulu_time_is_accepted(self):
		self.assertIsInstance(v1._parse_since("1970-01-01T00:00:00Z"), datetime)

	def test_bad_since_is_a_400(self):
		with self.assertRaises(v1.ReputApiError) as caught:
			v1._parse_since("18-12-2026")
		self.assertEqual(caught.exception.status, 400)

	def test_iso_round_trip_keeps_microseconds(self):
		value = datetime(2026, 12, 19, 2, 4, 51, 418201)
		self.assertEqual(from_iso(to_iso(value)), value)


class TestPageSize(unittest.TestCase):
	def test_default_and_limits(self):
		self.assertEqual(v1._page_size(None, 200, 500), 200)
		self.assertEqual(v1._page_size("50", 200, 500), 50)

	def test_over_max_is_a_400(self):
		with self.assertRaises(v1.ReputApiError) as caught:
			v1._page_size(5000, 200, 500)
		self.assertEqual(caught.exception.code, "INVALID_PARAMS")

	def test_zero_and_nonsense_are_400(self):
		for bad in (0, -1, "many"):
			with self.assertRaises(v1.ReputApiError):
				v1._page_size(bad, 200, 500)


class TestHighWaterMark(unittest.TestCase):
	"""plan.md section 6.0: no row written by a running sync is ever served."""

	def tearDown(self):
		frappe.db.set_value("Reput Settings", None, "sync_running_since", None)

	def test_trails_now_by_the_lag(self):
		frappe.db.set_value("Reput Settings", None, "sync_running_since", None)
		hwm = v1._high_water_mark()
		gap = (now_datetime() - hwm).total_seconds()
		self.assertGreaterEqual(gap, v1.HWM_LAG_SECONDS - 1)

	def test_capped_by_a_running_sync(self):
		running = now_datetime() - timedelta(hours=2)
		frappe.db.set_value("Reput Settings", None, "sync_running_since", running)
		self.assertLessEqual(v1._high_water_mark(), running)


class TestChangeType(unittest.TestCase):
	def test_never_shared_is_new(self):
		row = frappe._dict(record_status="Active", last_shared_updated_at=None)
		self.assertEqual(v1._change_type(row), "new")

	def test_shared_before_is_updated(self):
		row = frappe._dict(record_status="Active", last_shared_updated_at=now_datetime())
		self.assertEqual(v1._change_type(row), "updated")

	def test_cancelled_wins(self):
		row = frappe._dict(record_status="Cancelled", last_shared_updated_at=now_datetime())
		self.assertEqual(v1._change_type(row), "cancelled")
