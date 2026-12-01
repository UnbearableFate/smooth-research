"""The launcher's choice of environment and its build locks (design 2026-12-01, 2.2 rules 1-3, H2, H3, H5).

The project's own environment serves one build only: the one the project chose, once its records are in that build's
storage format; a source checkout's environment holds dependencies only and its code comes from its own src/; a
dependency stamp is not proof of the library a process loads; a build lock leaves nothing behind when the process is
killed; a hook never ends in exit 2. The environments are stand-ins and uv is a fake that logs its calls (lab.py)."""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from lab import ENGINE, Lab

pytestmark = pytest.mark.skipif(shutil.which("flock") is None, reason="needs flock (util-linux)")


@pytest.fixture
def lab(tmp_path):
    return Lab(tmp_path)


def where(lines) -> str:
    """Which environment ran the command (the stand-in says it)."""
    [ran] = lines
    return ran["env"]


# -- rule 1: whose records the project's environment may be under ------------------------------------------------


@pytest.mark.parametrize("case, expected", [
    ("records, no choice yet", "plugin"),
    ("records in format 1 under a choice of this build (rebuilt in place)", "plugin"),
    ("records in format 2 under a choice of this build", "project"),
    ("records in format 2 under a choice of another build of the same source", "project"),
    ("records in format 2, no choice", "plugin"),
    ("no records yet", "project"),
])
def test_the_projects_environment_serves_only_the_chosen_build_once_its_records_are_in_its_format(lab, case, expected):
    this, sibling = lab.plugin("this", "aaaa-claude"), lab.plugin("sibling", "aaaa-codex")
    lab.own_env()
    if case.startswith("records, no"):
        lab.records()
    elif "format 1" in case:
        lab.records(marker=1)
        lab.pin(this)
    elif "format 2 under a choice of this" in case:
        lab.records(marker=2)
        lab.pin(this)
    elif "another build" in case:
        lab.records(marker=2)
        lab.pin(sibling)
    elif "no choice" in case:
        lab.records(marker=2)
    done, lines = lab.run(this, "status")
    assert done.returncode == 0, done.stderr
    assert where(lines) == expected, case


def test_a_project_without_its_own_environment_runs_on_the_plugin(lab):
    this = lab.plugin("this", "aaaa-1")
    lab.records(marker=2)
    lab.pin(this)
    done, lines = lab.run(this, "status")
    assert where(lines) == "plugin"


def test_a_stale_environment_is_not_read_with_read_only_and_the_plugin_serves_instead(lab):
    this = lab.plugin("this", "aaaa-1")
    lab.fake_uv()
    lab.records(marker=2)
    lab.pin(this)
    lab.own_env(stamped=False)  # the dependencies changed: the stamp is not the plugin's
    done, lines = lab.run(this, "--read-only", "status")
    assert where(lines) == "plugin" and "--read-only" in done.stderr and "not updated" in done.stderr
    assert lab.uv_calls() == []  # nothing was added to the project


def test_init_and_setup_leave_the_environment_of_a_project_whose_records_they_do_not_run_yet(lab):
    this = lab.plugin("this", "aaaa-1")
    log = lab.fake_uv()
    lab.records(marker=1)
    lab.own_env()
    done, lines = lab.run(this, "init")
    assert where(lines) == "plugin" and lab.uv_calls() == []
    done, _ = lab.run(this, "setup")
    assert done.returncode == 0 and "was left as it is" in done.stderr
    assert [c for c in lab.uv_calls() if c[0] == "add"] == []  # the plugin's environment only
    # chosen and in the format: setup rebuilds it too
    lab.records(marker=2)
    lab.pin(this)
    done, _ = lab.run(this, "setup")
    assert "project environment ready" in done.stdout and [c for c in lab.uv_calls() if c[0] == "add"]


def test_init_dir_finds_the_project_of_the_directory_it_makes_not_the_one_it_is_called_from(lab, tmp_path):
    a, b = lab.plugin("a", "aaaa-1"), lab.plugin("b", "bbbb-1")
    lab.fake_uv()
    other = tmp_path / "other"
    (other / "research" / "state").mkdir(parents=True)
    (other / "smooth-research.yaml").write_text("{}\n")
    (other / "research" / "state" / "research.lattice").write_bytes(b"x")
    (other / "research" / "state" / "rl").write_text(b + "\n")  # the other project is started and chose b
    lab.pin(a)  # the current project chose a
    done, lines = lab.run(b, "init", "--dir", str(other))  # called as b, from inside the project that chose a
    assert done.returncode == 0, done.stderr
    assert lines[0]["rl"] == b and lines[0]["arrived"] == ""  # the other project's own choice is b: no forwarding to a
    done, lines = lab.run(a, "init", "--dir", str(other))  # called as a: forwarded to b, the other project's choice
    assert lines[0]["rl"] == b and lines[0]["arrived"] == a


