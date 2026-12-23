import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from errors import Invalid
from update_file import Ticket, main, parse

NOW = datetime(2027, 1, 19, 18, 10, tzinfo=timezone.utc)
EXAMPLE = {
    "version": 1, "started": "2027-01-19T18:09:04Z",
    "jira": {
        "ok": True, "error": None,
        "tickets": [{
            "key": "DEMO-12", "summary": "Order seeds", "type": "Sub-task", "status": "new", "due": "2027-01-29",
            "parent": {"key": "DEMO-10", "summary": "Planting plan", "type": "Story"},
            "epic": {"key": "DEMO-1", "summary": "Garden opening"},
            "blockedBy": [{"key": "DEMO-7", "on": "A Teammate"}, {"key": "DEMO-8", "on": None}]}],
        "checked": {"DEMO-14": "closed"}},
    "proposals": [{"bucketId": "demo-baking", "text": "Pick a first recipe"}],
}
FAILED_READ = {"version": 1, "started": "2027-01-19T18:09:04Z", "jira": {"ok": False, "error": "Timed out"}}


def changed(*path, to):
    """The example with one value replaced."""
    content = copy.deepcopy(EXAMPLE)
    target = content
    for step in path[:-1]:
        target = target[step]
    target[path[-1]] = to
    return content


def read(content):
    return parse(json.dumps(content).encode(), NOW)


