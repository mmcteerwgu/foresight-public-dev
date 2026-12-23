"""Makes macOS start the board at login and keep it running, or stops it doing so.

    python3 board/autostart.py install|uninstall
"""
import argparse
import http.client
import os
import plistlib
import shutil
import socket
import subprocess
import sys
import time
from contextlib import closing
from http import HTTPStatus
from pathlib import Path

from errors import Invalid
from server import BOARD_DIR, LOOPBACK, check_config, read_config

LABEL = "local.foresight.board"
RETRY_SECONDS = 60  # a board that can't start must not be retried in a tight loop
CHECK_SECONDS = 0.1
PATIENCE_SECONDS = 15  # how long macOS gets to stop the board, start it, or show its page


def agent(python: str, board_dir: Path) -> dict:
    """What macOS needs to know to run the board."""
    log = str(_log_path(board_dir))
    return {
        "Label": LABEL,
        "ProgramArguments": [python, "-B", str(board_dir / "server.py")],
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": RETRY_SECONDS,
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }


def install(home: Path, python: str, board_dir: Path, port: int, run=subprocess.run,
            patience: float = PATIENCE_SECONDS) -> str:
    """Start the board now and at every login. Returns what to tell the owner."""
    file = _agent_path(home)
    earlier = file.read_bytes() if file.exists() else None
    if _is_loaded(run):
        _stop(run, patience)
        _wait_until(lambda: not _is_taken(port), patience)
    if _is_taken(port):
        if earlier:
            _start(run, file, patience)  # it was waiting for the port, and should go on waiting
        raise Invalid(f"Port {port} is in use, so nothing was changed. If the board is open in a Terminal "
                      "window, stop it there with Control-C, then run this again.")

    _log_path(board_dir).parent.mkdir(exist_ok=True)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(plistlib.dumps(agent(python, board_dir)))
    refusal = _start(run, file, patience)
    if refusal:
        if earlier:
            file.write_bytes(earlier)
        else:
            file.unlink()
        raise Invalid(f"macOS would not start the board: {refusal}. Check that Foresight or python3 isn't "
                      "switched off in System Settings > General > Login Items, then run this again.")
    if not _wait_until(lambda: _answers(port), patience):
        raise Invalid(f"The board is installed but isn't answering. The reason should be in {_log_path(board_dir)}")
    return f"The board is running at http://localhost:{port} and will start each time you log in."


def uninstall(home: Path, run=subprocess.run, patience: float = PATIENCE_SECONDS) -> str:
    """Stop the board and don't start it at login. Its data stays."""
    file = _agent_path(home)
    is_loaded = _is_loaded(run)
    if not is_loaded and not file.exists():
        return "The board isn't set to start at login, so there is nothing to remove."
    if is_loaded:
        _stop(run, patience)
    file.unlink(missing_ok=True)
    return "The board is stopped and won't start at login. Your tasks are still there: open board/start.command."


def _start(run, file, patience):
    """Hand the agent to macOS. Returns its reason if it keeps refusing, which it can do just after a stop."""
    answer = None

    def is_started():
        nonlocal answer
        answer = _launchctl(run, "bootstrap", _domain(), str(file))
        return answer.returncode == 0
    return None if _wait_until(is_started, patience) else answer.stderr.strip()


def _stop(run, patience):
    # bootout can answer before the agent is gone, so its answer isn't proof. Looking for the agent is.
    answer = _launchctl(run, "bootout", _target())
    if not _wait_until(lambda: not _is_loaded(run), patience):
        raise Invalid(f"The board did not stop, so nothing else was changed. {answer.stderr.strip()}".strip())


def _is_loaded(run):
    return _launchctl(run, "print", _target()).returncode == 0


def _agent_path(home):
    return home / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _log_path(board_dir):
    return board_dir / "data" / "server.log"


def _domain():
    return f"gui/{os.getuid()}"


def _target():
    # Without the label, bootout would end the owner's whole login session.
    return f"{_domain()}/{LABEL}"


def _launchctl(run, *arguments):
    return run(["launchctl", *arguments], capture_output=True, text=True)


def _is_taken(port):
    with socket.socket() as probe:
        return probe.connect_ex((LOOPBACK, port)) == 0


def _answers(port):
    # Holding the port isn't enough: the server takes it before it opens its data.
    try:
        with closing(http.client.HTTPConnection(LOOPBACK, port, timeout=1)) as connection:
            connection.request("GET", "/")
            return connection.getresponse().status == HTTPStatus.OK
    except (OSError, http.client.HTTPException):
        return False


def _wait_until(is_true, seconds):
    deadline = time.monotonic() + seconds
    while not is_true():
        if time.monotonic() > deadline:
            return False
        time.sleep(CHECK_SECONDS)
    return True


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Start the Foresight board at login, or stop doing so.")
    parser.add_argument("action", choices=["install", "uninstall"])
    action = parser.parse_args(argv).action
    try:
        if action == "uninstall":
            print(uninstall(Path.home()))
            return 0
        config = read_config()
        check_config(config)
        # The python3 link, not the versioned file behind it, which goes away when Python is updated.
        python = shutil.which("python3") or sys.executable
        print(install(Path.home(), os.path.abspath(python), BOARD_DIR, config["port"]))
    except Invalid as problem:
        print(problem, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
