"""The cleanup of what a run wrote (design 2026-12-08, 4): the manifest's cleanup, the command printed with its variables,
the record of having run it, and what the delivery, the acceptance and the checks say of it."""

import json
import os
import subprocess
from pathlib import Path

import flow
import pytest
from conftest import git
from flow import ok

from smooth_research import cleanups, manifest
from smooth_research.util import RLError

R = "researcher-T-0002"
S = "scientist-H1"
CLEAN = ARMS = flow.ARMS + "cleanup:\n  command: echo cleaning $SR_RUN_DIR $SR_ATTEMPT_ID $SR_ARM $SR_SEED\n  keep: the final checkpoint\n" \
    "  release: echo releasing $SR_RUN_DIR\n"


def start(project, rl, arms=CLEAN):
    flow.dispatched(project, rl, arms=arms)


def register(rl, arm="single", seed=0, key="a", resource=None):
    more = ["--resource", resource] if resource else []
    out = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", f"r-{arm}-{seed}-{key}", "--arm", arm,
                           "--seed", seed, "--config", json.dumps({"k": 3 if arm == "mean3" else 1}), "--minutes", 1, *more,
                           who=R)))
    return out["attempt"]


def finish(project, rl, att, arm="single", seed=0):
    """The run ended and its result is imported; returns what import-result printed."""
    wt = flow.worktree(project, "T-0002")
    out_file = wt / "research" / "work" / "T-0002" / f"{arm}-{seed}.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["python3", "sim.py", "--arm", arm, "--seed", str(seed), "--out", str(out_file)], cwd=wt / "src" / "avg", check=True)
    ok(rl("run", "record", "--attempt", att, "--state", "ended", "--outcome", "success", who=R))
    return ok(rl("run", "import-result", "--attempt", att, "--request-id", f"i-{att}", "--manifest", out_file.read_text(), who=R))


def test_a_cleanup_in_the_manifest_parses_as_a_string_or_a_mapping_and_a_malformed_one_is_refused():
    assert manifest.cleanup_of({"cleanup": "python -m e1.clean"}) == {"command": "python -m e1.clean", "keep": None, "release": None}
    got = manifest.cleanup_of({"cleanup": {"command": "c", "keep": "k", "release": "r"}})
    assert got == {"command": "c", "keep": "k", "release": "r"} and manifest.cleanup_of({}) is None
    for bad in ({"cleanup": {"keep": "k"}}, {"cleanup": {"command": ["c"]}}, {"cleanup": {"command": "c", "keep": 3}}, {"cleanup": 3}):
        with pytest.raises(RLError):
            manifest.parse("arms: [{name: a}]\n" + "cleanup: " + json.dumps(bad["cleanup"]) + "\n", "x.yaml")


def here(project, name="here"):
    """A local resource, so that attempts are placed (a run directory under the project)."""
    import yaml
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config["compute"] = {"default": name, "resources": {name: {"kind": "local", "jobs": "shell"}}}
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    git(project.project.root, "add", "-A")  # (a run is registered at a commit: the configuration is committed)
    git(project.project.root, "commit", "-qm", "compute")


def printed(text: str) -> str:
    """The subshell a local cleanup is printed as (its parentheses at column one, its lines as the manifest has them)."""
    body, inside = [], False
    for line in text.splitlines():
        if line == "(":
            inside = True
        elif line == ")":
            break
        elif inside:
            body.append(line)
    return "(\n" + "\n".join(body) + "\n)"


def run_printed(text: str) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", "-c", printed(text)], check=False, capture_output=True, text=True)


def test_the_command_printed_after_an_import_has_its_variables_set_and_runs_where_the_code_is(project, rl):
    start(project, rl)
    here(project)
    att = register(rl, resource="here")
    text = finish(project, rl, att)
    root = project.project.root
    assert f"export SR_RUN_DIR={root}/research/artifacts/{att}" in text and f"export SR_ATTEMPT_ID={att}" in text
    assert "export SR_ARM=single" in text and "export SR_SEED=0" in text and f"cd {root} || exit 1\necho cleaning" in text
    assert "it keeps: the final checkpoint" in text and f"rl run cleanup {att} --record --exit" in text
    assert text.index("cleaning") < text.index("next: ")  # the cleanup first, then the next step
    done = run_printed(text)
    assert done.returncode == 0 and done.stdout.split() == ["cleaning", f"{root}/research/artifacts/{att}", att, "single", "0"]


