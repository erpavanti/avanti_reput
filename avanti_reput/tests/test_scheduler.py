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
