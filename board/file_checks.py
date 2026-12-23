"""Checks shared by the files that scheduled runs leave in inbox/.

These also run in a run's own workspace, so keep this file to Python 3.10.
Reasons never quote what a file says, because they are shown on the page and kept on disk.
"""
import _strptime  # noqa: F401  see below
import json
from datetime import datetime, timedelta, timezone

import fields
from errors import Invalid

# strptime loads _strptime the first time it is used. The board runs for weeks, and a Python update can
# remove that file in the meantime, after which every refresh would fail. So it is loaded at the start.

MAX_BYTES = 1_000_000
CLOCK_SLACK = timedelta(minutes=5)
MOMENT = "%Y-%m-%dT%H:%M:%SZ"


class NotJson(Invalid):
    """The file isn't complete JSON, perhaps because it is still being written."""


def load(content: bytes, version: int) -> dict:
    """The file's contents, once they are known to be an object of this version."""
    if len(content) > MAX_BYTES:
        raise Invalid("The file is too big.")
    try:
        given = json.loads(content)
        json.dumps(given, ensure_ascii=False).encode()  # half of an emoji can't be stored
    except (ValueError, RecursionError):
        raise NotJson("The file is not valid JSON.") from None
    if not isinstance(given, dict):
        raise Invalid("The file must be an object.")
    if given.get("version") != version:
        raise Invalid(f"The version must be {version}.")
    return given


def moment(value, name: str, now: datetime) -> datetime:
    try:
        when = datetime.strptime(value, MOMENT).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        raise Invalid(f"{name} must look like 2027-01-19T18:09:04Z.") from None
    # A wrong future time would make every later run look old, and the page look fresh.
    if when > now + CLOCK_SLACK:
        raise Invalid(f"{name} is in the future.")
    return when


def check_names(given, what: str, required: tuple, optional: tuple = ()) -> None:
    if not isinstance(given, dict):
        raise Invalid(f"{what} must be an object.")
    for name in given:
        if name not in required and name not in optional:
            raise Invalid(f"Unknown field: {name[:40]}.")
    for name in required:
        if name not in given:
            raise Invalid(f"{what}: {name} is missing.")


def list_of(value, name: str) -> list:
    if not isinstance(value, list):
        raise Invalid(f"{name} must be a list.")
    return value


def text(value, limit: int = fields.MAX_LINE_LENGTH) -> str:
    """Text on one line, cut rather than refused so one long value can't block a whole file."""
    if value is not None and not isinstance(value, str):
        raise Invalid("A text field holds something else.")
    return " ".join((value or "").split())[:limit].strip()
