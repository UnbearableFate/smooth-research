"""The store lock lets a waiting writer in before readers that come after it (design 2026-11-30 bugfix 010-012, 2.2)."""

import threading
import time
from contextlib import contextmanager

import pytest

from smooth_research import store as store_mod
from smooth_research.store import Store
from smooth_research.util import RLError


def test_a_late_reader_waits_behind_a_waiting_writer(project):
    order: list[str] = []
    first_in, release_first = threading.Event(), threading.Event()

    def first_reader():
        with project._lock(exclusive=False):
            first_in.set()
            release_first.wait(5)
        order.append("first reader out")

    def writer():
        with project._lock(exclusive=True):
            order.append("writer in")
            time.sleep(0.2)
        order.append("writer out")

    def late_reader():
        with project._lock(exclusive=False):
            order.append("late reader in")

    threads = [threading.Thread(target=first_reader)]
    threads[0].start()
    first_in.wait(5)
    threads.append(threading.Thread(target=writer))
    threads[1].start()
    time.sleep(0.2)  # the writer has the gate and waits for the first reader
    threads.append(threading.Thread(target=late_reader))
    threads[2].start()
    time.sleep(0.2)
    assert "late reader in" not in order  # it queues behind the writer, not beside the first reader
    release_first.set()
    for t in threads:
        t.join(5)
    assert order.index("writer in") < order.index("late reader in")
    assert order.index("first reader out") < order.index("writer in")


def test_one_deadline_covers_the_gate_and_the_lock(project, monkeypatch):
    monkeypatch.setattr(store_mod, "LOCK_TIMEOUT_S", 0.3)
    hold, out = threading.Event(), threading.Event()

    def writer():
        with project._lock(exclusive=True):
            hold.set()
            out.wait(5)

    t = threading.Thread(target=writer)
    t.start()
    hold.wait(5)
    began = time.monotonic()
    with pytest.raises(RLError) as raised:
        with project._lock(exclusive=False):
            pass
    assert raised.value.code == "LOCKED" and time.monotonic() - began < 1.5
    out.set()
    t.join(5)
    with project._lock(exclusive=True):  # released after the holder ended
        pass


def test_an_interrupted_holder_releases_both(project):
    with pytest.raises(KeyboardInterrupt):
        with project._lock(exclusive=True):
            raise KeyboardInterrupt
    with project._lock(exclusive=True):
        pass


def test_read_only_reads_without_making_the_gate(project):
    gate = project.project.state_dir / "write.gate"
    gate.unlink(missing_ok=True)
    ro = Store(project.project, "test", read_only=True)
    with ro.read() as tx:
        assert tx.meta().get("schema_version")
    assert not gate.exists()


def test_a_read_has_one_budget_for_the_format_check_the_lock_and_the_open(project, monkeypatch):
    """Design 2026-12-01, A7: read(timeout) is one budget. A store that has not looked at the format yet used to wait
    up to the whole timeout for the lock to check it and again up to the whole timeout to read: what the check waited
    is taken off what the lock may wait next."""
    fresh = Store(project.project, "test")  # has not checked the format: _ready takes the lock too
    real = Store._lock
    given: list[float] = []

    @contextmanager
    def slow_lock(self, exclusive, timeout=None):
        given.append(timeout)
        time.sleep(0.3)  # a lock that was waited for
        with real(self, exclusive, timeout):
            yield
    monkeypatch.setattr(Store, "_lock", slow_lock)
    with fresh.read(timeout=2.0):
        pass
    assert len(given) == 2 and given[0] <= 2.0 and given[1] < given[0] - 0.25, given  # the second has what is left
