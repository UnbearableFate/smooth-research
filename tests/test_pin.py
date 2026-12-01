"""One rl per project (design 2026-11-30, 4.2 and 8.1, item 004): research/state/rl names the plugin bin/rl the
project runs on; every bin/rl and the PATH link forward to it before doing anything; rl start and rl upgrade
--use-this choose it, and the first command that writes records does when there is no usable choice; the
resident observer follows it and rl resume replaces one that does not.

The launcher tests drive real copies of plugin/bin/rl. Each copy's Python environment is a stand-in (a script in
the place bin/rl runs, marked ready), which prints what it was started with, so no environment is built."""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from smooth_research import herdr, hooks, launch, upgrade, watch
from smooth_research.util import RLError, now_utc

REPO = Path(__file__).resolve().parents[1]
LAUNCHER = REPO / "plugin" / "bin" / "rl"

from lab import FAKE_ENV, Lab  # noqa: E402  (the launcher test lab, shared with test_launcher.py)


@pytest.fixture
def lab(tmp_path):
    return Lab(tmp_path)


def test_the_codex_and_claude_hooks_both_run_the_chosen_rl_and_leave_the_choice_alone(lab):
    claude, codex = lab.plugin("claude", "aaaa-claude"), lab.plugin("codex", "bbbb-codex")
    lab.pin(claude)
    event = '{"cwd": "x", "hook_event_name": "Stop"}'
    done, [ran] = lab.run(codex, "hook", "stop", "--host", "codex", stdin=event)
    assert done.returncode == 0, done.stderr
    assert ran["rl"] == claude and ran["build"] == "aaaa-claude"  # the chosen one ran it
    assert ran["stdin"] == event and ran["args"] == ["hook", "stop", "--host", "codex"]  # read once, as it was
    assert ran["arrived"] == codex and ran["fwd"] is None  # where it came from, read once and not passed on
    done, [ran] = lab.run(claude, "hook", "stop", "--host", "claude", stdin=event)
    assert ran["rl"] == claude and ran["arrived"] == ""  # the chosen one runs itself
    assert lab.pinned() == claude


def test_two_builds_of_one_source_do_not_forward(lab):
    claude, codex = lab.plugin("claude", "aaaa-claude"), lab.plugin("codex", "aaaa-codex")
    lab.pin(claude)
    _, [ran] = lab.run(codex, "status")
    assert ran["rl"] == codex


def test_project_option_before_or_after_the_command_exit_code_and_output_pass_through(lab, tmp_path):
    a, b = lab.plugin("a", "aaaa-1"), lab.plugin("b", "bbbb-1")
    lab.pin(b)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for args in (["--project", lab.project, "status"], ["status", f"--project={lab.project}"]):
        done, [ran] = lab.run(a, *args, cwd=elsewhere, FAKE_EXIT="7")
        assert done.returncode == 7 and ran["rl"] == b and ran["args"] == [str(x) for x in args]
        assert done.stdout.count("\n") == 1 and done.stderr == ""  # nothing added to what the CLI prints
    _, [ran] = lab.run(a, "status", cwd=elsewhere)  # not in the project: no choice to follow
    assert ran["rl"] == a


@pytest.mark.parametrize("args", [["start", "--plan", "plan.md"], ["upgrade", "--use-this"],
                                  ["--project", "{project}", "upgrade", "--use-this"]])
def test_the_commands_that_choose_the_rl_run_on_the_rl_called(lab, args):
    a, b = lab.plugin("a", "aaaa-1"), lab.plugin("b", "bbbb-1")
    lab.pin(a)
    _, [ran] = lab.run(b, *[x.format(project=lab.project) for x in args])
    assert ran["rl"] == b and ran["arrived"] == ""


