import copy
import json
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from errors import Invalid
from file_checks import NotJson
from found_file import FoundTask, Item, Section, parse

NOW = datetime(2027, 1, 19, 18, 20, tzinfo=timezone.utc)
STARTED = datetime(2027, 1, 19, 18, 19, 4, tzinfo=timezone.utc)
HOSTS = ("outlook.office365.com", "example.sharepoint.com")
LINK = "https://outlook.office365.com/owa/?ItemID=made-up-2"
EXAMPLE = {
    "version": 1, "started": "2027-01-19T18:19:04Z",
    "email": {"ok": True, "through": "2027-01-19T18:19:04Z", "items": [
        {"id": "made-up-1"},
        {"id": "made-up-2", "thread": "made-up-9", "name": "A Teammate", "day": "2027-01-19", "url": LINK,
         "tasks": [{"title": "Send the seed list", "bucketId": "demo-garden", "due": "2027-01-22",
                    "detail": "Asked of the whole garden group."}]}]},
    "meetings": {"ok": False, "error": "Outlook did not answer"}}


def read(given):
    return parse(json.dumps(given).encode(), NOW, HOSTS)


class FoundFileTest(unittest.TestCase):
    def setUp(self):
        self.given = copy.deepcopy(EXAMPLE)
        self.item = self.given["email"]["items"][1]
        self.task = self.item["tasks"][0]

    def refused(self, *words):
        with self.assertRaises(Invalid) as caught:
            read(self.given)
        for word in words:
            self.assertIn(word, str(caught.exception))
        return str(caught.exception)

    def test_when_the_file_is_good_expect_every_value(self):
        found = read(self.given)
        task = FoundTask("Send the seed list", "demo-garden", "2027-01-22", "Asked of the whole garden group.")
        self.assertEqual(found.started, STARTED)
        self.assertEqual(found.email, Section(None, (
            Item("made-up-1", None, None, None, None, ()),
            Item("made-up-2", "made-up-9", "A Teammate", "2027-01-19", LINK, (task,))), STARTED, 0))
        self.assertEqual(found.meetings, Section("Outlook did not answer", (), None, 0))

    def test_when_a_source_was_not_read_expect_none(self):
        del self.given["meetings"]
        self.assertIsNone(read(self.given).meetings)

    def test_when_neither_source_is_there_expect_a_refusal(self):
        del self.given["meetings"], self.given["email"]
        self.refused("email or meetings")

    def test_when_a_task_fits_no_goal_expect_none(self):
        self.task.update(bucketId=None, due=None)
        del self.task["detail"]
        self.assertEqual(read(self.given).email.items[1].tasks[0], FoundTask("Send the seed list", None, None, ""))

    def test_when_meetings_had_nothing_to_read_expect_the_count(self):
        self.given["meetings"] = {"ok": True, "items": [], "empty": 3}
        self.assertEqual(read(self.given).meetings, Section(None, (), None, 3))

    def test_when_a_count_is_not_a_whole_number_expect_a_refusal(self):
        for empty in (-1, True, 1.5, "2", 501):
            with self.subTest(empty=empty):
                self.given["meetings"] = {"ok": True, "items": [], "empty": empty}
                self.refused("empty")

    def test_when_text_is_too_long_expect_it_cut(self):
        self.task.update(title="t" * 600, detail="d " * 400)
        self.item["name"] = "n" * 600
        item = read(self.given).email.items[1]
        self.assertEqual((len(item.tasks[0].title), len(item.name)), (200, 200))
        self.assertLessEqual(len(item.tasks[0].detail), 200)

    def test_when_a_link_is_not_an_allowed_address_expect_a_refusal(self):
        for url in ("javascript:alert(1)", "http://outlook.office365.com/owa/", "https://evil.example/",
                    "https://outlook.office365.com.evil.example/", "https://outlook.office365.com@evil.example/",
                    "https://me@outlook.office365.com/", "https://outlook.office365.com:444/",
                    "https://evil.example\\@outlook.office365.com/", "https://outlook.office365.com\\.evil.example/",
                    "//outlook.office365.com/", "https://[bad/", "", 5, "https://outlook.office365.com/" + "a" * 2000):
            with self.subTest(url=url):
                self.item["url"] = url
                self.refused("link")

    def test_when_a_source_has_no_allowed_address_expect_it_kept_without_a_link(self):
        self.item["url"] = None
        self.assertIsNone(read(self.given).email.items[1].url)

    def test_when_one_item_is_bad_expect_its_source_and_place_named(self):
        self.item["url"] = "https://evil.example/"
        self.assertTrue(self.refused().startswith("email, item 2: "))

    def test_when_meetings_stopped_early_expect_how_far_they_got(self):
        self.given["meetings"] = {"ok": True, "through": "2027-01-12T18:00:00Z"}
        self.assertEqual(read(self.given).meetings.through, datetime(2027, 1, 12, 18, tzinfo=timezone.utc))

    def test_when_a_source_failed_without_a_reason_expect_it_still_a_failure(self):
        self.given["meetings"] = {"ok": False}
        self.assertEqual(read(self.given).meetings.error, "No reason given")

    def test_when_a_link_has_spaces_or_accents_expect_them_encoded(self):
        self.item["url"] = "https://example.sharepoint.com/AI Summary - Caf\u00e9%20plan.docx"
        self.assertEqual(read(self.given).email.items[1].url,
                         "https://example.sharepoint.com/AI%20Summary%20-%20Caf%C3%A9%20plan.docx")

    def test_when_source_text_is_included_expect_the_field_refused_by_name(self):
        for name in ("body", "subject"):
            with self.subTest(name=name):
                self.setUp()
                self.item[name] = "private words"
                self.assertNotIn("private", self.refused(name))

    def test_when_an_item_has_no_tasks_expect_only_its_id_allowed(self):
        self.item["tasks"] = []
        self.assertNotIn("Teammate", self.refused("only its id"))

    def test_when_an_item_with_tasks_lacks_its_source_expect_a_refusal(self):
        for name in ("name", "day", "url"):
            with self.subTest(name=name):
                self.setUp()
                del self.item[name]
                self.refused(name)

    def test_when_an_id_is_bad_expect_a_refusal(self):
        for bad in ("", "  ", None, 7, "x" * 501):
            with self.subTest(id=bad):
                self.item["id"] = bad
                self.refused("id")

    def test_when_an_item_is_listed_twice_expect_a_refusal_that_quotes_nothing(self):
        self.item["id"] = "made-up-1"
        self.assertNotIn("made-up", self.refused("twice"))

    def test_when_there_are_too_many_expect_a_refusal(self):
        self.item["tasks"] = [self.task] * 11
        self.refused("10 tasks")
        self.setUp()
        self.given["email"]["items"] = [{"id": str(number)} for number in range(501)]
        self.refused("500")

    def test_when_the_tasks_of_all_items_pass_the_limit_expect_a_refusal(self):
        self.item["tasks"] = [self.task] * 6
        self.given["email"]["items"].append({**self.item, "id": "made-up-3"})
        self.refused("10 tasks")

    def test_when_a_time_is_in_the_future_expect_a_refusal(self):
        later = (NOW + timedelta(minutes=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.given["email"]["through"] = later
        self.refused("through", "future")
        self.setUp()
        self.given["started"] = later
        self.refused("started", "future")

    def test_when_email_worked_without_saying_how_far_expect_a_refusal(self):
        del self.given["email"]["through"]
        self.refused("through")

    def test_when_a_value_is_wrong_expect_a_refusal_without_the_title(self):
        for change in ({"title": " "}, {"due": "2027-02-30"}, {"due": "Friday"}, {"bucketId": 4}, {"detail": ["x"]}):
            with self.subTest(change=change):
                self.setUp()
                self.task.update(change)
                self.assertNotIn("seed list", self.refused())

    def test_when_the_file_is_not_a_found_file_expect_a_refusal(self):
        self.given["version"] = 2
        self.refused("version")
        with self.assertRaises(NotJson):
            parse(b'{"version": 1', NOW, HOSTS)
        with self.assertRaises(Invalid):
            parse(b" " * 1_000_001, NOW, HOSTS)

    def test_when_checked_by_hand_expect_ok_or_the_problem(self):
        script = Path(__file__).with_name("found_file.py")
        self.given["started"] = self.given["email"]["through"] = "2026-01-01T00:00:00Z"

        def check():
            return subprocess.run([sys.executable, "-B", script, "/dev/stdin"], input=json.dumps(self.given),
                                  capture_output=True, text=True)
        self.assertEqual((check().stdout, check().returncode), ("OK\n", 0))
        self.given["version"] = 9
        self.assertEqual((check().stdout, check().returncode), ("The version must be 1.\n", 1))


if __name__ == "__main__":
    unittest.main()
