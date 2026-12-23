import contextlib
import http.client
import io
import json
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import demo
import server as board_server
from inbox import Inbox
from safekeeping import Safekeeper, open_store


class ServerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.export = self.dir / "export.json"
        self.store, _ = open_store(self.dir, self.export)
        self.addCleanup(self.store.close)
        self.store.add_bucket("b1", "goal", "Launch")
        self.start(Safekeeper(self.store, self.export, self.dir / "backups"))

    def start(self, keeper):
        self.server = board_server.BoardServer(0)
        self.inbox = Inbox(self.dir / "inbox", self.store, lambda: None)
        self.server.attach(self.store, keeper, self.dir / "goals", self.inbox)
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, headers=None):
        """Send one request. A header set to None is left out."""
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(connection.close)
        connection.putrequest(method, path, skip_host=True)
        for name, value in {"Host": f"localhost:{self.port}", **(headers or {})}.items():
            if value is not None:
                connection.putheader(name, value)
        connection.endheaders(body)
        response = connection.getresponse()
        response.body = response.read()
        return response

    def get(self, path, host=None):
        return self.request("GET", path, headers={"Host": host} if host else None)

    def post(self, path, body, headers=None):
        return self.request("POST", path, body, {
            "Origin": f"http://localhost:{self.port}",
            "X-Foresight-Token": self.server.token,
            "Content-Type": "application/json",
            "Content-Length": str(len(body)),
            **(headers or {}),
        })

    def add_task(self, title="Task", headers=None):
        body = json.dumps({"bucketId": "b1", "title": title}).encode()
        return self.post("/api/tasks", body, headers)

    def test_when_server_runs_expect_it_bound_to_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_when_host_is_foreign_or_missing_expect_403_for_page_and_data(self):
        for path in ("/", "/api/board", "/static/app.js"):
            for host in ("evil.example", f"evil.example:{self.port}", "localhost", None):
                with self.subTest(path=path, host=host):
                    response = self.request("GET", path, headers={"Host": host})
                    self.assertEqual(response.status, 403)
                    self.assertNotIn(self.server.token.encode(), response.body)

    def test_when_page_is_opened_expect_live_token_and_security_headers(self):
        for host in (f"localhost:{self.port}", f"127.0.0.1:{self.port}"):
            with self.subTest(host=host):
                response = self.get("/", host=host)
                self.assertEqual(response.status, 200)
                self.assertIn(self.server.token.encode(), response.body)
                self.assertNotIn(b"{{TOKEN}}", response.body)
                policy = response.headers["Content-Security-Policy"]
                self.assertIn("default-src 'none'", policy)
                self.assertIn("frame-ancestors 'none'", policy)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")

    def test_when_board_is_read_expect_snapshot_with_demo_and_warnings(self):
        response = self.get("/api/board")
        self.assertEqual(json.loads(response.body),
                         {**self.store.snapshot(), "demo": False, "jiraSite": None, "schedule": None, "captureSchedule": None, "start": self.server.start_id, "warnings": []})

    def post_json(self, path, value):
        return self.post(path, json.dumps(value).encode())

    def test_when_notice_is_dismissed_expect_it_gone(self):
        self.store.add_notice("Restored.")
        notice = json.loads(self.get("/api/board").body)["notices"][0]
        self.assertEqual(notice["text"], "Restored.")
        self.assertEqual(self.post_json(f"/api/notices/{notice['id']}/dismiss", {}).status, 200)
        self.assertEqual(json.loads(self.get("/api/board").body)["notices"], [])

    def test_when_settings_are_sent_expect_good_ones_saved_and_bad_ones_refused(self):
        good = self.post_json("/api/settings", {"changes": {"doneDays": 3}})
        self.assertEqual((good.status, json.loads(good.body)["doneDays"]), (200, 3))
        self.assertEqual(self.post_json("/api/settings", {"changes": {"doneDays": -3}}).status, 400)
        self.assertEqual(self.store.snapshot()["settings"]["doneDays"], 3)

    def test_when_path_climbs_out_of_static_expect_404(self):
        for path in ("/static/../server.py", "/static/%2e%2e/server.py", "/static/index.html", "/nope"):
            with self.subTest(path=path):
                self.assertEqual(self.get(path).status, 404)

    def test_when_a_jira_move_is_undone_or_a_field_handed_back_expect_the_card(self):
        jira = {"title": "Theirs", "due": None, "waitingOn": None, "storyKey": None, "storyTitle": None,
                "epicKey": None, "epicTitle": None, "status": "new", "state": "closed"}
        done = self.store.snapshot()["columns"][3]["id"]
        self.store.add_task("b1", "Mine", done, source="jira", jiraKey="DEMO-1", fromJira=jira,
                            ownerSet=["title"], closedMove={"from": 2, "at": "2027-01-19T18:00:00+00:00"})
        for path, body, name, value in (("undo-close", {}, "columnId", 2), ("use-jira", {"name": "title"}, "title", "Theirs")):
            with self.subTest(path=path):
                response = self.post_json(f"/api/tasks/1/{path}", body)
                self.assertEqual((response.status, json.loads(response.body)[name]), (200, value))
        self.assertEqual(self.post_json("/api/tasks/1/undo-close", {}).status, 400)
        self.assertEqual(self.post_json("/api/tasks/1/use-jira", {}).status, 400)

    def test_when_proposals_are_answered_expect_a_card_or_nothing(self):
        self.store.propose("b1", "One")
        self.store.propose("b1", "Two")
        accepted = self.post_json("/api/proposals/1/accept", {})
        self.assertEqual((accepted.status, json.loads(accepted.body)["title"]), (201, "One"))
        declined = self.post_json("/api/proposals/2/decline", {})
        self.assertEqual((declined.status, json.loads(declined.body)), (200, {}))
        self.assertEqual(self.post_json("/api/proposals/2/accept", {}).status, 404)

    def test_when_the_inbox_has_a_problem_expect_it_among_the_warnings(self):
        self.inbox.warnings = ["A problem."]
        self.assertEqual(json.loads(self.get("/api/board").body)["warnings"], ["A problem."])

    def test_when_the_server_starts_again_expect_a_new_start_id(self):
        first = json.loads(self.get("/api/board").body)["start"]
        self.assertEqual(json.loads(self.get("/api/board").body)["start"], first)
        self.start(self.server.keeper)
        self.assertNotEqual(json.loads(self.get("/api/board").body)["start"], first)

    def test_when_write_lacks_origin_or_token_expect_403_and_nothing_saved(self):
        before = self.store.snapshot()["rev"]
        for headers in ({"Origin": None}, {"Origin": "http://evil.example"}, {"Origin": "null"},
                        {"X-Foresight-Token": None}, {"X-Foresight-Token": "old"},
                        {"X-Foresight-Token": "\u00e9"}, {"Host": "evil.example"}):
            with self.subTest(headers=headers):
                self.assertEqual(self.add_task(headers=headers).status, 403)
        self.assertEqual(self.store.snapshot()["rev"], before)

    def test_when_task_added_expect_201_and_it_is_in_the_export(self):
        response = self.add_task(title="New <b>")
        self.assertEqual(response.status, 201)
        self.assertEqual(json.loads(response.body)["title"], "New <b>")
        self.assertEqual(json.loads(self.export.read_text("utf-8"))["tasks"][-1]["title"], "New <b>")

    def test_when_task_moved_expect_200_and_new_column(self):
        task = json.loads(self.add_task().body)
        done = self.store.snapshot()["columns"][-1]["id"]
        response = self.post(f"/api/tasks/{task['id']}/move",
                             json.dumps({"columnId": done, "beforeId": 99}).encode())
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.body)["columnId"], done)

    def test_when_task_is_edited_expect_200_or_the_reason(self):
        task_id = json.loads(self.add_task().body)["id"]
        for path_id, changes, status in ((task_id, {"notes": "Hi"}, 200), (task_id, {"price": 5}, 400),
                                         (999, {"notes": "Hi"}, 404)):
            with self.subTest(id=path_id, changes=changes):
                self.assertEqual(self.post_json(f"/api/tasks/{path_id}", {"changes": changes}).status, status)
        self.assertEqual(self.store.snapshot()["tasks"][0]["notes"], "Hi")

    def test_when_goal_is_added_expect_201_and_its_file(self):
        response = self.post_json("/api/buckets", {"kind": "goal", "title": "Garden", "doneWhen": "Planted"})
        self.assertEqual((response.status, json.loads(response.body)["id"]), (201, "goal-garden"))
        self.assertIn("**How success is measured**: Planted", (self.dir / "goals" / "goal-garden.md").read_text())

    def test_when_goal_file_fails_expect_the_goal_saved_and_a_notice(self):
        (self.dir / "goals").write_text("a file, not a folder")
        with contextlib.redirect_stderr(io.StringIO()):
            response = self.post_json("/api/buckets", {"kind": "goal", "title": "Garden"})
        self.assertEqual(response.status, 201)
        self.assertEqual([n["text"] for n in self.store.snapshot()["notices"]],
                         ['"Garden" was added, but its file in goals/ could not be written.'])

    def test_when_goal_is_edited_expect_200_or_the_reason(self):
        for bucket_id, changes, status in (("b1", {"status": "blocked"}, 200), ("b1", {"kind": "x"}, 400),
                                           ("nope", {"status": "blocked"}, 404)):
            with self.subTest(id=bucket_id, changes=changes):
                self.assertEqual(self.post_json(f"/api/buckets/{bucket_id}", {"changes": changes}).status, status)

    def test_when_columns_are_managed_expect_each_step_saved(self):
        made = self.post_json("/api/columns", {"name": "Someday", "category": "other"})
        column_id = json.loads(made.body)["id"]
        self.assertEqual(made.status, 201)
        address = f"/api/columns/{column_id}"
        self.assertEqual(self.post_json(address, {"changes": {"limit": 3}}).status, 200)
        self.assertEqual(self.store.snapshot()["columns"][-1]["limit"], 3)
        self.assertEqual(self.post_json(address + "/delete", {"moveTo": "x"}).status, 400)
        self.assertEqual(self.post_json(address + "/delete", {}).status, 200)
        self.assertEqual(self.post_json(address + "/delete", {}).status, 404)
        self.assertEqual(len(self.store.snapshot()["columns"]), 4)

    def test_when_moved_task_is_unknown_expect_404_with_message(self):
        response = self.post("/api/tasks/999/move", b'{"columnId": 1}')
        self.assertEqual(response.status, 404)
        self.assertEqual(json.loads(response.body), {"error": "That task no longer exists."})

    def test_when_body_is_bad_expect_400(self):
        bodies = (b"{", b"\xff", b"[]", b'{"bucketId": "b1"}', b'{"bucketId": "b1", "title": 5}',
                  b'{"bucketId": "b1", "title": "T", "columnId": true}',
                  b'{"bucketId": "b1", "title": "T", "source": "jira"}',
                  b'{"bucketId": "b1", "title": "\\ud800"}', b"[" * 60000)
        for body in bodies:
            with self.subTest(body=body[:60]):
                self.assertEqual(self.post("/api/tasks", body).status, 400)

    def test_when_number_is_too_big_for_the_database_expect_400(self):
        body = b'{"columnId": 99999999999999999999999}'
        self.assertEqual(self.post("/api/tasks/1/move", body).status, 400)

    def test_when_body_headers_are_wrong_expect_matching_status(self):
        cases = (({"Content-Type": "text/plain"}, 415), ({"Content-Length": None}, 411),
                 ({"Content-Length": "65537"}, 413), ({"Content-Length": "-1"}, 400),
                 ({"Content-Length": "x"}, 400))
        for headers, status in cases:
            with self.subTest(headers=headers):
                self.assertEqual(self.add_task(headers=headers).status, status)

    def test_when_export_fails_expect_201_and_a_warning_on_the_board(self):
        self.start(Safekeeper(self.store, self.dir / "gone" / "x.json", self.dir / "backups"))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.add_task().status, 201)
        self.assertEqual(json.loads(self.get("/api/board").body)["warnings"],
                         ["Saved, but the data copy could not be written."])

    def test_when_the_unexpected_happens_expect_500_without_details(self):
        with mock.patch.object(self.store, "snapshot", side_effect=RuntimeError("secret path")), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            response = self.get("/api/board")
        self.assertEqual(response.status, 500)
        self.assertEqual(json.loads(response.body),
                         {"error": "Something went wrong. See board/data/server.log, or the "
                                   "Terminal window if you started the board there."})
        self.assertIn("secret path", errors.getvalue())


