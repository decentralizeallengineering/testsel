"""pytest plugin used by `testsel build`: one coverage context per test id, the time of each test, and which tests
start another process (coverage does not see what runs there)."""
import json
import os
import sys

import coverage
import pytest

_seconds = {}
_spawns = set()
_now = [""]


def _watch(event, args):
    if event in ("subprocess.Popen", "os.system", "os.exec", "os.fork", "os.forkpty", "os.posix_spawn", "os.spawn", "pty.spawn"):
        _spawns.add(_now[0])


if os.environ.get("TESTSEL_OUT"):
    sys.addaudithook(_watch)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    c = coverage.Coverage.current()
    _now[0] = item.nodeid
    if c:
        c.switch_context(item.nodeid)
    yield
    _now[0] = ""
    if c:
        c.switch_context("")


def pytest_runtest_logreport(report):
    _seconds[report.nodeid] = _seconds.get(report.nodeid, 0.0) + report.duration


def pytest_sessionfinish(session):
    if os.environ.get("TESTSEL_OUT"):
        with open(os.environ["TESTSEL_OUT"], "w") as f:
            json.dump({"seconds": _seconds, "spawns": sorted(_spawns - {""})}, f)