def test_start_goes_to_the_choice_of_a_started_project_and_runs_here_in_a_new_one(lab, tmp_path):
    a, b = lab.plugin("a", "aaaa-1"), lab.plugin("b", "bbbb-1")
    lab.pin(b)
    _, [ran] = lab.run(a, "start", "--plan", "plan.md")  # no records yet: nothing to hand over to
    assert ran["rl"] == a and ran["arrived"] == ""
    lab.records(marker=2)
    _, [ran] = lab.run(a, "start", "--plan", "plan.md")  # started: the choice runs it
    assert ran["rl"] == b and ran["arrived"] == a
    _, [ran] = lab.run(a, "upgrade", "--use-this")  # the one command that changes the choice runs where it is called
    assert ran["rl"] == a and ran["arrived"] == ""


def test_a_choice_that_writes_an_older_storage_format_than_the_records_is_not_forwarded_to(lab):
    new, old = lab.plugin("new", "nnnn-1"), lab.plugin("old", "oooo-1")
    text = Path(old).read_text()
    assert text.count("records_format=2") == 1
    Path(old).write_text(text.replace("records_format=2", "records_format=1"))  # a launcher of 0.7.0 has no line at all
    lab.records(marker=2)
    lab.pin(old)
    _, [ran] = lab.run(new, "status")
    assert ran["rl"] == new and ran["arrived"] == ""
    Path(old).write_text(text)  # a choice of this storage format is followed
    _, [ran] = lab.run(new, "status")
    assert ran["rl"] == old and ran["arrived"] == new


def test_the_path_link_does_not_forward_to_a_choice_that_cannot_open_the_records(lab, tmp_path):
    chosen, installed = lab.plugin("chosen", "cccc-1"), lab.plugin("inst", "iiii-1")
    bin_dir = tmp_path / "bin"
    env = {"SMOOTH_RESEARCH_BIN": str(bin_dir)}
    assert lab.run(installed, "setup", "--link", **env)[0].returncode == 0
    link = str(bin_dir / "rl")
    lab.pin(chosen)
    lab.records(marker=2)
    _, [ran] = lab.run(link, "status", **env)
    assert ran["rl"] == chosen  # a choice that opens format 2
    text = Path(chosen).read_text()
    Path(chosen).write_text(text.replace("records_format=2", "records_format=1"))
    _, [ran] = lab.run(link, "status", **env)  # not the old choice: the plugin that wrote the link runs it
    assert ran["build"] == "iiii-1" and ran["arrived"] == ""


# -- rule 2: the library in the environment is the one this build locks ----------------------------------------------


def test_a_matching_stamp_is_not_enough_the_library_installed_must_be_the_locked_one(lab):
    this = lab.plugin("this", "aaaa-1")
    lab.fake_uv()
    lab.records(marker=2)
    lab.pin(this)
    lab.own_env(engine="0.15.0")  # the stamp says rl's dependencies, the environment holds the old library
    done, lines = lab.run(this, "status")
    assert done.returncode == 0 and where(lines) == "project"
    assert [c[0] for c in lab.uv_calls()] == ["add"]  # updated first, with the dependencies of this build
    assert any(a.startswith("latticedb==") for a in lab.uv_calls()[0])
    done, lines = lab.run(this, "status")  # now it is the locked one: nothing to update
    assert [c[0] for c in lab.uv_calls()] == ["add"]


def test_an_environment_that_has_the_locked_library_is_used_without_uv(lab):
    this = lab.plugin("this", "aaaa-1")
    lab.fake_uv()
    lab.records(marker=2)
    lab.pin(this)
    lab.own_env()
    done, lines = lab.run(this, "status")
    assert where(lines) == "project" and lab.uv_calls() == []


# -- H3: uv add fails ------------------------------------------------------------------------------------------------


def test_when_uv_add_fails_the_command_runs_on_the_plugins_environment_with_a_warning(lab):
    this = lab.plugin("this", "aaaa-1")
    lab.fake_uv()
    lab.records(marker=2)
    lab.pin(this)
    lab.own_env(stamped=False)
    done, lines = lab.run(this, "status", FAKE_UV_FAIL="add")
    assert done.returncode == 0 and where(lines) == "plugin"
    assert "uv add" in done.stderr and "failed" in done.stderr and "runs on the plugin's environment" in done.stderr