def test_a_forwarded_process_does_not_pass_the_guard_to_the_commands_it_starts(lab):
    a, b, c = lab.plugin("a", "aaaa-1"), lab.plugin("b", "bbbb-1"), lab.plugin("c", "cccc-1")
    lab.pin(b)
    done, lines = lab.run(a, "status", FAKE_CHILD=a, FAKE_NEW_PIN=c,
                          FAKE_PIN_FILE=str(lab.project / "research" / "state" / "rl"))
    assert done.returncode == 0, done.stderr
    first, child = lines
    assert first["rl"] == b and first["arrived"] == a
    assert child["rl"] == c and child["arrived"] == a  # forwarded again, to the new choice


@pytest.mark.parametrize("bad", ["missing", "not-executable", "not-a-plugin"])
def test_an_unusable_choice_runs_the_rl_called_and_adds_nothing_to_json(lab, bad):
    a = lab.plugin("a", "aaaa-1")
    target = lab.tmp / "bogus" / "bin" / "rl"
    if bad != "missing":
        target.parent.mkdir(parents=True)
        target.write_text("#!/bin/sh\necho bogus\n")
        target.chmod(0o644 if bad == "not-executable" else 0o755)
    lab.pin(str(target))
    done, [ran] = lab.run(a, "--json", "status")
    assert ran["rl"] == a and done.stdout.count("\n") == 1 and done.stderr == ""


def test_two_source_checkouts_always_forward(lab):
    a, b = lab.plugin("a"), lab.plugin("b")  # no .build-id: dev
    lab.pin(b)
    _, [ran] = lab.run(a, "status")
    assert ran["rl"] == b and ran["arrived"] == a


def test_in_a_task_worktree_the_main_checkouts_choice_is_followed(lab):
    """smooth-research.yaml is committed (as in llm-opt): the worktree has its own copy, and still the project is
    the main checkout's, so there is one choice per project."""
    def git(*args, cwd=lab.project):
        subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                       env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e", "GIT_COMMITTER_NAME": "t",
                            "GIT_COMMITTER_EMAIL": "t@e"})
    a, b = lab.plugin("a", "aaaa-1"), lab.plugin("b", "bbbb-1")
    (lab.project / ".gitignore").write_text("research/state/\n")
    (lab.project / "src").mkdir()
    (lab.project / "src" / "x.py").write_text("")
    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("commit", "-qm", "init")
    wt = lab.tmp / "proj-worktrees" / "T-0001"
    git("worktree", "add", "-q", "-b", "sr/T-0001", str(wt))
    lab.pin(b)
    _, [ran] = lab.run(a, "status", cwd=wt / "src")
    assert ran["rl"] == b
    assert not (wt / "research" / "state" / "rl").exists()


def test_the_path_link_runs_the_projects_choice_and_else_the_installed_plugin(lab, tmp_path):
    a, installed, chosen = lab.plugin("a", "aaaa-1"), lab.plugin("inst", "iiii-1"), lab.plugin("chosen", "cccc-1")
    bin_dir, claude = tmp_path / "bin", tmp_path / "claude"
    (claude / "plugins").mkdir(parents=True)
    (claude / "plugins" / "installed_plugins.json").write_text(
        json.dumps({"plugins": {"smooth-research@smooth-research": [
            {"installPath": str(Path(installed).parent.parent)}]}}, indent=2).replace(
            str(Path(installed).parent.parent), str(tmp_path / "x" / "smooth-research" / "1.0")))
    # installed_plugins.json names .../smooth-research/<version>: link the installed copy there
    (tmp_path / "x" / "smooth-research").mkdir(parents=True)
    (tmp_path / "x" / "smooth-research" / "1.0").symlink_to(Path(installed).parent.parent)
    env = {"SMOOTH_RESEARCH_BIN": str(bin_dir), "CLAUDE_CONFIG_DIR": str(claude)}
    done, _ = lab.run(a, "setup", "--link", **env)
    assert done.returncode == 0 and "wrote " in done.stdout, done.stderr
    link = str(bin_dir / "rl")
    _, [ran] = lab.run(link, "status", cwd=tmp_path, **env)  # outside the project: the installed plugin
    assert ran["build"] == "iiii-1"
    lab.pin(chosen)
    _, [ran] = lab.run(link, "status", **env)
    assert ran["rl"] == chosen and ran["arrived"] == ""
    _, [ran] = lab.run(link, "upgrade", "--use-this", **env)  # choosing runs on the rl called: the installed one
    assert ran["build"] == "iiii-1"


