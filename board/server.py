#!/usr/bin/env python3
"""Serves the Foresight board to this computer only."""
import argparse
import errno
import hmac
import json
import re
import secrets
import sqlite3
import sys
import threading
import traceback
from collections.abc import Sequence
from contextlib import closing
from datetime import date
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from types import MappingProxyType, NoneType

import demo as demo_data
from errors import Invalid, NotFound
from goal_files import write_goal_file
from inbox import Inbox
from safekeeping import Safekeeper, open_store
from store import Store

BOARD_DIR = Path(__file__).resolve().parent
STATIC_DIR = BOARD_DIR / "static"
DATA_DIR = BOARD_DIR / "data"
EXPORT_NAME = "foresight-data.json"
LOOPBACK = "127.0.0.1"
MAX_BODY_BYTES = 65536
MAX_INTEGER = 2**63 - 1  # the largest SQLite can hold
SCRIPT = "text/javascript; charset=utf-8"
STATIC_TYPES = {
    "style.css": "text/css; charset=utf-8",
    "icon.svg": "image/svg+xml",
    "app.js": SCRIPT,
    "api.js": SCRIPT,
    "board.js": SCRIPT,
    "controls.js": SCRIPT,
    "details.js": SCRIPT,
    "dom.js": SCRIPT,
    "panel.js": SCRIPT,
    "refresh.js": SCRIPT,
    "settings.js": SCRIPT,
    "tray.js": SCRIPT,
    "view.js": SCRIPT,
}
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
}


