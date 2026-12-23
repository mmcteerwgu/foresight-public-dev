"""Writes the goals/ file for a new goal or project, in the format of the files already there."""
import re
import unicodedata
from itertools import count
from pathlib import Path

MAX_SLUG_LENGTH = 60


def slug(title: str) -> str:
    """The title as a plain file name: lower-case letters, digits and hyphens only."""
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", ascii_title).strip("-")[:MAX_SLUG_LENGTH].strip("-") or "untitled"


def write_goal_file(folder: Path, bucket: dict) -> Path:
    """Write a new file and return its path. Never replaces one, because the owner edits them by hand."""
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{bucket['kind']}-{slug(bucket['title'])}"
    for number in count(1):
        path = folder / (f"{name}.md" if number == 1 else f"{name}-{number}.md")
        try:
            with open(path, "x", encoding="utf-8") as file:
                file.write(_text(bucket))
            return path
        except FileExistsError:
            continue


def _text(bucket):
    sections = [f"## {bucket['kind'].capitalize()}:", bucket["title"], "## Description:"]
    if bucket["doneWhen"]:
        sections.append(f"**How success is measured**: {bucket['doneWhen']}")
    due = bucket["due"].replace("-", ".") if bucket["due"] else "None"
    sections += [f"## Status: {bucket['status'].replace('_', ' ').title()}", f"## Due Date: {due}"]
    return "\n\n".join(sections) + "\n"