def test_init_does_not_run_without_the_environment_it_exists_to_make(lab):
    this = lab.plugin("this", "aaaa-1")
    lab.fake_uv()
    lab.own_env(stamped=False)
    done, lines = lab.run(this, "init", FAKE_UV_FAIL="add")
    assert done.returncode == 1 and lines == [] and "uv add" in done.stderr


# -- rule 3: source checkouts -----------------------------------------------------------------------------------------


def test_two_source_checkouts_run_their_own_code_each_on_the_dependencies_of_their_own_lock(lab):
    a, b = lab.plugin("a"), lab.plugin("b")  # no .build-id: source checkouts, their lock files differ
    _, [ran_a] = lab.run(a, "status")
    _, [ran_b] = lab.run(b, "status")
    assert ran_a["src"] == str(Path(a).parent.parent / "src") and ran_b["src"] == str(Path(b).parent.parent / "src")
    envs = sorted(p.name for p in lab.home.iterdir() if p.name.startswith("env-dev-"))
    assert len(envs) == 2


def test_a_source_checkouts_environment_is_rebuilt_when_its_lock_file_changed(lab):
    a = lab.plugin("a")
    lab.fake_uv()
    root = Path(a).parent.parent
    (root / "uv.lock").write_text("# a new lock\n")  # the checkout moved on: no environment for this lock yet
    done, lines = lab.run(a, "status")
    assert done.returncode == 0 and where(lines) == "plugin"
    sync = [c for c in lab.uv_calls() if c[0] == "sync"]
    assert len(sync) == 1 and "--no-install-project" in sync[0] and "--no-editable" not in sync[0]
    env = next(p for p in lab.home.iterdir() if p.name.startswith("env-dev-") and (p / "uv.lock").read_text() == "# a new lock\n")
    assert (env / ".ready").exists()
    done, lines = lab.run(a, "status")  # the same lock: nothing to build again
    assert len([c for c in lab.uv_calls() if c[0] == "sync"]) == 1


# -- H2: build locks leave nothing behind ----------------------------------------------------------------------------