class UpdateFileTest(unittest.TestCase):
    def test_when_file_is_complete_expect_every_value_read(self):
        update = read(EXAMPLE)
        self.assertEqual(update.started, datetime(2027, 1, 19, 18, 9, 4, tzinfo=timezone.utc))
        self.assertIsNone(update.error)
        self.assertEqual(update.tickets, (Ticket(
            key="DEMO-12", summary="Order seeds", type="Sub-task", status="new", due="2027-01-29",
            story=("DEMO-10", "Planting plan"), epic=("DEMO-1", "Garden opening"),
            waiting_on="A Teammate, DEMO-8"),))
        self.assertEqual(update.checked, {"DEMO-14": "closed"})
        self.assertEqual(update.proposals, (("demo-baking", "Pick a first recipe"),))

    def test_when_a_task_sits_under_an_epic_expect_an_epic_and_no_story(self):
        ticket = {"key": "DEMO-2", "summary": "Dig", "type": "Task", "status": "indeterminate",
                  "parent": {"key": "DEMO-1", "summary": "Garden opening", "type": "Epic"}}
        got = read(changed("jira", "tickets", to=[ticket])).tickets[0]
        self.assertEqual((got.story, got.epic, got.due, got.waiting_on),
                         (None, ("DEMO-1", "Garden opening"), None, None))

    def test_when_a_subtask_sits_under_a_task_expect_that_as_its_story(self):
        update = read(changed("jira", "tickets", 0, "parent", "type", to="Task"))
        self.assertEqual(update.tickets[0].story, ("DEMO-10", "Planting plan"))

    def test_when_text_is_too_long_or_has_line_breaks_expect_it_cut_to_one_line(self):
        update = read(changed("jira", "tickets", 0, "summary", to=" a\nb " + "x" * 600))
        self.assertEqual(update.tickets[0].summary, ("a b " + "x" * 600)[:500])
        many = [{"key": f"DEMO-{n}", "on": "A Long Teammate Name"} for n in range(20, 60)]
        self.assertEqual(len(read(changed("jira", "tickets", 0, "blockedBy", to=many)).tickets[0].waiting_on), 20)
        many = [{"key": f"DEMO-{n}", "on": f"Teammate number {n}"} for n in range(20, 60)]
        self.assertEqual(len(read(changed("jira", "tickets", 0, "blockedBy", to=many)).tickets[0].waiting_on), 199)

    def test_when_jira_could_not_be_read_expect_its_error_and_no_tickets(self):
        update = read(FAILED_READ)
        self.assertEqual((update.error, update.tickets, update.checked), ("Timed out", (), {}))
        self.assertEqual(read({**FAILED_READ, "jira": {"ok": False}}).error, "No reason given")

    def test_when_a_listed_ticket_is_in_the_done_category_expect_it_kept_for_the_merge(self):
        self.assertEqual(read(changed("jira", "tickets", 0, "status", to="done")).tickets[0].status, "done")

    def test_when_started_is_a_little_ahead_expect_it_accepted(self):
        for minutes, fine in ((5, True), (6, False)):
            stamp = (NOW + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
            with self.subTest(minutes=minutes):
                if fine:
                    read(changed("started", to=stamp))
                else:
                    self.assert_refused(changed("started", to=stamp), "in the future")

    def assert_refused(self, content, reason):
        with self.assertRaisesRegex(Invalid, reason):
            read(content)

    def test_when_something_is_wrong_expect_it_refused_with_the_reason(self):
        ticket = EXAMPLE["jira"]["tickets"][0]
        for content, reason in (
                ([], "must be an object"),
                (changed("version", to=2), "version"),
                (changed("started", to="yesterday"), "started"),
                (changed("started", to="2027-01-19T18:09:04"), "started"),
                (changed("started", to=5), "started"),
                ({"version": 1, "started": "2027-01-19T18:09:04Z"}, "jira is missing"),
                (changed("extra", to=1), "Unknown field: extra"),
                (changed("jira", "ok", to="yes"), "ok"),
                (changed("jira", "tickets", to=[]), "Jira returned no tickets"),
                (changed("jira", "tickets", to=[ticket, ticket]), "DEMO-12 is listed twice"),
                (changed("jira", "tickets", 0, "description", to="Secret"), "Unknown field: description"),
                (changed("jira", "tickets", 0, "key", to="../x"), "key"),
                (changed("jira", "tickets", 0, "key", to="DEMO-1\n"), "key"),
                (changed("jira", "tickets", 0, "summary", to=" "), "DEMO-12: summary"),
                (changed("jira", "tickets", 0, "status", to="To Do"), "DEMO-12: status"),
                (changed("jira", "tickets", 0, "status", to=[]), "DEMO-12: status"),
                (changed("jira", "tickets", 0, "due", to="2027-02-30"), "DEMO-12: Enter a real date"),
                (changed("jira", "tickets", 0, "parent", to="DEMO-10"), "parent must be an object"),
                (changed("jira", "tickets", 0, "blockedBy", to={}), "blockedBy must be a list"),
                (changed("jira", "checked", to={"DEMO-14": "gone"}), "DEMO-14"),
                (changed("jira", "checked", to={"DEMO-12": "closed"}), "DEMO-12 is listed twice"),
                (changed("proposals", 0, "text", to=""), "text")):
            with self.subTest(reason=reason):
                self.assert_refused(content, reason)

    def test_when_content_is_not_json_or_too_big_expect_it_refused(self):
        for content, reason in ((b'{"version": 1', "not valid JSON"), (b"\xff\xfe", "not valid JSON"),
                                (b"[" * 100_000, "not valid JSON"), (b'"\\ud83d"', "not valid JSON"),
                                (b" " * 1_000_001, "too big")):
            with self.subTest(reason=reason, size=len(content)), self.assertRaisesRegex(Invalid, reason):
                parse(content, NOW)

    def test_when_a_reason_is_given_expect_no_ticket_text_in_it(self):
        content = changed("jira", "tickets", 0, "summary", to="Private words")
        content["jira"]["tickets"][0]["due"] = "Private words"
        with self.assertRaises(Invalid) as caught:
            read(content)
        self.assertNotIn("Private", str(caught.exception))

    def test_when_run_by_hand_expect_ok_or_the_problem(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "update.tmp"
            for content, code, words in ((FAILED_READ, 0, "OK"), ({}, 1, "version")):
                stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                path.write_text(json.dumps({**content, "started": stamp}), "utf-8")
                out = io.StringIO()
                with self.subTest(code=code), redirect_stdout(out):
                    self.assertEqual(main([str(path)]), code)
                    self.assertIn(words, out.getvalue())


if __name__ == "__main__":
    unittest.main()
