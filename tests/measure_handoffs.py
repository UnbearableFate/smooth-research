"""The fixed scene of the simplification plan (design 2026-12-07, step 0): a tree of twelve hypotheses that can all be
scheduled, a researcher who submits a queued job and records it running, and a design review with a long history.
It counts what reaches the models: how often each session's Stop hook blocks its turn before it may end, how many items
it is handed, and how long each role's pack is. Run before and after a change and compare:

    uv run python tests/measure_handoffs.py

The numbers go to stdout as JSON; nothing is asserted here (test_handoff_budget.py asserts the changed behaviour)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "src"))

import flow  # noqa: E402
from flow import ok  # noqa: E402

from smooth_research import hooks, research  # noqa: E402
from smooth_research.cli import main  # noqa: E402
from smooth_research.project import find_project  # noqa: E402
from smooth_research.store import Store  # noqa: E402

C, S, R = "coordinator", "scientist-H1", "researcher-T-0002"

TWELVE = "why: twelve independent claims, each testable now.\nhypotheses:\n" + "".join(f"""\
  - key: h{n}
    kind: main
    title: Claim {n} holds
    statement: mean of 3 beats 1 in setting {n}
    purpose: whether claim {n} holds
    source: docs/plan.md § Averaging
    cost: about 0.01 cpu·h
    tier: low
""" for n in range(1, 13))


def _git(cwd, *args) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _rl(capture):
    def run(*args, who=None):
        argv = (["--as", who] if who else []) + [str(a) for a in args]
        with capture() as out:
            code = main(argv)
        return code, out.getvalue(), ""
    return run


def _capture():
    import contextlib
    import io

    @contextlib.contextmanager
    def cap():
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            yield buf
    return cap


def _project(root: Path) -> Store:
    root.mkdir()
    os.chdir(root)
    _git(root, "init", "-q", "-b", "main")
    (root / "plan.md").write_text("# Toy plan\n\n## Averaging\nThe mean of three noisy estimates is better.\n")
    research.init_project(root, "plan.md", "toy")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")
    return Store(find_project(), "measure")


def _session(store: Store, name: str, role: str, subject: str) -> None:
    with store.write() as tx:
        tx.create("Session", {"id": tx.next_id("Session"), "name": name, "role": role, "subject": subject,
                              "host": "claude", "entry": "claude:x", "status": "open",
                              "cwd": str(store.project.root)})


def _stops(store: Store, name: str, limit: int = 20) -> tuple[int, int]:
    """(how many times the Stop hook blocks before the turn may end, how many item lines it showed in all)."""
    os.environ["SMOOTH_RESEARCH_SESSION"] = name
    raw = json.dumps({"cwd": str(store.project.root), "stop_hook_active": False})
    blocks = lines = 0
    for _ in range(limit):
        got = hooks.stop("claude", raw)
        if got.get("decision") != "block":
            break
        blocks += 1
        lines += sum(1 for x in got["reason"].splitlines() if x.startswith("[smooth-research] ")
                     and " more: " not in x and "New since you last looked" not in x)
    os.environ.pop("SMOOTH_RESEARCH_SESSION", None)
    return blocks, lines


def _pack(rl, who: str) -> int:
    return len(ok(rl("pack", who=who)))


def coordinator_scene(base: Path) -> dict:
    store = _project(base / "twelve")
    rl = _rl(_capture())
    _session(store, C, C, "project")
    flow.tree(store, rl, draft=TWELVE)
    blocks, shown = _stops(store, C)
    out = {"coordinator_stop_blocks_after_tree": blocks, "coordinator_items_shown": shown,
           "coordinator_pack_chars": _pack(rl, C)}
    ok(rl("tree", "receive", "D-0001", who=C))
    out["coordinator_stop_blocks_after_receive"] = _stops(store, C)[0]
    return out


def researcher_scene(base: Path) -> dict:
    store = _project(base / "queued")
    rl = _rl(_capture())
    flow.dispatched(store, rl)
    _session(store, R, "researcher", "T-0002")
    first = _stops(store, R)[0]
    att = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "q1", "--trial", "--arm",
                           "single", "--seed", "0", who=R)))["attempt"]
    ok(rl("run", "record", "--attempt", att, "--state", "queued", who=R))
    after_queue = _stops(store, R)[0]
    ok(rl("run", "record", "--attempt", att, "--state", "running", who=R))
    after_running = _stops(store, R)[0]
    return {"researcher_stop_blocks_at_dispatch": first, "researcher_stop_blocks_after_own_queue": after_queue,
            "researcher_stop_blocks_after_own_running": after_running, "researcher_pack_chars": _pack(rl, R),
            "scientist_pack_chars": _pack(rl, S)}


def reviewer_scene(base: Path) -> dict:
    store = _project(base / "review")
    rl = _rl(_capture())
    flow.designed(store, rl)
    wt = flow.worktree(store, "T-0002")
    ok(rl("review", "request", "T-0002", who=S))
    for n in range(1, 3):  # two reviews with findings, each answered by a new commit
        findings = json.dumps([{"category": "method", "severity": "medium", "text": f"finding {n}: " + "x" * 300,
                                "loc": "src/avg/sim.py"}])
        ok(rl("review", "answer", "RV-0001", "--verdict", "fail", "--at", flow.head(store, "T-0002")[:12],
              "--findings", findings, who="reviewer-RV-0001"))
        (wt / "src" / "avg" / f"note{n}.txt").write_text(f"fix {n}\n")
        _git(wt, "add", "-A")
        _git(wt, "commit", "-qm", f"fix {n}")
        ok(rl("task", "test", "T-0002", who=S))
        ok(rl("review", "request", "T-0002", "--recheck-of", "RV-0001", who=S))
    return {"reviewer_pack_chars": _pack(rl, "reviewer-RV-0001")}


def main_() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        for key in ("SMOOTH_RESEARCH_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR"):
            os.environ[key] = str(base / key.lower())
        for key in ("HERDR_ENV", "HERDR_PANE_ID", "HERDR_TAB_ID", "HERDR_WORKSPACE_ID", "SMOOTH_RESEARCH_SESSION",
                    "SMOOTH_RESEARCH_SESSION_INSTANCE"):
            os.environ.pop(key, None)
        for key, value in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@example.org"),
                           ("GIT_COMMITTER_NAME", "t"), ("GIT_COMMITTER_EMAIL", "t@example.org")):
            os.environ[key] = value
        out = {}
        for scene in (coordinator_scene, researcher_scene, reviewer_scene):
            try:
                out.update(scene(base))
            except Exception as exc:  # a scene the current code cannot run is reported, not hidden
                out[scene.__name__] = f"failed: {exc!r}"
        print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main_()
