import contextlib
import http.client
import http.server
import io
import json
import os
import plistlib
import re
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import autostart
from errors import Invalid

BOARD_DIR = Path(__file__).resolve().parent
PYTHON = "/opt/homebrew/bin/python3"


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *_args):
        pass


class FakeLaunchctl:
    """Stands in for launchctl, and keeps track of whether the board's agent is loaded.

    `slow` is how many times `print` still finds an agent after `bootout`, as when macOS is stopping it.
    `refusals` is how many times `bootstrap` fails before it works.
    """

    def __init__(self, on_start=lambda: None, on_stop=lambda: None, refusals=0, slow=0, loaded=False):
        self.calls = []
        self.on_start, self.on_stop = on_start, on_stop
        self.refusals, self.slow, self.loaded = refusals, slow, loaded
        self.stopping = 0

    def __call__(self, command, **_options):
        verb = command[1]
        if verb == "print":
            return self.answer(command, 0 if self.is_present() else 113, "Could not find service")
        self.calls.append(command[1:])
        if verb == "bootout":
            self.loaded, self.stopping = False, self.slow
            self.on_stop()
            return self.answer(command, 36 if self.slow else 0, "Operation now in progress")
        if self.refusals:
            self.refusals -= 1
            return self.answer(command, 5, "Bootstrap failed: 5")
        self.loaded = True
        self.on_start()
        return self.answer(command, 0, "")

    def is_present(self):
        if self.stopping:
            self.stopping -= 1
            return True
        return self.loaded

    @staticmethod
    def answer(command, code, reason):
        return subprocess.CompletedProcess(command, code, "", reason if code else "")

    @property
    def verbs(self):
        return [call[0] for call in self.calls]


class AgentTest(unittest.TestCase):
    def test_when_built_expect_the_server_kept_running_from_full_paths(self):
        agent = autostart.agent(PYTHON, BOARD_DIR)
        log = str(BOARD_DIR / "data" / "server.log")
        self.assertEqual(agent, {
            "Label": "local.foresight.board",
            "ProgramArguments": [PYTHON, "-B", str(BOARD_DIR / "server.py")],
            "RunAtLoad": True,
            "KeepAlive": True,
            "ThrottleInterval": 60,
            "StandardOutPath": log,
            "StandardErrorPath": log,
        })


class InstallTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name) / "home"
        self.home.mkdir()
        self.board = Path(folder.name) / "my board & more"
        self.board.mkdir()
        self.file = self.home / "Library" / "LaunchAgents" / "local.foresight.board.plist"
        self.domain = f"gui/{os.getuid()}"
        self.start_call = ["bootstrap", self.domain, str(self.file)]
        self.stop_call = ["bootout", f"{self.domain}/local.foresight.board"]
        self.port = free_port()
        self.listener = None
        self.addCleanup(self.stop_listening)
        self.launchctl = self.fake()

    def fake(self, **options):
        return FakeLaunchctl(**{"on_start": self.listen, "on_stop": self.stop_listening, **options})

    def listen(self):
        self.listener = http.server.HTTPServer(("127.0.0.1", self.port), Page)
        threading.Thread(target=self.listener.serve_forever, args=(0.01,)).start()

    def stop_listening(self):
        if self.listener:
            self.listener.shutdown()
            self.listener.server_close()
            self.listener = None

    def install(self, python=PYTHON):
        return autostart.install(self.home, python, self.board, self.port, self.launchctl, patience=0.5)

    def uninstall(self):
        return autostart.uninstall(self.home, self.launchctl, patience=0.5)

    def installed_before(self):
        """An earlier install with another Python, so its file differs from a new one."""
        self.install(python="/old/python3")
        self.launchctl.calls.clear()
        return self.file.read_bytes()

    def test_when_installed_expect_the_file_loaded_and_the_address_named(self):
        message = self.install()
        self.assertEqual(self.launchctl.calls, [self.start_call])
        self.assertIn(f"http://localhost:{self.port}", message)

    def test_when_the_folder_name_has_a_space_and_an_ampersand_expect_it_kept(self):
        self.install()
        saved = plistlib.loads(self.file.read_bytes())
        self.assertEqual(saved["ProgramArguments"][2], str(self.board / "server.py"))

    def test_when_installed_expect_the_log_folder_to_exist(self):
        self.install()
        self.assertTrue((self.board / "data").is_dir())

    def test_when_another_copy_has_the_port_expect_nothing_changed(self):
        self.listen()
        with self.assertRaisesRegex(Invalid, str(self.port)):
            self.install()
        self.assertFalse(self.file.exists())
        self.assertEqual(self.launchctl.calls, [])

    def test_when_installed_again_expect_the_first_stopped_and_replaced(self):
        before = self.installed_before()
        self.install()
        self.assertEqual(self.launchctl.calls, [self.stop_call, self.start_call])
        self.assertNotEqual(self.file.read_bytes(), before)
        self.assertEqual(list(self.file.parent.iterdir()), [self.file])

    def test_when_macos_is_slow_to_stop_the_first_expect_a_wait_before_the_second(self):
        self.installed_before()
        self.launchctl.slow = 2
        self.install()
        self.assertEqual(self.launchctl.stopping, 0)
        self.assertTrue(self.launchctl.loaded)

    def test_when_the_first_never_stops_expect_it_said_and_its_file_kept(self):
        before = self.installed_before()
        self.launchctl.slow = 10_000
        with self.assertRaisesRegex(Invalid, "did not stop"):
            self.install()
        self.assertEqual(self.launchctl.calls, [self.stop_call])
        self.assertEqual(self.file.read_bytes(), before)

    def test_when_a_copy_by_hand_blocks_an_installed_board_expect_the_agent_left_loaded(self):
        before = self.installed_before()
        self.launchctl.on_stop = self.launchctl.on_start = lambda: None  # the port is someone else's
        with self.assertRaisesRegex(Invalid, str(self.port)):
            self.install()
        self.assertTrue(self.launchctl.loaded)
        self.assertEqual(self.file.read_bytes(), before)

    def test_when_macos_refuses_at_first_expect_another_try(self):
        self.launchctl = self.fake(refusals=1)
        self.install()
        self.assertEqual(self.launchctl.verbs, ["bootstrap", "bootstrap"])

    def test_when_macos_keeps_refusing_expect_its_reason_and_no_file_left(self):
        self.launchctl = self.fake(refusals=10_000)
        with self.assertRaisesRegex(Invalid, "Bootstrap failed: 5.*Login Items"):
            self.install()
        self.assertFalse(self.file.exists())

    def test_when_a_reinstall_is_refused_expect_the_earlier_file_back(self):
        before = self.installed_before()
        self.launchctl.refusals = 10_000
        with self.assertRaises(Invalid):
            self.install()
        self.assertEqual(self.file.read_bytes(), before)

    def test_when_the_board_does_not_answer_expect_the_log_named(self):
        self.launchctl = self.fake(on_start=lambda: None)
        with self.assertRaisesRegex(Invalid, re.escape(str(self.board / "data" / "server.log"))):
            self.install()

    def test_when_the_port_is_held_but_no_page_comes_expect_the_log_named(self):
        def hold_the_port():
            holder = socket.create_server(("127.0.0.1", self.port))
            self.addCleanup(holder.close)
        self.launchctl = self.fake(on_start=hold_the_port)
        with self.assertRaisesRegex(Invalid, "server.log"):
            self.install()

    def test_when_uninstalled_expect_it_stopped_and_only_the_file_gone(self):
        self.installed_before()
        kept = self.board / "data" / "foresight.db"
        kept.write_text("tasks")
        self.uninstall()
        self.assertEqual(self.launchctl.calls, [self.stop_call])
        self.assertFalse(self.file.exists())
        self.assertEqual(kept.read_text(), "tasks")

    def test_when_macos_will_not_stop_it_expect_the_file_kept(self):
        self.installed_before()
        self.launchctl.slow = 10_000
        with self.assertRaisesRegex(Invalid, "did not stop"):
            self.uninstall()
        self.assertTrue(self.file.exists())

    def test_when_it_runs_without_its_file_expect_uninstall_to_stop_it(self):
        self.launchctl = self.fake(loaded=True)
        self.uninstall()
        self.assertEqual(self.launchctl.calls, [self.stop_call])

    def test_when_not_installed_expect_uninstall_to_say_so(self):
        self.assertIn("isn't set to start", self.uninstall())
        self.assertEqual(self.launchctl.calls, [])


class CommandTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_when_python_is_a_link_expect_the_link_and_not_the_file_behind_it(self):
        versioned = self.folder / "python3.15"
        versioned.touch(mode=0o755)
        link = self.folder / "python3"
        link.symlink_to(versioned)
        with mock.patch.dict(os.environ, PATH=str(self.folder)), \
                mock.patch("autostart.install", return_value="Done") as install, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(autostart.main(["install"]), 0)
        self.assertEqual(install.call_args.args[1], str(link))

    def test_when_the_config_is_wrong_expect_it_named_and_nothing_installed(self):
        for config in ("{ not json", json.dumps({"jiraSite": "wrong"})):
            (self.folder / "config.json").write_text(config)
            said = io.StringIO()
            with self.subTest(config), mock.patch("server.BOARD_DIR", self.folder), \
                    mock.patch("autostart.install") as install, contextlib.redirect_stderr(said):
                self.assertEqual(autostart.main(["install"]), 1)
                self.assertIn("config.json", said.getvalue())
                install.assert_not_called()

    def test_when_a_command_file_is_opened_expect_its_own_action(self):
        python = self.folder / "python3"
        python.write_text('#!/bin/sh\n[ "$1" = -c ] || echo "$@"\n')
        python.chmod(0o755)
        for action in ("install", "uninstall"):
            with self.subTest(action):
                ran = subprocess.run([BOARD_DIR / f"{action}-autostart.command"], capture_output=True, text=True,
                                     env={"PATH": f"{self.folder}:/usr/bin:/bin"})
                self.assertEqual(ran.stdout.strip(), f"-B autostart.py {action}")


class LongRunningTest(unittest.TestCase):
    def test_when_the_server_starts_expect_the_date_reader_already_loaded(self):
        check = "import sys, server; sys.exit('_strptime' not in sys.modules)"
        self.assertEqual(subprocess.run([sys.executable, "-B", "-c", check], cwd=BOARD_DIR).returncode, 0)


class BareEnvironmentTest(unittest.TestCase):
    def test_when_started_with_no_environment_expect_accents_saved_and_read_back(self):
        port = free_port()
        with tempfile.TemporaryDirectory() as folder:
            command = [sys.executable, "-B", str(BOARD_DIR / "server.py"), "--port", str(port), "--data-dir", folder]
            server = subprocess.Popen(command, env={}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            with server:
                try:
                    server.stdout.readline()  # printed once the board is ready
                    page = self.ask(port, "GET", "/")
                    token = re.search(r'name="[^"]*token[^"]*" content="([^"]+)"', page).group(1)
                    headers = {"X-Foresight-Token": token, "Origin": f"http://localhost:{port}",
                               "Content-Type": "application/json"}
                    self.ask(port, "POST", "/api/buckets", {"kind": "goal", "title": "Café"}, headers)
                    bucket = json.loads(self.ask(port, "GET", "/api/board"))["buckets"][0]["id"]
                    self.ask(port, "POST", "/api/tasks", {"title": "Café visit", "bucketId": bucket}, headers)
                finally:
                    server.terminate()
            saved = json.loads((Path(folder) / "foresight-data.json").read_text(encoding="utf-8"))
        self.assertEqual([task["title"] for task in saved["tasks"]], ["Café visit"])

    def ask(self, port, method, path, body=None, headers=None):
        with contextlib.closing(http.client.HTTPConnection("localhost", port, timeout=5)) as connection:
            connection.request(method, path, body and json.dumps(body), headers or {})
            response = connection.getresponse()
            text = response.read().decode()
            self.assertLess(response.status, 300, text)
            return text


if __name__ == "__main__":
    unittest.main()
