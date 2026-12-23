import contextlib
import io
import functools
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from unittest import mock

from safekeeping import Safekeeper, open_store
from store import Invalid

GARBAGE = b"garbage" * 500


class SafekeepingTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.db = self.dir / "foresight.db"
        self.backups = self.dir / "backups"
        self.export = self.dir / "export.json"
        self.store, self.notice = open_store(self.dir, self.export)
        self.addCleanup(lambda: self.store.close())
        self.store.add_bucket("b1", "goal", "Launch")
        self.keeper = Safekeeper(self.store, self.export, self.backups)

    def after_change(self, keeper, day):
        """Run after_change and return what it told the server window."""
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            keeper.after_change(date(2027, 1, day))
        return errors.getvalue()

    def test_when_database_is_new_expect_no_notice(self):
        self.assertIsNone(self.notice)

    def test_when_task_added_expect_export_equal_to_snapshot(self):
        self.store.add_task("b1", "Task 🎉")
        self.after_change(self.keeper, 4)
        self.assertEqual(json.loads(self.export.read_text("utf-8")), self.store.snapshot())
        self.assertEqual(self.keeper.warnings, [])

    def test_when_export_folder_is_missing_expect_warning_then_cleared(self):
        keeper = Safekeeper(self.store, self.dir / "gone" / "x.json", self.backups)
        self.assertIn("gone", self.after_change(keeper, 4))
        self.assertEqual(keeper.warnings, ["Saved, but the data copy could not be written."])
        (self.dir / "gone").mkdir()
        self.after_change(keeper, 4)
        self.assertEqual(keeper.warnings, [])

    def test_when_backup_folder_is_blocked_expect_warning_and_export_still_written(self):
        blocked = self.dir / "blocked"
        blocked.write_text("a file, not a folder")
        keeper = Safekeeper(self.store, self.export, blocked)
        self.after_change(keeper, 4)
        self.assertEqual(keeper.warnings, ["Saved, but today's backup could not be made."])
        self.assertTrue(self.export.exists())

    def test_when_sixteen_days_pass_expect_newest_fourteen_backups(self):
        for day in range(1, 17):
            self.after_change(self.keeper, day)
        self.assertEqual(sorted(p.name for p in self.backups.iterdir()),
                         [f"foresight-2027-01-{d:02}.db" for d in range(3, 17)])

    def test_when_database_is_damaged_expect_newest_good_backup(self):
        self.store.add_task("b1", "Kept")
        self.after_change(self.keeper, 4)
        self.store.close()
        (self.backups / "foresight-2027-01-05.db").write_bytes(GARBAGE)
        self.db.write_bytes(GARBAGE)

        self.store, notice = open_store(self.dir, self.export)

        self.assertTrue(notice.startswith("The database was damaged. Restored the backup from 2027-01-04."))
        self.assertEqual([t["title"] for t in self.store.snapshot()["tasks"]], ["Kept"])
        damaged = list(self.dir.glob("foresight-damaged-*.db"))
        self.assertEqual([p.read_bytes() for p in damaged], [GARBAGE])

    def test_when_damaged_without_backup_expect_invalid_and_file_kept(self):
        self.store.close()
        for content in (GARBAGE, b""):
            with self.subTest(size=len(content)):
                self.db.write_bytes(content)
                with self.assertRaisesRegex(Invalid, "damaged and there is no good backup"):
                    open_store(self.dir, self.export)
                self.assertEqual(self.db.read_bytes(), content)

    def test_when_database_is_missing_but_backups_exist_expect_restore(self):
        self.store.add_task("b1", "Kept")
        self.after_change(self.keeper, 4)
        self.store.close()
        self.db.unlink()
        self.store, notice = open_store(self.dir, self.export)
        self.assertTrue(notice.startswith("The database was missing. Restored the backup from 2027-01-04."))
        self.assertEqual([t["title"] for t in self.store.snapshot()["tasks"]], ["Kept"])

    def test_when_edits_are_newer_than_the_backup_expect_them_kept_after_a_restore(self):
        self.after_change(self.keeper, 4)
        self.store.add_task("b1", "Afternoon")
        self.after_change(self.keeper, 4)
        self.store.close()
        self.db.write_bytes(GARBAGE)

        self.store, notice = open_store(self.dir, self.export)
        self.after_change(Safekeeper(self.store, self.export, self.backups), 4)

        kept = list(self.dir.glob("foresight-data-before-restore-*.json"))
        self.assertEqual([t["title"] for p in kept for t in json.loads(p.read_text("utf-8"))["tasks"]],
                         ["Afternoon"])
        self.assertIn(kept[0].name, notice)

    def test_when_damaged_file_left_a_journal_expect_none_beside_the_restored_database(self):
        self.after_change(self.keeper, 4)
        self.store.close()
        self.db.write_bytes(GARBAGE)
        (self.dir / "foresight.db-journal").write_bytes(b"old journal")
        self.store, _ = open_store(self.dir, self.export)
        self.assertFalse((self.dir / "foresight.db-journal").exists())
        self.assertEqual([b["id"] for b in self.store.snapshot()["buckets"]], ["b1"])

    def test_when_database_is_locked_expect_error_and_no_restore(self):
        self.after_change(self.keeper, 4)
        self.store.close()
        before = self.db.read_bytes()
        impatient = functools.partial(sqlite3.connect, timeout=0)
        with closing(sqlite3.connect(self.db, isolation_level=None)) as other:
            other.execute("BEGIN EXCLUSIVE")
            with mock.patch("safekeeping.sqlite3.connect", impatient), \
                    self.assertRaises(sqlite3.OperationalError):
                open_store(self.dir, self.export)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(list(self.dir.glob("foresight-damaged-*")), [])

    def test_when_database_fails_during_export_expect_a_warning_not_an_error(self):
        self.after_change(self.keeper, 4)
        with mock.patch.object(self.store, "snapshot", side_effect=sqlite3.OperationalError("disk I/O error")):
            self.after_change(self.keeper, 4)
        self.assertEqual(self.keeper.warnings, ["Saved, but the data copy could not be written."])

    def test_when_both_copies_fail_expect_both_warnings(self):
        blocked = self.dir / "blocked"
        blocked.write_text("a file, not a folder")
        keeper = Safekeeper(self.store, blocked / "x.json", blocked)
        self.after_change(keeper, 4)
        self.assertEqual(len(keeper.warnings), 2)

    def test_when_a_half_written_backup_was_left_behind_expect_backup_still_made(self):
        self.backups.mkdir()
        (self.backups / "foresight-2027-01-04.tmp").write_bytes(GARBAGE)
        self.after_change(self.keeper, 4)
        self.assertEqual(self.keeper.warnings, [])
        self.assertEqual([p.name for p in self.backups.iterdir()], ["foresight-2027-01-04.db"])


if __name__ == "__main__":
    unittest.main()