def test_a_builder_killed_mid_build_leaves_no_lock_and_the_next_command_builds_at_once(lab):
    this = lab.plugin("this", "zzzz-1")
    shutil.rmtree(lab.home / "env-zzzz-1")  # no environment yet: the first command builds it
    lab.fake_uv()
    first = subprocess.Popen([this, "status"], cwd=lab.project, env={**lab.env, "FAKE_UV_SLEEP": "30",
                                                                   "FAKE_UV_SLEEP_ON": "sync"},
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and not any(c[0] == "sync" for c in lab.uv_calls()):
        time.sleep(0.05)
    assert any(c[0] == "sync" for c in lab.uv_calls())
    os.killpg(first.pid, signal.SIGKILL)  # the build, the launcher and everything it started
    first.wait()
    started = time.monotonic()
    done, lines = lab.run(this, "status")
    assert done.returncode == 0 and where(lines) == "plugin"
    assert time.monotonic() - started < 10  # not 600 seconds of silence
    assert len([c for c in lab.uv_calls() if c[0] == "sync"]) == 2


def test_a_second_command_waits_for_a_build_in_progress_and_uses_its_result(lab):
    this = lab.plugin("this", "zzzz-1")
    shutil.rmtree(lab.home / "env-zzzz-1")
    lab.fake_uv()
    first = subprocess.Popen([this, "status"], cwd=lab.project, env={**lab.env, "FAKE_UV_SLEEP": "2",
                                                                   "FAKE_UV_SLEEP_ON": "sync"},
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and not any(c[0] == "sync" for c in lab.uv_calls()):
        time.sleep(0.05)
    done, lines = lab.run(this, "status")  # comes while the first still builds: waits, then runs on what it built
    assert done.returncode == 0 and where(lines) == "plugin" and "waiting for the build in progress" in done.stderr
    first.communicate()
    assert len([c for c in lab.uv_calls() if c[0] == "sync"]) == 1  # built once


def tools_without_flock(tmp_path: Path) -> Path:
    """A PATH of the tools the launcher needs, without flock (macOS has none)."""
    bin_dir = tmp_path / "noflock"
    bin_dir.mkdir()
    for tool in ("sh", "sed", "awk", "cat", "cksum", "cut", "dirname", "basename", "grep", "mkdir", "rm", "sleep",
                 "uname", "date", "cmp", "cp", "tail", "head", "git", "python3", "env", "printf", "ls", "true",
                 "tr", "uniq", "sort", "touch", "wc", "mv", "readlink", "id", "hostname", "kill"):
        found = shutil.which(tool)
        if found:
            (bin_dir / tool).symlink_to(found)
    return bin_dir


def test_without_flock_two_takers_of_a_dead_holders_lock_both_say_how_to_remove_it_and_take_nothing(lab, tmp_path):
    this = lab.plugin("this", "zzzz-1")
    shutil.rmtree(lab.home / "env-zzzz-1")
    lab.fake_uv()
    bin_dir = tools_without_flock(tmp_path)
    fake = lab.tmp / "fakebin"
    env = {**lab.env, "PATH": f"{fake}:{bin_dir}"}
    dead = subprocess.Popen(["true"])
    dead.wait()
    lock = lab.home / "env-zzzz-1.building"
    lock.mkdir(parents=True)
    host = subprocess.run(["uname", "-n"], capture_output=True, text=True).stdout.strip()
    (lock / "holder").write_text(f"{host} pid {dead.pid} since long ago\n")
    procs = [subprocess.Popen([this, "status"], cwd=lab.project, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) for _ in range(2)]
    for proc in procs:
        out, err = proc.communicate(timeout=30)
        assert proc.returncode == 3 and f"process {dead.pid}" in err and "rm -r" in err and "has ended" in err, err
    assert lock.is_dir() and not any(c[0] == "sync" for c in lab.uv_calls())  # neither took it over


# -- H5: a hook is never told to block --------------------------------------------------------------------------------


def test_a_hook_whose_command_exits_2_ends_with_an_empty_answer_and_exit_0(lab):
    this = lab.plugin("this", "aaaa-1")
    done, _ = lab.run(this, "hook", "stop", "--host", "claude", stdin="{}", FAKE_EXIT="2")
    assert done.returncode == 0 and done.stdout.strip().splitlines()[-1] == "{}"
    done, _ = lab.run(this, "status", FAKE_EXIT="2")  # any other command keeps its exit code
    assert done.returncode == 2
    done, _ = lab.run(this, "hook", "stop", "--host", "claude", stdin="{}", FAKE_EXIT="1")
    assert done.returncode == 1  # only the code a host reads as "block" is turned


def test_a_hook_that_cannot_find_uv_is_not_a_block_either(lab, tmp_path):
    this = lab.plugin("this", "yyyy-1")
    shutil.rmtree(lab.home / "env-yyyy-1")
    bin_dir = tools_without_flock(tmp_path)
    (bin_dir / "flock").unlink(missing_ok=True)
    env = {**lab.env, "PATH": str(bin_dir)}
    done = subprocess.run([this, "hook", "stop"], cwd=lab.project, env=env, input="{}", capture_output=True, text=True)
    assert done.returncode == 0 and done.stdout.strip() == "{}"
    # and a hook that arrives with the arguments of an older manifest is parsed by this build's launcher untouched
    done, [ran] = lab.run(lab.plugin("again", "aaaa-2"), "hook", "session-start", "--host", "codex", stdin="{}")
    assert ran["args"] == ["hook", "session-start", "--host", "codex"]


def test_a_plugin_reached_through_a_link_names_the_build_itself_not_the_link(lab, tmp_path):
    """H10: dist/<host> is a link to the current build; what a pin and the commands printed for agents hold is the
    resolved path of the build, which never changes."""
    real = lab.plugin("builds/real", "aaaa-1")
    link = tmp_path / "link-to-the-build"
    link.symlink_to(Path(real).parent.parent)
    done, [ran] = lab.run(str(link / "bin" / "rl"), "status")
    assert ran["rl"] == str(Path(real).resolve()) and "link-to-the-build" not in ran["rl"]


# -- review 1 ---------------------------------------------------------------------------------------------------------


def old_launcher(lab, name: str, build: str) -> str:
    """A plugin of 0.7.0's kind: its launcher declares no storage format (format 1)."""
    rl = lab.plugin(name, build)
    Path(rl).write_text(Path(rl).read_text().replace("records_format=2", "records_format=1"))  # (0.7.0 declared none: 1)
    return rl


def test_a_switch_under_way_is_not_forwarded_to_the_old_pin_and_no_project_environment_is_touched(lab):
    """Review 1, high 1 and medium 1: with a switch record in research/state, the command goes to no pin (the old rl
    would write records after the backup was made), and runs on the plugin's environment, which finishes the switch;
    also once the marker is written and the record is still there."""
    this, old = lab.plugin("this", "aaaa-1"), old_launcher(lab, "old", "oooo-1")
    log = lab.fake_uv()
    lab.records()  # format 1: no marker
    lab.pin(old)
    lab.own_env(engine="0.15.0")
    journal = lab.project / "research/state/switch.json"
    journal.write_text(json.dumps({"backup": "research/state/backups/x", "pin": old, "target": this,
                                   "target_build": "aaaa-1"}, indent=1, sort_keys=True))
    _, [ran] = lab.run(this, "status")  # the switch is this plugin's own: it goes on with it, here
    assert ran["rl"] == this and ran["arrived"] == "" and ran["env"] == "plugin"
    assert lab.uv_calls() == []
    lab.records(marker=2)  # the marker is written, the record is not deleted yet
    lab.pin(this)
    lab.own_env()
    _, [ran] = lab.run(this, "status")
    assert ran["env"] == "plugin" and lab.uv_calls() == []
    journal.unlink()  # finished: the project's environment serves again
    _, [ran] = lab.run(this, "status")
    assert ran["env"] == "project"


def test_init_acts_on_the_directory_it_makes_whatever_project_option_or_variable_names_another(lab, tmp_path):
    """Review 1, high 3: rl init is of --dir (else the working directory); --project and SMOOTH_RESEARCH_PROJECT are not
    what it works on, so they are not what its pin and its environment are looked up by."""
    a, b = lab.plugin("a", "aaaa-1"), lab.plugin("b", "bbbb-1")
    lab.fake_uv()
    other = tmp_path / "other"
    lab.records(marker=2, project=other)
    (other / "smooth-research.yaml").write_text("{}\n")
    lab.own_env(project=other)
    (other / "research/state/rl").write_text(b + "\n")  # the other project is switched and chose b
    lab.pin(a)  # the project the command is called from chose a (an older rl)
    for args, env in ((["init", "--project", str(lab.project), "--dir", str(other)], {}),
                      (["init", "--dir", str(other)], {"SMOOTH_RESEARCH_PROJECT": str(lab.project)})):
        done, lines = lab.run(b, *args, **env)
        assert done.returncode == 0, done.stderr
        assert lines[0]["rl"] == b and lines[0]["arrived"] == "" and lines[0]["env"] == "project"
        assert lab.uv_calls() == []  # its environment was ready for this build: nothing was changed
    # a global option before the command word is still the command init: it makes the environment of an empty directory
    fresh = tmp_path / "fresh"
    done, lines = lab.run(b, "--json", "init", "--dir", str(fresh))
    assert done.returncode == 0, done.stderr
    assert any(c[0] == "add" and str(fresh) in c for c in lab.uv_calls()) and lines[0]["env"] == "project"


def test_global_options_before_the_command_word_are_no_obstacle_to_setup_and_hooks(lab):
    this = lab.plugin("this", "aaaa-1")
    lab.fake_uv()
    done, _ = lab.run(this, "--project", str(lab.project), "setup")
    assert done.returncode == 0 and "CLI ready" in done.stdout
    done, lines = lab.run(this, "--project", str(lab.project), "hook", "stop", "--host", "claude", stdin="{}",
                          FAKE_EXIT="2")
    assert done.returncode == 0 and done.stdout.strip().splitlines()[-1] == "{}"  # a hook is never told to block


def test_the_first_hook_after_a_switch_runs_on_the_plugin_environment_while_the_project_one_is_updated(lab):
    """Review 1, high 4: the SessionStart hook of a session that was opened before the switch carries its conversation's
    id, which only the hook can note; it must not be answered with 'the environment is being updated' and dropped."""
    this = lab.plugin("this", "aaaa-1")
    log = lab.fake_uv()
    lab.records(marker=2)
    lab.pin(this)
    lab.own_env(stamped=False)  # the project's environment still has to be updated for this build
    event = json.dumps({"cwd": str(lab.project), "session_id": "host-123"})
    done, lines = lab.run(this, "hook", "session-start", "--host", "codex", stdin=event)
    assert done.returncode == 0 and where(lines) == "plugin" and lines[0]["stdin"] == event  # the hook itself ran
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not any(c[0] == "add" for c in lab.uv_calls()):
        time.sleep(0.05)
    assert any(c[0] == "add" for c in lab.uv_calls())  # and the update goes on in the background
    while time.monotonic() < deadline and not (lab.project / ".venv/.smooth-research-deps").exists():
        time.sleep(0.05)  # (it has finished when it has stamped the environment)
    # with no plugin environment either, the host gets the notice and the exit 0 it always got
    shutil.rmtree(lab.home / "env-aaaa-1")
    shutil.rmtree(lab.project / ".venv")
    lab.own_env(stamped=False)  # stale again (the update above has finished); this time the update fails
    done, lines = lab.run(this, "hook", "session-start", "--host", "codex", stdin=event, FAKE_UV_FAIL="add")
    assert done.returncode == 0 and lines == [] and "being updated" in done.stdout


def test_a_build_that_fails_is_not_marked_ready_and_setup_says_so(lab):
    """Review 1, medium 3: a failed uv sync left .ready; the next command then failed on a missing module."""
    this = lab.plugin("this", "zzzz-1")
    shutil.rmtree(lab.home / "env-zzzz-1")
    lab.fake_uv()
    done, _ = lab.run(this, "setup", FAKE_UV_FAIL="sync")
    assert done.returncode == 1 and not (lab.home / "env-zzzz-1" / ".ready").exists()
    assert "CLI ready" not in done.stdout
    done, lines = lab.run(this, "status")  # uv works now: the next command builds it
    assert done.returncode == 0 and where(lines) == "plugin" and (lab.home / "env-zzzz-1" / ".ready").exists()


def test_without_uv_a_command_that_needs_the_project_environment_updated_runs_on_the_plugin_environment(lab, tmp_path):
    this = lab.plugin("this", "aaaa-1")
    lab.records(marker=2)
    lab.pin(this)
    lab.own_env(stamped=False)
    bin_dir = tools_without_flock(tmp_path)  # no uv here (and no flock)
    done, lines = lab.run(this, "status", PATH=str(bin_dir))
    assert done.returncode == 0 and where(lines) == "plugin"
    assert "needs uv" in done.stderr and "runs on the plugin's environment" in done.stderr


def test_a_switch_under_way_goes_to_the_rl_that_started_it_from_every_launcher_and_the_path_link(lab, tmp_path):
    """Review 1 round 2, high 1: with a switch record, the pin is not the answer and the host's installed plugin is not
    either (an old one would write the records after the backup): the record's target is."""
    starter, other, old = lab.plugin("starter", "ssss-1"), lab.plugin("other", "oooo-2"), old_launcher(lab, "old", "oooo-1")
    lab.records()
    lab.pin(old)
    (lab.project / "research/state/switch.json").write_text(json.dumps(
        {"backup": "x", "pin": old, "target": starter, "target_build": "ssss-1"}, indent=1, sort_keys=True))
    _, [ran] = lab.run(other, "status")
    assert ran["rl"] == starter and ran["arrived"] == other  # forwarded to the one that goes on with it
    bin_dir = tmp_path / "bin"
    env = {"SMOOTH_RESEARCH_BIN": str(bin_dir)}
    assert lab.run(old, "setup", "--link", **env)[0].returncode == 0  # a link whose "installed plugin" is the old one
    _, [ran] = lab.run(str(bin_dir / "rl"), "status", **env)
    assert ran["rl"] == starter  # the link too: not the old plugin the host has installed


def test_the_path_a_user_writes_with_a_tilde_and_an_empty_project_option_mean_what_the_cli_means_by_them(lab, tmp_path):
    a, b = lab.plugin("a", "aaaa-1"), lab.plugin("b", "bbbb-1")
    home_project = tmp_path / "A"  # HOME is tmp_path in the lab
    lab.records(project=home_project)
    (home_project / "smooth-research.yaml").write_text("{}\n")
    (home_project / "research/state/rl").write_text(b + "\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _, [ran] = lab.run(a, "--project", "~/A", "status", cwd=elsewhere)  # not expanded by any shell: the CLI expands it
    assert ran["rl"] == b and ran["arrived"] == a  # and so the launcher found A's choice
    _, [ran] = lab.run(a, "--project=~/A", "status", cwd=elsewhere)
    assert ran["rl"] == b
    lab.pin(a)  # the project the command runs in chose a; an empty --project is no project: the working directory's is
    _, [ran] = lab.run(b, "--project=", "status")
    assert ran["rl"] == a and ran["arrived"] == b


def test_init_hook_and_usage_reach_an_older_launcher_with_the_command_word_first(lab):
    this, old = lab.plugin("this", "nnnn-1"), old_launcher(lab, "old", "oooo-1")
    lab.fake_uv()
    lab.records()
    lab.pin(old)
    for args in (["--json", "init", "--dir", str(lab.project)], ["--project", str(lab.project), "hook", "stop",
                                                                 "--host", "claude"]):
        _, [ran] = lab.run(this, *args)
        word = "init" if "init" in args else "hook"
        assert ran["rl"] == old and ran["args"][0] == word  # the old launcher reads it by its first argument
        assert sorted(ran["args"][1:]) == sorted(a for a in args if a != word)  # the rest as it was, in its own order
    _, [ran] = lab.run(this, "--json", "usage", "statusline")
    assert ran["args"][:2] == ["usage", "--json"] or ran["args"][0] == "usage"


def test_a_read_only_hook_changes_nothing_and_a_usage_statusline_is_found_behind_its_options(lab):
    this = lab.plugin("this", "aaaa-1")
    lab.fake_uv()
    lab.records(marker=2)
    lab.pin(this)
    lab.own_env(stamped=False)  # needs an update: a plain hook would start one
    done, lines = lab.run(this, "--read-only", "hook", "stop", "--host", "claude", stdin="{}")
    assert where(lines) == "plugin"
    time.sleep(0.5)
    assert lab.uv_calls() == []  # nothing was added to the project, now or in the background
    shutil.rmtree(lab.home / "env-aaaa-1")  # and with no environment at all the status line shows nothing and waits for none
    for args in (["--json", "usage", "statusline"], ["usage", "--json", "statusline"], ["usage", "statusline", "--json"]):
        done, lines = lab.run(this, *args)
        assert done.returncode == 0 and lines == [] and lab.uv_calls() == [], args


def test_a_hook_runs_on_the_other_hosts_environment_of_the_same_source_while_its_own_is_built(lab):
    """Review 1 round 2, high 4: the Claude plugin's first hook after a switch made with the Codex plugin: its own
    environment is not built, the project's needs an update; another build of the same source has a ready one."""
    claude, codex = lab.plugin("claude", "ffff-claude"), lab.plugin("codex", "ffff-codex")
    lab.fake_uv()
    shutil.rmtree(lab.home / "env-ffff-claude")  # the Claude plugin has built no environment yet
    lab.records(marker=2)
    lab.pin(codex)  # the switch was made with the other host's plugin: the same source, so not forwarded
    lab.own_env(stamped=False)
    event = json.dumps({"cwd": str(lab.project), "session_id": "conv-cross"})
    done, lines = lab.run(claude, "hook", "session-start", "--host", "claude", stdin=event)
    assert done.returncode == 0 and where(lines) == "plugin" and lines[0]["stdin"] == event  # it ran: on the Codex one's
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not (lab.home / "env-ffff-claude" / ".ready").exists():
        time.sleep(0.05)
    assert (lab.home / "env-ffff-claude" / ".ready").exists()  # and its own is being built in the background


# -- review point 1, round 3 ---------------------------------------------------------------------------------------


def test_a_switch_record_names_its_target_as_json_says_it_and_the_target_must_write_the_format_it_goes_to(lab):
    """The record is a JSON file: a target whose path has a quote or a character outside ASCII is read back as it was
    written, and a target that is an older build now (a checkout switched back to the old code) is not the rl that
    goes on with the switch."""
    odd = lab.plugin('starter "q" 版本', "ssss-1")
    other = lab.plugin("other", "oooo-2")
    lab.records()
    (lab.project / "research/state/rl").write_text(other + "\n")
    journal = lab.project / "research/state/switch.json"
    journal.write_text(json.dumps({"backup": "x", "pin": other, "target": odd, "target_build": "ssss-1", "format": 2},
                                  indent=1, sort_keys=True, ensure_ascii=False))
    _, [ran] = lab.run(other, "status")
    assert ran["rl"] == odd  # forwarded to the one that started the switch, the path as it is
    Path(odd).write_text(Path(odd).read_text().replace("records_format=2", "records_format=1"))  # now an older code
    _, [ran] = lab.run(other, "status")
    assert ran["rl"] == other and ran["arrived"] == ""  # not forwarded to it: this one goes on with the switch


def test_the_path_link_does_not_run_an_installed_plugin_that_cannot_open_the_records_it_is_for(lab, tmp_path):
    writer, old = lab.plugin("writer", "wwww-1"), old_launcher(lab, "claude-cache/smooth-research/0.5.0", "oooo-1")
    lab.records(marker=2)
    lab.env["CLAUDE_CONFIG_DIR"] = str(tmp_path / "claude")
    (tmp_path / "claude" / "plugins").mkdir(parents=True)
    (tmp_path / "claude" / "plugins" / "installed_plugins.json").write_text(json.dumps(
        {"plugins": {"smooth-research@x": [{"installPath": str(Path(old).parent.parent)}]}}))
    bin_dir = tmp_path / "bin"
    env = {"SMOOTH_RESEARCH_BIN": str(bin_dir)}
    assert lab.run(writer, "setup", "--link", **env)[0].returncode == 0
    lab.pin("/nowhere/bin/rl")  # the project's choice is gone: the link looks among the installed plugins
    _, [ran] = lab.run(str(bin_dir / "rl"), "status", **env)
    assert ran["rl"] == writer  # the installed one writes format 1 and the records are in 2: not it


def test_global_options_stay_where_they_were_when_the_older_launcher_has_no_other_place_for_them(lab):
    this, old = lab.plugin("this", "nnnn-1"), old_launcher(lab, "old", "oooo-1")
    lab.fake_uv()
    lab.records()
    lab.pin(old)
    cases = {
        ("--read-only", "usage", "statusline"): ["--read-only", "usage", "statusline"],  # read before the command only
        ("--json", "usage", "statusline"): ["usage", "statusline", "--json"],  # the cold status line is found by its words
        ("--project", str(lab.project), "hook", "--host", "claude", "stop"):
            ["hook", "stop", "--project", str(lab.project), "--host", "claude"],
    }
    for args, expected in cases.items():
        _, [ran] = lab.run(this, *args)
        assert ran["rl"] == old and ran["args"] == expected, (args, ran["args"])


def test_a_project_without_an_environment_of_its_own_gets_its_first_hook_on_the_other_hosts_environment(lab):
    """Review 1 round 3, high 4: a restored project has no pyproject.toml of its own; its first hook from the host whose
    plugin environment is not built binds the session like any other."""
    claude, codex = lab.plugin("claude", "ffff-claude"), lab.plugin("codex", "ffff-codex")
    lab.fake_uv()
    shutil.rmtree(lab.home / "env-ffff-claude")
    lab.records(marker=2)  # no lab.own_env(): no pyproject.toml, no .venv
    lab.pin(codex)
    event = json.dumps({"cwd": str(lab.project), "session_id": "conv-restored"})
    done, lines = lab.run(claude, "hook", "session-start", "--host", "claude", stdin=event)
    assert done.returncode == 0 and where(lines) == "plugin" and lines[0]["stdin"] == event
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not (lab.home / "env-ffff-claude" / ".ready").exists():
        time.sleep(0.05)
    assert (lab.home / "env-ffff-claude" / ".ready").exists()  # its own environment is being built meanwhile
    shutil.rmtree(lab.home / "env-ffff-claude")
    calls = len(lab.uv_calls())
    done, lines = lab.run(claude, "--read-only", "hook", "stop", "--host", "claude", stdin="{}")
    assert where(lines) == "plugin"
    time.sleep(0.5)
    assert len(lab.uv_calls()) == calls and not (lab.home / "env-ffff-claude").exists()  # --read-only: nothing is built


def test_a_stop_hook_where_there_is_no_project_answers_at_once_without_python_or_uv(lab, tmp_path):
    this = lab.plugin("this", "aaaa-1")
    lab.fake_uv()
    nowhere = tmp_path / "nowhere"  # no smooth-research.yaml here or above (tmp_path holds only the lab's own project)
    nowhere.mkdir()
    for event in ("stop", "user-prompt"):
        done, lines = lab.run(this, "hook", event, "--host", "claude", stdin="{}", cwd=nowhere)
        assert done.returncode == 0 and done.stdout.strip() == "{}" and lines == [], event
    assert lab.uv_calls() == []  # nothing was built either
    done, lines = lab.run(this, "hook", "stop", "--host", "claude", stdin="{}")  # in the project: it runs as before
    assert done.returncode == 0 and len(lines) == 1
    done, lines = lab.run(this, "hook", "session-start", "--host", "claude", stdin="{}", cwd=nowhere)
    assert len(lines) == 1  # a session start is not cut short: it says what it has to say
    named = lab.run(this, "--project", str(lab.project), "hook", "stop", "--host", "claude", stdin="{}", cwd=nowhere)
    assert len(named[1]) == 1  # a project named by --project is one
