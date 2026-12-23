"""The board's database. Every read and write of board data goes through Store."""
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from itertools import chain, count
from pathlib import Path

import capture
import fields
import merge
import schema
import settings
from errors import Invalid, NotFound
from found_file import Found
from goal_files import slug
from update_file import Update

SNAPSHOT_VERSION = 2
READ_ITEMS_SHOWN = timedelta(days=30)  # longer than a run normally looks back

COLUMN_FIELDS = {
    "id": "id", "name": "name", "position": "position", "color": "color",
    "limit": "card_limit", "category": "category",
}
BUCKET_FIELDS = {
    "id": "id", "kind": "kind", "title": "title", "status": "status", "due": "due",
    "doneWhen": "done_when", "tasksIn": "tasks_in", "jiraScope": "jira_scope",
    "milestones": "milestones", "color": "color", "ownerSet": "owner_set", "archived": "archived",
}
TASK_FIELDS = {
    "id": "id", "bucketId": "bucket_id", "columnId": "column_id", "position": "position",
    "title": "title", "due": "due", "notes": "notes", "source": "source", "jiraKey": "jira_key",
    "waitingOn": "waiting_on", "storyKey": "story_key",
    "storyTitle": "story_title", "epicKey": "epic_key", "epicTitle": "epic_title",
    "ownerSet": "owner_set", "extra": "extra", "doneAt": "done_at", "archived": "archived",
    "fromJira": "from_jira", "closedMove": "closed_move", "origin": "origin",
}
OPEN_TASKS = ("SELECT count(*) FROM tasks JOIN columns ON columns.id = column_id"
              " WHERE NOT tasks.archived AND category != 'done'")
JSON_FIELDS = {"milestones", "ownerSet", "extra", "fromJira", "closedMove", "origin"}


def _from_row(row, mapping):
    record = {}
    for key, column in mapping.items():
        value = row[column]
        if key in JSON_FIELDS:
            value = json.loads(value)
        elif key == "archived":
            value = bool(value)
        record[key] = value
    return record


def _to_row(record):
    return [json.dumps(value, ensure_ascii=False) if key in JSON_FIELDS else value
            for key, value in record.items()]


def _with_owner(record, names):
    """The record's ownerSet with these names added. A refresh never changes a field named there."""
    return record["ownerSet"] + [name for name in names if name not in record["ownerSet"]]


