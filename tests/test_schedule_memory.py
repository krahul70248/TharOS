"""Regression tests for the schedule parser and memory store (no bot required)."""
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from tharos import memory, schedule


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 10, 10, 15)  # Thursday

    def test_relative_time(self):
        for text, delta in (
            ("in 20m", timedelta(minutes=20)),
            ("in 2h", timedelta(hours=2)),
            ("in 1d", timedelta(days=1)),
        ):
            with self.subTest(text=text):
                self.assertEqual(schedule.parse_when(text, self.now), self.now + delta)

    def test_calendar_time(self):
        cases = {
            "fri 17:00": datetime(2026, 12, 11, 17),
            "tomorrow 9:00": datetime(2026, 12, 11, 9),
            "9:00": datetime(2026, 12, 11, 9),
            "today 6:30pm": datetime(2026, 12, 10, 18, 30),
            "2026-12-24 08:00": datetime(2026, 12, 24, 8),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(schedule.parse_when(text, self.now), expected)

    def test_invalid_or_past_explicit_time(self):
        for text in ("today 9:00", "25:00", "in a minute", ""):
            with self.subTest(text=text):
                with self.assertRaises(schedule.ScheduleError):
                    schedule.parse_when(text, self.now)

    def test_normalize_repeat(self):
        for text, expected in (
            ("every weekday", "weekdays"),
            ("thu, mon, monday", "mon,thu"),
            ("every 2 hours", "every 2h"),
            ("every month", "monthly"),
            ("once", ""),
        ):
            with self.subTest(text=text):
                self.assertEqual(schedule.normalize_repeat(text), expected)
        with self.assertRaises(schedule.ScheduleError):
            schedule.normalize_repeat("every 4m")

    def test_next_weekday_skips_weekend(self):
        anchor = datetime(2026, 12, 11, 9)
        item = {"repeat": "weekdays", "anchor": anchor.timestamp(), "next": anchor.timestamp()}
        self.assertEqual(datetime.fromtimestamp(schedule.next_after(item, anchor.timestamp())),
                         datetime(2026, 12, 14, 9))

    def test_selected_days(self):
        anchor = datetime(2026, 12, 10, 9)
        item = {"repeat": "mon,thu", "anchor": anchor.timestamp(), "next": anchor.timestamp()}
        self.assertEqual(datetime.fromtimestamp(schedule.next_after(item, anchor.timestamp())),
                         datetime(2026, 12, 14, 9))

    def test_interval_skips_missed_occurrences(self):
        anchor = self.now.timestamp()
        item = {"repeat": "every 2h", "next": anchor}
        self.assertEqual(schedule.next_after(item, anchor + 5 * 3600), anchor + 6 * 3600)
        self.assertEqual(schedule.next_after(item, anchor + 6 * 3600), anchor + 8 * 3600)

    def test_monthly_clamps_then_recovers_original_day(self):
        for year, feb_day in ((2027, 28), (2028, 29)):
            with self.subTest(year=year):
                anchor = datetime(year, 1, 31, 9)
                item = {"repeat": "monthly", "anchor": anchor.timestamp(), "next": anchor.timestamp()}
                feb = schedule.next_after(item, anchor.timestamp())
                self.assertEqual(datetime.fromtimestamp(feb), datetime(year, 2, feb_day, 9))
                self.assertEqual(datetime.fromtimestamp(schedule.next_after(item, feb)),
                                 datetime(year, 3, 31, 9))


class MemoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for name, value in (("PATH", root / "memory.json"), ("LOCK", root / "memory.lock")):
            patcher = patch.object(memory, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_normalized_duplicate_is_not_written_twice(self):
        first, status = memory.add("Prefers  concise replies.", topic="Preferences")
        self.assertEqual(status, "added")
        second, status = memory.add("PREFERS concise replies")
        self.assertEqual(status, "exists")
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(len(memory.items()), 1)

    def test_secret_patterns_are_rejected_without_persistence(self):
        for text in ("password: example", "API key = dummy", "OTP is 000000", "seed phrase: example"):
            with self.subTest(text=text):
                with self.assertRaises(memory.MemoryError_):
                    memory.add(text)
        self.assertEqual(memory.items(), [])
        self.assertFalse(memory.PATH.exists())

    def test_update_rejects_secret_and_preserves_existing_fact(self):
        item, _ = memory.add("Prefers tea")
        with self.assertRaises(memory.MemoryError_):
            memory.update(item["id"], "token: dummy")
        self.assertEqual(memory.items()[0]["text"], "Prefers tea")


if __name__ == "__main__":
    unittest.main()