# -- the Python side: who writes the choice, who reads it ----------------------------------------------------


def _fake_plugin(root: Path, build: str | None = None) -> str:
    (root / "bin").mkdir(parents=True)
    (root / "src" / "smooth_research").mkdir(parents=True)
    (root / "src" / "smooth_research" / "cli.py").write_text("")
    (root / "pyproject.toml").write_text("")
    (root / "bin" / "rl").write_text("#!/bin/sh\nrecords_format=2\n")  # as a launcher of this build declares
    (root / "bin" / "rl").chmod(0o755)
    if build:
        (root / ".build-id").write_text(build)
    return str(root / "bin" / "rl")


def test_only_a_command_that_writes_records_chooses_when_there_is_no_choice(project, rl, tmp_path, monkeypatch):
    a, b = _fake_plugin(tmp_path / "a", "aaaa-1"), _fake_plugin(tmp_path / "b", "bbbb-1")
    monkeypatch.setenv("SMOOTH_RESEARCH_RL", a)
    pin = launch.pin_path(project.project)
    assert rl("--read-only", "status")[0] == 0 and not pin.exists()  # read-only never writes it
    assert rl("status")[0] == 0 and not pin.exists()  # nor does a command that only reads
    assert rl("upgrade")[0] == 0 and launch.read_pin(project.project) == (a, None)
    monkeypatch.setenv("SMOOTH_RESEARCH_RL", b)
    assert rl("upgrade")[0] == 0 and launch.read_pin(project.project) == (a, None)  # a usable choice is kept
    pin.write_text("/nowhere/bin/rl\n")
    assert launch.read_pin(project.project)[1]
    assert rl("upgrade")[0] == 0 and launch.read_pin(project.project) == (b, None)  # an unusable one is replaced


def test_upgrade_use_this_chooses_the_rl_that_runs_it(project, rl, tmp_path, monkeypatch):
    a, b = _fake_plugin(tmp_path / "a", "aaaa-1"), _fake_plugin(tmp_path / "b", "bbbb-1")
    launch.write_pin(project.project, a)
    code, _, err = rl("upgrade", "--use-this")
    assert code == 1 and "<plugin>/bin/rl upgrade --use-this" in err  # not started by a plugin's bin/rl
    monkeypatch.setenv("SMOOTH_RESEARCH_RL", b)
    code, out, _ = rl("upgrade", "--use-this")
    assert code == 0 and f"the project runs on {b}" in out and f"was {a}" in out
    assert launch.read_pin(project.project) == (b, None)
    code, out, _ = rl("history", "--limit", "5")
    assert "project.rl" in out


def test_sessions_and_hooks_are_given_the_chosen_rl(project, tmp_path, monkeypatch):
    a, b = _fake_plugin(tmp_path / "a", "aaaa-1"), _fake_plugin(tmp_path / "b", "bbbb-1")
    monkeypatch.setenv("SMOOTH_RESEARCH_RL", b)
    assert launch.rl_command(project.project) == b and launch.rl_command() == b
    launch.write_pin(project.project, a)
    assert launch.rl_command(project.project) == a
    raw = json.dumps({"cwd": str(project.project.root)})
    text = hooks.session_start("codex", raw)["hookSpecificOutput"]["additionalContext"]
    assert f"CLI: {a}" in text and "upgrade --use-this" not in text
    monkeypatch.setattr(launch, "ARRIVED_FROM", b)  # this host's plugin forwarded the hook to the chosen one
    text = hooks.session_start("codex", raw)["hookSpecificOutput"]["additionalContext"]
    assert f"This host's plugin is {b} (build bbbb-1); the project uses {a} (build aaaa-1)" in text
    assert f"`{b} upgrade --use-this`" in text