class Store:
    def __init__(self, path: Path):
        self._lock = threading.RLock()
        # Requests arrive on different threads; the lock keeps them one at a time.
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        try:
            self._db.row_factory = sqlite3.Row
            self._db.execute("PRAGMA foreign_keys = ON")
            schema.prepare(self._db, path)
        except BaseException:
            self._db.close()
            raise

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "schema": SNAPSHOT_VERSION,
                "rev": self._db.execute("SELECT rev FROM board").fetchone()["rev"],
                "columns": self._records("SELECT * FROM columns ORDER BY position", COLUMN_FIELDS),
                "buckets": self._records("SELECT * FROM buckets ORDER BY rowid", BUCKET_FIELDS),
                "tasks": self._records(
                    "SELECT tasks.* FROM tasks JOIN columns ON columns.id = column_id"
                    " ORDER BY columns.position, tasks.position", TASK_FIELDS),
                "settings": self._settings(),
                "notices": [dict(row) for row in self._db.execute("SELECT * FROM notices ORDER BY id")],
                "refresh": json.loads(self._db.execute("SELECT state FROM refresh").fetchone()["state"]),
                "proposals": [
                    {"id": row["id"], "bucketId": row["bucket_id"], "text": row["text"], "state": row["state"]}
                    for row in self._db.execute("SELECT * FROM proposals WHERE state != 'accepted' ORDER BY id")],
                # Lets a run skip these without opening them. The full record stays in the database.
                "readItems": [dict(row) for row in self._db.execute(
                    "SELECT kind, id FROM read_items WHERE read >= ? ORDER BY read, kind, id",
                    ((datetime.now(timezone.utc) - READ_ITEMS_SHOWN).isoformat(timespec="seconds"),))],
            }

    def add_bucket(self, id: str, kind: str, title: str, **others) -> dict:
        with self._change():
            self._insert("buckets", BUCKET_FIELDS,
                         {**others, "id": id, "kind": kind, "title": fields.title(title)})
            return self._bucket(id)

    def create_bucket(self, kind: str, title: str, due: str | None, done_when: str) -> dict:
        """Add a goal or project for the owner, with an id made from its title."""
        given = fields.cleaned({"kind": kind, "title": title, "due": due, "doneWhen": done_when}, fields.BUCKET)
        with self._change():
            name = f"{given['kind']}-{slug(given['title'])}"
            taken = {row["id"] for row in self._db.execute("SELECT id FROM buckets")}
            free = next(id for id in chain([name], (f"{name}-{n}" for n in count(2))) if id not in taken)
            owner_set = [key for key, value in given.items() if value]
            self._insert("buckets", BUCKET_FIELDS, {**given, "id": free, "ownerSet": owner_set})
            return self._bucket(free)

    def edit_bucket(self, bucket_id: str, changes: dict) -> dict:
        with self._change():
            bucket = self._bucket(bucket_id)
            changes = fields.cleaned(changes, fields.BUCKET)
            if changes.get("archived"):
                self._refuse_open_tasks(bucket_id)
                if self._settings()["capture"]["bucketId"] == bucket_id:
                    raise Invalid("Found tasks go here. Choose another in Settings first.")
            self._update("buckets", BUCKET_FIELDS, bucket_id,
                         {**changes, "ownerSet": _with_owner(bucket, changes)})
            return self._bucket(bucket_id)

    def add_task(self, bucket_id: str, title: str, column_id: int | None = None, **others) -> dict:
        with self._change():
            return self._create_task(bucket_id, title, column_id, others)

    def edit_task(self, task_id: int, changes: dict) -> dict:
        with self._change():
            task = self._task(task_id)
            changes = fields.cleaned(changes, fields.TASK)
            if "bucketId" in changes:
                self._open_bucket(changes["bucketId"])
            self._update("tasks", TASK_FIELDS, task_id, {**changes, "ownerSet": _with_owner(task, changes)})
            return self._visible_task(task_id)

    def move_task(self, task_id: int, column_id: int, before_id: int | None = None) -> dict:
        """Move a card for the owner: above another card, or to the end if that card isn't there."""
        with self._change():
            task, column = self._task(task_id), self._column(column_id)
            if column_id == task["columnId"]:
                # Only the order changed, so the card still follows Jira from column to column.
                self._put(task, column, before_id)
            else:
                self._put(task, column, before_id, ownerSet=_with_owner(task, ["column"]), closedMove=None)
            return self._visible_task(task_id)

    def apply_update(self, update: Update, digest: str) -> bool:
        """Apply a refresh file. Returns False if it was applied before, or a newer one was."""
        with self._lock:
            before = self.snapshot()
            last = before["refresh"]["ran"]
            if self._was_applied(digest) or (last and update.started < datetime.fromisoformat(last)):
                return False
            changes = merge.decide(before, update)
            with self._change():
                self._db.execute("INSERT INTO applied_files VALUES (?)", (digest,))
                self._db.execute("UPDATE refresh SET state = ?", (json.dumps(changes.refresh),))
                for task_id, edit in changes.edits.items():
                    self._update("tasks", TASK_FIELDS, task_id, edit)
                for task_id, column_id in changes.moves.items():
                    column = self._column(column_id)
                    # A closed card goes where the owner will notice it.
                    first = self._task_ids(column_id)[:1] if column["category"] == "done" else []
                    self._put(self._task(task_id), column, *first)
                for task in changes.new_tasks:
                    position = len(self._task_ids(task["columnId"]))
                    self._insert("tasks", TASK_FIELDS, {**task, "position": position})
                for text in changes.notices:
                    self._insert_notice(text)
                for bucket_id, text in changes.proposals:
                    self._insert_proposal(bucket_id, text)
            return True

    def apply_found(self, found: Found, digest: str) -> bool:
        """Add the tasks an email and meetings run found. Returns False if this file was applied before."""
        with self._lock:
            if self._was_applied(digest):
                return False
            known = {(row["kind"], row["id"]) for row in self._db.execute("SELECT kind, id FROM read_items")}
            additions = capture.decide(self.snapshot(), found, known)
            with self._change():
                self._db.execute("INSERT INTO applied_files VALUES (?)", (digest,))
                self._db.execute("UPDATE refresh SET state = ?", (json.dumps(additions.refresh),))
                self._db.executemany("INSERT INTO read_items VALUES (?, ?, ?)",
                                     [(kind, id, self._now()) for kind, id in additions.read])
                for task in additions.tasks:
                    self._create_task(task.pop("bucketId"), task.pop("title"), None, task)
            return True

    def propose(self, bucket_id: str, text: str) -> None:
        """Ask the owner whether to add a task."""
        with self._change():
            self._insert_proposal(bucket_id, text)

    def answer_proposal(self, proposal_id: int, accept: bool) -> dict | None:
        """Turn a proposal into a card and return it, or record that the owner declined."""
        with self._change():
            found = self._db.execute(
                "SELECT * FROM proposals WHERE id = ? AND state = 'waiting'", (proposal_id,)).fetchone()
            if not found:
                raise NotFound("That was already answered.")
            self._db.execute("UPDATE proposals SET state = ? WHERE id = ?",
                             ("accepted" if accept else "declined", proposal_id))
            return self._create_task(found["bucket_id"], found["text"], None, {"source": "claude"}) if accept else None

    def undo_close(self, task_id: int) -> dict:
        """Put back a card that moved to Done because Jira closed its ticket."""
        with self._change():
            task = self._task(task_id)
            if not task["closedMove"]:
                raise Invalid("There is no move to undo.")
            old = task["closedMove"]["from"]
            column = self._column(old) if old in self._column_ids() else self._first_next_column()
            self._put(task, column, ownerSet=_with_owner(task, ["column"]), closedMove=None)
            return self._visible_task(task_id)

    def use_jira(self, task_id: int, name: str) -> dict:
        """Hand a field the owner set back to Jira, taking Jira's last value now."""
        with self._change():
            task = self._task(task_id)
            if not task["fromJira"] or name not in {*merge.SUPPLIED.values(), "column"}:
                raise Invalid("Jira doesn't supply that.")
            owner_set = [one for one in task["ownerSet"] if one != name]
            if name == "column":
                columns = self._records("SELECT * FROM columns ORDER BY position", COLUMN_FIELDS)
                self._put(task, merge.column_for(task["fromJira"], columns), ownerSet=owner_set, closedMove=None)
            else:
                self._update("tasks", TASK_FIELDS, task_id,
                             {**merge.supplied_by_jira(task["fromJira"], owner_set), "ownerSet": owner_set})
            return self._visible_task(task_id)

    def add_column(self, name: str, category: str) -> dict:
        given = fields.cleaned({"name": name, "category": category}, fields.COLUMN)
        with self._change():
            return self._column(self._insert(
                "columns", COLUMN_FIELDS, {**given, "position": len(self._column_ids())}))

    def edit_column(self, column_id: int, changes: dict) -> dict:
        with self._change():
            self._column(column_id)
            changes = fields.cleaned(changes, fields.COLUMN)
            position = changes.pop("position", None)
            if changes:
                self._update("columns", COLUMN_FIELDS, column_id, changes)
            if position is not None:
                order = [id for id in self._column_ids() if id != column_id]
                order.insert(position, column_id)
                self._renumber(order, "columns")
            if "category" in changes:
                self._settle_columns(column_id)
            return self._column(column_id)

    def delete_column(self, column_id: int, move_to: int | None = None) -> None:
        """Delete a column after moving its tasks, archived ones included, to another."""
        with self._change():
            self._column(column_id)
            moving = self._task_ids(column_id)
            if moving:
                if move_to is None or move_to == column_id:
                    raise Invalid(f"Choose where its {len(moving)} task{'s go' if len(moving) > 1 else ' goes'}.")
                self._column(move_to)
                order = self._task_ids(move_to) + moving
                self._db.execute("UPDATE tasks SET column_id = ? WHERE column_id = ?", (move_to, column_id))
                self._renumber(order)
            self._db.execute("DELETE FROM columns WHERE id = ?", (column_id,))
            self._renumber(self._column_ids(), "columns")
            current = self._settings()
            if current["quickAdd"]["columnId"] == column_id:
                self._save_settings(settings.merged(current, {"quickAdd": {"columnId": None}}))
            self._settle_columns(move_to if moving else None)

    def update_settings(self, changes: dict) -> dict:
        with self._change():
            changed = settings.merged(self._settings(), changes)
            if "capture" in changes:
                self._check_capture(changed["capture"])
            self._save_settings(changed)
            return changed

    def add_notice(self, text: str) -> None:
        """Keep a message on the page until the owner dismisses it."""
        with self._change():
            self._insert_notice(text)

    def dismiss_notice(self, notice_id: int) -> None:
        with self._change():
            if not self._db.execute("DELETE FROM notices WHERE id = ?", (notice_id,)).rowcount:
                raise NotFound("That message was already dismissed.")

    def backup_to(self, path: Path) -> None:
        copy = sqlite3.connect(path)
        try:
            with self._lock:
                self._db.backup(copy)
        finally:
            copy.close()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def together(self):
        """Make every change inside a `with` block one change: all of them are saved, or none."""
        return self._change()

    @contextmanager
    def _change(self):
        with self._lock:
            if self._db.in_transaction:
                yield  # part of a larger change, which saves or undoes it
                return
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self._db.execute("UPDATE board SET rev = rev + 1")
                self._db.execute("COMMIT")
            except BaseException as error:
                self._db.execute("ROLLBACK")
                if isinstance(error, sqlite3.IntegrityError):
                    raise Invalid("That value isn't allowed, or it is already in use.") from error
                raise

    def _settings(self):
        changed = json.loads(self._db.execute("SELECT changed FROM settings").fetchone()["changed"])
        return settings.merged(settings.DEFAULTS, changed)

    def _check_capture(self, choices):
        """Every task needs a goal or project, so a source can't be on without one to fall back to."""
        if choices["email"] or choices["meetings"] or choices["bucketId"]:
            if not self._db.execute("SELECT 1 FROM buckets WHERE id = ? AND NOT archived",
                                    (choices["bucketId"],)).fetchone():
                raise Invalid("Choose where tasks go when no goal fits.")

    def _save_settings(self, changed):
        self._db.execute("UPDATE settings SET changed = ?", (json.dumps(changed, ensure_ascii=False),))

    def _was_applied(self, digest):
        return self._db.execute("SELECT 1 FROM applied_files WHERE digest = ?", (digest,)).fetchone() is not None

    def _insert_notice(self, text):
        self._db.execute("INSERT INTO notices (text, created) VALUES (?, ?)", (text, self._now()))

    def _insert_proposal(self, bucket_id, text):
        self._db.execute("INSERT INTO proposals (bucket_id, text, created) VALUES (?, ?, ?)",
                         (bucket_id, fields.title(text), self._now()))

    def _create_task(self, bucket_id, title, column_id, others):
        self._open_bucket(bucket_id)
        column = self._first_next_column() if column_id is None else self._column(column_id)
        task = {"source": "you", **others, "bucketId": bucket_id, "columnId": column["id"],
                "position": len(self._task_ids(column["id"])), "title": fields.title(title)}
        if task["source"] == "you":
            task.setdefault("ownerSet", ["title"])
        if column["category"] == "done":
            task.setdefault("doneAt", self._now())
        return self._task(self._insert("tasks", TASK_FIELDS, task))

    def _put(self, task, column, before_id=None, **changes):
        """Put a card in a column, above another card or at the end, and save other changes with it."""
        task_id, moved = task["id"], task["columnId"] != column["id"]
        order = self._task_ids(column["id"])
        if before_id != task_id or moved:
            order = [id for id in order if id != task_id]
            order.insert(order.index(before_id) if before_id in order else len(order), task_id)
        done_at = (task["doneAt"] or self._now()) if column["category"] == "done" else None
        self._update("tasks", TASK_FIELDS, task_id, {**changes, "columnId": column["id"], "doneAt": done_at})
        self._renumber(order)
        if moved:
            self._renumber(self._task_ids(task["columnId"]))

    def _settle_columns(self, changed_id):
        """After a column changed: check the board still works, and set or clear its tasks' done dates."""
        categories = {row["category"] for row in self._db.execute("SELECT category FROM columns")}
        for needed in ("next", "done"):
            if needed not in categories:
                raise Invalid(f"The board needs a column for {needed} tasks.")
        if changed_id is None:
            return
        if self._column(changed_id)["category"] == "done":
            self._db.execute("UPDATE tasks SET done_at = ? WHERE column_id = ? AND done_at IS NULL",
                             (self._now(), changed_id))
        else:
            self._db.execute("UPDATE tasks SET done_at = NULL WHERE column_id = ?", (changed_id,))
        reopened = self._db.execute(
            OPEN_TASKS + " AND bucket_id IN (SELECT id FROM buckets WHERE archived)").fetchone()[0]
        if reopened:
            raise Invalid("That would reopen tasks in an archived goal or project. Restore it first.")

    def _insert(self, table, mapping, record):
        unknown = record.keys() - mapping.keys()
        if unknown:
            raise Invalid(f"Unknown field: {', '.join(sorted(unknown))}.")
        columns = ", ".join(mapping[key] for key in record)
        marks = ", ".join("?" for _ in record)
        return self._db.execute(
            f"INSERT INTO {table} ({columns}) VALUES ({marks})", _to_row(record)).lastrowid

    def _update(self, table, mapping, id, changes):
        columns = ", ".join(f"{mapping[key]} = ?" for key in changes)
        self._db.execute(f"UPDATE {table} SET {columns} WHERE id = ?", [*_to_row(changes), id])

    def _records(self, query, mapping, parameters=()):
        return [_from_row(row, mapping) for row in self._db.execute(query, parameters)]

    def _one(self, query, mapping, id, missing):
        found = self._records(query, mapping, (id,))
        if not found:
            raise NotFound(missing)
        return found[0]

    def _bucket(self, id):
        return self._one("SELECT * FROM buckets WHERE id = ?", BUCKET_FIELDS, id,
                         "That goal or project no longer exists.")

    def _refuse_open_tasks(self, bucket_id):
        open_tasks = self._db.execute(OPEN_TASKS + " AND bucket_id = ?", (bucket_id,)).fetchone()[0]
        if open_tasks:
            raise Invalid(f"Move or archive its {open_tasks} open task{'s' * (open_tasks > 1)} first.")

    def _visible_task(self, id):
        """The task, refusing the change if it left an open task under an archived goal or project."""
        task = self._task(id)
        is_open = self._db.execute(OPEN_TASKS + " AND tasks.id = ?", (id,)).fetchone()[0]
        if is_open:
            self._open_bucket(task["bucketId"])
        return task

    def _open_bucket(self, id):
        bucket = self._bucket(id)
        if bucket["archived"]:
            raise Invalid("That goal or project is archived. Restore it first.")
        return bucket

    def _column(self, id):
        return self._one("SELECT * FROM columns WHERE id = ?", COLUMN_FIELDS, id,
                         "That column no longer exists.")

    def _task(self, id):
        return self._one("SELECT * FROM tasks WHERE id = ?", TASK_FIELDS, id,
                         "That task no longer exists.")

    def _first_next_column(self):
        found = self._records(
            "SELECT * FROM columns WHERE category = 'next' ORDER BY position LIMIT 1", COLUMN_FIELDS)
        if not found:
            raise Invalid("Choose a column. The board has no Next column.")
        return found[0]

    def _task_ids(self, column_id):
        return [row["id"] for row in self._db.execute(
            "SELECT id FROM tasks WHERE column_id = ? ORDER BY position", (column_id,))]

    def _column_ids(self):
        return [row["id"] for row in self._db.execute("SELECT id FROM columns ORDER BY position")]

    def _renumber(self, ids, table="tasks"):
        self._db.executemany(f"UPDATE {table} SET position = ? WHERE id = ?", list(enumerate(ids)))

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat(timespec="seconds")