class Refused(Exception):
    """A request the server won't act on. The message is safe to show the owner."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class BoardServer(ThreadingHTTPServer):
    # Two copies must never share the port: the second start has to fail.
    allow_reuse_port = False

    def __init__(self, port: int, demo: bool = False, jira_site: str | None = None, schedule: dict | None = None,
                 capture_times: Sequence[str] = (), source_hosts: Sequence[str] = ()):
        """Take the port. Call attach() before serving."""
        super().__init__((LOOPBACK, port), BoardHandler)
        # Made-up tickets have no page in Jira.
        self.facts = {"demo": demo, "jiraSite": None if demo else jira_site, "schedule": schedule,
                      "captureSchedule": schedule and {**schedule, "times": capture_times}}
        self.demo = demo
        self.source_hosts = source_hosts
        self.token = secrets.token_urlsafe(32)
        self.start_id = secrets.token_hex(8)
        self.hosts = {f"localhost:{self.server_port}", f"{LOOPBACK}:{self.server_port}"}

    def server_bind(self):
        # HTTPServer also looks up this computer's network name, which nothing here uses and which
        # can hold up the start for half a minute.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def attach(self, store: Store, keeper: Safekeeper, goals_dir: Path, inbox: Inbox):
        self.store = store
        self.keeper = keeper
        self.goals_dir = goals_dir
        self.inbox = inbox


class BoardHandler(BaseHTTPRequestHandler):
    timeout = 10  # seconds a silent connection may hold a thread

    def do_GET(self):
        self._answer(self._get)

    def do_POST(self):
        self._answer(self._post)

    def _answer(self, handle):
        try:
            self._check_host()
            handle()
        except Refused as refusal:
            self._send_error_message(refusal.status, str(refusal))
        except NotFound as missing:
            self._send_error_message(HTTPStatus.NOT_FOUND, str(missing))
        except Invalid as problem:
            self._send_error_message(HTTPStatus.BAD_REQUEST, str(problem))
        except ConnectionError:
            pass  # the page was closed before the answer arrived
        except Exception:
            traceback.print_exc()
            self._send_error_message(HTTPStatus.INTERNAL_SERVER_ERROR,
                                     "Something went wrong. See board/data/server.log, or the "
                                     "Terminal window if you started the board there.")

    def _get(self):
        if self.path == "/":
            page = (STATIC_DIR / "index.html").read_text("utf-8")
            self._send(HTTPStatus.OK, "text/html; charset=utf-8",
                       page.replace("{{TOKEN}}", self.server.token).encode())
        elif self.path == "/api/board":
            self._send_json(HTTPStatus.OK, self._board())
        elif (name := self.path.removeprefix("/static/")) in STATIC_TYPES:
            self._send(HTTPStatus.OK, STATIC_TYPES[name], (STATIC_DIR / name).read_bytes())
        else:
            raise Refused(HTTPStatus.NOT_FOUND, "Not found.")

    def _post(self):
        self._check_writer()
        body = self._read_body()
        for pattern, handle in ROUTES:
            if match := pattern.fullmatch(self.path):
                status, answer = handle(self.server, body, *_ids(match))
                break
        else:
            raise Refused(HTTPStatus.NOT_FOUND, "Not found.")
        self.server.keeper.after_change(date.today())
        self._send_json(status, answer)

    def _board(self):
        return {**self.server.store.snapshot(), **self.server.facts, "start": self.server.start_id,
                "warnings": self.server.keeper.warnings + self.server.inbox.warnings}

    def _check_host(self):
        # Stops DNS rebinding: a foreign site pointed at 127.0.0.1 still sends its own name here.
        if self.headers.get("Host") not in self.server.hosts:
            raise Refused(HTTPStatus.FORBIDDEN, "Open Foresight at its localhost address.")

    def _check_writer(self):
        origin = self.headers.get("Origin") or ""
        token = self.headers.get("X-Foresight-Token") or ""
        known_origin = origin.startswith("http://") and origin[len("http://"):] in self.server.hosts
        if not known_origin or not hmac.compare_digest(token.encode(), self.server.token.encode()):
            raise Refused(HTTPStatus.FORBIDDEN, "Reload the page and try again.")

    def _read_body(self):
        if self.headers.get_content_type() != "application/json":
            raise Refused(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Send JSON.")
        length = self.headers.get("Content-Length")
        if length is None:
            raise Refused(HTTPStatus.LENGTH_REQUIRED, "Send a Content-Length.")
        if not re.fullmatch(r"[0-9]{1,18}", length):
            raise Refused(HTTPStatus.BAD_REQUEST, "The Content-Length is not a number.")
        if int(length) > MAX_BODY_BYTES:
            raise Refused(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "That is too much text.")
        try:
            body = json.loads(self.rfile.read(int(length)))
            # Half of an emoji is legal in JSON but can't be stored, so find it here.
            json.dumps(body, ensure_ascii=False).encode()
        except (ValueError, RecursionError):
            raise Refused(HTTPStatus.BAD_REQUEST, "The request is not valid JSON.") from None
        return body

    def _send_json(self, status, value):
        self._send(status, "application/json; charset=utf-8",
                   json.dumps(value, ensure_ascii=False).encode())

    def _send_error_message(self, status, message):
        self._send_json(status, {"error": message})

    def _send(self, status, content_type, content):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(content)

    def log_request(self, code="-", size="-"):
        pass  # the page polls every few seconds, which would bury real errors


def _checked(body, required=MappingProxyType({}), optional=MappingProxyType({})):
    """Return the body if it has exactly the allowed fields with the right types."""
    if not isinstance(body, dict):
        raise Refused(HTTPStatus.BAD_REQUEST, "Send a JSON object.")
    allowed = {**required, **optional}
    for name in body.keys() - allowed.keys():
        raise Refused(HTTPStatus.BAD_REQUEST, f"Unknown field: {name}.")
    for name in required.keys() - body.keys():
        raise Refused(HTTPStatus.BAD_REQUEST, f"Missing field: {name}.")
    for name, value in body.items():
        types = allowed[name] if isinstance(allowed[name], tuple) else (allowed[name],)
        # type() rather than isinstance(), because True counts as an int in Python
        too_big = type(value) is int and abs(value) > MAX_INTEGER
        if type(value) not in types or too_big:
            raise Refused(HTTPStatus.BAD_REQUEST, f"{name} has the wrong type.")
    return body


def _add_task(server, body):
    fields = _checked(body, required={"bucketId": str, "title": str}, optional={"columnId": int})
    return HTTPStatus.CREATED, server.store.add_task(fields["bucketId"], fields["title"], fields.get("columnId"))


def _move_task(server, body, task_id):
    fields = _checked(body, required={"columnId": int}, optional={"beforeId": int})
    return HTTPStatus.OK, server.store.move_task(task_id, fields["columnId"], fields.get("beforeId"))


def _edit_task(server, body, task_id):
    return HTTPStatus.OK, server.store.edit_task(task_id, _checked(body, required={"changes": dict})["changes"])


def _undo_close(server, body, task_id):
    _checked(body)
    return HTTPStatus.OK, server.store.undo_close(task_id)


def _use_jira(server, body, task_id):
    return HTTPStatus.OK, server.store.use_jira(task_id, _checked(body, required={"name": str})["name"])


def _add_column(server, body):
    fields = _checked(body, required={"name": str, "category": str})
    return HTTPStatus.CREATED, server.store.add_column(fields["name"], fields["category"])


def _edit_column(server, body, column_id):
    changes = _checked(body, required={"changes": dict})["changes"]
    return HTTPStatus.OK, server.store.edit_column(column_id, changes)


def _delete_column(server, body, column_id):
    server.store.delete_column(column_id, _checked(body, optional={"moveTo": int}).get("moveTo"))
    return HTTPStatus.OK, {}


def _change_settings(server, body):
    return HTTPStatus.OK, server.store.update_settings(_checked(body, required={"changes": dict})["changes"])


def _dismiss_notice(server, body, notice_id):
    _checked(body)
    server.store.dismiss_notice(notice_id)
    return HTTPStatus.OK, {}


def _accept_proposal(server, body, proposal_id):
    _checked(body)
    return HTTPStatus.CREATED, server.store.answer_proposal(proposal_id, accept=True)


def _decline_proposal(server, body, proposal_id):
    _checked(body)
    server.store.answer_proposal(proposal_id, accept=False)
    return HTTPStatus.OK, {}


def _add_bucket(server, body):
    fields = _checked(body, required={"kind": str, "title": str},
                      optional={"due": (str, NoneType), "doneWhen": str})
    bucket = server.store.create_bucket(
        fields["kind"], fields["title"], fields.get("due"), fields.get("doneWhen", ""))
    try:
        write_goal_file(server.goals_dir, bucket)
    except OSError as error:
        print(f"Goal file failed: {error}", file=sys.stderr)
        server.store.add_notice(
            f'"{bucket["title"]}" was added, but its file in goals/ could not be written.')
    return HTTPStatus.CREATED, bucket


def _edit_bucket(server, body, bucket_id):
    changes = _checked(body, required={"changes": dict})["changes"]
    return HTTPStatus.OK, server.store.edit_bucket(bucket_id, changes)


# What each POST address does. <id> is a number, and <name> is a goal or project's id.
ROUTES = [(re.compile(address.replace("<id>", "(?P<id>[0-9]{1,18})").replace("<name>", "(?P<name>[\\w-]{1,100})")),
           handle) for address, handle in (
    ("/api/tasks", _add_task),
    ("/api/tasks/<id>", _edit_task),
    ("/api/tasks/<id>/move", _move_task),
    ("/api/tasks/<id>/undo-close", _undo_close),
    ("/api/tasks/<id>/use-jira", _use_jira),
    ("/api/buckets", _add_bucket),
    ("/api/buckets/<name>", _edit_bucket),
    ("/api/columns", _add_column),
    ("/api/columns/<id>", _edit_column),
    ("/api/columns/<id>/delete", _delete_column),
    ("/api/settings", _change_settings),
    ("/api/notices/<id>/dismiss", _dismiss_notice),
    ("/api/proposals/<id>/accept", _accept_proposal),
    ("/api/proposals/<id>/decline", _decline_proposal),
)]


def _ids(match):
    return [int(value) if kind == "id" else value for kind, value in match.groupdict().items()]


def read_config() -> dict:
    try:
        return json.loads((BOARD_DIR / "config.json").read_text("utf-8"))
    except (OSError, ValueError) as error:
        raise Invalid(f"config.json can't be read: {error}") from None


def check_config(config: dict) -> None:
    """Refuse a config the page can't use safely, naming the setting."""
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+", config["jiraSite"]):
        raise Invalid("In config.json, jiraSite must look like https://example.atlassian.net.")
    hosts = config["sourceHosts"]
    if not isinstance(hosts, list) or not all(re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", host) for host in hosts):
        raise Invalid("In config.json, sourceHosts must be a list of names like mail.example.com.")
    for name in ("refresh", "capture"):
        times = config[name]["times"]
        if not times or not all(re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", time) for time in times):
            raise Invalid(f"In config.json, each {name} time must look like 07:09.")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Run the Foresight board on this computer.")
    parser.add_argument("--demo", action="store_true", help="use made-up data, kept apart from yours")
    parser.add_argument("--port", type=int, help="use this port instead of the one in config.json")
    parser.add_argument("--data-dir", type=Path, help="keep every file in this folder instead")
    options = parser.parse_args(argv)

    try:
        config = read_config()
        check_config(config)
    except Invalid as problem:
        print(problem, file=sys.stderr)
        return 1
    port = config["port"] if options.port is None else options.port
    try:
        server = BoardServer(port, options.demo, config["jiraSite"], config["refresh"],
                             config["capture"]["times"], config["sourceHosts"])
    except OSError as error:
        if error.errno != errno.EADDRINUSE:
            raise
        print(f"Port {port} is already in use. Foresight may already be running: "
              f"http://localhost:{port}", file=sys.stderr)
        return 1
    # Opening the data can restore a backup, so it waits until holding the port
    # proves that no other copy is using the database.
    with server:
        if options.data_dir:
            return _run(server, options.data_dir, options.data_dir)
        if options.demo:
            # Demo tasks must never reach the export that refreshes read.
            return _run(server, DATA_DIR / "demo", DATA_DIR / "demo")
        return _run(server, DATA_DIR, BOARD_DIR.parent)


def _run(server, data_dir, shared_dir):
    """Serve the data in data_dir. Files meant for Claude or the owner to read go in shared_dir."""
    export_path = shared_dir / EXPORT_NAME
    try:
        store, notice = open_store(data_dir, export_path)
    except Invalid as problem:
        print(problem, file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error) as error:
        print(f"Foresight could not open its data: {error}", file=sys.stderr)
        return 1
    with closing(store):
        keeper = Safekeeper(store, export_path, data_dir / "backups")
        inbox = Inbox(shared_dir / "inbox", store, lambda: keeper.after_change(date.today()),
                      server.source_hosts)
        server.attach(store, keeper, shared_dir / "goals", inbox)
        if notice:
            store.add_notice(notice)
        if server.demo:
            demo_data.fill(store)
        keeper.after_change(date.today())
        print(f"Foresight is running at http://localhost:{server.server_port}  (Control-C stops it)",
              flush=True)
        stop = threading.Event()
        watcher = threading.Thread(target=inbox.watch, args=(stop,))
        watcher.start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")
        finally:
            stop.set()
            watcher.join()  # the store must stay open until the last file is finished
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