def test_the_forwarding_source_is_read_once_and_not_inherited(monkeypatch):
    monkeypatch.setenv(launch.ENV_ARRIVED, "/x/bin/rl")
    launch.take_arrived()
    assert launch.ARRIVED_FROM == "/x/bin/rl" and launch.ENV_ARRIVED not in os.environ
    launch.take_arrived()
    assert launch.ARRIVED_FROM is None


# -- the observer ---------------------------------------------------------------------------------------------


class Panes:
    """herdr's tabs and panes as the observer launcher uses them."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.panes = {"w1:p5": "w1:t5"}  # pane -> tab

    def call(self, *args, timeout=90):
        self.calls.append(args)
        group, command, rest = args[0], args[1], list(args[2:])
        if (group, command) == ("tab", "create"):
            n = 10 + len(self.panes)
            self.panes[f"w1:p{n}"] = f"w1:t{n}"
            return {"tab": {"tab_id": f"w1:t{n}"}, "root_pane": {"pane_id": f"w1:p{n}"}}
        if (group, command) == ("pane", "get"):
            if rest[0] not in self.panes:
                raise RLError("HERDR", "no pane", herdr_code="pane_not_found")
            return {"pane": {"pane_id": rest[0], "tab_id": self.panes[rest[0]]}}
        if (group, command) == ("pane", "list"):
            return {"panes": [{"pane_id": p, "tab_id": t} for p, t in self.panes.items()]}
        if (group, command) == ("pane", "run"):
            return {}
        raise AssertionError(f"unexpected herdr call {args}")

    def runs(self):
        return [c[2:] for c in self.calls if c[:2] == ("pane", "run")]


@pytest.fixture
def panes(monkeypatch):
    h = Panes()
    monkeypatch.setattr(herdr, "call", h.call)
    monkeypatch.setattr(herdr, "problem", lambda: None)
    return h


def _watcher(project, **env):
    """A process that looks like this project's `rl watch run` (its argv, its folder, its environment)."""
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "/old/bin/rl", "watch", "run"],
                            cwd=project.project.root, env={**os.environ, **env})


def _beat(project, **values):
    path = watch.heartbeat_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"at": now_utc(), "generation": watch.GENERATION, **values}))


def _old_choice(project, rl):
    """The choice (and its build) changed long enough ago that an observer would have followed it."""
    launch.write_pin(project.project, rl)
    long_ago = time.time() - 3600
    for path in (launch.pin_path(project.project), Path(rl).parent.parent / ".build-id"):
        if path.exists():
            os.utime(path, (long_ago, long_ago))


def test_the_resident_observer_writes_who_it_is_and_follows_the_choice(project, tmp_path, monkeypatch):
    old, new = _fake_plugin(tmp_path / "old", "oooo-1"), _fake_plugin(tmp_path / "new", "nnnn-1")
    monkeypatch.setenv("SMOOTH_RESEARCH_RL", old)
    monkeypatch.setenv("SMOOTH_RESEARCH_BUILD", "oooo-1")
    monkeypatch.setenv("HERDR_PANE_ID", "w1:p5")
    monkeypatch.setattr(sys, "argv", ["rl", "--project", str(project.project.root), "watch", "run"])
    execs, slept = [], []

    def execv(path, argv):
        execs.append((path, argv))
        raise OSError("not here")

    def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 1:
            launch.write_pin(project.project, new)  # chosen while it runs
        if len(slept) == 4:
            raise KeyboardInterrupt
    monkeypatch.setattr(watch.os, "execv", execv)
    monkeypatch.setattr(watch.time, "sleep", sleep)
    monkeypatch.setattr(watch, "beat", lambda store: {"actions": [], "summary": "nothing to do"})
    out = watch.run(project)
    assert out["summary"] == "stopped"
    beat = watch.heartbeat(project)
    assert beat["pid"] == os.getpid() and beat["proc_start"] == watch.proc_start(os.getpid())
    assert (beat["build"], beat["rl"], beat["pane"]) == ("oooo-1", old, "w1:p5")
    assert beat["argv"] == ["--project", str(project.project.root), "watch", "run"]
    # the second beat that found the choice changed execs it, with its own arguments; a failed exec goes on
    assert execs == [(new, [new, "--project", str(project.project.root), "watch", "run"])]
    assert len(slept) == 4