def test_an_attempt_the_records_placed_nowhere_says_to_set_the_run_directory_itself(project, rl):
    start(project, rl)
    att = register(rl)
    text = finish(project, rl, att)
    assert "SR_RUN_DIR=" not in text and f"rl placed {att} nowhere: set SR_RUN_DIR" in text and "cd " not in text


def test_a_run_of_a_remote_resource_is_wrapped_as_its_connection_runs_things(project, rl, tmp_path):
    from test_staging import configure
    start(project, rl)
    configure(project, tmp_path / "ws")
    att = register(rl, key="remote", resource="shared")
    with project.read() as tx:
        res = tx.require(att, "Attempt")["resource"]
    assert res["run_dir"].startswith(str(tmp_path / "ws"))
    text = finish(project, rl, att)
    assert "sh -s <<'SR_EOF'" in text and f"export SR_RUN_DIR={res['run_dir']}" in text
    assert f"cd {res['project']} || exit 1\necho cleaning" in text and "SR_EOF" in text


def test_a_recorded_cleanup_is_shown_by_the_check_and_the_result_and_a_missing_one_is_said_at_delivery_and_acceptance(project, rl):
    start(project, rl)
    here(project)
    a = register(rl, "single", key="1", resource="here")
    b = register(rl, "mean3", key="2", resource="here")
    finish(project, rl, a)
    finish(project, rl, b, "mean3")
    ok(rl("run", "cleanup", a, "--record", "--exit", "0", who=R))
    log = project.project.root / "clean.log"
    log.write_text("removed 3 files\nfreed 1.2 GB\n")
    out = ok(rl("run", "cleanup", b, "--record", "--exit", "1", "--ran", "rm -rf nothing", "--log", str(log), who=R))
    assert "recorded" in out and "exited 1" in out and "does not count" in out
    with project.read() as tx:
        first, second = tx.require(a, "Attempt")["cleanups"][0], tx.require(b, "Attempt")["cleanups"][0]
        assert tx.events("run.cleanup", a)
    assert first["for"] == "command" and first["exit"] == 0 and first["by"] == R and "ran" not in first
    assert second["ran"] == "rm -rf nothing" and "freed 1.2 GB" in second["tail"] and second["exit"] == 1
    # the failed one does not count: the delivery warns of it, a recorded success does not
    wt = flow.worktree(project, "T-0002")
    git(wt, "add", "-A")
    git(wt, "commit", "-qm", "results")
    ok(rl("evidence", "add", "--task", "T-0002", "--summary", "s", "--level", "diagnostic", "--results", "RES-0001,RES-0002", who=R))
    ok(rl("task", "test", "T-0002", who=R))
    out = ok(rl("task", "deliver", "T-0002", "--conclusion", "c (EV-0001)", "--limitations", "one seed", who=R))
    assert f"no cleanup recorded for {b}" in out and a not in out.split("no cleanup recorded for ")[1].split(":")[0]
    check = ok(rl("task", "check", "T-0002", who=S))
    assert f"{a}: cleaned by {a}'s cleanup: command at" in check and "exit 0" in check
    assert f"{b}: {b}'s cleanup was run and exited with an error, which does not count: other at" in check
    assert "(ran: rm -rf nothing)" in check and f"its design's cleanup is not recorded as done (rl run cleanup {b})" in check
    assert "the manifest keeps: the final checkpoint" in check
    assert "cleanup: " in ok(rl("show", "RES-0001"))
    out = ok(rl("task", "accept", "T-0002", who=S))
    assert f"no cleanup recorded for {b}; the command: rl run cleanup {b}" in out and f"rl run cleanup {b}" in out
    ok(rl("run", "cleanup", b, "--record", "--exit", "0", who=R))
    assert "no cleanup recorded" not in ok(rl("task", "check", "T-0002", who=S))


