import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import schema
from settings import DEFAULTS
from store import Store


class UpgradeTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "foresight.db"
        self.copy = Path(folder.name) / "foresight-before-v5.db"
        with closing(sqlite3.connect(self.path)) as database:
            database.executescript(schema.VERSION_1 + """
                PRAGMA user_version = 1;
                INSERT INTO buckets (id, kind, title) VALUES ('b1', 'goal', 'Launch');
                INSERT INTO tasks (bucket_id, column_id, position, title) VALUES ('b1', 1, 0, 'Kept');
            """)

    def titles(self, path):
        with closing(sqlite3.connect(path)) as database:
            version = database.execute("PRAGMA user_version").fetchone()[0]
            return version, [title for title, in database.execute("SELECT title FROM tasks")]

    def test_when_database_is_version_1_expect_tasks_kept_and_a_copy_made(self):
        with closing(Store(self.path)) as store:
            board = store.snapshot()
        self.assertEqual([t["title"] for t in board["tasks"]], ["Kept"])
        self.assertEqual((board["settings"], board["notices"]), (DEFAULTS, []))
        self.assertEqual(self.titles(self.copy), (1, ["Kept"]))

    def test_when_version_2_has_tags_expect_only_the_tags_removed(self):
        with closing(sqlite3.connect(self.path)) as database:
            database.executescript(schema.UPGRADES[2] + '''
                PRAGMA user_version = 2;
                UPDATE tasks SET tags = '["quick"]', owner_set = '["title", "tags", "notes"]', notes = 'Mine';
                UPDATE settings SET changed =
                    '{"doneDays": 3, "tagColors": {"quick": "red"}, "cardLabels": ["due", "tags", "bucket"]}';
            ''')
        with closing(Store(self.path)) as store:
            board = store.snapshot()
        task = board["tasks"][0]
        self.assertNotIn("tags", task)
        self.assertEqual((task["title"], task["notes"], task["ownerSet"]), ("Kept", "Mine", ["title", "notes"]))
        self.assertEqual(board["settings"], {**DEFAULTS, "doneDays": 3, "cardLabels": ["due", "bucket"]})
        self.assertEqual(self.titles(self.copy), (2, ["Kept"]))

    def test_when_version_3_has_a_jira_card_expect_it_kept_with_nothing_known_from_jira(self):
        with closing(sqlite3.connect(self.path)) as database:
            database.executescript(schema.UPGRADES[2] + schema.UPGRADES[3] + '''
                PRAGMA user_version = 3;
                UPDATE tasks SET source = 'jira', jira_key = 'DEMO-1';
            ''')
        with closing(Store(self.path)) as store:
            board = store.snapshot()
        task = board["tasks"][0]
        self.assertEqual((task["jiraKey"], task["fromJira"], task["closedMove"]), ("DEMO-1", None, None))
        self.assertEqual((board["refresh"]["ran"], board["proposals"]), (None, []))

    def test_when_version_4_has_been_refreshed_expect_that_kept_and_nothing_read_from_email(self):
        with closing(sqlite3.connect(self.path)) as database:
            database.executescript("".join(schema.UPGRADES[number] for number in (2, 3, 4)) + '''
                PRAGMA user_version = 4;
                UPDATE refresh SET state = '{"ran": "r", "good": "g", "error": null, "storiesLeftOut": 2,
                    "unplaced": 0, "unchecked": 1}';
                UPDATE settings SET changed = '{"doneDays": 3}';
            ''')
        with closing(Store(self.path)) as store:
            board = store.snapshot()
        self.assertEqual(board["refresh"], {
            "ran": "r", "good": "g", "error": None, "storiesLeftOut": 2, "unplaced": 0, "unchecked": 1,
            "email": {"ran": None, "good": None, "error": None},
            "meetings": {"ran": None, "good": None, "error": None, "empty": 0}})
        self.assertEqual((board["tasks"][0]["title"], board["tasks"][0]["origin"]), ("Kept", None))
        self.assertEqual((board["settings"], board["readItems"]), ({**DEFAULTS, "doneDays": 3}, []))
        self.assertEqual(self.titles(self.copy), (4, ["Kept"]))

    def test_when_already_upgraded_expect_no_new_copy(self):
        Store(self.path).close()
        self.copy.unlink()
        Store(self.path).close()
        self.assertFalse(self.copy.exists())

    def test_when_a_copy_exists_expect_it_kept_and_another_made(self):
        self.copy.write_text("an earlier copy")
        Store(self.path).close()
        self.assertEqual(self.copy.read_text(), "an earlier copy")
        self.assertEqual(self.titles(self.copy.with_name("foresight-before-v5-2.db")), (1, ["Kept"]))

    def test_when_database_is_new_expect_no_copy(self):
        Store(self.path.with_name("new.db")).close()
        self.assertFalse(self.copy.exists())

    def test_when_upgrade_fails_partway_expect_version_1_still_readable(self):
        broken = {**schema.UPGRADES, 5: schema.UPGRADES[5] + "INSERT INTO no_such_table VALUES (1);"}
        with mock.patch.object(schema, "UPGRADES", broken), self.assertRaises(sqlite3.Error):
            Store(self.path)
        self.assertEqual(self.titles(self.path), (1, ["Kept"]))
        with closing(Store(self.path)) as store:
            self.assertEqual(store.snapshot()["settings"], DEFAULTS)


if __name__ == "__main__":
    unittest.main()