def test_one_beat_and_the_launcher_do_not_write_the_observers_heartbeat(project, panes):
    watch.run(project, once=True)
    assert watch.heartbeat(project) is None
    assert watch.start(project) == "the observer started in tab w1:t11"
    assert watch.heartbeat(project) is None and watch.launched(project)["tab"] == "w1:t11"
    assert watch.start(project).startswith("the observer is starting")  # launched, no heartbeat yet
    assert len(panes.runs()) == 1
    assert any(line.startswith("observer: starting") for line in watch.status_lines(project))


def test_rl_resume_replaces_an_observer_that_does_not_follow(project, panes, tmp_path):
    new = _fake_plugin(tmp_path / "new", "nnnn-1")
    _old_choice(project, new)
    proc = _watcher(project, SMOOTH_RESEARCH_RL="/old/bin/rl", SMOOTH_RESEARCH_BUILD="oooo-1")
    try:
        time.sleep(0.2)
        _beat(project, pid=proc.pid, proc_start=watch.proc_start(proc.pid), build="oooo-1", rl="/old/bin/rl",
              pane="w1:p5")
        assert any("other code" in line for line in watch.status_lines(project))
        out = watch.replace_stale(project)
        assert out.startswith(f"stopped the observer (pid {proc.pid}, running /old/bin/rl (build oooo-1))"), out
        assert "started in pane w1:p5" in out and proc.wait(timeout=5) == -signal.SIGTERM
        assert panes.runs() == [("w1:p5", f"{new} --project {project.project.root} watch run")]
        assert watch.heartbeat(project) is None and watch.launched(project)["rl"] == new
    finally:
        proc.kill()


def test_an_observer_that_already_follows_or_still_may_is_left_alone(project, panes, tmp_path):
    new = _fake_plugin(tmp_path / "new", "nnnn-1")
    _old_choice(project, new)
    following = _watcher(project, SMOOTH_RESEARCH_RL=new, SMOOTH_RESEARCH_BUILD="nnnn-1")  # it execed already
    behind = _watcher(project, SMOOTH_RESEARCH_RL="/old/bin/rl", SMOOTH_RESEARCH_BUILD="oooo-1")
    try:
        time.sleep(0.2)
        # the heartbeat it wrote before its exec still names the old code: its environment is what counts
        _beat(project, pid=following.pid, proc_start=watch.proc_start(following.pid), build="oooo-1", rl="/old/bin/rl")
        assert watch.replace_stale(project) is None
        launch.write_pin(project.project, new)  # chosen just now: it has two beats to follow by itself
        _beat(project, pid=behind.pid, proc_start=watch.proc_start(behind.pid), build="oooo-1", rl="/old/bin/rl")
        assert watch.replace_stale(project) is None
        assert following.poll() is None and behind.poll() is None and not panes.runs()
    finally:
        following.kill()
        behind.kill()


def test_an_observer_from_before_is_found_by_its_pid_or_on_this_host(project, panes, tmp_path):
    new = _fake_plugin(tmp_path / "new", "nnnn-1")
    _old_choice(project, new)
    proc = _watcher(project)
    try:
        time.sleep(0.2)
        # llm-opt's heartbeat now: no build; its pid overwritten by rl watch once (this process)
        _beat(project, pid=os.getpid(), tab="w1:t5", page_seq=3, page_at=now_utc())
        assert any("from before" in line for line in watch.status_lines(project))
        out = watch.replace_stale(project)
        assert f"stopped the observer (pid {proc.pid}" in out and "pane w1:p5" in out, out
        assert proc.wait(timeout=5) == -signal.SIGTERM
    finally:
        proc.kill()