def test_a_design_without_a_cleanup_says_so_at_dispatch_and_a_cleanup_with_no_text_asks_for_what_was_run(project, rl):
    flow.designed(project, rl)
    ok(rl("review", "request", "T-0002", who=S))
    ok(rl("review", "answer", "RV-0001", "--verdict", "pass", "--at", flow.head(project, "T-0002")[:12], who="reviewer-RV-0001"))
    out = ok(rl("task", "dispatch", "T-0002", "--note", "both arms", who=S))
    assert "its design has no cleanup" in out
    att = register(rl)
    finish(project, rl, att)
    assert "its design has no cleanup" in ok(rl("run", "cleanup", att, who=R))
    code, _, err = rl("run", "cleanup", att, "--record", "--exit", "0", who=R)
    assert code != 0 and "--ran" in err
    ok(rl("run", "cleanup", att, "--record", "--exit", "0", "--ran", "rm -rf out", who=R))


def test_a_release_is_listed_when_the_route_ends_and_not_again_once_it_is_recorded(project, rl):
    start(project, rl)
    here(project)
    att = register(rl, resource="here")
    finish(project, rl, att)
    ok(rl("run", "cleanup", att, "--record", "--exit", "0", who=R))
    ok(rl("evidence", "add", "--task", "T-0002", "--summary", "s", "--level", "diagnostic", "--results", "RES-0001", who=R))
    git(flow.worktree(project, "T-0002"), "add", "-A")
    git(flow.worktree(project, "T-0002"), "commit", "-qm", "r")
    ok(rl("task", "test", "T-0002", who=R))
    ok(rl("task", "deliver", "T-0002", "--conclusion", "c (EV-0001)", "--limitations", "l", who=R))
    ok(rl("task", "accept", "T-0002", who=S))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "lower",
          "--supports", "EV-0001", "--did", "simulated", "--means", "helps", who=S))
    ok(rl("review", "request", "D-0003", who=S))
    ok(rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", "D-0003", who="reviewer-RV-0002"))
    final = ok(rl("decide", "--final", "D-0003", who=S))
    listing = f"1 attempt(s) kept files that nothing has released yet ({att}: the final checkpoint)"
    assert listing in final and f"rl run cleanup {att} --release" in final  # the step after the final verdict
    out = ok(rl("task", "deliver", "T-0001", "--conclusion", "averaging helps", who=S))
    assert listing in out
    shown = ok(rl("run", "cleanup", att, "--release", who=S))
    assert "echo releasing" in shown and f"export SR_ATTEMPT_ID={att}" in shown
    ok(rl("task", "accept", "T-0001", who="coordinator"))
    assert listing in ok(rl("doctor"))  # the route has ended and nobody released
    ok(rl("run", "cleanup", att, "--release", "--record", "--exit", "0", who=S))
    assert "kept files" not in ok(rl("doctor"))


def test_a_staged_source_is_not_removable_until_the_cleanup_that_runs_in_it_is_recorded(project, rl, tmp_path):
    from test_staging import configure, scripts, stage
    start(project, rl)
    configure(project, tmp_path / "ws")
    a = register(rl, key="staged", resource="shared")
    assert stage(rl, a).returncode == 0
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "success", who=R))
    handled = ok(rl("run", "handled", a, "--note", "no results", who=R))
    assert "its cleanup" not in handled and "echo cleaning" in handled and "remove it" not in handled  # the cleanup first
    text = ok(rl("compute", "steps", "--cleanup", who=R))
    assert f"in use by {a} (ended) (its cleanup is not recorded)" in text and not scripts(text)
    recorded = ok(rl("run", "cleanup", a, "--record", "--exit", "0", who=R))
    assert "remove it" in recorded  # the staged source is the next thing that can go
    assert scripts(ok(rl("compute", "steps", "--cleanup", who=R)))


def test_printing_a_cleanup_is_read_only_and_recording_it_is_not(project, rl):
    start(project, rl)
    here(project)
    att = register(rl, resource="here")
    finish(project, rl, att)
    assert "echo cleaning" in ok(rl("--read-only", "run", "cleanup", att, who=R))
    code, _, err = rl("--read-only", "run", "cleanup", att, "--record", "--exit", "0", who=R)
    assert code != 0 and "writes" in err
    code, _, err = rl("run", "cleanup", att, "--exit", "0", who=R)
    assert code != 0 and "--record" in err
    with project.read() as tx:
        assert not tx.require(att, "Attempt").get("cleanups")


