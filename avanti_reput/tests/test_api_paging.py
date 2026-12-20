# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""plan.md section 10: cursor paging and the high-water-mark rule.

These run anywhere - no site, no bench. The site timezone is pinned so the
assertions are about our own logic and not about however the machine running
them happens to be configured.
"""

import unittest
from datetime import datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

import frappe

from avanti_reput.api import v1
from avanti_reput.utils import dt as dtutil
from avanti_reput.utils.dt import EPOCH

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 19, 22, 30, 0)


def _tz():
	return IST


class SiteTimezoneFixed(unittest.TestCase):
	"""Pins the site timezone so these need no System Settings."""

	def setUp(self):
		patcher = mock.patch.object(dtutil, "site_tz", _tz)
		patcher.start()
		self.addCleanup(patcher.stop)


class TestCursor(SiteTimezoneFixed):
	def test_round_trip(self):
		updated_at = datetime(2026, 12, 19, 2, 4, 51, 418201)
		hwm = datetime(2026, 12, 19, 9, 15, 4, 112233)

		cursor = v1._encode_cursor(updated_at, "RSD-00123", hwm, v1.STYLE_DOCTYPE)
		decoded = v1._decode_cursor(cursor, v1.STYLE_DOCTYPE)

		self.assertEqual(decoded["n"], "RSD-00123")
		self.assertEqual(dtutil.from_iso(decoded["u"]), updated_at)
		self.assertEqual(dtutil.from_iso(decoded["h"]), hwm)

	def test_cursor_is_url_safe_and_unpadded(self):
		cursor = v1._encode_cursor(NOW, "ROR-00001", NOW, v1.ORDER_DOCTYPE)
		for bad in ("=", "+", "/"):
			self.assertNotIn(bad, cursor)

	def test_cursor_of_the_other_endpoint_is_rejected(self):
		cursor = v1._encode_cursor(NOW, "ROR-1", NOW, v1.ORDER_DOCTYPE)
		with self.assertRaises(v1.ReputApiError) as caught:
			v1._decode_cursor(cursor, v1.STYLE_DOCTYPE)
		self.assertEqual(caught.exception.status, 400)
		self.assertEqual(caught.exception.code, "INVALID_PARAMS")

	def test_garbage_cursor_is_rejected(self):
		for bad in ("not-base64!!", "", "eyJ4IjoxfQ"):
			with self.assertRaises(v1.ReputApiError):
				v1._decode_cursor(bad, v1.ORDER_DOCTYPE)


class TestSince(SiteTimezoneFixed):
	def test_missing_since_is_the_epoch(self):
		self.assertEqual(v1._parse_since(None), EPOCH)
		self.assertEqual(v1._parse_since(""), EPOCH)

	def test_offset_aware_since_is_converted_to_site_time(self):
		# 02:30 IST is 02:30 in site time, because the site is IST.
		self.assertEqual(
			v1._parse_since("2026-12-18T02:30:00.000000+05:30"),
			datetime(2026, 12, 18, 2, 30, 0),
		)

	def test_a_utc_since_is_shifted(self):
		# 00:00Z is 05:30 IST.
		self.assertEqual(
			v1._parse_since("2026-12-18T00:00:00Z"), datetime(2026, 12, 18, 5, 30, 0)
		)

	def test_bad_since_is_a_400(self):
		with self.assertRaises(v1.ReputApiError) as caught:
			v1._parse_since("18-12-2026")
		self.assertEqual(caught.exception.status, 400)

	def test_iso_round_trip_keeps_microseconds(self):
		value = datetime(2026, 12, 19, 2, 4, 51, 418201)
		self.assertEqual(dtutil.from_iso(dtutil.to_iso(value)), value)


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
	"""plan.md section 6.0. If this rule breaks, rows are lost silently."""

	def test_trails_now_by_the_lag(self):
		hwm = v1.high_water_mark(NOW, None)
		self.assertEqual(hwm, NOW - timedelta(seconds=v1.HWM_LAG_SECONDS))

	def test_capped_by_a_running_sync(self):
		running = NOW - timedelta(hours=2)
		self.assertEqual(v1.high_water_mark(NOW, running), running)

	def test_the_earlier_of_the_two_always_wins(self):
		# A sync that started one second ago is later than now - 5s, so the
		# lag still decides. H is always the earlier bound, never the later:
		# taking the later one would serve rows that are not safely committed.
		running = NOW - timedelta(seconds=1)
		self.assertEqual(
			v1.high_water_mark(NOW, running), NOW - timedelta(seconds=v1.HWM_LAG_SECONDS)
		)

	def test_a_sync_older_than_the_lag_wins_over_the_lag(self):
		running = NOW - timedelta(seconds=v1.HWM_LAG_SECONDS + 30)
		self.assertEqual(v1.high_water_mark(NOW, running), running)

	def test_a_finished_sync_does_not_cap(self):
		self.assertGreater(v1.high_water_mark(NOW, None), NOW - timedelta(minutes=1))


class TestUnusableLock(unittest.TestCase):
	"""A lock value that cannot be a running sync must cap nothing.

	On 20 Dec 2026 staging answered both endpoints 200 with count 0 for every
	`since` RePut could send - EPOCH included - because the mark had been
	capped at a moment no row could ever predate. The window (since, H] was
	empty, so nothing was ever served and nothing looked wrong. These are the
	shapes that must never do that again.
	"""

	def _unchanged(self, value):
		self.assertEqual(
			v1.high_water_mark(NOW, value),
			NOW - timedelta(seconds=v1.HWM_LAG_SECONDS),
			f"{value!r} capped the high-water mark",
		)

	def test_datetime_min_does_not_cap(self):
		self._unchanged(datetime.min)

	def test_the_epoch_does_not_cap(self):
		self._unchanged(EPOCH)

	def test_a_zero_date_string_does_not_cap(self):
		self._unchanged("0000-00-00 00:00:00")

	def test_year_one_string_does_not_cap(self):
		self._unchanged("0001-01-01 00:00:00")

	def test_unparseable_text_does_not_cap(self):
		self._unchanged("not a datetime")

	def test_a_number_does_not_cap(self):
		self._unchanged(0)

	def test_none_and_empty_do_not_cap(self):
		for value in (None, "", False):
			self._unchanged(value)

	def test_a_real_lock_still_caps(self):
		# The safety rule itself has to survive all of the above.
		running = NOW - timedelta(minutes=12)
		self.assertEqual(v1.high_water_mark(NOW, running), running)

	def test_a_real_lock_as_a_string_still_caps(self):
		running = NOW - timedelta(minutes=12)
		self.assertEqual(
			v1.high_water_mark(NOW, running.strftime("%Y-%m-%d %H:%M:%S.%f")), running
		)

	def test_a_lock_in_the_future_is_kept_and_simply_loses(self):
		# It caps nothing anyway, so there is no reason to discard it.
		self.assertIsNotNone(v1.usable_lock(NOW + timedelta(days=1)))

	def test_the_floor_is_the_only_test(self):
		just_under = v1.LOCK_NOT_BEFORE - timedelta(seconds=1)
		self.assertIsNone(v1.usable_lock(just_under))
		self.assertIsNotNone(v1.usable_lock(v1.LOCK_NOT_BEFORE))


class TestChangeType(unittest.TestCase):
	def test_never_shared_is_new(self):
		row = frappe._dict(record_status="Active", last_shared_updated_at=None)
		self.assertEqual(v1._change_type(row), "new")

	def test_shared_before_is_updated(self):
		row = frappe._dict(record_status="Active", last_shared_updated_at=NOW)
		self.assertEqual(v1._change_type(row), "updated")

	def test_cancelled_wins(self):
		row = frappe._dict(record_status="Cancelled", last_shared_updated_at=NOW)
		self.assertEqual(v1._change_type(row), "cancelled")


class TestLogDatetimeConversion(SiteTimezoneFixed):
	"""What goes into a Datetime column of the API log."""

	def setUp(self):
		super().setUp()
		from avanti_reput.api import logging as apilog

		self.as_datetime = apilog._as_datetime

	def test_an_offset_aware_iso_string_becomes_a_naive_site_datetime(self):
		# Exactly what the envelope carries, and exactly what MariaDB refuses.
		self.assertEqual(
			self.as_datetime("2026-12-20T10:06:49.642187+05:30"),
			datetime(2026, 12, 20, 10, 6, 49, 642187),
		)

	def test_utc_is_converted_not_just_stripped(self):
		self.assertEqual(
			self.as_datetime("2026-12-20T00:00:00Z"), datetime(2026, 12, 20, 5, 30)
		)

	def test_a_datetime_passes_through(self):
		self.assertEqual(self.as_datetime(NOW), NOW)

	def test_nothing_stays_nothing(self):
		for value in (None, ""):
			self.assertIsNone(self.as_datetime(value))

	def test_a_malformed_value_does_not_cost_us_the_row(self):
		self.assertIsNone(self.as_datetime("not a datetime"))


if __name__ == "__main__":
	unittest.main()
