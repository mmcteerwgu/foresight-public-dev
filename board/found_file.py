#!/usr/bin/env python3
"""The file an email and meetings run leaves in inbox/: what it may hold, and how it is read.

A run checks its own file with: python3 board/found_file.py <path>
That happens in the run's workspace, so keep this file to Python 3.10.
"""
import json
import string
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit

import fields
from errors import Invalid
from file_checks import check_names, list_of, load, moment, text

VERSION = 1
MAX_TASKS = 10  # in each source, so one bad run can't flood the board
MAX_ITEMS = 500
MAX_ID_LENGTH = 500
MAX_LINK_LENGTH = 2000


@dataclass(frozen=True)
class FoundTask:
    title: str
    bucket_id: str | None  # None when no goal or project clearly fits
    due: str | None
    detail: str


@dataclass(frozen=True)
class Item:
    """One email, or one occurrence of a meeting."""
    id: str
    thread: str | None  # the email conversation, or the meeting series
    name: str | None  # who sent it, or the meeting's title
    day: str | None
    url: str | None  # None when the source has no address on an allowed site
    tasks: tuple[FoundTask, ...]


@dataclass(frozen=True)
class Section:
    error: str | None  # why the source couldn't be read
    items: tuple[Item, ...] = ()  # everything read, including what held no tasks
    through: datetime | None = None  # everything up to here has been read; meetings give it only when stopped early
    empty: int = 0  # meetings only: how many had no summary or transcript


@dataclass(frozen=True)
class Found:
    started: datetime
    email: Section | None  # None when that source wasn't read
    meetings: Section | None


def parse(content: bytes, now: datetime, hosts: Sequence[str]) -> Found:
    """Read a found file. Raises Invalid with a reason that never quotes an email or a meeting."""
    given = load(content, VERSION)
    check_names(given, "The file", required=("version", "started"), optional=("email", "meetings"))
    if "email" not in given and "meetings" not in given:
        raise Invalid("The file needs email or meetings.")
    started = moment(given["started"], "started", now)
    email = meetings = None
    if "email" in given:
        email = _section(given["email"], "email", ("through",), now, hosts)
    if "meetings" in given:
        meetings = _section(given["meetings"], "meetings", ("through", "empty"), now, hosts)
    return Found(started, email, meetings)


def _section(given, name, extra, now, hosts):
    check_names(given, name, required=("ok",), optional=("error", "items", *extra))
    if not isinstance(given["ok"], bool):
        raise Invalid(f"{name}: ok must be true or false.")
    if not given["ok"]:
        return Section(text(given.get("error")) or "No reason given")
    listed = list_of(given.get("items", []), "items")
    if len(listed) > MAX_ITEMS:
        raise Invalid(f"{name}: list at most {MAX_ITEMS} items.")
    items = tuple(_placed_item(one, f"{name}, item {place}", hosts) for place, one in enumerate(listed, 1))
    if len({item.id for item in items}) < len(items):
        raise Invalid(f"{name}: an item is listed twice.")
    if sum(len(item.tasks) for item in items) > MAX_TASKS:
        raise Invalid(f"{name}: list at most {MAX_TASKS} tasks.")
    # Email must say how far it got. Meetings that don't were read up to when the run started.
    has_through = name == "email" or "through" in given
    through = moment(given.get("through"), "through", now) if has_through else None
    return Section(None, items, through, _count(given.get("empty", 0)))


def _placed_item(given, place, hosts):
    try:
        return _item(given, hosts)
    except Invalid as problem:
        raise Invalid(f"{place}: {problem}") from None


def _item(given, hosts):
    check_names(given, "An item", required=("id",), optional=("thread", "name", "day", "url", "tasks"))
    id = _id(given["id"])
    if not given.get("tasks"):
        if given.keys() != {"id"}:
            raise Invalid("An item with no tasks may hold only its id.")
        return Item(id, None, None, None, None, ())
    check_names(given, "An item with tasks", required=("id", "name", "day", "url", "tasks"), optional=("thread",))
    name, day = text(given["name"]), fields.day(given["day"])
    if not name or not day:
        raise Invalid(f"An item with tasks needs a {'day' if name else 'name'}.")
    thread = None if given.get("thread") is None else _id(given["thread"])
    tasks = tuple(_task(one) for one in list_of(given["tasks"], "tasks"))
    return Item(id, thread, name, day, _link(given["url"], hosts), tasks)


def _task(given):
    check_names(given, "A task", required=("title",), optional=("bucketId", "due", "detail"))
    title = text(given["title"])
    if not title:
        raise Invalid("A task needs a title.")
    return FoundTask(title, text(given.get("bucketId")) or None, fields.day(given.get("due")), text(given.get("detail")))


def _id(value):
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_ID_LENGTH:
        raise Invalid("An id is missing or malformed.")
    return value


def _count(value):
    if type(value) is not int or not 0 <= value <= MAX_ITEMS:
        raise Invalid(f"empty must be a whole number up to {MAX_ITEMS}.")
    return value


def _link(value, hosts):
    """An address the page may link to. The host must match exactly, which also rules out sign-in names and ports."""
    if value is None:
        return None
    if isinstance(value, str) and len(value) <= MAX_LINK_LENGTH and "\\" not in value:
        address = quote(value, safe=string.punctuation)  # file names in SharePoint links hold spaces
        try:
            parts = urlsplit(address)
            if parts.scheme == "https" and parts.netloc in hosts:
                return address
        except ValueError:
            pass
    raise Invalid("A link must be an https address on one of the sites in config.json, or null.")


def main(arguments: list[str]) -> int:
    config = json.loads(Path(__file__).with_name("config.json").read_text("utf-8"))
    try:
        parse(Path(arguments[0]).read_bytes(), datetime.now(timezone.utc), config["sourceHosts"])
    except (Invalid, OSError) as problem:
        print(problem)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 board/found_file.py <path>")
    sys.exit(main(sys.argv[1:]))
