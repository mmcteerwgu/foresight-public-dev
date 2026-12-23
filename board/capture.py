"""Which tasks found in email and meetings become cards. Only works it out: Store makes the changes."""
from dataclasses import dataclass, field
from datetime import datetime

from found_file import Found, FoundTask, Item, Section


@dataclass
class Additions:
    refresh: dict  # what the page says about each source, along with what it says about Jira
    tasks: list[dict] = field(default_factory=list)
    read: list[tuple[str, str]] = field(default_factory=list)  # "email" or "meeting", and its id


def decide(board: dict, found: Found, known: set[tuple[str, str]]) -> Additions:
    """`known` is every email and meeting ever read. One read before is ignored, however it is worded now."""
    additions = Additions(dict(board["refresh"]))
    choices = board["settings"]["capture"]
    open_buckets = {bucket["id"] for bucket in board["buckets"] if not bucket["archived"]}
    titles = {(task["origin"]["kind"], task["origin"]["thread"], task["title"].casefold())
              for task in board["tasks"] if task["origin"]}
    for source, kind, section in (("email", "email", found.email), ("meetings", "meeting", found.meetings)):
        if section is None or not choices[source]:
            continue
        additions.refresh[source] = _status(board["refresh"][source], source, section, found.started)
        for item in section.items:
            if (kind, item.id) in known:
                continue
            additions.read.append((kind, item.id))
            if kind == "meeting" and _is_skipped(item, choices["skipWords"]):
                continue
            # Without a thread, only this one item can repeat itself.
            thread = item.thread or item.id
            for task in item.tasks:
                name = (kind, thread, task.title.casefold())
                if name not in titles:
                    titles.add(name)
                    bucket_id = task.bucket_id if task.bucket_id in open_buckets else choices["bucketId"]
                    additions.tasks.append(_new_task(kind, item, thread, task, bucket_id))
    return additions


def _is_skipped(item, words):
    return any(word.casefold() in (item.name or "").casefold() for word in words)


def _new_task(kind: str, item: Item, thread: str, task: FoundTask, bucket_id: str) -> dict:
    return {"bucketId": bucket_id, "title": task.title, "due": task.due, "notes": task.detail, "source": "inbox",
            "origin": {"kind": kind, "id": item.id, "thread": thread, "name": item.name,
                       "day": item.day, "url": item.url}}


def _status(before: dict, source: str, section: Section, started: datetime) -> dict:
    if before["ran"] and started < datetime.fromisoformat(before["ran"]):
        return before  # a file that arrived late says nothing about now
    ran = started.isoformat()
    if section.error:
        return {**before, "ran": ran, "error": section.error}
    through = section.through or started
    if before["good"]:
        through = max(through, datetime.fromisoformat(before["good"]))
    status = {"ran": ran, "good": through.isoformat(), "error": None}
    return {**status, "empty": section.empty} if source == "meetings" else status
