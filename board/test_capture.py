import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from errors import Invalid
from found_file import Found, FoundTask, Item, Section
from store import Store
from update_file import Ticket, Update

START = datetime(2027, 1, 19, 18, 19, tzinfo=timezone.utc)
LINK = "https://outlook.office365.com/owa/?ItemID=1"


def task(title, bucket="garden", due=None, detail=""):
    return FoundTask(title, bucket, due, detail)


def item(id, *tasks, thread=None, name="A Teammate"):
    tasks = tuple(task(one) if isinstance(one, str) else one for one in tasks)
    return Item(id, thread, name, "2027-01-19", LINK, tasks) if tasks else Item(id, None, None, None, None, ())


class CaptureTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "foresight.db"
        self.store = Store(self.path)
        self.addCleanup(lambda: self.store.close())
        self.store.add_bucket("garden", "goal", "Open the garden")
        self.store.add_bucket("unsorted", "project", "Unsorted")
        self.settings(bucketId="unsorted", email=True, meetings=True)
        self.files = 0

    def settings(self, **capture):
        self.store.update_settings({"capture": capture})

    def apply(self, email=None, meetings=None, at=None):
        """Apply one file, an hour after the last unless told when."""
        self.files += 1
        found = Found(at or START + timedelta(hours=self.files), email, meetings)
        self.assertTrue(self.store.apply_found(found, f"digest {self.files}"))

    def email(self, *items, through=START, at=None):
        self.apply(email=Section(None, items, through), at=at)

    def meetings(self, *items, empty=0, through=None):
        self.apply(meetings=Section(None, items, through, empty))

    def board(self):
        return self.store.snapshot()

    def titles(self):
        return [one["title"] for one in self.board()["tasks"]]

    def read(self):
        return {(one["kind"], one["id"]) for one in self.board()["readItems"]}

    # ---- cards ----

    def test_when_an_email_holds_a_task_expect_a_card_that_names_its_source(self):
        self.email(item("m1", task("Send the seed list", due="2027-01-22", detail="Asked of the group."), thread="t1"))
        card = self.board()["tasks"][0]
        self.assertEqual(
            (card["title"], card["bucketId"], card["due"], card["notes"], card["source"], card["ownerSet"], card["columnId"]),
            ("Send the seed list", "garden", "2027-01-22", "Asked of the group.", "inbox", [],
             self.board()["columns"][0]["id"]))
        self.assertEqual(card["origin"], {"kind": "email", "id": "m1", "thread": "t1", "name": "A Teammate",
                                          "day": "2027-01-19", "url": LINK})

    def test_when_a_meeting_holds_a_task_expect_its_kind_on_the_card(self):
        self.meetings(item("e1", "Order pots", name="Garden planning"))
        origin = self.board()["tasks"][0]["origin"]
        self.assertEqual((origin["kind"], origin["name"]), ("meeting", "Garden planning"))

    def test_when_cards_are_found_expect_them_below_the_others_in_order(self):
        self.store.add_task("garden", "Mine")
        self.email(item("m1", "First", "Second"))
        self.assertEqual(self.titles(), ["Mine", "First", "Second"])

    def test_when_no_goal_fits_expect_the_chosen_one(self):
        self.store.add_bucket("old", "goal", "Archived", archived=True)
        self.email(item("m1", task("A", None), task("B", "gone"), task("C", "old")))
        self.assertEqual({one["bucketId"] for one in self.board()["tasks"]}, {"unsorted"})

    # ---- never twice ----

    def test_when_an_email_is_read_again_in_other_words_expect_one_card(self):
        self.email(item("m1", "Send the seed list"))
        self.email(item("m1", "Email the list of seeds"))
        self.assertEqual(self.titles(), ["Send the seed list"])

    def test_when_a_found_card_was_archived_expect_it_to_stay_away(self):
        self.email(item("m1", "Send the seed list"))
        self.store.edit_task(self.board()["tasks"][0]["id"], {"archived": True})
        self.email(item("m1", "Send the seed list"))
        self.assertEqual([one["archived"] for one in self.board()["tasks"]], [True])

    def test_when_an_email_held_no_task_expect_it_never_used_later(self):
        self.email(item("m1"))
        self.email(item("m1", "Send the seed list"))
        self.assertEqual((self.titles(), self.read()), ([], {("email", "m1")}))

    def test_when_an_old_email_was_read_months_ago_expect_it_still_ignored(self):
        with mock.patch.object(Store, "_now", return_value="2026-06-01T00:00:00+00:00"):
            self.email(item("m1", "Send the seed list"))
        self.assertEqual(self.read(), set())
        self.email(item("m1", "Email the list of seeds"))
        self.assertEqual(self.titles(), ["Send the seed list"])

    def test_when_items_were_read_expect_the_last_thirty_days_listed(self):
        for days in (29, 31):
            read = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
            with mock.patch.object(Store, "_now", return_value=read):
                self.email(item(f"{days} days ago"))
        self.assertEqual(self.read(), {("email", "29 days ago")})

    def test_when_a_meeting_and_an_email_share_an_id_expect_both_read(self):
        self.email(item("x", "From mail"))
        self.meetings(item("x", "From the meeting"))
        self.assertEqual(self.titles(), ["From mail", "From the meeting"])

    def test_when_a_reply_repeats_a_task_expect_one_card(self):
        self.email(item("m1", "Send the seed list", thread="t1"))
        self.store.edit_task(self.board()["tasks"][0]["id"], {"archived": True})
        self.email(item("m2", "send the SEED list", "Order pots", thread="t1"))
        self.assertEqual(self.titles(), ["Send the seed list", "Order pots"])

    def test_when_one_email_lists_a_task_twice_expect_one_card(self):
        self.email(item("m1", "Send the seed list", "Send the seed list"))
        self.assertEqual(self.titles(), ["Send the seed list"])

    def test_when_another_conversation_has_the_same_title_expect_two_cards(self):
        self.email(item("m1", "Follow up", thread="t1"), item("m2", "Follow up", thread="t2"),
                   item("m3", "Follow up"), item("m4", "Follow up"))
        self.assertEqual(len(self.titles()), 4)

    def test_when_the_same_file_comes_twice_expect_it_refused(self):
        found = Found(START, Section(None, (item("m1", "Once"),), START), None)
        self.assertTrue(self.store.apply_found(found, "same"))
        rev = self.board()["rev"]
        self.assertFalse(self.store.apply_found(found, "same"))
        self.assertEqual(self.board()["rev"], rev)

    # ---- the owner's choices ----

    def test_when_a_source_is_off_expect_it_ignored_and_not_marked_read(self):
        self.settings(email=False)
        self.apply(Section(None, (item("m1", "From mail"),), START), Section(None, (item("e1", "From a meeting"),)))
        self.assertEqual((self.titles(), self.read()), (["From a meeting"], {("meeting", "e1")}))
        self.assertIsNone(self.board()["refresh"]["email"]["ran"])
        self.settings(email=True)
        self.email(item("m1", "From mail"))
        self.assertIn("From mail", self.titles())

    def test_when_a_meeting_title_has_a_skipped_word_expect_no_card(self):
        self.meetings(item("e1", "Private", name="INTERVIEWS with a candidate"), item("e2", "Order pots", name="Pots"))
        self.assertEqual((self.titles(), self.read()), (["Order pots"], {("meeting", "e1"), ("meeting", "e2")}))

    def test_when_a_sender_has_a_skipped_word_expect_the_email_kept(self):
        self.email(item("m1", "Reply", name="Performance Hall"))
        self.assertEqual(self.titles(), ["Reply"])

    def test_when_no_fallback_is_chosen_expect_a_source_refused(self):
        self.settings(email=False, meetings=False, bucketId=None)
        for name in ("email", "meetings"):
            with self.subTest(name=name), self.assertRaisesRegex(Invalid, "Choose where tasks go"):
                self.settings(**{name: True})
        with self.assertRaisesRegex(Invalid, "Choose where tasks go"):
            self.settings(email=True, bucketId="no-such-goal")

    def test_when_the_fallback_is_cleared_while_on_expect_a_refusal(self):
        with self.assertRaisesRegex(Invalid, "Choose where tasks go"):
            self.settings(bucketId=None)
        self.assertEqual(self.board()["settings"]["capture"]["bucketId"], "unsorted")

    def test_when_the_fallback_is_archived_expect_a_refusal(self):
        with self.assertRaisesRegex(Invalid, "Found tasks go here"):
            self.store.edit_bucket("unsorted", {"archived": True})

    # ---- status ----

    def test_when_email_was_read_expect_how_far_it_got(self):
        self.email(through=START - timedelta(hours=3), at=START)
        self.assertEqual(self.board()["refresh"]["email"], {
            "ran": START.isoformat(), "good": (START - timedelta(hours=3)).isoformat(), "error": None})

    def test_when_email_reports_an_earlier_point_expect_it_never_to_move_back(self):
        self.email(through=START)
        self.email(through=START - timedelta(days=1))
        self.assertEqual(self.board()["refresh"]["email"]["good"], START.isoformat())

    def test_when_meetings_were_read_expect_the_time_and_the_empty_count(self):
        self.meetings(empty=2)
        ran = (START + timedelta(hours=1)).isoformat()
        self.assertEqual(self.board()["refresh"]["meetings"], {"ran": ran, "good": ran, "error": None, "empty": 2})

    def test_when_meetings_stopped_early_expect_how_far_they_got_and_never_back(self):
        self.meetings(through=START - timedelta(days=9))
        self.assertEqual(self.board()["refresh"]["meetings"]["good"], (START - timedelta(days=9)).isoformat())
        self.meetings(through=START - timedelta(days=12))
        self.assertEqual(self.board()["refresh"]["meetings"]["good"], (START - timedelta(days=9)).isoformat())

    def test_when_a_source_failed_expect_the_last_good_time_kept(self):
        self.meetings(empty=2)
        good = self.board()["refresh"]["meetings"]
        self.apply(meetings=Section("Outlook did not answer"))
        self.assertEqual(self.board()["refresh"]["meetings"], {
            **good, "ran": (START + timedelta(hours=2)).isoformat(), "error": "Outlook did not answer"})

    def test_when_an_older_file_comes_late_expect_its_cards_but_not_its_status(self):
        self.email(through=START, at=START)
        status = self.board()["refresh"]["email"]
        self.email(item("m0", "Late"), through=START, at=START - timedelta(days=1))
        self.assertEqual((self.titles(), self.board()["refresh"]["email"]), (["Late"], status))

    def test_when_jira_refreshes_expect_found_cards_and_status_untouched(self):
        self.store.add_bucket("rest", "goal", "Everything else", tasksIn="jira")
        self.email(item("m1", "Send the seed list"))
        before = self.board()
        ticket = Ticket("DEMO-1", "Dig", "Task", "new", None, None, None, None)
        self.store.apply_update(Update(START, None, (ticket,), {}, ()), "jira 1")
        after = self.board()
        self.assertEqual(after["refresh"]["email"], before["refresh"]["email"])
        self.assertEqual([one for one in after["tasks"] if not one["jiraKey"]], before["tasks"])
        self.email(item("m2", "Order pots"))
        jira = ("ran", "good", "error", "storiesLeftOut", "unplaced", "unchecked")
        self.assertEqual([self.board()["refresh"][name] for name in jira], [after["refresh"][name] for name in jira])
        self.assertEqual(next(one for one in self.board()["tasks"] if one["jiraKey"]),
                         next(one for one in after["tasks"] if one["jiraKey"]))

    def test_when_applying_fails_partway_expect_nothing_changed(self):
        before = self.board()
        found = Found(START, Section(None, (item("m1", "First", "Second"),), START), None)
        create = Store._create_task

        def fail_on_second(store, bucket_id, title, *others):
            if title == "Second":
                raise RuntimeError("stopped")
            return create(store, bucket_id, title, *others)
        with mock.patch.object(Store, "_create_task", fail_on_second), self.assertRaises(RuntimeError):
            self.store.apply_found(found, "digest")
        self.assertEqual(self.board(), before)
        self.assertTrue(self.store.apply_found(found, "digest"))


if __name__ == "__main__":
    unittest.main()