def test_the_attempts_owing_a_cleanup_are_the_ones_that_ran_and_were_settled(project, rl):
    start(project, rl)
    here(project)
    ran = register(rl, "single", key="ran", resource="here")
    never = register(rl, "mean3", key="never", resource="here")
    finish(project, rl, ran)
    ok(rl("run", "record", "--attempt", never, "--state", "ended", "--outcome", "cancelled", "--note", "never started", who=R))
    ok(rl("run", "handled", never, "--note", "never submitted", who=R))
    with project.read() as tx:
        owing = [a["id"] for a in cleanups.owing(tx, [tx.require(x, "Attempt") for x in (ran, never)])]
    assert owing == [ran]


# -- code review of d8fe8d9, round 1 ---------------------------------------------------------------------------


def test_an_attempt_keeps_the_cleanup_of_the_design_it_ran_under_when_the_design_is_replaced(project, rl):
    start(project, rl)
    here(project)
    att = register(rl, resource="here")
    finish(project, rl, att)
    trial = json.loads(ok(rl("--json", "run", "register", "--task", "T-0002", "--request-id", "t1", "--trial", "--resource", "here",
                             "--minutes", 1, who=R)))["attempt"]
    ok(rl("run", "record", "--attempt", trial, "--state", "ended", "--outcome", "success", who=R))
    again = ok(rl("run", "register", "--task", "T-0002", "--request-id", "retry", "--arm", "single", "--seed", "0", "--config",
                  json.dumps({"k": 1}), "--minutes", 1, "--resource", "here", "--run", "RUN-0001", who=R))
    assert "ATT-0001-2" in again  # a retry of a run is compared as it always was: the policy is no part of its identity
    newer = flow.ARMS + "cleanup:\n  command: echo new-policy\n  keep: nothing\n"
    with project.write() as tx:  # a redispatch under a new revision: the task's sealed design is another one
        sealed = dict(tx.require("T-0002")["sealed_design"])
        sealed["manifest"] = manifest.parse(newer, "arms.yaml")
        sealed["manifest_digest"] = "another"
        tx.update("T-0002", {"sealed_design": sealed})
    for a in (att, trial):  # the evidence run and the trial both keep what they were registered under
        text = ok(rl("run", "cleanup", a, who=R))
        assert "echo cleaning" in text and "new-policy" not in text and "it keeps: the final checkpoint" in text
    # a run that did not record its policy (an older one) is not given a newer revision's
    with project.write() as tx:
        for a in (att, trial):
            tx.update(tx.require(a, "Attempt")["run_id"], {"cleanup": None})
    for a in (att, trial):
        text = ok(rl("run", "cleanup", a, who=R))
        assert "new-policy" not in text and "echo cleaning" not in text and "has no cleanup" in text


def test_a_partial_result_imported_while_the_attempt_runs_prints_no_cleanup_until_it_ends(project, rl):
    start(project, rl)
    here(project)
    att = register(rl, resource="here")
    wt = flow.worktree(project, "T-0002")
    out_file = wt / "research" / "work" / "T-0002" / "single-0.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["python3", "sim.py", "--arm", "single", "--seed", "0", "--out", str(out_file)], cwd=wt / "src" / "avg", check=True)
    ok(rl("run", "record", "--attempt", att, "--state", "running", "--source", "tool", who=R))
    partial = json.loads(out_file.read_text()) | {"status": "partial"}
    out = ok(rl("run", "import-result", "--attempt", att, "--request-id", "p1", "--manifest", json.dumps(partial), who=R))
    assert "attempt is still running" in out and "echo cleaning" not in out
    ended = ok(rl("run", "record", "--attempt", att, "--state", "ended", "--outcome", "success", who=R))
    assert "echo cleaning" in ended and f"rl run cleanup {att} --record" in ended  # the end is when it is owed


def test_a_printed_cleanup_stops_when_the_directory_cannot_be_entered_whatever_its_statements(project, rl, tmp_path):
    from test_staging import configure, scripts, sh
    marker = tmp_path / "ran-anyway"
    start(project, rl, arms=flow.ARMS + f"cleanup: 'echo first; echo second > {marker}'\n")
    configure(project, tmp_path / "ws")
    att = register(rl, key="gone", resource="shared")  # never staged: the source directory is not there
    text = finish(project, rl, att)
    [block] = scripts(text)
    done = sh(block)
    assert done.returncode == 1 and "first" not in done.stdout and not marker.exists()


