import tempfile
import unittest
from pathlib import Path

from goal_files import slug, write_goal_file


def bucket(**changes):
    return {"kind": "goal", "title": "Open the garden", "due": "2027-06-30", "doneWhen": "Ten beds planted.",
            "status": "not_started", **changes}


class GoalFileTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.goals = self.root / "goals"

    def test_when_goal_is_written_expect_the_same_format_as_the_existing_files(self):
        path = write_goal_file(self.goals, bucket())
        self.assertEqual(path.name, "goal-open-the-garden.md")
        self.assertEqual(path.read_text("utf-8"), (
            "## Goal:\n\nOpen the garden\n\n## Description:\n\n"
            "**How success is measured**: Ten beds planted.\n\n"
            "## Status: Not Started\n\n## Due Date: 2027.06.30\n"))

    def test_when_project_has_no_date_or_text_expect_none_and_no_bold_line(self):
        path = write_goal_file(self.goals, bucket(kind="project", due=None, doneWhen=""))
        self.assertEqual(path.name, "project-open-the-garden.md")
        self.assertEqual(path.read_text("utf-8"), (
            "## Project:\n\nOpen the garden\n\n## Description:\n\n"
            "## Status: Not Started\n\n## Due Date: None\n"))

    def test_when_name_is_taken_expect_a_new_file_and_the_old_one_untouched(self):
        first = write_goal_file(self.goals, bucket())
        first.write_text("Edited by hand")
        second = write_goal_file(self.goals, bucket())
        self.assertEqual(second.name, "goal-open-the-garden-2.md")
        self.assertEqual(first.read_text(), "Edited by hand")

    def test_when_title_looks_like_a_path_expect_the_file_inside_the_folder(self):
        path = write_goal_file(self.goals, bucket(title="../../etc/x"))
        self.assertEqual(path, self.goals / "goal-etc-x.md")

    def test_when_title_is_unusual_expect_a_plain_name(self):
        for title, expected in (("Café  Déjà vu!", "cafe-deja-vu"), ("🎉", "untitled"), ("計画", "untitled"),
                                ("a" * 100, "a" * 60), ("a" * 59 + " b", "a" * 59)):
            with self.subTest(title=title):
                self.assertEqual(slug(title), expected)


if __name__ == "__main__":
    unittest.main()
