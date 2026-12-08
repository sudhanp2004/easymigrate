"""Releasing a state lock a killed job left behind: only a real, old lock id."""

from __future__ import annotations

import io
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from easymigrate.engine.tofu import Tofu, TofuError, stale_lock_id

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def _error(lock_id: str = "1700000000000000", created: str | None = "2026-12-08 11:00:00") -> str:
    lines = ["Error: Error acquiring the state lock", "", "Lock Info:", f"  ID:        {lock_id}"]
    if created:
        lines.append(f"  Created:   {created}.123456789 +0000 UTC")
    return "\n".join(lines)


def test_an_old_lock_is_returned():
    assert stale_lock_id(_error(), now=NOW) == "1700000000000000"


def test_a_fresh_lock_may_belong_to_a_live_run_and_is_left_alone():
    assert stale_lock_id(_error(created="2026-12-08 11:55:00"), now=NOW) is None


@pytest.mark.parametrize(
    "lock_id", ["-force", "--help", "abc", "has space 123456", "x" * 80, "a;echo pwned;00"]
)
def test_an_id_that_does_not_look_like_an_id_is_never_used(lock_id):
    assert stale_lock_id(_error(lock_id), now=NOW) is None


def test_a_lock_without_a_creation_time_is_left_alone():
    assert stale_lock_id(_error(created=None), now=NOW) is None


def test_other_errors_are_not_lock_errors():
    assert stale_lock_id("Error: quota exceeded", now=NOW) is None


class _Hung:
    """A process that never finishes by itself: `wait` returns only once it is killed."""

    stdout = iter(())

    def __init__(self):
        self.stderr = io.StringIO("")
        self._killed = threading.Event()

    def kill(self):
        self._killed.set()

    def wait(self):
        self._killed.wait(5)
        return -9


def test_a_hung_tofu_is_killed_at_the_timeout():
    tofu = Tofu(Path("tofu"), Path("."), popen=lambda *a, **k: _Hung(), timeout_s=0.05)
    started = datetime.now(UTC)
    with pytest.raises(TofuError, match="was stopped after"):
        tofu.plan(Path("plan"), lambda line: None)
    assert datetime.now(UTC) - started < timedelta(seconds=3)