def test_several_old_observers_or_no_herdr_are_only_reported(project, panes, tmp_path, monkeypatch):
    new = _fake_plugin(tmp_path / "new", "nnnn-1")
    _old_choice(project, new)
    procs = [_watcher(project), _watcher(project)]
    try:
        time.sleep(0.2)
        _beat(project, pid=1, tab="w1:t5")
        out = watch.replace_stale(project)
        assert "several observers of this project run" in out and all(str(p.pid) in out for p in procs)
        _beat(project, pid=procs[0].pid, tab="w1:t5")
        monkeypatch.setattr(herdr, "problem", lambda: "no herdr here")
        out = watch.replace_stale(project)
        assert "it was not replaced (no herdr here)" in out and f"kill {procs[0].pid}" in out
        assert all(p.poll() is None for p in procs) and not panes.runs()
    finally:
        for p in procs:
            p.kill()


def test_status_names_the_projects_rl_and_an_unusable_choice(project, tmp_path):
    new = _fake_plugin(tmp_path / "new", "nnnn-1")
    launch.write_pin(project.project, new)
    assert f"project rl: {new} (build nnnn-1)" in watch.status_lines(project)
    launch.pin_path(project.project).write_text("/nowhere/bin/rl\n")
    assert any(line.startswith("project rl: unusable (/nowhere/bin/rl is not an executable file)")
               for line in watch.status_lines(project))
    assert upgrade.same_source("nnnn-1", "nnnn-2") and launch.differs(new, "nnnn-1", new, "nnnn-2")


def test_rl_start_keeps_a_usable_choice_and_chooses_when_there_is_none(project, rl, tmp_path, monkeypatch):
    """Design 2026-12-01, H4: bin/rl sends a start in a started project to its pin, so a start that reaches Python
    there runs on the pinned code: it does not change the choice. Only a project with no usable choice (new, or the
    pin is gone) gets this rl, and says so in an event."""
    a, b = _fake_plugin(tmp_path / "a", "aaaa-1"), _fake_plugin(tmp_path / "b", "bbbb-1")
    launch.write_pin(project.project, b)
    monkeypatch.setenv("SMOOTH_RESEARCH_RL", a)
    assert rl("start")[0] == 0
    assert launch.read_pin(project.project) == (b, None)  # a usable choice stays
    shutil.rmtree(tmp_path / "b")  # its plugin is gone: the choice is unusable
    assert rl("start")[0] == 0
    assert launch.read_pin(project.project) == (a, None)
    with project.read() as tx:
        said = [e["summary"] for e in tx.all("Event") if e["type"] == "project.rl"]
    assert len(said) == 1 and "chosen by rl start" in said[0] and "not usable" in said[0]


def test_a_replaced_observer_whose_pane_is_gone_starts_in_a_new_tab(project, panes, tmp_path):
    new = _fake_plugin(tmp_path / "new", "nnnn-1")
    _old_choice(project, new)
    proc = _watcher(project, SMOOTH_RESEARCH_RL="/old/bin/rl", SMOOTH_RESEARCH_BUILD="oooo-1")
    try:
        time.sleep(0.2)
        _beat(project, pid=proc.pid, proc_start=watch.proc_start(proc.pid), build="oooo-1", rl="/old/bin/rl",
              pane="w1:p99")
        out = watch.replace_stale(project)
        assert "the observer started in tab w1:t11" in out, out
        assert panes.runs() == [("w1:p11", f"{new} --project {project.project.root} watch run")]
    finally:
        proc.kill()