CONFIG = {"jiraSite": "https://jira.example", "sourceHosts": ["mail.example"], "refresh": {"times": ["07:09"], "zone": "America/Denver"},
          "capture": {"times": ["07:19"]}}


class CommandLineTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.data = self.root / "board" / "data"

    def run_main(self, *argv, port=0, **config):
        """Run the command line in a temporary folder. Returns its exit code and error text."""
        with mock.patch.object(board_server, "read_config", return_value={**CONFIG, "port": port, **config}), \
                mock.patch.object(board_server, "BOARD_DIR", self.root / "board"), \
                mock.patch.object(board_server, "DATA_DIR", self.data), \
                mock.patch.object(board_server.BoardServer, "serve_forever", side_effect=KeyboardInterrupt), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            return board_server.main(list(argv)), errors.getvalue().strip()

    def test_when_already_running_expect_plain_message_and_damaged_data_untouched(self):
        self.assertEqual(self.run_main()[0], 0)  # leaves a database and a good backup
        database = self.data / "foresight.db"
        database.write_bytes(b"garbage" * 500)
        with board_server.BoardServer(0) as running:
            port = running.server_port
            code, errors = self.run_main(port=port)
        self.assertEqual((code, errors), (
            1, f"Port {port} is already in use. Foresight may already be running: http://localhost:{port}"))
        self.assertEqual(database.read_bytes(), b"garbage" * 500)

    def test_when_the_config_is_unsafe_or_wrong_expect_a_plain_message(self):
        for config, name in (({"jiraSite": "javascript:alert(1)//"}, "jiraSite"), ({"jiraSite": "http://jira.example"}, "jiraSite"),
                             ({"refresh": {"times": ["7:09"], "zone": "America/Denver"}}, "refresh time"),
                             ({"refresh": {"times": [], "zone": "America/Denver"}}, "refresh time"),
                             ({"capture": {"times": ["25:00"]}}, "capture time"),
                             ({"sourceHosts": ["https://mail.example"]}, "sourceHosts"),
                             ({"sourceHosts": ["mail.example:444"]}, "sourceHosts"),
                             ({"sourceHosts": ["*.example"]}, "sourceHosts"),
                             ({"sourceHosts": "mail.example"}, "sourceHosts")):
            with self.subTest(config=config):
                code, errors = self.run_main(**config)
                self.assertEqual(code, 1)
                self.assertIn(name, errors)

    def test_when_the_real_config_is_checked_expect_no_problem(self):
        board_server.check_config(board_server.read_config())

    def test_when_data_cannot_be_opened_expect_plain_message_and_exit_1(self):
        for problem in (sqlite3.OperationalError("database is locked"), PermissionError("not allowed")):
            with self.subTest(problem=problem), \
                    mock.patch.object(board_server, "open_store", side_effect=problem):
                self.assertEqual(self.run_main(), (1, f"Foresight could not open its data: {problem}"))

    def test_when_demo_runs_expect_its_export_kept_apart(self):
        self.assertEqual(self.run_main("--demo"), (0, ""))
        self.assertTrue((self.data / "demo" / "foresight-data.json").exists())
        self.assertFalse((self.root / "foresight-data.json").exists())
        self.assertFalse((self.root / "goals").exists())

    def test_when_a_refresh_file_waits_expect_it_applied_by_that_board_only(self):
        for folder, options, key in ((self.root, (), "REAL-1"), (self.data / "demo", ("--demo",), "DEMO-99")):
            (folder / "inbox").mkdir(parents=True)
            (folder / "inbox" / "update-1.json").write_text(json.dumps({
                "version": 1, "started": "2027-01-01T00:00:00Z", "jira": {"ok": True, "tickets": [
                    {"key": key, "summary": "Task", "type": "Task", "status": "new"}]}}), "utf-8")
        with mock.patch("inbox.datetime", mock.Mock(now=lambda zone: datetime(2027, 1, 2, tzinfo=zone))):
            self.run_main("--demo")
            self.assertTrue((self.root / "inbox" / "update-1.json").exists())
            self.run_main()
        self.assertTrue((self.root / "inbox" / "done" / "update-1.json").exists())
        demo_board = json.loads((self.data / "demo" / "foresight-data.json").read_text("utf-8"))
        self.assertIn("DEMO-99", {task["jiraKey"] for task in demo_board["tasks"]})

    def test_when_a_found_file_waits_expect_its_card_on_the_board(self):
        store, _ = open_store(self.data, self.root / "export.json")
        store.add_bucket("b1", "goal", "Launch")
        store.update_settings({"capture": {"email": True, "bucketId": "b1"}})
        store.close()
        (self.root / "inbox").mkdir()
        (self.root / "inbox" / "found-1.json").write_text(json.dumps({
            "version": 1, "started": "2026-01-01T00:00:00Z", "email": {
                "ok": True, "through": "2026-01-01T00:00:00Z", "items": [{
                    "id": "m1", "name": "A Teammate", "day": "2026-01-01", "url": "https://mail.example/1",
                    "tasks": [{"title": "Send the seed list"}]}]}}), "utf-8")
        self.run_main()
        board = json.loads((self.root / "foresight-data.json").read_text("utf-8"))
        self.assertEqual([task["title"] for task in board["tasks"]], ["Send the seed list"])

    def test_when_a_backup_was_restored_expect_the_notice_kept_across_restarts(self):
        self.run_main()
        (self.data / "foresight.db").write_bytes(b"garbage" * 500)
        self.run_main()
        self.run_main()
        store, _ = open_store(self.data, self.root / "export.json")
        self.addCleanup(store.close)
        self.assertRegex([n["text"] for n in store.snapshot()["notices"]][0], "^The database was damaged")

    def test_when_data_folder_is_given_expect_every_file_in_it(self):
        elsewhere = self.root / "elsewhere"
        self.assertEqual(self.run_main("--data-dir", str(elsewhere)), (0, ""))
        self.assertTrue((elsewhere / "foresight.db").exists())
        self.assertTrue((elsewhere / "foresight-data.json").exists())
        self.assertFalse(self.data.exists())

    def test_when_demo_is_filled_twice_expect_ten_tasks_across_every_column(self):
        store, _ = open_store(self.data, self.root / "export.json")
        self.addCleanup(store.close)
        demo.fill(store)
        demo.fill(store)
        board = store.snapshot()
        self.assertEqual(len(board["tasks"]), 10)
        self.assertEqual({t["columnId"] for t in board["tasks"]}, {c["id"] for c in board["columns"]})



class StartTest(unittest.TestCase):
    def test_when_the_server_takes_its_port_expect_no_network_name_lookup(self):
        with mock.patch("socket.getfqdn", side_effect=AssertionError("looked up a name")):
            board_server.BoardServer(0).server_close()


if __name__ == "__main__":
    unittest.main()
