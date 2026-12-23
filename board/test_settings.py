import copy
import unittest

from settings import DEFAULTS, merged
from store import Invalid


class SettingsTest(unittest.TestCase):
    def test_when_theme_mode_changes_expect_other_theme_values_kept(self):
        self.assertEqual(merged(DEFAULTS, {"theme": {"mode": "dark"}})["theme"],
                         {**DEFAULTS["theme"], "mode": "dark"})

    def test_when_merged_expect_the_original_untouched(self):
        before = copy.deepcopy(DEFAULTS)
        merged(DEFAULTS, {"theme": {"mode": "dark"}, "doneDays": 0})
        self.assertEqual(DEFAULTS, before)

    def test_when_one_capture_setting_changes_expect_the_others_kept(self):
        changed = merged(DEFAULTS, {"capture": {"skipWords": ["review"]}})["capture"]
        self.assertEqual(changed, {"email": False, "meetings": False, "bucketId": None, "skipWords": ["review"]})

    def test_when_capture_values_are_not_allowed_expect_invalid(self):
        for change in ({"email": 1}, {"meetings": None}, {"bucketId": 3}, {"skipWords": "interview"},
                       {"skipWords": [""]}, {"skipWords": [" x "]}, {"skipWords": [4]}, {"skipWords": ["x" * 41]},
                       {"skipWords": ["x"] * 31}, {"chats": True}):
            with self.subTest(change=change), self.assertRaises(Invalid):
                merged(DEFAULTS, {"capture": change})

    def test_when_values_are_allowed_expect_them_kept(self):
        for changes in ({"doneDays": 0}, {"doneDays": 365}, {"cardLabels": []},
                        {"cardLabels": ["due", "bucket"]},
                        {"singleKeys": False}, {"quickAdd": {"bucketId": "b1", "columnId": 2}}):
            with self.subTest(changes=changes):
                name = next(iter(changes))
                self.assertEqual(merged(DEFAULTS, changes)[name], changes[name])

    def test_when_values_are_not_allowed_expect_invalid(self):
        for changes in ({"doneDays": -1}, {"doneDays": 366}, {"doneDays": True}, {"doneDays": "7"},
                        {"cardLabels": ["due", "due"]}, {"cardLabels": ["price"]}, {"cardLabels": [[]]},
                        {"cardLabels": ["tags"]}, {"tagColors": {}},
                        {"theme": {"mode": "dim"}}, {"theme": {"size": "big"}}, {"theme": "dark"},
                        {"theme": {"mode": ["dark"]}}, {"quickAdd": {"bucketId": 5}},
                        {"quickAdd": {"columnId": True}}, {"singleKeys": 1}, {"unknown": 1}, []):
            with self.subTest(changes=changes), self.assertRaises(Invalid):
                merged(DEFAULTS, changes)


if __name__ == "__main__":
    unittest.main()
