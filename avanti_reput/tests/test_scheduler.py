# Copyright (c) 2026, Auriga IT and contributors
# For license information, please see license.txt
"""Telling a dead sync from a slow one.

A worker killed mid-sync - a deploy, a restart, an OOM - never runs run_sync's
finally block, so `sync_running_since` stays set. The APIs cap their
high-water mark at that value, so a lock nobody clears means RePut is served
nothing newer than the moment the dead run started.

The heartbeat is what separates the two cases: a slow run keeps touching it, a
dead one cannot.
"""

import unittest
from datetime import datetime, timedelta

from avanti_reput.sync import scheduler

NOW = datetime(2026, 12, 19, 22, 30, 0)


def minutes_ago(n):
	return NOW - timedelta(minutes=n)


class TestLockSilence(unittest.TestCase):
	def test_no_lock_is_not_silence(self):
		self.assertIsNone(scheduler.lock_silence_minutes(None, None, NOW))
		self.assertIsNone(scheduler.lock_silence_minutes(None, minutes_ago(5), NOW))

	def test_silence_is_measured_from_the_heartbeat(self):
		silence = scheduler.lock_silence_minutes(minutes_ago(600), minutes_ago(3), NOW)
		self.assertAlmostEqual(silence, 3, places=3)

	def test_without_a_heartbeat_it_is_measured_from_the_start(self):
		silence = scheduler.lock_silence_minutes(minutes_ago(45), None, NOW)
		self.assertAlmostEqual(silence, 45, places=3)


class TestIsStale(unittest.TestCase):
	def test_no_lock_is_never_stale(self):
		self.assertFalse(scheduler.is_stale(None, None, NOW))

	def test_a_long_run_that_keeps_breathing_is_not_stale(self):
		# Twelve hours in - a live backfill - but it wrote a batch a minute ago.
		self.assertFalse(scheduler.is_stale(minutes_ago(720), minutes_ago(1), NOW))

	def test_a_run_killed_mid_sync_is_stale(self):
		# This is the staging case: started 21:45, last wrote 22:26, deploy
		# restarted the workers, nothing since.
		self.assertTrue(scheduler.is_stale(minutes_ago(180), minutes_ago(120), NOW))

	def test_an_old_lock_with_no_heartbeat_at_all_is_stale(self):
		# A lock set by a version that predates the heartbeat field.
		self.assertTrue(scheduler.is_stale(minutes_ago(90), None, NOW))

	def test_a_run_that_just_started_is_not_stale(self):
		self.assertFalse(scheduler.is_stale(NOW, NOW, NOW))

	def test_the_threshold_is_not_crossed_until_it_is_passed(self):
		threshold = scheduler.STALE_AFTER_MINUTES
		self.assertFalse(scheduler.is_stale(minutes_ago(threshold), None, NOW))
		self.assertTrue(scheduler.is_stale(minutes_ago(threshold + 1), None, NOW))


if __name__ == "__main__":
	unittest.main()


class TestDrainWindow(unittest.TestCase):
	"""plan.md has nothing to say here; the live server does.

	A backfill is some fourteen hours of continuous querying on live. The
	window is how that is confined to the night, so the rule that decides
	"inside or outside" is worth pinning down - especially across midnight,
	which every useful window does.
	"""

	def _at(self, hhmm):
		hour, minute = (int(x) for x in hhmm.split(":"))
		return datetime(2026, 12, 21, hour, minute)

	def test_no_window_means_always(self):
		for value in ((None, None), ("", ""), ("22:00:00", None), (None, "06:00:00")):
			self.assertTrue(
				scheduler.in_drain_window(self._at("13:00"), *value), value
			)

	def test_a_daytime_window(self):
		inside = scheduler.in_drain_window(self._at("13:00"), "09:00:00", "17:00:00")
		outside = scheduler.in_drain_window(self._at("20:00"), "09:00:00", "17:00:00")
		self.assertTrue(inside)
		self.assertFalse(outside)

	def test_a_window_across_midnight(self):
		night = ("22:00:00", "06:00:00")
		for hhmm in ("22:00", "23:30", "00:10", "05:59"):
			self.assertTrue(scheduler.in_drain_window(self._at(hhmm), *night), hhmm)
		for hhmm in ("06:00", "09:00", "13:00", "21:59"):
			self.assertFalse(scheduler.in_drain_window(self._at(hhmm), *night), hhmm)

	def test_the_start_is_inside_and_the_end_is_not(self):
		# Half-open, so a window that ends where another starts cannot both
		# include the same minute.
		self.assertTrue(
			scheduler.in_drain_window(self._at("09:00"), "09:00:00", "17:00:00")
		)
		self.assertFalse(
			scheduler.in_drain_window(self._at("17:00"), "09:00:00", "17:00:00")
		)

	def test_an_empty_window_is_not_a_ban(self):
		# from == to would otherwise mean "never", which is a trap: it reads
		# like "no window" and would silently stop every backfill.
		self.assertTrue(
			scheduler.in_drain_window(self._at("13:00"), "02:00:00", "02:00:00")
		)

	def test_rubbish_does_not_stop_the_sync(self):
		self.assertTrue(
			scheduler.in_drain_window(self._at("13:00"), "not a time", "06:00:00")
		)


class TestContinuationJobId(unittest.TestCase):
	"""The chain must not be deduplicated against the job doing the chaining.

	enqueue_continue() is called from inside a running run_sync(). Frappe's
	deduplicate refuses any job whose id is QUEUED or STARTED, and that job is
	STARTED under the incremental id - so sharing the id meant every chain was
	dropped without a word, and a backfill crawled along on the 15-minute tick
	with a third of every cycle idle. On staging on 21 Dec 2026 the slices ran
	11:15, 11:30, 11:45 - tick times, not chain times.
	"""

	def test_the_continuation_has_its_own_id(self):
		from avanti_reput import sync

		self.assertNotEqual(sync.CONTINUE_JOB_ID, sync.INCREMENTAL_JOB_ID)

	def test_both_ids_are_namespaced_to_this_app(self):
		from avanti_reput import sync

		for job_id in (sync.CONTINUE_JOB_ID, sync.INCREMENTAL_JOB_ID):
			self.assertTrue(job_id.startswith("avanti_reput::"), job_id)

	def test_a_fresh_lock_still_blocks_a_second_run(self):
		# Splitting the ids removes the accidental guard, so the real one has
		# to hold: a live lock means a run is in progress.
		now = datetime(2026, 12, 21, 11, 20)
		self.assertFalse(
			scheduler.is_stale(datetime(2026, 12, 21, 11, 15), now, now)
		)

	def test_a_dead_lock_does_not_block_forever(self):
		now = datetime(2026, 12, 21, 11, 50)
		self.assertTrue(
			scheduler.is_stale(datetime(2026, 12, 21, 11, 15), None, now)
		)
