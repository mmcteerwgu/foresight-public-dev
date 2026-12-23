#!/usr/bin/env python3
"""The file a refresh run leaves in inbox/: what it may hold, and how it is read.

A run checks its own file with: python3 board/update_file.py <path>
That happens in the run's workspace, so keep this file to Python 3.10.
"""
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import fields
from errors import Invalid
from file_checks import check_names, list_of, load, moment, text

VERSION = 1
KEY = re.compile(r"[A-Z][A-Z0-9_]{1,19}-[0-9]{1,9}")
STATUSES = ("new", "indeterminate", "done")  # Jira's status category keys
CARD_STATES = ("open", "closed", "reassigned", "missing")


@dataclass(frozen=True)
class Ticket:
    key: str
    summary: str
    type: str
    status: str
    due: str | None
    story: tuple[str, str] | None  # key and title
    epic: tuple[str, str] | None
    waiting_on: str | None


@dataclass(frozen=True)
class Update:
    started: datetime  # when the run began reading Jira
    error: str | None  # why Jira couldn't be read
    tickets: tuple[Ticket, ...]  # the owner's open tickets, in Jira's rank order
    checked: dict[str, str]  # what became of cards whose tickets weren't in that list
    proposals: tuple[tuple[str, str], ...]  # bucket id and text


def parse(content: bytes, now: datetime) -> Update:
    """Read a refresh file. Raises Invalid with a reason that never quotes a ticket's text."""
    given = load(content, VERSION)
    check_names(given, "The file", required=("version", "started", "jira"), optional=("proposals",))
    started = moment(given["started"], "started", now)
    proposals = tuple(_proposal(one) for one in list_of(given.get("proposals", []), "proposals"))

    jira = given["jira"]
    check_names(jira, "jira", required=("ok",), optional=("error", "tickets", "checked"))
    if not isinstance(jira["ok"], bool):
        raise Invalid("jira: ok must be true or false.")
    if not jira["ok"]:
        return Update(started, text(jira.get("error")) or "No reason given", (), {}, proposals)
    tickets = tuple(_ticket(one) for one in list_of(jira.get("tickets", []), "tickets"))
    if not tickets:
        raise Invalid("Jira returned no tickets.")
    checked = _checked(jira.get("checked", {}))
    seen = set(checked)
    for ticket in tickets:
        if ticket.key in seen:
            raise Invalid(f"{ticket.key} is listed twice.")
        seen.add(ticket.key)
    return Update(started, None, tickets, checked, proposals)


def _ticket(given):
    check_names(given, "A ticket", required=("key", "summary", "type", "status"),
                optional=("due", "parent", "epic", "blockedBy"))
    key = _key(given["key"])
    summary, kind = text(given["summary"], fields.MAX_TITLE_LENGTH), text(given["type"])
    if not summary or not kind:
        raise Invalid(f"{key}: {'type' if summary else 'summary'} must be text.")
    if given["status"] not in STATUSES:
        raise Invalid(f"{key}: status must be one of {', '.join(STATUSES)}.")
    try:
        due = fields.day(given.get("due"))
    except Invalid as problem:
        raise Invalid(f"{key}: {problem}") from None
    story, epic = None, _named(given.get("epic"), "epic")
    if given.get("parent") is not None:
        parent = _named(given["parent"], "parent", extra=("type",))
        if kind == "Sub-task":
            story = parent
        elif given["parent"].get("type") == "Epic":
            epic = parent
    return Ticket(key, summary, kind, given["status"], due, story, epic, _waiting_on(given.get("blockedBy", [])))


def _named(given, name, extra=()):
    """A parent or epic, as its key and title."""
    if given is None:
        return None
    check_names(given, name, required=("key", "summary"), optional=extra)
    key = _key(given["key"])
    return key, text(given["summary"]) or key


def _waiting_on(given):
    names = []
    for blocker in list_of(given, "blockedBy"):
        check_names(blocker, "A blocker", required=("key",), optional=("on",))
        names.append(text(blocker.get("on")) or _key(blocker["key"]))
    return ", ".join(dict.fromkeys(names))[:fields.MAX_LINE_LENGTH].strip() or None


def _checked(given):
    if not isinstance(given, dict):
        raise Invalid("checked must be an object.")
    for key, state in given.items():
        if _key(key) and state not in CARD_STATES:
            raise Invalid(f"{key}: must be one of {', '.join(CARD_STATES)}.")
    return given


def _proposal(given):
    check_names(given, "A proposal", required=("bucketId", "text"))
    bucket_id, step = text(given["bucketId"]), text(given["text"], fields.MAX_TITLE_LENGTH)
    if not bucket_id or not step:
        raise Invalid("A proposal needs a bucketId and text.")
    return bucket_id, step


def _key(value):
    if not isinstance(value, str) or not KEY.fullmatch(value):
        raise Invalid("A ticket key is missing or malformed.")
    return value


def main(arguments: list[str]) -> int:
    try:
        parse(Path(arguments[0]).read_bytes(), datetime.now(timezone.utc))
    except (Invalid, OSError) as problem:
        print(problem)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 board/update_file.py <path>")
    sys.exit(main(sys.argv[1:]))
