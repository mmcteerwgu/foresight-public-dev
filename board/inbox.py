"""Watches inbox/ for files from scheduled runs, applies them in order, and puts them away."""
import hashlib
import os
import threading
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import found_file
import update_file
from errors import Invalid
from file_checks import MAX_BYTES, NotJson
from store import Store

CHECK_SECONDS = 3
WRITING_SECONDS = 10  # a broken file younger than this may still be on its way
FILES_KEPT = 40  # of each kind in each folder: about two weeks of runs
REASON_SUFFIX = ".reason.txt"


@dataclass(frozen=True)
class _Kind:
    names: str  # the pattern its files' names follow
    parse: Callable
    apply: Callable
    refusal: str


class Inbox:
    def __init__(self, folder: Path, store: Store, after_change: Callable[[], None], source_hosts: Sequence[str] = ()):
        """`source_hosts` are the only sites a card found in email or a meeting may link to."""
        self._kinds = (
            _Kind("update-*.json", update_file.parse, lambda *file: store.apply_update(*file),
                  "A refresh file could not be used"),
            _Kind("found-*.json", lambda content, now: found_file.parse(content, now, source_hosts),
                  lambda *file: store.apply_found(*file), "An email and meetings file could not be used"),
        )
        self.warnings: list[str] = []
        self._folder = folder
        self._store = store
        self._after_change = after_change
        self._refused: set[str] = set()  # digests the owner was already told about
        self._last_problem = ""

    def watch(self, stop: threading.Event) -> None:
        """Check now and every few seconds until told to stop."""
        while True:
            self.check(datetime.now(timezone.utc))
            if stop.wait(CHECK_SECONDS):
                return

    def check(self, now: datetime) -> None:
        """Apply every waiting file, oldest name first. One bad file never stops the others."""
        warnings = []
        for path, kind in self._waiting():
            try:
                self._take(path, kind, now)
            except _NotMoved as problem:
                self._report(problem)
                warnings.append("A refresh file could not be moved out of inbox/.")
            except Exception as problem:  # the watcher has to outlive anything a file can cause
                self._report(problem)
                warnings.append("A refresh file could not be read. Foresight will keep trying.")
        self.warnings = warnings

    def _waiting(self):
        if not self._folder.is_dir():
            return []
        found = [(path, kind) for kind in self._kinds for path in self._folder.glob(kind.names)]
        return sorted(((path, kind) for path, kind in found if path.is_file() and not path.is_symlink()),
                      key=lambda one: one[0])

    def _take(self, path, kind, now):
        with path.open("rb") as file:
            content = file.read(MAX_BYTES + 1)
        digest = hashlib.sha256(content).hexdigest()
        try:
            applied = kind.apply(kind.parse(content, now), digest)
        except Invalid as problem:
            if isinstance(problem, NotJson) and now.timestamp() - path.stat().st_mtime < WRITING_SECONDS:
                return
            self._refuse(path, kind, digest, str(problem))
            return
        if applied:
            self._after_change()
        self._put_away(path, kind, "done")

    def _refuse(self, path, kind, digest, reason):
        if digest not in self._refused:
            self._refused.add(digest)
            self._store.add_notice(f"{kind.refusal}: {reason}")
            self._after_change()
        self._put_away(path, kind, "failed", reason)

    def _put_away(self, path, kind, folder_name, reason=None):
        folder = self._folder / folder_name
        try:
            folder.mkdir(exist_ok=True)
            if reason:
                (folder / (path.name + REASON_SUFFIX)).write_text(reason + "\n", "utf-8")
            os.replace(path, folder / path.name)
            for old in sorted(folder.glob(kind.names), reverse=True)[FILES_KEPT:]:
                old.unlink()
                old.with_name(old.name + REASON_SUFFIX).unlink(missing_ok=True)
        except OSError as problem:
            raise _NotMoved(str(problem)) from problem

    def _report(self, problem):
        # Checks come every few seconds, so the same problem is printed only once in a row.
        if repr(problem) != self._last_problem:
            self._last_problem = repr(problem)
            traceback.print_exception(problem)


class _NotMoved(Exception):
    """The file was dealt with but is still in inbox/."""
