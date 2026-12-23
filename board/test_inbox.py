import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from inbox import FILES_KEPT, Inbox
from store import Store

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def content(minutes_ago, key="DEMO-1", summary="Task"):
    started = (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return json.dumps({"version": 1, "started": started, "jira": {"ok": True, "tickets": [
        {"key": key, "summary": summary, "type": "Task", "status": "new"}]}})


def found(title="Send the seed list", id="m1", url="https://mail.example/1"):
    started = (NOW - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return json.dumps({"version": 1, "started": started, "email": {"ok": True, "through": started, "items": [
        {"id": id, "name": "A Teammate", "day": "2027-01-19", "url": url, "tasks": [{"title": title}]}]}})


class InboxTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name) / "inbox"
        self.dir.mkdir()
        self.store = Store(Path(folder.name) / "foresight.db")
        self.addCleanup(self.store.close)
        self.store.add_bucket("b1", "goal", "Launch", tasksIn="jira")
        self.changes = []
        self.inbox = self.make()

    def make(self):
        return Inbox(self.dir, self.store, lambda: self.changes.append(1), ["mail.example"])

    def read_email(self):
        self.store.update_settings({"capture": {"email": True, "bucketId": "b1"}})

    def drop(self, name, text):
        path = self.dir / name
        path.write_text(text, "utf-8")
        return path

    def check(self, inbox=None, now=NOW):
        with contextlib.redirect_stderr(io.StringIO()):
            (inbox or self.inbox).check(now)

    def titles(self):
        return {task["jiraKey"]: task["title"] for task in self.store.snapshot()["tasks"]}

    def names(self, folder=""):
        return sorted(path.name for path in (self.dir / folder).iterdir() if path.is_file() or path.is_symlink())

    def notices(self):
        return [notice["text"] for notice in self.store.snapshot()["notices"]]

    def test_when_a_file_arrives_expect_its_card_and_the_file_put_away(self):
        self.drop("update-1.json", content(5))
        self.check()
        self.assertEqual(self.titles(), {"DEMO-1": "Task"})
        self.assertEqual((self.names(), self.names("done"), self.changes), ([], ["update-1.json"], [1]))

    def test_when_the_folder_does_not_exist_expect_nothing(self):
        self.dir.rmdir()
        self.check()
        self.assertEqual((self.changes, self.inbox.warnings), ([], []))

    def test_when_a_bad_file_is_between_good_ones_expect_both_applied_and_the_reason_kept(self):
        self.drop("update-1.json", content(9, "DEMO-1"))
        self.drop("update-2.json", '{"version": 7}')
        self.drop("update-3.json", content(5, "DEMO-3"))
        self.check()
        self.assertEqual(set(self.titles()), {"DEMO-1", "DEMO-3"})
        self.assertEqual(self.names("failed"), ["update-2.json", "update-2.json.reason.txt"])
        self.assertIn("The version must be 1.", (self.dir / "failed/update-2.json.reason.txt").read_text("utf-8"))
        self.assertEqual(self.notices(), ["A refresh file could not be used: The version must be 1."])

    def test_when_files_come_out_of_order_expect_the_newest_facts_kept(self):
        self.drop("update-1.json", content(5, summary="Newer"))
        self.drop("update-2.json", content(50, summary="Older"))
        self.check()
        self.assertEqual(self.titles(), {"DEMO-1": "Newer"})
        self.assertEqual(self.names("done"), ["update-1.json", "update-2.json"])

    def test_when_the_server_stopped_before_moving_a_file_expect_it_not_applied_again(self):
        path = self.drop("update-1.json", content(5))
        with mock.patch("inbox.os.replace", side_effect=OSError("disk")):
            self.check()
        self.assertTrue(path.exists())
        self.assertEqual(self.inbox.warnings, ["A refresh file could not be moved out of inbox/."])
        rev = self.store.snapshot()["rev"]
        after_restart = self.make()
        self.check(after_restart)
        self.assertEqual((self.store.snapshot()["rev"], self.names("done"), after_restart.warnings),
                         (rev, ["update-1.json"], []))

    def test_when_a_bad_file_cannot_be_moved_expect_one_notice(self):
        self.drop("update-1.json", "{}")
        with mock.patch("inbox.os.replace", side_effect=OSError("disk")):
            for _ in range(3):
                self.check()
        self.assertEqual(len(self.notices()), 1)

    def test_when_a_file_is_half_written_expect_it_read_once_complete(self):
        path = self.drop("update-1.json", content(5)[:60])
        self.check(now=datetime.now(timezone.utc))
        self.assertEqual((self.names(), self.notices()), (["update-1.json"], []))
        path.write_text(content(5), "utf-8")
        self.check(now=datetime.now(timezone.utc))
        self.assertEqual(self.titles(), {"DEMO-1": "Task"})

    def test_when_a_broken_file_stays_broken_expect_it_failed(self):
        path = self.drop("update-1.json", content(5)[:60])
        os.utime(path, (NOW.timestamp() - 11,) * 2)
        self.check()
        self.assertEqual(self.notices(), ["A refresh file could not be used: The file is not valid JSON."])

    def test_when_other_files_or_links_are_there_expect_them_ignored(self):
        outside = self.dir.parent / "outside.json"
        outside.write_text(content(5), "utf-8")
        (self.dir / "update-1.json").symlink_to(outside)
        (self.dir / "update-3.json").mkdir()
        self.drop("update-2.tmp", content(5))
        self.drop("probe.json", "{}")
        self.check()
        self.assertEqual((self.titles(), self.notices()), ({}, []))
        self.assertEqual(self.names(), ["probe.json", "update-1.json", "update-2.tmp"])

    def test_when_something_unexpected_happens_expect_a_warning_and_a_later_try(self):
        self.drop("update-1.json", content(5))
        with mock.patch.object(self.store, "apply_update", side_effect=RuntimeError("surprise")):
            self.check()
        self.assertEqual(self.inbox.warnings, ["A refresh file could not be read. Foresight will keep trying."])
        self.check()
        self.assertEqual((self.titles(), self.inbox.warnings), ({"DEMO-1": "Task"}, []))

    def test_when_many_files_were_put_away_expect_only_the_newest_kept(self):
        for folder in ("done", "failed"):
            (self.dir / folder).mkdir()
            for number in range(100, 100 + FILES_KEPT):
                self.drop(f"{folder}/update-{number}.json", "old")
        self.drop("failed/update-100.json.reason.txt", "old")
        self.drop("done/notes.txt", "not ours")
        self.drop("update-900.json", content(5))
        self.drop("update-901.json", "{}")
        self.check()
        for folder, last in (("done", "update-900.json"), ("failed", "update-901.json")):
            files = [name for name in self.names(folder) if name.endswith(".json")]
            self.assertEqual((len(files), files[0], files[-1]), (FILES_KEPT, "update-101.json", last))
        self.assertFalse((self.dir / "failed/update-100.json.reason.txt").exists())
        self.assertTrue((self.dir / "done/notes.txt").exists())

    # ---- files from the email and meetings run ----

    def test_when_both_kinds_wait_expect_both_applied(self):
        self.read_email()
        self.drop("found-1.json", found())
        self.drop("update-1.json", content(5))
        self.check()
        self.assertEqual(self.titles(), {None: "Send the seed list", "DEMO-1": "Task"})
        self.assertEqual((self.names(), self.names("done")), ([], ["found-1.json", "update-1.json"]))

    def test_when_a_found_file_is_bad_expect_jira_still_applied_and_its_own_notice(self):
        self.read_email()
        self.drop("found-1.json", found(url="https://evil.example/1"))
        self.drop("update-1.json", content(5))
        self.check()
        self.assertEqual(self.titles(), {"DEMO-1": "Task"})
        self.assertEqual(self.names("failed"), ["found-1.json", "found-1.json.reason.txt"])
        self.assertEqual(self.notices(), ["An email and meetings file could not be used: "
                                          "email, item 1: A link must be an https address on one of the sites in config.json, or null."])

    def test_when_a_found_file_is_half_written_expect_it_read_once_complete(self):
        self.read_email()
        path = self.drop("found-1.json", found()[:60])
        self.check(now=datetime.now(timezone.utc))
        self.assertEqual((self.names(), self.notices()), (["found-1.json"], []))
        path.write_text(found(), "utf-8")
        self.check(now=datetime.now(timezone.utc))
        self.assertEqual(self.titles(), {None: "Send the seed list"})

    def test_when_many_found_files_were_put_away_expect_jira_files_kept(self):
        (self.dir / "done").mkdir()
        for number in range(100, 100 + FILES_KEPT):
            self.drop(f"done/found-{number}.json", "old")
        self.drop("done/update-100.json", "old")
        self.drop("found-900.json", found())
        self.check()
        names = self.names("done")
        self.assertIn("update-100.json", names)
        self.assertEqual((len(names), "found-100.json" in names), (FILES_KEPT + 1, False))

    def test_when_watching_expect_a_waiting_file_applied_at_start(self):
        self.drop("update-1.json", content(5))
        stop, applied = threading.Event(), threading.Event()
        inbox = Inbox(self.dir, self.store, applied.set)
        thread = threading.Thread(target=inbox.watch, args=(stop,))
        self.addCleanup(stop.set)  # or a failure here leaves the thread running and the suite never ends
        thread.start()
        self.assertTrue(applied.wait(5))
        stop.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())


if __name__ == "__main__":
    unittest.main()
