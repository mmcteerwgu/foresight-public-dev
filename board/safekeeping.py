"""Copies of the board's data: the JSON export, daily backups, and restoring from them."""
import json
import os
import shutil
import sqlite3
import sys
import threading
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from errors import Invalid
from store import Store

DATABASE_NAME = "foresight.db"
BACKUPS_NAME = "backups"
BACKUP_PATTERN = "foresight-????-??-??.db"
BACKUPS_KEPT = 14


def open_store(data_dir: Path, export_path: Path) -> tuple[Store, str | None]:
    """Open the board, restoring the newest good backup if the database was lost.

    The second value is a notice for the owner when a restore happened.
    """
    data_dir.mkdir(parents=True, exist_ok=True)
    database = data_dir / DATABASE_NAME
    backups = _newest_first(data_dir / BACKUPS_NAME)
    existed = database.exists()
    if (existed and _is_intact(database)) or (not existed and not backups):
        return Store(database), None

    good = next((backup for backup in backups if _is_intact(backup)), None)
    problem = "damaged" if existed else "missing"
    if good is None:
        raise Invalid(f"The database is {problem} and there is no good backup.")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    newer_edits = _keep_export(export_path, data_dir / f"foresight-data-before-restore-{stamp}.json")
    if existed:
        database.rename(data_dir / f"foresight-damaged-{stamp}.db")
    partial = database.with_suffix(".tmp")
    shutil.copyfile(good, partial)
    os.replace(partial, database)
    day = good.stem.removeprefix("foresight-")
    return Store(database), f"The database was {problem}. Restored the backup from {day}.{newer_edits}"


class Safekeeper:
    def __init__(self, store: Store, export_path: Path, backup_dir: Path):
        self.warnings: list[str] = []
        self._store = store
        self._export_path = export_path
        self._backup_dir = backup_dir
        self._lock = threading.Lock()

    def after_change(self, today: date) -> None:
        """Refresh the copies. Failures become warnings, because the edit itself is saved."""
        # The snapshot is taken inside the lock, so an older export can't replace a newer one.
        with self._lock:
            warnings = []
            try:
                self._back_up(today)
            except (OSError, sqlite3.Error) as error:
                print(f"Backup failed: {error}", file=sys.stderr)
                warnings.append("Saved, but today's backup could not be made.")
            try:
                self._write_export()
            except (OSError, sqlite3.Error) as error:
                print(f"Data copy failed: {error}", file=sys.stderr)
                warnings.append("Saved, but the data copy could not be written.")
            self.warnings = warnings

    def _write_export(self):
        text = json.dumps(self._store.snapshot(), ensure_ascii=False, indent=1)
        partial = self._export_path.with_name(self._export_path.name + ".tmp")
        partial.write_text(text, encoding="utf-8")
        os.replace(partial, self._export_path)

    def _back_up(self, today):
        self._backup_dir.mkdir(parents=True, exist_ok=True)
        target = self._backup_dir / f"foresight-{today.isoformat()}.db"
        if target.exists():
            return
        partial = target.with_suffix(".tmp")
        partial.unlink(missing_ok=True)  # left by a crash, and SQLite can't write over it
        self._store.backup_to(partial)
        os.replace(partial, target)
        for old in _newest_first(self._backup_dir)[BACKUPS_KEPT:]:
            old.unlink()


def _newest_first(backup_dir):
    return sorted(backup_dir.glob(BACKUP_PATTERN), reverse=True)


def _is_intact(path):
    # Read-write, so SQLite can finish recovering a write that a crash interrupted. That also
    # clears the leftover journal, which would otherwise be applied to a restored database.
    try:
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=rw", uri=True)) as database:
            healthy = database.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            has_schema = database.execute("PRAGMA user_version").fetchone()[0] > 0
            return healthy and has_schema
    except sqlite3.OperationalError:
        raise  # locked or unreadable is not damage, and must never trigger a restore
    except sqlite3.DatabaseError:
        return False


def _keep_export(export_path, kept_path):
    """Copy the export before the restored data replaces it, because it holds the latest edits."""
    if not export_path.exists():
        return ""
    shutil.copyfile(export_path, kept_path)
    return f" Later edits may be missing from the board. A copy is in {kept_path.name}, beside the database."
