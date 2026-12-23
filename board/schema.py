"""The database's tables, and the upgrades from one version to the next."""
import os
import sqlite3
from contextlib import closing
from itertools import chain, count
from pathlib import Path

from errors import Invalid

SCHEMA_VERSION = 5

VERSION_1 = """
CREATE TABLE board (rev INTEGER NOT NULL);
INSERT INTO board VALUES (0);
CREATE TABLE columns (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    position INTEGER NOT NULL,
    color TEXT,
    card_limit INTEGER,
    category TEXT NOT NULL CHECK (category IN ('next', 'doing', 'waiting', 'done', 'other'))
);
INSERT INTO columns (name, position, category) VALUES
    ('Next', 0, 'next'), ('Doing', 1, 'doing'), ('Waiting', 2, 'waiting'), ('Done', 3, 'done');
CREATE TABLE buckets (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('goal', 'project')),
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'not_started'
        CHECK (status IN ('not_started', 'in_progress', 'blocked', 'done')),
    due TEXT,
    done_when TEXT NOT NULL DEFAULT '',
    tasks_in TEXT NOT NULL DEFAULT 'claude' CHECK (tasks_in IN ('jira', 'claude')),
    jira_scope TEXT,
    milestones TEXT NOT NULL DEFAULT '[]',
    color TEXT,
    owner_set TEXT NOT NULL DEFAULT '[]',
    archived INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE tasks (
    id INTEGER PRIMARY KEY,
    bucket_id TEXT NOT NULL REFERENCES buckets (id),
    column_id INTEGER NOT NULL REFERENCES columns (id),
    position INTEGER NOT NULL,
    title TEXT NOT NULL,
    due TEXT,
    notes TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'you' CHECK (source IN ('jira', 'you', 'claude', 'inbox')),
    jira_key TEXT UNIQUE,
    waiting_on TEXT,
    tags TEXT NOT NULL DEFAULT '[]',
    story_key TEXT,
    story_title TEXT,
    epic_key TEXT,
    epic_title TEXT,
    owner_set TEXT NOT NULL DEFAULT '[]',
    extra TEXT NOT NULL DEFAULT '{}',
    done_at TEXT,
    archived INTEGER NOT NULL DEFAULT 0
);
"""

# version -> what turns the version before it into this one
UPGRADES = {
    2: """
CREATE TABLE settings (changed TEXT NOT NULL);
INSERT INTO settings VALUES ('{}');
CREATE TABLE notices (id INTEGER PRIMARY KEY, text TEXT NOT NULL, created TEXT NOT NULL);
""",
    # Removes tags, which the owner didn't want. Settings must lose them too, or they'd be refused as unknown.
    3: """
ALTER TABLE tasks DROP COLUMN tags;
UPDATE tasks SET owner_set =
    (SELECT json_group_array(value) FROM (SELECT value FROM json_each(owner_set) WHERE value != 'tags' ORDER BY key));
UPDATE settings SET changed = json_remove(changed, '$.tagColors');
UPDATE settings SET changed = json_set(changed, '$.cardLabels',
    json((SELECT json_group_array(value) FROM
        (SELECT value FROM json_each(changed, '$.cardLabels') WHERE value != 'tags' ORDER BY key))))
    WHERE json_type(changed, '$.cardLabels') IS NOT NULL;
""",
    # What Jira last said about each card, and what refreshes have done. JSON null means nothing yet.
    4: """
ALTER TABLE tasks ADD COLUMN from_jira TEXT NOT NULL DEFAULT 'null';
ALTER TABLE tasks ADD COLUMN closed_move TEXT NOT NULL DEFAULT 'null';
CREATE TABLE refresh (state TEXT NOT NULL);
INSERT INTO refresh VALUES
    ('{"ran": null, "good": null, "error": null, "storiesLeftOut": 0, "unplaced": 0, "unchecked": 0}');
CREATE TABLE applied_files (digest TEXT PRIMARY KEY);
CREATE TABLE proposals (
    id INTEGER PRIMARY KEY,
    bucket_id TEXT NOT NULL REFERENCES buckets (id),
    text TEXT NOT NULL,
    created TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'waiting' CHECK (state IN ('waiting', 'accepted', 'declined'))
);
""",
    # Where a card found in email or a meeting came from, and which of those were read, so none is used twice.
    5: """
ALTER TABLE tasks ADD COLUMN origin TEXT NOT NULL DEFAULT 'null';
CREATE TABLE read_items (
    kind TEXT NOT NULL CHECK (kind IN ('email', 'meeting')),
    id TEXT NOT NULL,
    read TEXT NOT NULL,
    PRIMARY KEY (kind, id)
);
UPDATE refresh SET state = json_set(state,
    '$.email', json('{"ran": null, "good": null, "error": null}'),
    '$.meetings', json('{"ran": null, "good": null, "error": null, "empty": 0}'));
""",
}


def prepare(db: sqlite3.Connection, path: Path) -> None:
    """Create the tables, or upgrade an older database after copying it."""
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise Invalid("This database was made by a newer version of Foresight.")
    if version == SCHEMA_VERSION:
        return
    if version > 0:
        _copy(db, _free_name(path.with_name(f"foresight-before-v{SCHEMA_VERSION}.db")))
    steps = [VERSION_1] if version == 0 else []
    steps += [UPGRADES[number] for number in range(max(version, 1) + 1, SCHEMA_VERSION + 1)]
    try:
        db.executescript(f"BEGIN; {''.join(steps)} PRAGMA user_version = {SCHEMA_VERSION}; COMMIT;")
    except sqlite3.Error:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def _free_name(path):
    """The path, or one with a number added if an earlier upgrade left a copy there."""
    numbered = (path.with_stem(f"{path.stem}-{n}") for n in count(2))
    return next(option for option in chain([path], numbered) if not option.exists())


def _copy(db, target):
    partial = target.with_suffix(".tmp")
    partial.unlink(missing_ok=True)
    with closing(sqlite3.connect(partial)) as copy:
        db.backup(copy)
    os.replace(partial, target)