def test_a_refused_switch_keeps_the_earlier_choice(project, rl, tmp_path, monkeypatch):
    """Code review of 186314d, finding 2: a switch the store refuses (upgraded by a newer plugin) leaves the pin."""
    from smooth_research import schema
    from smooth_research.store import Store
    a, b = _fake_plugin(tmp_path / "a", "aaaa-1"), _fake_plugin(tmp_path / "b", "bbbb-1")
    launch.write_pin(project.project, a)
    with Store(project.project, "newer").write() as tx:
        tx.set_meta(schema_version=schema.SCHEMA_VERSION + 1)
    monkeypatch.setenv("SMOOTH_RESEARCH_RL", b)
    code, _, err = rl("upgrade", "--use-this")
    assert code == 1 and "newer smooth-research" in err
    assert launch.read_pin(project.project) == (a, None)


def test_a_switch_whose_record_fails_restores_the_earlier_choice(project, rl, tmp_path, monkeypatch):
    """Recheck of 3413a0d, finding 3: restored inside the write lock, before another writer can run."""
    from smooth_research.store import Tx
    a, b = _fake_plugin(tmp_path / "a", "aaaa-1"), _fake_plugin(tmp_path / "b", "bbbb-1")
    launch.write_pin(project.project, a)
    real = Tx.event

    def event(self, type_, *args, **kw):
        if type_ == "project.rl":
            raise OSError("disk full")
        return real(self, type_, *args, **kw)
    monkeypatch.setattr(Tx, "event", event)
    monkeypatch.setenv("SMOOTH_RESEARCH_RL", b)
    code, _, err = rl("upgrade", "--use-this")  # an unexpected error: its traceback and the hint (design 010-012, 6.3)
    assert code == 1 and "OSError: disk full" in err and "unexpected error" in err
    assert launch.read_pin(project.project) == (a, None)


def test_a_call_that_never_wrote_the_pin_does_not_put_one_back_over_another_commands(project, tmp_path, monkeypatch):
    """Review 1, medium 2: the command that stayed busy (the lock timed out) never changed the pin; it must not undo the
    pin another command wrote and recorded meanwhile."""
    a, b, c = (_fake_plugin(tmp_path / n, f"{n}{n}{n}{n}-1") for n in "abc")
    launch.write_pin(project.project, a)
    real_write = type(project).write

    def busy(self, timeout=None):
        launch.write_pin(self.project, b)  # another command chose b while this one waited for the lock ...
        raise RLError("LOCKED", "the research store stayed busy")  # ... and this one gave up
    monkeypatch.setattr(type(project), "write", busy)
    with pytest.raises(RLError):
        launch.choose(project, c, "chosen by a test")
    monkeypatch.setattr(type(project), "write", real_write)
    assert launch.read_pin(project.project) == (b, None)


def test_a_pin_that_was_written_and_not_recorded_is_put_back_only_while_it_is_still_that_pin(project, tmp_path,
                                                                                             monkeypatch):
    from latticedb import Transaction
    a, b, c = (_fake_plugin(tmp_path / n, f"{n}{n}{n}{n}-1") for n in "abc")
    launch.write_pin(project.project, a)
    real = Transaction.commit

    def commit_fails(self):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(Transaction, "commit", commit_fails)
    with pytest.raises(OSError):
        launch.choose(project, b, "chosen by a test")
    assert launch.read_pin(project.project) == (a, None)  # the transaction did not commit: the earlier choice stands
    monkeypatch.setattr(Transaction, "commit", real)


def test_the_parser_takes_no_abbreviations_so_the_launcher_and_the_cli_read_the_same_words(project, rl):
    for args in (("--proj", str(project.project.root), "status"), ("status", "--read-on"), ("task", "lis")):
        with pytest.raises(SystemExit) as exc:
            rl(*args)
        assert exc.value.code == 2
    code, _, _ = rl("--project", str(project.project.root), "status")
    assert code == 0
