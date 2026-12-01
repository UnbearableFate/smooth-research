"""Counting the git processes started while the records' lock is held (design 2026-12-01, A4): a reader that asks git
under the lock holds every writer up for as long as git takes (a hook is killed after 30 s, and a slow filesystem
makes git slow)."""

from __future__ import annotations

import subprocess
from contextlib import contextmanager

from smooth_research import store as store_mod


@contextmanager
def git_in_lock():
    """A list of the git command lines started while some Store holds its lock (shared or exclusive)."""
    started: list[list[str]] = []
    depth = [0]
    real_lock = store_mod.Store._lock
    real_run, real_popen, real_check = subprocess.run, subprocess.Popen, subprocess.check_output

    @contextmanager
    def lock(self, exclusive, timeout=None):
        with real_lock(self, exclusive, timeout):
            depth[0] += 1
            try:
                yield
            finally:
                depth[0] -= 1

    def note(args):
        argv = args if isinstance(args, (list, tuple)) else [args]
        if depth[0] and argv and str(argv[0]).split("/")[-1] == "git":
            started.append([str(a) for a in argv])

    def run(args, *a, **k):
        note(args)
        return real_run(args, *a, **k)

    class Popen(real_popen):
        def __init__(self, args, *a, **k):
            note(args)
            super().__init__(args, *a, **k)

    def check_output(args, *a, **k):
        note(args)
        return real_check(args, *a, **k)

    store_mod.Store._lock = lock
    subprocess.run, subprocess.Popen, subprocess.check_output = run, Popen, check_output
    try:
        yield started
    finally:
        store_mod.Store._lock = real_lock
        subprocess.run, subprocess.Popen, subprocess.check_output = real_run, real_popen, real_check
