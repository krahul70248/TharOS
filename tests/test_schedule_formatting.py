import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from tharos import memory, schedule
from tharos.formatting import md_to_html


class ScheduleRegressionTests(unittest.TestCase):
    def test_calendar_repeats_keep_explicit_seconds(self):
        anchor = datetime(2026, 12, 12, 8, 30, 45)
        for repeat in ("daily", "weekly", "weekends", "monthly"):
            with self.subTest(repeat=repeat):
                item = {"repeat": repeat, "anchor": anchor.timestamp(), "next": anchor.timestamp()}
                self.assertEqual(schedule.next_after(item, anchor.timestamp() - 1), anchor.timestamp())
        item = {"repeat": "daily", "anchor": anchor.timestamp(), "next": anchor.timestamp()}
        self.assertEqual(schedule.next_after(item, anchor.timestamp()),
                         (anchor + timedelta(days=1)).timestamp())


class MemoryRegressionTests(unittest.TestCase):
    def test_context_respects_character_budget_even_with_truncation_notice(self):
        records = [
            {"id": "m1", "text": "a" * 30, "updated": 2},
            {"id": "m2", "text": "b" * 30, "updated": 1},
        ]
        with patch.object(memory, "items", return_value=records):
            for budget in (0, 10, 40, 70):
                with self.subTest(budget=budget):
                    self.assertLessEqual(len(memory.context_block(budget)), budget)
            full = memory.context_block(200)
            self.assertIn("a" * 30, full)
            self.assertIn("b" * 30, full)


class FormattingRegressionTests(unittest.TestCase):
    def test_links_escape_attribute_quotes_and_preserve_markers_in_url(self):
        self.assertEqual(md_to_html('[Source](https://example.test/?x="v"&y=1)'),
                         '<a href="https://example.test/?x=&quot;v&quot;&amp;y=1">Source</a>')
        self.assertEqual(md_to_html('[Source](https://example.test/a**b**) **bold**'),
                         '<a href="https://example.test/a**b**">Source</a> <b>bold</b>')
        self.assertEqual(md_to_html('**[Source](https://example.test)**'),
                         '<b><a href="https://example.test">Source</a></b>')
