"""Rules for the fields the owner can edit. Each cleaner returns the value to store, or raises Invalid."""
import re
from datetime import date

from errors import Invalid
from settings import COLORS

MAX_TITLE_LENGTH = 500
MAX_LINE_LENGTH = 200
MAX_NOTES_LENGTH = 10_000
MAX_MILESTONES = 50
MAX_COLUMN_NAME_LENGTH = 40
MAX_LIMIT = 99


def _need(ok, message):
    if not ok:
        raise Invalid(message)


def title(value):
    _need(isinstance(value, str), "Enter a title.")
    cleaned = " ".join(value.split())
    _need(cleaned, "Enter a title.")
    _need(len(cleaned) <= MAX_TITLE_LENGTH, f"Keep the title to {MAX_TITLE_LENGTH} characters or fewer.")
    return cleaned


def line(value):
    """Optional text on one line. Blank means none."""
    if value is None:
        return None
    _need(isinstance(value, str), "Enter text.")
    cleaned = " ".join(value.split())
    _need(len(cleaned) <= MAX_LINE_LENGTH, f"Keep it to {MAX_LINE_LENGTH} characters or fewer.")
    return cleaned or None


def notes(value):
    _need(isinstance(value, str), "Enter text.")
    _need(len(value) <= MAX_NOTES_LENGTH, f"Keep it to {MAX_NOTES_LENGTH:,} characters or fewer.")
    return value


def day(value):
    if value is None:
        return None
    _need(isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value), "Enter a real date.")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise Invalid("Enter a real date.") from None
    return value


def flag(value):
    _need(isinstance(value, bool), "Choose yes or no.")
    return value


def text_id(value):
    _need(isinstance(value, str), "Choose a goal or project.")
    return value


def one_of(*choices):
    def check(value):
        _need(isinstance(value, str) and value in choices, f"Choose one of: {', '.join(choices)}.")
        return value
    return check


def project_key(value):
    """One Jira project's key. Blank means every ticket no other goal or project takes."""
    cleaned = line(value)
    if cleaned is None:
        return None
    _need(re.fullmatch(r"[A-Z][A-Z0-9_]{1,19}", cleaned.upper()), "Enter one project key, such as DEMO.")
    return cleaned.upper()


def color(value):
    return None if value is None else one_of(*COLORS)(value)


def milestones(value):
    _need(isinstance(value, list) and len(value) <= MAX_MILESTONES,
          f"Use {MAX_MILESTONES} milestones or fewer.")
    cleaned = []
    for milestone in value:
        _need(isinstance(milestone, dict) and milestone.keys() == {"date", "label", "done"},
              "A milestone needs a date, a label and a done mark.")
        label = line(milestone["label"])
        _need(label, "Name the milestone.")
        cleaned.append({"date": day(milestone["date"]), "label": label, "done": flag(milestone["done"])})
    return cleaned


def column_name(value):
    cleaned = line(value)
    _need(cleaned and len(cleaned) <= MAX_COLUMN_NAME_LENGTH,
          f"Name the column, in {MAX_COLUMN_NAME_LENGTH} characters or fewer.")
    return cleaned


def limit(value):
    _need(value is None or (type(value) is int and 1 <= value <= MAX_LIMIT),
          f"Set a limit from 1 to {MAX_LIMIT}, or none.")
    return value


def position(value):
    _need(type(value) is int and value >= 0, "The position can't be negative.")
    return value


TASK = {
    "title": title, "bucketId": text_id, "due": day, "notes": notes, "waitingOn": line,
    "storyTitle": line, "epicTitle": line, "archived": flag,
}
BUCKET = {
    "title": title, "kind": one_of("goal", "project"),
    "status": one_of("not_started", "in_progress", "blocked", "done"), "due": day, "doneWhen": notes,
    "tasksIn": one_of("jira", "claude"), "jiraScope": project_key, "milestones": milestones, "color": color,
    "archived": flag,
}

COLUMN = {
    "name": column_name, "color": color, "limit": limit,
    "category": one_of("next", "doing", "waiting", "done", "other"), "position": position,
}


def cleaned(changes: dict, rules: dict) -> dict:
    """Apply the rules to every change. Raises Invalid if any field is unknown or any value is bad."""
    _need(changes, "There is nothing to change.")
    for name in changes:
        _need(name in rules, f"{name} can't be changed.")
    return {name: rules[name](value) for name, value in changes.items()}
