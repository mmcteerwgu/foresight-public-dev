import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from store import Invalid, NotFound, Store


class StoreTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "foresight.db"
        self.store = Store(self.path)
        self.addCleanup(lambda: self.store.close())
        self.store.add_bucket("b1", "goal", "Launch")
        ids = {c["category"]: c["id"] for c in self.store.snapshot()["columns"]}
        self.next_id, self.done_id = ids["next"], ids["done"]

    def test_when_database_is_new_expect_four_default_columns(self):
        self.assertEqual(
            [(c["name"], c["category"]) for c in self.store.snapshot()["columns"]],
            [("Next", "next"), ("Doing", "doing"), ("Waiting", "waiting"), ("Done", "done")],
        )

    def test_when_task_added_expect_it_last_in_next_and_rev_up_by_one(self):
        before = self.store.snapshot()["rev"]
        self.store.add_task("b1", "First")
        second = self.store.add_task("b1", "Second")
        self.assertEqual(
            (second["columnId"], second["position"], second["source"]), (self.next_id, 1, "you")
        )
        self.assertEqual(second["ownerSet"], ["title"])
        self.assertEqual(self.store.snapshot()["rev"], before + 2)

    def test_when_title_has_markup_and_emoji_expect_it_stored_as_typed(self):
        self.assertEqual(self.store.add_task("b1", "<b>Hi</b> & 🎉")["title"], "<b>Hi</b> & 🎉")

    def test_when_title_has_line_breaks_expect_single_spaces(self):
        self.assertEqual(self.store.add_task("b1", "  one\n\n two ")["title"], "one two")

    def test_when_title_is_blank_or_over_500_expect_invalid_and_rev_unchanged(self):
        before = self.store.snapshot()["rev"]
        for bad in ("", " \n ", "x" * 501):
            with self.subTest(length=len(bad)), self.assertRaises(Invalid):
                self.store.add_task("b1", bad)
        self.assertEqual(self.store.snapshot()["rev"], before)

    def test_when_bucket_is_unknown_expect_not_found(self):
        with self.assertRaises(NotFound):
            self.store.add_task("nope", "Task")

    def test_when_bucket_kind_is_unknown_expect_invalid(self):
        with self.assertRaises(Invalid):
            self.store.add_bucket("b2", "hobby", "Title")

    def test_when_field_is_unknown_expect_invalid(self):
        with self.assertRaises(Invalid):
            self.store.add_task("b1", "Task", colour="red")

    def test_when_jira_key_repeats_expect_invalid(self):
        self.store.add_task("b1", "One", source="jira", jiraKey="DEMO-1")
        with self.assertRaises(Invalid):
            self.store.add_task("b1", "Two", source="jira", jiraKey="DEMO-1")

    def test_when_task_moved_within_its_column_expect_order_and_no_owner_mark(self):
        a, _, c = (self.store.add_task("b1", t) for t in "abc")
        before = self.store.snapshot()["rev"]
        moved = self.store.move_task(c["id"], self.next_id, a["id"])
        self.assertEqual([t["title"] for t in self.store.snapshot()["tasks"]], ["c", "a", "b"])
        self.assertNotIn("column", moved["ownerSet"])
        self.assertEqual(self.store.snapshot()["rev"], before + 1)

    def test_when_task_moved_to_another_column_expect_owner_mark(self):
        task = self.store.add_task("b1", "a")
        self.assertIn("column", self.store.move_task(task["id"], self.done_id)["ownerSet"])

    def test_when_task_leaves_column_expect_the_rest_renumbered(self):
        a, _, _ = (self.store.add_task("b1", t) for t in "abc")
        self.store.move_task(a["id"], self.done_id)
        left = [t for t in self.store.snapshot()["tasks"] if t["columnId"] == self.next_id]
        self.assertEqual([(t["title"], t["position"]) for t in left], [("b", 0), ("c", 1)])

    def titles(self):
        return [t["title"] for t in self.store.snapshot()["tasks"]]

    def test_when_moved_before_a_card_expect_it_there(self):
        _, b, c = (self.store.add_task("b1", t) for t in "abc")
        self.store.move_task(c["id"], self.next_id, before_id=b["id"])
        self.assertEqual(self.titles(), ["a", "c", "b"])

    def test_when_no_card_or_a_card_from_elsewhere_is_named_expect_the_end(self):
        a, _ = (self.store.add_task("b1", t) for t in "ab")
        elsewhere = self.store.add_task("b1", "z", self.done_id)
        for before_id in (None, elsewhere["id"], 999):
            with self.subTest(before=before_id):
                self.assertEqual(self.store.move_task(a["id"], self.next_id, before_id)["position"], 1)

    def test_when_moved_before_itself_expect_no_change_in_order(self):
        a, _ = (self.store.add_task("b1", t) for t in "ab")
        self.store.move_task(a["id"], self.next_id, a["id"])
        self.assertEqual(self.titles(), ["a", "b"])

    def test_when_due_is_edited_expect_it_marked_as_the_owners(self):
        task = self.store.edit_task(self.store.add_task("b1", "Task")["id"], {"due": "2027-01-19"})
        self.assertEqual((task["due"], task["ownerSet"]), ("2027-01-19", ["title", "due"]))

    def test_when_one_of_two_changes_is_bad_expect_neither_saved(self):
        task = self.store.add_task("b1", "Task")
        with self.assertRaises(Invalid):
            self.store.edit_task(task["id"], {"notes": "Good", "due": "2027-02-30"})
        self.assertEqual(self.store.snapshot()["tasks"], [task])

    def test_when_edits_are_allowed_expect_them_stored_cleanly(self):
        task_id = self.store.add_task("b1", "Task")["id"]
        self.store.add_bucket("b2", "project", "Other")
        for name, given, stored in (
                ("title", " New\nname ", "New name"), ("bucketId", "b2", "b2"), ("due", None, None),
                ("notes", "one\n\ntwo", "one\n\ntwo"), ("notes", "x" * 10000, "x" * 10000),
                ("waitingOn", " Legal ", "Legal"), ("waitingOn", " ", None), ("waitingOn", None, None),
                ("storyTitle", "x" * 200, "x" * 200), ("epicTitle", "Epic", "Epic"),
                ("archived", True, True), ("archived", False, False)):
            with self.subTest(name=name, given=str(given)[:30]):
                self.assertEqual(self.store.edit_task(task_id, {name: given})[name], stored)

    def test_when_edits_are_not_allowed_expect_invalid(self):
        task_id = self.store.add_task("b1", "Task")["id"]
        self.store.add_bucket("old", "project", "Old", archived=True)
        for changes in ({}, {"title": ""}, {"title": 5}, {"due": "2027-1-9"}, {"due": "20270109"},
                        {"due": ""}, {"due": 5}, {"notes": "x" * 10001}, {"notes": None},
                        {"waitingOn": "x" * 201}, {"waitingOn": 5}, {"tags": ["quick"]},
                        {"archived": 1}, {"bucketId": "old"}, {"bucketId": 5}, {"columnId": 1}, {"source": "jira"}, {"ownerSet": []}):
            with self.subTest(changes=str(changes)[:40]), self.assertRaises(Invalid):
                self.store.edit_task(task_id, changes)

    def test_when_edited_task_or_new_bucket_is_unknown_expect_not_found(self):
        task_id = self.store.add_task("b1", "Task")["id"]
        for wanted, changes in ((999, {"notes": "x"}), (task_id, {"bucketId": "nope"})):
            with self.subTest(changes=changes), self.assertRaises(NotFound):
                self.store.edit_task(wanted, changes)

    def test_when_task_is_added_to_an_archived_bucket_expect_invalid(self):
        self.store.add_bucket("old", "project", "Old", archived=True)
        with self.assertRaises(Invalid):
            self.store.add_task("old", "Task")

    def test_when_task_or_column_is_unknown_expect_not_found(self):
        task = self.store.add_task("b1", "Task")
        for task_id, column_id in ((999, self.next_id), (task["id"], 999)):
            with self.subTest(task=task_id, column=column_id), self.assertRaises(NotFound):
                self.store.move_task(task_id, column_id)

    def test_when_task_enters_and_leaves_done_expect_done_at_set_then_cleared(self):
        task = self.store.add_task("b1", "Task")
        self.assertIsNotNone(self.store.move_task(task["id"], self.done_id)["doneAt"])
        self.assertIsNone(self.store.move_task(task["id"], self.next_id)["doneAt"])

    def test_when_store_is_reopened_expect_same_snapshot(self):
        self.store.add_task("b1", "Task", waitingOn="Legal", extra={"size": 2})
        before = self.store.snapshot()
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.store.snapshot(), before)

    def test_when_twenty_threads_add_tasks_expect_unique_positions(self):
        with ThreadPoolExecutor(20) as pool:
            list(pool.map(lambda n: self.store.add_task("b1", f"t{n}"), range(20)))
        self.assertEqual([t["position"] for t in self.store.snapshot()["tasks"]], list(range(20)))

    def test_when_bucket_is_created_expect_defaults_and_the_owners_fields_marked(self):
        made = self.store.create_bucket("goal", "Open the garden", "2027-06-30", "Ten beds.")
        self.assertEqual((made["id"], made["status"], made["due"], made["doneWhen"]),
                         ("goal-open-the-garden", "not_started", "2027-06-30", "Ten beds."))
        self.assertEqual(made["ownerSet"], ["kind", "title", "due", "doneWhen"])
        again = self.store.create_bucket("goal", "Open the garden", None, "")
        self.assertEqual((again["id"], again["ownerSet"]), ("goal-open-the-garden-2", ["kind", "title"]))

    def test_when_bucket_edits_are_allowed_expect_them_stored(self):
        milestone = {"date": "2027-02-01", "label": "Beds built", "done": False}
        for name, value in (("title", "New"), ("kind", "project"), ("status", "blocked"), ("due", None),
                            ("doneWhen", "a\nb"), ("tasksIn", "jira"), ("jiraScope", "DEMO"),
                            ("milestones", [milestone, {**milestone, "date": None}]), ("color", "teal"),
                            ("color", None)):
            with self.subTest(name=name):
                edited = self.store.edit_bucket("b1", {name: value})
                self.assertEqual(edited[name], value)
                self.assertIn(name, edited["ownerSet"])

    def test_when_a_project_key_is_typed_loosely_expect_it_tidied(self):
        for given, stored in ((" demo ", "DEMO"), ("", None), (None, None), ("A1_B", "A1_B")):
            with self.subTest(given=given):
                self.assertEqual(self.store.edit_bucket("b1", {"jiraScope": given})["jiraScope"], stored)

    def test_when_bucket_edits_are_not_allowed_expect_invalid(self):
        good = {"date": None, "label": "x", "done": False}
        for changes in ({}, {"kind": "hobby"}, {"status": "late"}, {"color": "#fff"}, {"id": "b9"},
                        {"milestones": [{**good, "label": " "}]}, {"milestones": [{**good, "date": "soon"}]},
                        {"milestones": [{**good, "done": 1}]}, {"milestones": [{"label": "x"}]},
                        {"milestones": [{**good, "more": 1}]}, {"milestones": [good] * 51}, {"title": ""},
                        {"jiraScope": "project = DEMO"}, {"jiraScope": "DEMO-1"}, {"jiraScope": 5}):
            with self.subTest(changes=str(changes)[:50]), self.assertRaises(Invalid):
                self.store.edit_bucket("b1", changes)

    def test_when_bucket_has_open_tasks_expect_archiving_refused_until_they_are_closed(self):
        first, second, third = (self.store.add_task("b1", t) for t in "abc")
        with self.assertRaisesRegex(Invalid, "^Move or archive its 3 open tasks first.$"):
            self.store.edit_bucket("b1", {"archived": True})
        self.store.move_task(first["id"], self.done_id)
        self.store.edit_task(second["id"], {"archived": True})
        with self.assertRaisesRegex(Invalid, "^Move or archive its 1 open task first.$"):
            self.store.edit_bucket("b1", {"archived": True})
        self.store.move_task(third["id"], self.done_id)
        self.assertTrue(self.store.edit_bucket("b1", {"archived": True})["archived"])

    def test_when_task_would_reopen_under_an_archived_bucket_expect_invalid(self):
        done, shelved = self.store.add_task("b1", "a", self.done_id), self.store.add_task("b1", "b")
        self.store.edit_task(shelved["id"], {"archived": True})
        self.store.edit_bucket("b1", {"archived": True})
        with self.assertRaises(Invalid):
            self.store.move_task(done["id"], self.next_id)
        with self.assertRaises(Invalid):
            self.store.edit_task(shelved["id"], {"archived": False})

    def columns(self):
        return [(c["name"], c["position"]) for c in self.store.snapshot()["columns"]]

    def test_when_column_is_added_expect_it_last(self):
        made = self.store.add_column(" Someday ", "other")
        self.assertEqual((made["name"], made["category"], made["limit"], made["color"]),
                         ("Someday", "other", None, None))
        self.assertEqual(self.columns()[-1], ("Someday", 4))

    def test_when_column_edits_are_allowed_expect_them_stored(self):
        for name, value in (("name", "x" * 40), ("color", "red"), ("color", None), ("limit", 1),
                            ("limit", 99), ("limit", None), ("category", "other")):
            with self.subTest(name=name, value=value):
                column_id = self.store.snapshot()["columns"][1]["id"]
                self.assertEqual(self.store.edit_column(column_id, {name: value})[name], value)

    def test_when_column_edits_are_not_allowed_expect_invalid(self):
        for changes in ({}, {"name": " "}, {"name": "x" * 41}, {"limit": 0}, {"limit": 100}, {"limit": True},
                        {"color": "pink"}, {"category": "later"}, {"position": -1}, {"position": True},
                        {"id": 9}):
            with self.subTest(changes=changes), self.assertRaises(Invalid):
                self.store.edit_column(self.next_id, changes)

    def test_when_column_position_changes_expect_the_others_to_shift(self):
        self.store.edit_column(self.done_id, {"position": 1})
        self.assertEqual(self.columns(), [("Next", 0), ("Done", 1), ("Doing", 2), ("Waiting", 3)])
        self.store.edit_column(self.next_id, {"position": 99})
        self.assertEqual(self.columns(), [("Done", 0), ("Doing", 1), ("Waiting", 2), ("Next", 3)])

    def test_when_last_next_or_done_column_would_go_expect_invalid(self):
        for column_id, message in ((self.next_id, "for next tasks"), (self.done_id, "for done tasks")):
            for change in (lambda: self.store.delete_column(column_id),
                           lambda: self.store.edit_column(column_id, {"category": "other"})):
                with self.subTest(message=message), self.assertRaisesRegex(Invalid, message):
                    change()

    def test_when_category_becomes_done_or_stops_expect_done_dates_to_follow(self):
        doing = self.store.snapshot()["columns"][1]["id"]
        self.store.add_task("b1", "Task", doing)
        self.store.edit_column(doing, {"category": "done"})
        self.assertIsNotNone(self.store.snapshot()["tasks"][0]["doneAt"])
        self.store.edit_column(doing, {"category": "doing"})
        self.assertIsNone(self.store.snapshot()["tasks"][0]["doneAt"])

    def test_when_column_with_tasks_is_deleted_expect_a_destination_needed(self):
        doing = self.store.snapshot()["columns"][1]["id"]
        for title in ("b", "c"):
            self.store.add_task("b1", title, doing)
        self.store.edit_task(self.store.snapshot()["tasks"][0]["id"], {"archived": True})
        self.store.add_task("b1", "a")
        for move_to in (None, doing):
            with self.subTest(move_to=move_to), \
                    self.assertRaisesRegex(Invalid, "^Choose where its 2 tasks go.$"):
                self.store.delete_column(doing, move_to)
        self.store.delete_column(doing, self.next_id)
        board = self.store.snapshot()
        self.assertEqual([(t["title"], t["position"]) for t in board["tasks"]], [("a", 0), ("b", 1), ("c", 2)])
        self.assertFalse(any("column" in t["ownerSet"] for t in board["tasks"]))
        self.assertEqual(self.columns(), [("Next", 0), ("Waiting", 1), ("Done", 2)])

    def test_when_tasks_go_to_done_with_their_column_expect_done_dates(self):
        doing = self.store.snapshot()["columns"][1]["id"]
        self.store.add_task("b1", "a", doing)
        self.store.delete_column(doing, self.done_id)
        self.assertIsNotNone(self.store.snapshot()["tasks"][0]["doneAt"])

    def test_when_default_column_is_deleted_expect_the_default_cleared(self):
        doing = self.store.snapshot()["columns"][1]["id"]
        self.store.update_settings({"quickAdd": {"columnId": doing}})
        self.store.delete_column(doing)
        self.assertIsNone(self.store.snapshot()["settings"]["quickAdd"]["columnId"])

    def test_when_done_column_would_reopen_tasks_of_an_archived_bucket_expect_invalid(self):
        extra = self.store.add_column("Shipped", "done")
        self.store.add_task("b1", "a", extra["id"])
        self.store.edit_bucket("b1", {"archived": True})
        with self.assertRaisesRegex(Invalid, "archived"):
            self.store.edit_column(extra["id"], {"category": "other"})
        with self.assertRaisesRegex(Invalid, "archived"):
            self.store.delete_column(extra["id"], self.next_id)

    def test_when_settings_change_expect_them_after_a_reopen(self):
        before = self.store.snapshot()["rev"]
        self.store.update_settings({"doneDays": 3})
        self.store.close()
        self.store = Store(self.path)
        board = self.store.snapshot()
        self.assertEqual((board["settings"]["doneDays"], board["rev"]), (3, before + 1))

    def test_when_notice_is_dismissed_expect_only_the_others_left(self):
        self.store.add_notice("One")
        self.store.add_notice("Two")
        self.store.dismiss_notice(self.store.snapshot()["notices"][0]["id"])
        self.assertEqual([n["text"] for n in self.store.snapshot()["notices"]], ["Two"])

    def test_when_notice_is_unknown_expect_not_found(self):
        with self.assertRaises(NotFound):
            self.store.dismiss_notice(9)

    def test_when_database_is_newer_expect_invalid(self):
        self.store.close()
        connection = sqlite3.connect(self.path)
        connection.execute("PRAGMA user_version = 99")
        connection.close()
        with self.assertRaisesRegex(Invalid, "made by a newer version of Foresight"):
            Store(self.path)


if __name__ == "__main__":
    unittest.main()