def test_an_attempt_placed_nowhere_gets_no_directory_guess_and_a_release_says_the_stage_may_be_gone(project, rl, tmp_path):
    from test_staging import configure
    start(project, rl)
    att = register(rl)
    wt = flow.worktree(project, "T-0002")
    project.project.checkout = wt  # the caller works in the task's worktree: the text does not depend on it
    first = ok(rl("run", "cleanup", att, who=R))
    project.project.checkout = project.project.root
    assert first == ok(rl("run", "cleanup", att, who=R)) and "cd " not in first and "nowhere" in first
    configure(project, tmp_path / "ws")
    staged = register(rl, key="staged", resource="shared")
    finish(project, rl, staged)
    release = ok(rl("run", "cleanup", staged, "--release", who=R))
    assert "which goes once the cleanup is recorded" in release and f"rl compute steps --attempt {staged}" in release
    assert "drop the claim" in release


def test_removing_a_stage_for_one_attempt_says_what_its_unrecorded_cleanup_costs_and_still_prints_the_commands(project, rl, tmp_path):
    from test_staging import configure, scripts, stage
    start(project, rl)
    configure(project, tmp_path / "ws")
    a = register(rl, key="targeted", resource="shared")
    assert stage(rl, a).returncode == 0
    ok(rl("run", "record", "--attempt", a, "--state", "ended", "--outcome", "success", who=R))
    ok(rl("run", "handled", a, "--note", "no results", who=R))
    text = ok(rl("compute", "steps", "--cleanup", "--attempt", a, who=R))
    assert f"note: {a} (this stage's attempts) have a cleanup that is not recorded" in text and len(scripts(text)) == 2


def test_an_import_looks_only_at_the_stages_it_touched_for_owed_cleanups(project, rl, monkeypatch):
    start(project, rl, arms=flow.ARMS)  # no cleanup anywhere
    a = register(rl, key="x")
    seen = []
    real = cleanups.declared
    monkeypatch.setattr(cleanups, "declared", lambda tx, att: (seen.append(att["id"]), real(tx, att))[1])
    finish(project, rl, a)
    assert set(seen) <= {a}  # the attempts of other runs are not asked


def test_a_failed_cleanup_is_shown_as_failed_and_the_owed_line_stays(project, rl):
    start(project, rl, arms=flow.ARMS + "cleanup: 'false'\n")
    here(project)
    att = register(rl, resource="here")
    finish(project, rl, att)
    ok(rl("run", "cleanup", att, "--record", "--exit", "1", who=R))
    check = ok(rl("task", "check", "T-0002", who=S))
    assert "cleaned by" not in check and "exited with an error, which does not count" in check
    assert f"its design's cleanup is not recorded as done (rl run cleanup {att})" in check
    shown = ok(rl("show", "RES-0001"))
    assert "cleaned by" not in shown and "exited with an error" in shown


