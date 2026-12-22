import importlib
import json
import os
import unittest
from unittest import mock

from lib import perf


def values_of(expression):
    """The arguments an expression is called with: the JSON object in its last call."""
    start = expression.rindex("({") + 1
    return json.loads(expression[start:-1])


class SettingsTest(unittest.TestCase):
    def test_group_keys_and_their_earlier_names(self):
        for cfg in ({"count_selectors": {"groups": ".g"}, "group_id_attribute": "data-g"},
                    {"count_selectors": {"shelves": ".g"}, "shelf_id_attribute": "data-g"}):
            with self.subTest(cfg=cfg):
                self.assertEqual(values_of(perf.mount_expression(cfg))["groups"], ".g")
                scale = values_of(perf.scale_expression(cfg))
                self.assertEqual((scale["group"], scale["idAttr"]), (".g", "data-g"))

    def test_the_id_attribute_defaults_to_id(self):
        self.assertEqual(values_of(perf.scale_expression({}))["idAttr"], "id")

    def test_summary_counts_groups(self):
        data = {"project": "p", "thresholds": dict(perf.DEFAULT_THRESHOLDS),
                "mount_ms": {"avg": 100, "p90": 120}, "frame_gap_ms": {"avg": 20, "p90": 30},
                "scale": {"groups_rendered": 3, "cards_rendered": 12, "configured": []}, "heap_mb": {}}
        self.assertIn("3 groups, 12 items", perf.summary(data))
        self.assertTrue(perf.passed(data))


class SelectorNamesTest(unittest.TestCase):
    def tearDown(self):
        importlib.reload(importlib.import_module("lib.selectors"))

    def selectors(self, environ):
        with mock.patch.dict(os.environ, environ, clear=True):
            return importlib.reload(importlib.import_module("lib.selectors"))

    def test_earlier_names_are_still_read(self):
        found = self.selectors({"DECKPROBE_SHELF_SEL": ".s", "DECKPROBE_NEWS_SEL": ".n"})
        self.assertEqual((found.GROUP_SEL, found.BEFORE_SEL), (".s", ".n"))

    def test_the_current_names_win(self):
        found = self.selectors({"DECKPROBE_GROUP_SEL": ".g", "DECKPROBE_SHELF_SEL": ".s"})
        self.assertEqual(found.GROUP_SEL, ".g")
        self.assertEqual(found.probe_args()["before"], "")
