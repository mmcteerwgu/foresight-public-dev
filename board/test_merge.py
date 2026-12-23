import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from errors import Invalid, NotFound
from store import Store
from update_file import Ticket, Update

START = datetime(2027, 1, 19, 18, 9, tzinfo=timezone.utc)


def ticket(key, summary="Task", type="Task", status="new", due=None, story=None, epic=None, waiting_on=None):
    return Ticket(key, summary, type, status, due, story, epic, waiting_on)


class MergeTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / "foresight.db")
        self.addCleanup(self.store.close)
        self.store.add_bucket("rest", "goal", "Everything else", tasksIn="jira")
        self.runs = 0

    def apply(self, *tickets, checked=None, error=None, proposals=()):
        self.runs += 1
        update = Update(START + timedelta(hours=self.runs), error, tickets, checked or {}, tuple(proposals))
        self.assertTrue(self.store.apply_update(update, f"digest {self.runs}"))

    def board(self):
        return self.store.snapshot()

    def card(self, key):
        return next((task for task in self.board()["tasks"] if task["jiraKey"] == key), None)

    def column(self, name):
        return next(column["id"] for column in self.board()["columns"] if column["name"] == name)

    def column_of(self, key):
        return next(c["name"] for c in self.board()["columns"] if c["id"] == self.card(key)["columnId"])

    def keys_in(self, name):
        return [task["jiraKey"] for task in self.board()["tasks"] if task["columnId"] == self.column(name)]

    def move(self, key, name):
        self.store.move_task(self.card(key)["id"], self.column(name))

    # ---- new tickets ----

    def test_when_a_ticket_is_new_expect_a_card_with_everything_filled_in(self):
        self.apply(ticket("DEMO-1", "Order seeds", "Sub-task", due="2027-01-29", waiting_on="A Teammate",
                          story=("DEMO-10", "Planting plan"), epic=("DEMO-2", "Garden")))
        card = self.card("DEMO-1")
        wanted = {"title": "Order seeds", "source": "jira", "bucketId": "rest", "due": "2027-01-29",
                  "waitingOn": "A Teammate", "storyKey": "DEMO-10", "storyTitle": "Planting plan",
                  "epicKey": "DEMO-2", "epicTitle": "Garden", "ownerSet": [], "closedMove": None}
        self.assertEqual({name: card[name] for name in wanted}, wanted)
        self.assertEqual(self.column_of("DEMO-1"), "Waiting")

    def test_when_tickets_are_new_expect_columns_by_status_and_rank_order_kept(self):
        self.store.add_task("rest", "Mine")
        self.apply(ticket("DEMO-3"), ticket("DEMO-1"), ticket("DEMO-2", status="indeterminate"),
                   ticket("DEMO-4", status="done"))
        self.assertEqual((self.keys_in("Next"), self.keys_in("Doing")), ([None, "DEMO-3", "DEMO-1"], ["DEMO-2"]))
        self.assertIsNone(self.card("DEMO-4"))

    def test_when_the_board_lacks_a_column_expect_the_next_best_one(self):
        self.store.delete_column(self.column("Waiting"))
        self.apply(ticket("DEMO-1", status="indeterminate", waiting_on="A Teammate"))
        self.assertEqual(self.column_of("DEMO-1"), "Doing")
        self.store.delete_column(self.column("Doing"), self.column("Next"))
        self.apply(ticket("DEMO-1", status="indeterminate"), ticket("DEMO-2", status="indeterminate"))
        self.assertEqual(self.keys_in("Next"), ["DEMO-1", "DEMO-2"])

    def test_when_goals_have_scopes_expect_the_project_first_then_the_rest(self):
        self.store.add_bucket("here", "project", "On this board", jiraScope="DEMO")
        self.store.add_bucket("old", "project", "Archived", tasksIn="jira", jiraScope="DEMO", archived=True)
        self.store.add_bucket("demo", "project", "One project", tasksIn="jira", jiraScope="DEMO")
        self.apply(ticket("DEMO-1"), ticket("OTHER-1"))
        self.assertEqual([self.card(key)["bucketId"] for key in ("DEMO-1", "OTHER-1")], ["demo", "rest"])

    def test_when_no_goal_fits_expect_no_card_and_a_count(self):
        self.store.edit_bucket("rest", {"jiraScope": "DEMO"})
        self.apply(ticket("DEMO-1"), ticket("OTHER-1"), ticket("OTHER-2"), ticket("OTHER-3", type="Epic"))
        self.assertIsNone(self.card("OTHER-1"))
        self.assertEqual(self.board()["refresh"]["unplaced"], 2)

    def test_when_stories_and_epics_arrive_expect_no_cards_and_empty_stories_counted(self):
        sub_task = ticket("DEMO-5", type="Sub-task", story=("DEMO-2", "Has a task"))
        self.apply(ticket("DEMO-1", type="Epic"), ticket("DEMO-2", type="Story"), ticket("DEMO-3", type="Story"),
                   ticket("DEMO-4", type="Story", status="done"), sub_task)
        self.assertEqual([task["jiraKey"] for task in self.board()["tasks"]], ["DEMO-5"])
        self.assertEqual(self.board()["refresh"]["storiesLeftOut"], 1)
        self.store.edit_task(self.card("DEMO-5")["id"], {"archived": True})
        self.apply(ticket("DEMO-2", type="Story"), sub_task)
        self.assertEqual(self.board()["refresh"]["storiesLeftOut"], 1)

    # ---- cards that exist ----

    def test_when_a_ticket_changes_expect_its_card_to_follow(self):
        self.apply(ticket("DEMO-1", waiting_on="A Teammate", story=("DEMO-9", "Old")))
        self.apply(ticket("DEMO-1", "Renamed", status="indeterminate", due="2027-02-01", story=("DEMO-8", "New")))
        card = self.card("DEMO-1")
        self.assertEqual((card["title"], card["due"], card["waitingOn"], card["storyKey"], card["storyTitle"]),
                         ("Renamed", "2027-02-01", None, "DEMO-8", "New"))
        self.assertEqual(self.column_of("DEMO-1"), "Doing")

    def test_when_the_owner_changed_the_due_date_expect_a_refresh_to_keep_it(self):
        self.apply(ticket("DEMO-1", due="2027-01-19"))
        self.store.edit_task(self.card("DEMO-1")["id"], {"due": "2027-02-02"})
        self.apply(ticket("DEMO-1", due="2027-03-03", summary="Renamed"))
        card = self.card("DEMO-1")
        self.assertEqual((card["due"], card["title"]), ("2027-02-02", "Renamed"))

    def test_when_the_owner_set_everything_expect_a_refresh_to_change_nothing_shown(self):
        self.store.add_bucket("mine", "goal", "Mine")
        self.apply(ticket("DEMO-1", story=("DEMO-9", "Story"), epic=("DEMO-8", "Epic")))
        self.store.edit_task(self.card("DEMO-1")["id"], {
            "title": "Mine", "bucketId": "mine", "due": None, "notes": "Mine", "waitingOn": None,
            "storyTitle": "Mine", "epicTitle": None})
        self.move("DEMO-1", "Doing")
        before = self.card("DEMO-1")
        self.apply(ticket("DEMO-1", "Theirs", due="2027-03-03", waiting_on="A Teammate",
                          story=("DEMO-7", "Theirs"), epic=("DEMO-6", "Theirs")))
        after = self.card("DEMO-1")
        self.assertEqual({**after, "fromJira": None}, {**before, "fromJira": None})

    def test_when_a_card_is_in_another_column_of_the_same_kind_expect_it_left_there(self):
        self.apply(ticket("DEMO-1"))
        self.store.add_column("Soon", "next")
        self.store.delete_column(self.column("Next"), self.column("Soon"))
        self.store.add_column("Next", "next")
        self.store.edit_column(self.column("Next"), {"position": 0})
        self.apply(ticket("DEMO-1"))
        self.assertEqual(self.column_of("DEMO-1"), "Soon")

    def test_when_a_card_is_archived_expect_a_refresh_to_leave_it(self):
        self.apply(ticket("DEMO-1"))
        self.store.edit_task(self.card("DEMO-1")["id"], {"archived": True})
        before = self.card("DEMO-1")
        self.apply(ticket("DEMO-1", "Renamed", status="indeterminate"))
        after = self.card("DEMO-1")
        self.assertEqual(after["fromJira"]["title"], "Renamed")
        self.assertEqual({**after, "fromJira": None}, {**before, "fromJira": None})

    # ---- tickets that left the list ----

    def test_when_a_ticket_closes_expect_its_card_first_in_done_and_the_move_recorded(self):
        self.store.add_task("rest", "Done before", self.column("Done"))
        self.apply(ticket("DEMO-1", status="indeterminate"), ticket("DEMO-2"), ticket("DEMO-3"))
        self.move("DEMO-1", "Waiting")
        self.apply(ticket("DEMO-3"), ticket("DEMO-2", status="done"), checked={"DEMO-1": "closed"})
        card = self.card("DEMO-1")
        self.assertEqual(set(self.keys_in("Done")[:2]), {"DEMO-1", "DEMO-2"})
        self.assertEqual(card["closedMove"], {"from": self.column("Waiting"), "at": "2027-01-19T20:09:00+00:00"})
        self.assertIsNotNone(card["doneAt"])

    def test_when_a_closed_ticket_was_already_in_done_expect_no_move_recorded(self):
        self.apply(ticket("DEMO-1"), ticket("DEMO-2"))
        self.move("DEMO-1", "Done")
        before = self.card("DEMO-1")
        self.apply(ticket("DEMO-2"), checked={"DEMO-1": "closed"})
        self.assertEqual({**self.card("DEMO-1"), "fromJira": None}, {**before, "fromJira": None})

    def test_when_a_close_was_undone_expect_the_next_refresh_to_leave_it(self):
        self.apply(ticket("DEMO-1", status="indeterminate"))
        self.apply(ticket("DEMO-2"), checked={"DEMO-1": "closed"})
        undone = self.store.undo_close(self.card("DEMO-1")["id"])
        self.assertEqual((undone["closedMove"], undone["doneAt"], undone["ownerSet"]), (None, None, ["column"]))
        self.apply(ticket("DEMO-2"), checked={"DEMO-1": "closed"})
        self.assertEqual(self.column_of("DEMO-1"), "Doing")

    def test_when_the_old_column_is_gone_expect_undo_to_use_next(self):
        self.apply(ticket("DEMO-1", status="indeterminate"))
        self.apply(ticket("DEMO-2"), checked={"DEMO-1": "closed"})
        self.store.delete_column(self.column("Doing"))
        self.store.undo_close(self.card("DEMO-1")["id"])
        self.assertEqual(self.column_of("DEMO-1"), "Next")

    def test_when_there_is_nothing_to_undo_expect_invalid(self):
        self.apply(ticket("DEMO-1"))
        self.apply(ticket("DEMO-2"), checked={"DEMO-1": "closed"})
        self.move("DEMO-1", "Waiting")
        with self.assertRaises(Invalid):
            self.store.undo_close(self.card("DEMO-1")["id"])
        with self.assertRaises(NotFound):
            self.store.undo_close(999)

    def test_when_a_ticket_reopens_expect_its_card_back_where_it_belongs(self):
        self.apply(ticket("DEMO-1"), ticket("DEMO-2"))
        self.move("DEMO-2", "Waiting")
        self.apply(ticket("DEMO-3"), checked={"DEMO-1": "closed", "DEMO-2": "closed"})
        self.apply(ticket("DEMO-1", status="indeterminate"), ticket("DEMO-2", status="indeterminate"))
        self.assertEqual([self.column_of(key) for key in ("DEMO-1", "DEMO-2")], ["Doing", "Waiting"])
        self.assertEqual([self.card(key)["closedMove"] for key in ("DEMO-1", "DEMO-2")], [None, None])

    def test_when_a_ticket_reopens_under_an_archived_goal_expect_one_notice_and_the_rest_applied(self):
        self.store.add_bucket("demo", "project", "One project", tasksIn="jira", jiraScope="DEMO")
        self.apply(ticket("DEMO-1"), ticket("OTHER-1"))
        self.apply(ticket("OTHER-1"), checked={"DEMO-1": "closed"})
        self.store.edit_bucket("demo", {"archived": True})
        for _ in range(2):
            self.apply(ticket("DEMO-1"), ticket("OTHER-2"))
        self.assertEqual(self.column_of("DEMO-1"), "Done")
        self.assertIsNotNone(self.card("OTHER-2"))
        self.assertEqual([notice["text"] for notice in self.board()["notices"]],
                         ["DEMO-1 was reopened in Jira, but its goal or project is archived."])

    def test_when_the_owner_put_a_card_in_done_and_its_ticket_reopens_expect_it_back(self):
        self.apply(ticket("DEMO-1"), ticket("DEMO-2"))
        self.move("DEMO-1", "Done")
        self.apply(ticket("DEMO-1", status="indeterminate"), ticket("DEMO-2"))
        self.assertEqual(self.column_of("DEMO-1"), "Done")
        self.apply(ticket("DEMO-2"), checked={"DEMO-1": "closed"})
        self.apply(ticket("DEMO-1", status="indeterminate"), ticket("DEMO-2"))
        self.assertEqual(self.column_of("DEMO-1"), "Doing")

    def test_when_the_owner_emptied_a_goal_and_archived_it_expect_a_notice_if_a_ticket_reopens(self):
        self.store.add_bucket("demo", "project", "One project", tasksIn="jira", jiraScope="DEMO")
        self.apply(ticket("DEMO-1"), ticket("OTHER-1"))
        self.move("DEMO-1", "Done")
        self.apply(ticket("OTHER-1"), checked={"DEMO-1": "closed"})
        self.store.edit_bucket("demo", {"archived": True})
        self.apply(ticket("DEMO-1"), ticket("OTHER-1", "Renamed"))
        self.assertEqual([one["text"] for one in self.board()["notices"]],
                         ["DEMO-1 was reopened in Jira, but its goal or project is archived."])
        self.assertEqual((self.column_of("DEMO-1"), self.card("OTHER-1")["title"]), ("Done", "Renamed"))

    def test_when_the_owner_moved_a_closed_card_out_of_done_expect_it_left_there_on_reopening(self):
        self.apply(ticket("DEMO-1"), ticket("DEMO-2"))
        self.apply(ticket("DEMO-2"), checked={"DEMO-1": "closed"})
        self.move("DEMO-1", "Waiting")
        self.apply(ticket("DEMO-1", status="indeterminate"), ticket("DEMO-2"))
        self.assertEqual(self.column_of("DEMO-1"), "Waiting")

    def test_when_the_owner_only_reorders_a_column_expect_its_cards_to_keep_following_jira(self):
        self.apply(ticket("DEMO-1"), ticket("DEMO-2"))
        self.store.move_task(self.card("DEMO-2")["id"], self.column("Next"), self.card("DEMO-1")["id"])
        self.apply(ticket("DEMO-1"), ticket("DEMO-2"))
        self.assertEqual(self.keys_in("Next"), ["DEMO-2", "DEMO-1"])
        self.apply(ticket("DEMO-1"), ticket("DEMO-2", status="indeterminate"))
        self.assertEqual(self.column_of("DEMO-2"), "Doing")

    def test_when_a_closed_card_is_reordered_in_done_expect_undo_still_offered(self):
        self.apply(ticket("DEMO-1"), ticket("DEMO-2"))
        self.apply(checked={"DEMO-1": "closed", "DEMO-2": "closed"})
        self.store.move_task(self.card("DEMO-1")["id"], self.column("Done"))
        self.store.undo_close(self.card("DEMO-1")["id"])
        self.assertEqual(self.column_of("DEMO-1"), "Next")

    def test_when_a_ticket_goes_to_someone_else_or_is_missing_expect_only_its_state_changed(self):
        self.apply(ticket("DEMO-1", "Kept", due="2027-01-29"), ticket("DEMO-2"))
        before = self.card("DEMO-1")
        for state in ("reassigned", "missing", "open"):
            with self.subTest(state=state):
                self.apply(ticket("DEMO-2"), checked={"DEMO-1": state})
                after = self.card("DEMO-1")
                self.assertEqual(after["fromJira"], {**before["fromJira"], "state": state})
                self.assertEqual({**after, "fromJira": None}, {**before, "fromJira": None})

    def test_when_a_card_is_not_mentioned_expect_it_untouched_and_counted(self):
        self.apply(ticket("DEMO-1"), ticket("DEMO-2"), ticket("DEMO-3"), ticket("DEMO-4"))
        self.store.edit_task(self.card("DEMO-3")["id"], {"archived": True})
        self.apply(ticket("DEMO-2"), checked={"DEMO-4": "closed", "DEMO-1": "open"})
        self.store.add_task("rest", "Mine")
        before = self.card("DEMO-1")
        self.apply(ticket("DEMO-2"))
        self.assertEqual(self.card("DEMO-1"), before)
        self.assertEqual(self.board()["refresh"]["unchecked"], 1)

    # ---- the record of refreshes ----

    def test_when_jira_fails_expect_cards_and_the_last_good_time_kept(self):
        self.apply(ticket("DEMO-1", type="Story"), ticket("DEMO-2"))
        before = self.board()
        self.apply(error="Timed out")
        after = self.board()
        self.assertEqual(after["tasks"], before["tasks"])
        self.assertEqual(after["refresh"], {**before["refresh"], "ran": "2027-01-19T20:09:00+00:00",
                                            "error": "Timed out"})
        self.apply(ticket("DEMO-2"))
        self.assertEqual(self.board()["refresh"], {
            **before["refresh"], "ran": "2027-01-19T21:09:00+00:00", "good": "2027-01-19T21:09:00+00:00", "error": None,
            "storiesLeftOut": 0, "unplaced": 0, "unchecked": 0})

    def test_when_a_file_was_applied_or_is_older_expect_nothing_changed(self):
        self.apply(ticket("DEMO-1"))
        self.apply(ticket("DEMO-1", "Newest"))
        before = self.board()
        for hours, digest in ((3, "digest 2"), (1, "another")):
            old = Update(START + timedelta(hours=hours), None, (ticket("DEMO-1", "Old"),), {}, ())
            with self.subTest(digest=digest):
                self.assertFalse(self.store.apply_update(old, digest))
                self.assertEqual(self.board(), before)

    def test_when_applying_fails_partway_expect_the_board_as_it_was(self):
        self.apply(ticket("DEMO-1"))
        before = self.board()
        twice = Update(START + timedelta(hours=9), None, (ticket("DEMO-1", "New"), ticket("DEMO-2"), ticket("DEMO-2")), {}, ())
        with self.assertRaises(Invalid):
            self.store.apply_update(twice, "twice")
        self.assertEqual(self.board(), before)

    # ---- proposals ----

    def waiting(self):
        return [(one["bucketId"], one["text"]) for one in self.board()["proposals"] if one["state"] == "waiting"]

    def test_when_steps_are_proposed_expect_at_most_two_for_a_goal_with_nothing_to_do(self):
        for id, fields in (("quiet", {}), ("archived", {"archived": True}), ("finished", {"status": "done"}),
                           ("busy", {}), ("tidy", {})):
            self.store.add_bucket(id, "goal", id, **fields)
        self.store.add_task("busy", "Open")
        self.store.add_task("tidy", "Closed", self.column("Done"))
        self.apply(ticket("DEMO-1"), proposals=[
            ("quiet", "One"), ("quiet", "ONE"), ("quiet", "Two"), ("quiet", "Three"), ("archived", "No"),
            ("finished", "No"), ("busy", "No"), ("rest", "No"), ("unknown", "No"), ("tidy", "Yes")])
        self.assertEqual(self.waiting(), [("quiet", "One"), ("quiet", "Two"), ("tidy", "Yes")])
        self.apply(ticket("DEMO-1"), proposals=[("quiet", "Four")])
        self.assertEqual(len(self.waiting()), 3)

    def test_when_jira_failed_expect_proposals_still_shown(self):
        self.store.add_bucket("quiet", "goal", "Quiet")
        self.apply(error="Timed out", proposals=[("quiet", "One")])
        self.assertEqual(self.waiting(), [("quiet", "One")])

    def test_when_a_proposal_is_accepted_expect_one_card_in_next(self):
        self.store.add_bucket("quiet", "goal", "Quiet")
        self.store.propose("quiet", "One")
        id = self.board()["proposals"][0]["id"]
        card = self.store.answer_proposal(id, accept=True)
        self.assertEqual((card["title"], card["bucketId"], card["source"], card["columnId"], card["ownerSet"]),
                         ("One", "quiet", "claude", self.column("Next"), []))
        with self.assertRaises(NotFound):
            self.store.answer_proposal(id, accept=True)
        self.assertEqual((len(self.board()["tasks"]), self.board()["proposals"]), (1, []))

    def test_when_a_proposal_is_declined_expect_it_never_proposed_again(self):
        self.store.add_bucket("quiet", "goal", "Quiet")
        self.store.propose("quiet", "One")
        self.assertIsNone(self.store.answer_proposal(self.board()["proposals"][0]["id"], accept=False))
        self.apply(ticket("DEMO-1"), proposals=[("quiet", "one"), ("quiet", "Two")])
        self.assertEqual(self.waiting(), [("quiet", "Two")])

    def test_when_the_goal_was_archived_since_expect_accepting_refused_and_the_proposal_kept(self):
        self.store.add_bucket("quiet", "goal", "Quiet")
        self.store.propose("quiet", "One")
        self.store.edit_bucket("quiet", {"archived": True})
        with self.assertRaisesRegex(Invalid, "Restore it first"):
            self.store.answer_proposal(self.board()["proposals"][0]["id"], accept=True)
        self.assertEqual(self.waiting(), [("quiet", "One")])

    # ---- handing a field back ----

    def test_when_a_field_is_handed_back_expect_jiras_value_now_and_later(self):
        self.apply(ticket("DEMO-1", "Theirs", due="2027-01-19", story=("DEMO-9", "Story"), epic=("DEMO-8", "Epic")))
        id = self.card("DEMO-1")["id"]
        mine = {"title": "Mine", "due": None, "waitingOn": "Me", "storyTitle": "Mine", "epicTitle": "Mine"}
        theirs = {"title": "Theirs", "due": "2027-01-19", "waitingOn": None, "storyTitle": "Story", "epicTitle": "Epic"}
        self.store.edit_task(id, mine)
        for name, value in theirs.items():
            with self.subTest(name=name):
                changed = self.store.use_jira(id, name)
                self.assertEqual(changed[name], value)
                self.assertNotIn(name, changed["ownerSet"])
        self.apply(ticket("DEMO-1", "Newer"))
        self.assertEqual(self.card("DEMO-1")["title"], "Newer")

    def test_when_the_column_is_handed_back_expect_the_card_where_jira_has_it(self):
        self.apply(ticket("DEMO-1", status="indeterminate"))
        self.move("DEMO-1", "Waiting")
        self.store.use_jira(self.card("DEMO-1")["id"], "column")
        self.assertEqual(self.column_of("DEMO-1"), "Doing")
        self.apply(ticket("DEMO-2"), checked={"DEMO-1": "closed"})
        self.store.undo_close(self.card("DEMO-1")["id"])
        self.store.use_jira(self.card("DEMO-1")["id"], "column")
        self.assertEqual((self.column_of("DEMO-1"), self.card("DEMO-1")["ownerSet"]), ("Done", []))

    def test_when_a_field_cannot_be_handed_back_expect_invalid(self):
        self.apply(ticket("DEMO-1"))
        own = self.store.add_task("rest", "Mine")["id"]
        for id, name in ((self.card("DEMO-1")["id"], "notes"), (own, "title")):
            with self.subTest(name=name), self.assertRaises(Invalid):
                self.store.use_jira(id, name)


if __name__ == "__main__":
    unittest.main()