def test_the_commands_the_summaries_generate_parse_and_files_kept_without_a_release_are_listed(project, rl):
    start(project, rl, arms=flow.ARMS + "cleanup:\n  command: echo c\n  keep: the final checkpoint\n")
    here(project)
    a = register(rl, "single", key="1", resource="here")
    b = register(rl, "mean3", key="2", resource="here")
    finish(project, rl, a)
    finish(project, rl, b, "mean3")
    git(flow.worktree(project, "T-0002"), "add", "-A")
    git(flow.worktree(project, "T-0002"), "commit", "-qm", "r")
    ok(rl("evidence", "add", "--task", "T-0002", "--summary", "s", "--level", "diagnostic", "--results", "RES-0001,RES-0002", who=R))
    ok(rl("task", "test", "T-0002", who=R))
    out = ok(rl("task", "deliver", "T-0002", "--conclusion", "c (EV-0001)", "--limitations", "l", who=R))
    assert f"rl run cleanup {a},{b}" in out  # comma-separated
    assert "echo c" in ok(rl("run", "cleanup", f"{a},{b}", who=R)) and ok(rl("run", "cleanup", a, b, who=R)).count("echo c") == 2
    ok(rl("run", "cleanup", a, b, "--record", "--exit", "0", who=R))
    ok(rl("task", "accept", "T-0002", who=S))
    ok(rl("decide", "--kind", "verdict", "--targets", "H-0001", "--status", "supported", "--rationale", "lower",
          "--supports", "EV-0001", "--did", "simulated", "--means", "helps", who=S))
    ok(rl("review", "request", "D-0003", who=S))
    ok(rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", "D-0003", who="reviewer-RV-0002"))
    ok(rl("decide", "--final", "D-0003", who=S))
    ok(rl("task", "deliver", "T-0001", "--conclusion", "averaging helps", who=S))
    ok(rl("task", "accept", "T-0001", who="coordinator"))
    doctor = ok(rl("doctor"))
    assert f"2 attempt(s) kept files that nothing has released yet ({a}: the final checkpoint; {b}: the final checkpoint)" in doctor
    assert "--release --record --exit N" in doctor and "prints the manifest's release" not in doctor  # no release declared


def test_removing_one_attempts_stage_lists_the_cleanup_every_attempt_of_that_source_still_owes(project, rl, tmp_path):
    from test_staging import configure, scripts, stage
    start(project, rl)
    configure(project, tmp_path / "ws")
    a = register(rl, "single", key="1", resource="shared")
    b = register(rl, "mean3", key="2", resource="shared")
    for att in (a, b):
        assert stage(rl, att).returncode == 0
        ok(rl("run", "record", "--attempt", att, "--state", "ended", "--outcome", "success", who=R))
        ok(rl("run", "handled", att, "--note", "no results", who=R))
    ok(rl("run", "cleanup", a, "--record", "--exit", "0", who=R))
    text = ok(rl("compute", "steps", "--cleanup", "--attempt", a, who=R))
    assert f"{b} (this stage's attempts) have a cleanup that is not recorded" in text and a not in text.split("note: ")[1].split(" (")[0]
    assert len(scripts(text)) == 2  # still printed: they are the person's to run


def test_the_printed_block_is_the_manifests_text_as_it_is_so_a_heredoc_in_it_runs_whole(project, rl, tmp_path):
    from test_staging import configure, stage
    body = 'cat > "$SR_RUN_DIR/body" <<\'BODY\'\none\nBODY\nprintf done > "$SR_RUN_DIR/done"\n'
    start(project, rl, arms=flow.ARMS + "cleanup: " + json.dumps(body) + "\n")
    configure(project, tmp_path / "ws")
    att = register(rl, key="heredoc", resource="shared")
    assert stage(rl, att).returncode == 0
    with project.read() as tx:
        run_dir = tx.require(att, "Attempt")["resource"]["run_dir"]
    os.makedirs(run_dir, exist_ok=True)
    text = finish(project, rl, att)
    lines = text.splitlines()
    block = "\n".join(lines[lines.index("   sh -s <<'SR_EOF'") + 1:lines.index("SR_EOF")]) + "\n"  # pasted as printed: no stripping
    done = subprocess.run(["sh", "-s"], input=block, text=True, capture_output=True, check=False)
    assert done.returncode == 0, done.stderr
    assert Path(f"{run_dir}/body").read_text() == "one\n" and Path(f"{run_dir}/done").read_text() == "done"


def test_a_heredoc_in_the_manifest_with_the_wrappers_own_delimiter_still_runs_whole_in_the_stage(project, rl, tmp_path):
    from test_staging import configure, stage
    caller = tmp_path / "caller"
    caller.mkdir()
    (tmp_path / ".cleanup-cache").write_text("x")  # the caller's parent: what a `rm -f ../.cleanup-cache` that left the wrapper would hit
    body = 'cat > "$SR_RUN_DIR/body" <<\'SR_EOF\'\none\nSR_EOF\nrm -f ../.cleanup-cache\n'
    start(project, rl, arms=flow.ARMS + "cleanup: " + json.dumps(body) + "\n")
    configure(project, tmp_path / "ws")
    att = register(rl, key="delimiter", resource="shared")
    assert stage(rl, att).returncode == 0
    (tmp_path / "ws" / "src" / ".cleanup-cache").write_text("x")  # the stage's parent: where the command's own rm goes
    with project.read() as tx:
        run_dir = tx.require(att, "Attempt")["resource"]["run_dir"]
    os.makedirs(run_dir, exist_ok=True)
    text = finish(project, rl, att)
    assert "sh -s <<'SR_EOF_'" in text and "\nSR_EOF_" in text  # a delimiter the command does not hold
    lines = text.splitlines()
    block = "\n".join(lines[lines.index("   sh -s <<'SR_EOF_'") + 1:lines.index("SR_EOF_")]) + "\n"
    done = subprocess.run(["sh", "-s"], input=block, text=True, capture_output=True, check=False, cwd=caller)
    assert done.returncode == 0, done.stderr
    assert Path(f"{run_dir}/body").read_text() == "one\n" and (tmp_path / ".cleanup-cache").exists()
    assert not (tmp_path / "ws" / "src" / ".cleanup-cache").exists()  # it ran in the stage, not in the caller's directory


def test_two_resources_that_name_one_shared_filesystem_share_a_stage_and_it_waits_for_either_cleanup(project, rl, tmp_path):
    import yaml
    from test_staging import configure, scripts, stage
    start(project, rl)
    configure(project, tmp_path / "ws", host="login-a")
    path = project.project.root / "smooth-research.yaml"
    config = yaml.safe_load(path.read_text())
    config["compute"]["resources"]["other"] = {**config["compute"]["resources"]["shared"], "host": "login-b"}
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    a = register(rl, "single", key="1", resource="shared")
    b = register(rl, "mean3", key="2", resource="other")
    for att in (a, b):
        assert stage(rl, att).returncode == 0
        ok(rl("run", "record", "--attempt", att, "--state", "ended", "--outcome", "success", who=R))
        ok(rl("run", "handled", att, "--note", "no results", who=R))
    first = ok(rl("run", "cleanup", a, "--record", "--exit", "0", who=R))
    assert scripts(first) == []  # the stage is still used by b's unrecorded cleanup, whatever the host label says
    listing = ok(rl("compute", "steps", "--cleanup", who=R))
    assert "0 removable" in listing and f"in use by {b}" in listing and "(its cleanup is not recorded)" in listing
    assert len(scripts(ok(rl("run", "cleanup", b, "--record", "--exit", "0", who=R)))) == 1
    assert "1 removable" in ok(rl("compute", "steps", "--cleanup", who=R))


def test_a_stage_is_one_place_by_how_it_is_reached_and_a_local_connection_has_no_other_host():
    from smooth_research import compute
    assert compute._reach({"connect": "local", "host": "login-a"}) == compute._reach({"connect": "local", "host": "login-b"})
    assert compute._reach({"connect": "ssh", "host": "login-a"}) != compute._reach({"connect": "ssh", "host": "login-b"})
    assert compute._reach({"connect": "pi-env-mcp"}) == compute._reach({"connect": "pi-env-mcp", "server": "pi-env-mcp"})


def test_a_cleanup_printed_after_the_checkout_it_names_is_gone_says_to_run_it_from_another_checkout(project, rl, monkeypatch):
    start(project, rl)
    here(project)
    wt = flow.worktree(project, "T-0002")
    monkeypatch.chdir(wt)  # registered from the task's checkout, which acceptance removes before the route's release
    att = register(rl, resource="here")
    monkeypatch.chdir(project.project.root)
    with project.read() as tx:
        placed = tx.require(att, "Attempt")["resource"]
    code = placed.get("project") or placed.get("checkout")
    assert code == str(wt) and "is gone" not in ok(rl("run", "cleanup", att, who=R))
    finish(project, rl, att)
    git(project.project.root, "worktree", "remove", "--force", str(wt))
    text = ok(rl("run", "cleanup", att, "--release", who=R))
    assert f"{code} is gone" in text and "run it from a checkout of the code instead, with the same SR_RUN_DIR" in text
    assert f"cd {code} || exit 1" in text  # (the block still stops there: the person changes the line)


def test_the_route_summary_names_every_attempt_that_kept_files_whatever_their_number(monkeypatch):
    atts = [{"id": f"ATT-000{i}-1", "run_id": f"RUN-000{i}"} for i in range(1, 8)]
    monkeypatch.setattr(cleanups, "release_owed", lambda tx, attempts: attempts)
    monkeypatch.setattr(cleanups, "declared", lambda tx, att: {"command": "echo c", "keep": "the checkpoint"})
    [line] = cleanups.release_lines(None, atts)
    assert "7 attempt(s) kept files" in line
    assert all(a["id"] in line for a in atts) and "also ATT-0006-1,ATT-0007-1" in line  # five with their text, the rest by id
