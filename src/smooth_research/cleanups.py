"""What a run's own code does with the outputs it wrote (design 2026-12-08, 4).

The experiment manifest's `cleanup` names the command that deletes a run's outputs; the code that wrote them brings that
deletion. rl prints the command for an attempt with its variables set and where to run it, and records that it was run
(Attempt.cleanups). rl itself deletes nothing and refuses nothing: a cleanup that was not recorded is a line in the
delivery and the acceptance, and in rl doctor, for whoever decides.

A recorded cleanup is {at, by, for: command|release, exit, ran, tail}. `ran` is there only when what was run is not
the manifest's text for that call (it then shows as "other"). One that exited with a code other than 0 is recorded and
does not count as the cleanup of the attempt."""

from __future__ import annotations

import shlex
from pathlib import Path

from . import manifest
from .research import task_design
from .roles import Actor, need
from .store import Store, Tx
from .util import RLError, now_utc

CALLS = ("command", "release")


def declared(tx: Tx, att: dict) -> dict | None:
    """The cleanup an attempt's run was designed with ({command, keep, release}); None when there is none (a test job has
    none). A run keeps the cleanup of the design it was registered under (Run.cleanup: a later revision does not change what
    its outputs are for); an older run reads the task's sealed design, as long as that is still the manifest it recorded
    (spec.design); one with no record of either is not given a newer revision's."""
    run = tx.get(att["run_id"], "Run")
    if not run or run.get("purpose"):
        return None
    if run.get("cleanup") is not None:
        return run["cleanup"].get("cleanup")
    design = (run.get("spec") or {}).get("design") or {}

    def read():
        try:
            exp = task_design(tx, run["task_id"])
            if not design.get("manifest_digest") or (exp or {}).get("manifest_digest") != design["manifest_digest"]:
                return None  # no record of the design it ran under, or it was replaced: another revision's cleanup is not its
            return declared_in(exp)
        except RLError:
            return None
    return tx.memo(f"cleanup of {run['task_id']} for {design.get('manifest_digest')}", read)


def snapshot(exp: dict | None) -> dict:
    """What a run registered under this design keeps of its cleanup (Run.cleanup)."""
    return {"design": (exp or {}).get("manifest_digest"), "cleanup": declared_in(exp)}


def declared_in(exp: dict | None) -> dict | None:
    """The cleanup of an experiment's manifest (a draft's too); None when there is none or it cannot be read."""
    try:
        return manifest.cleanup_of((exp or {}).get("manifest") or {})
    except RLError:
        return None


def kind(entry: dict) -> str:
    """How a record shows: command, release, or other (what was run is not the manifest's text)."""
    return "other" if entry.get("ran") else entry["for"]


def entries(att: dict, call: str | None = None, ok_only: bool = False) -> list[dict]:
    return [c for c in att.get("cleanups") or [] if (call is None or c.get("for") == call)
            and (not ok_only or c.get("exit") == 0)]


def wrote(att: dict) -> bool:
    """The attempt ran (it was seen running, or ended with an outcome or a result): there may be outputs. One that was
    never submitted is not a cleanup's business."""
    return bool(att.get("started_at") or att["outcome"] in ("success", "failed") or att["result_status"] != "absent")


def owes(tx: Tx, att: dict) -> bool:
    """The attempt ran, its design has a cleanup, and no run of its command with exit 0 is recorded."""
    return wrote(att) and bool(declared(tx, att)) and not entries(att, "command", True)


def owed(tx: Tx, atts: list[dict]) -> set[str]:
    """Of these attempts (a staged source's, a delivery's), the ones that owe their cleanup."""
    return {a["id"] for a in atts if owes(tx, a)}


def owing(tx: Tx, atts: list[dict]) -> list[dict]:
    """The attempts of atts that are settled (their end disposed of) and still owe their cleanup."""
    from . import compute
    from .runs import settled
    todo = [a for a in atts if owes(tx, a)]
    if not todo:
        return []
    recorded, runs = compute._recorded_tests(tx), compute._runs(tx)
    return [a for a in todo if settled(a, recorded, runs.get(a["run_id"]))]


def release_owed(tx: Tx, atts: list[dict]) -> list[dict]:
    """The attempts of atts whose cleanup keeps files (keep), cleaned by its command, with no release recorded."""
    return [a for a in atts if (declared(tx, a) or {}).get("keep") and entries(a, "command", True)
            and not entries(a, "release", True)]


# -- the command, with its variables ---------------------------------------------------------------------------


def variables(project, att: dict, run: dict) -> list[tuple[str, str | None]]:
    """(name, value) of what a cleanup command sees; SR_RUN_DIR is None when rl planned no run directory for the attempt."""
    res = att.get("resource") or {}
    run_dir = res.get("run_dir")
    if run_dir and not str(run_dir).startswith("/") and res.get("kind") != "remote":
        run_dir = str(project.root / run_dir)  # (this machine's layout: under the project)
    return [("SR_RUN_DIR", run_dir or None), ("SR_ATTEMPT_ID", att["id"]),
            ("SR_ARM", "" if run.get("arm") is None else str(run["arm"])),
            ("SR_SEED", "" if run.get("seed") is None else str(run["seed"]))]


def script(project, att: dict, run: dict, text: str) -> list[str]:
    """The lines of one subshell: the variables exported, the code's directory entered when the records place the attempt
    (the command text, whatever its statements, never runs anywhere else when that fails), then the command text as it is.
    An attempt placed nowhere has no directory the records know: it runs where it is started."""
    res = att.get("resource") or {}
    code = res.get("project") or res.get("checkout")
    lines = [f"export {name}={shlex.quote(value)}" for name, value in variables(project, att, run) if value is not None]
    return [*lines, *([f"cd {shlex.quote(str(code))} || exit 1"] if code else []), text]


def command_lines(project, tx: Tx, att: dict, release: bool = False) -> list[str]:
    """What to run for an attempt's cleanup, and where: the printed command of the manifest (command, or release), the
    files it keeps, or why there is nothing to print."""
    from . import compute
    run = tx.require(att["run_id"], "Run")
    d = declared(tx, att)
    call = "release" if release else "command"
    what = f"{att['id']} ({run.get('arm') or 'no arm'}{'' if run.get('seed') is None else f' seed {run['seed']}'})"
    if not d:
        return [(f"{what}: its design has no cleanup (the dispatch note says what to do with its outputs; whatever you "
                 f"run, record it: rl run cleanup {att['id']} --record --exit N --ran \"<what you ran>\")")]
    if not d.get(call):
        return [f"{what}: the manifest's cleanup has no {call}" + (f" (it keeps: {d['keep']})" if d.get("keep") else "")]
    res = att.get("resource") or {}
    body = script(project, att, run, d[call])
    unplaced = not res
    missing = (f"\n   rl placed {att['id']} nowhere: set SR_RUN_DIR to where its outputs are, and run this in the checkout "
               "the run used") if unplaced else ""
    keeps = f"\n   it keeps: {d['keep']}" if d.get("keep") and not release else ""
    code = res.get("project") or res.get("checkout")
    if code and res.get("layout") not in ("worktree", "snapshot") and not Path(str(code)).is_dir() \
            and (res.get("kind") != "remote" or res.get("connect") == "local"):  # (a staged source has its own note, above)
        keeps += (f"\n   {code} is gone (a task's checkout goes when the task is accepted): run it from a checkout of the "
                  f"code instead, with the same SR_RUN_DIR (change the cd line)")
    if release and res.get("layout") in ("worktree", "snapshot") and res.get("source"):
        keeps += (f"\n   its code is the staged source {res['source']}, which goes once the cleanup is recorded: if it is "
                  f"gone, stage it again (the first script of rl compute steps --attempt {att['id']}, only that one: it "
                  "does not start the job again) and, when the release has run, drop the claim that script made (it prints "
                  "the command), or run the release from a checkout of the code, with the same SR_RUN_DIR")
    if res.get("kind") == "remote":
        recorded = compute._recorded_resource(res) if res.get("connect") else None
        placed = recorded or compute.placed_resource(project, res)[0]
        if placed is not None:
            return [f"{what}: run on {res.get('host') or res.get('name')} ({call}):\n"
                    + compute._remote(placed, "\n".join(body), literal=True) + missing + keeps]
    return [f"{what}: run on this machine ({call}):\n(\n" + "\n".join(body) + "\n)" + missing + keeps]


def after_import(project, tx: Tx, attempts: list[str]) -> list[str]:
    """The cleanup command lines for these attempts that have ended and whose design has a cleanup that is not recorded
    yet (printed after an import or `handled`: the one who ran them runs the cleanup now; one still running, whose
    partial result was imported, gets it when its end is recorded: progress._after_run)."""
    out: list[str] = []
    for a in attempts:
        att = tx.get(a, "Attempt")
        if att and att["execution_state"] == "ended" and owes(tx, att):
            out += command_lines(project, tx, att)
            out.append(f"   then record it: rl run cleanup {a} --record --exit <its exit code> [--ran \"<what you "
                       "ran, if not this>\"] [--log <file>]")
    return out


# -- the record ---------------------------------------------------------------------------------------------------


def show(store: Store, attempts: list[str], release: bool = False) -> dict:
    """rl run cleanup ATT-x [ATT-y..] [--release]: what to run for each attempt (read-only)."""
    with store.read() as tx:
        atts = [tx.require(a, "Attempt") for a in attempts]
        lines = [x for att in atts for x in command_lines(store.project, tx, att, release)]
        for att in atts:
            done = entries(att)
            if done:
                lines.append(f"{att['id']} already has: " + "; ".join(describe(c) for c in done))
    return {"attempts": attempts, "summary": "\n".join(lines)}


def describe(entry: dict) -> str:
    """One recorded cleanup, as the displays say it."""
    text = (f"{kind(entry)} at {(entry.get('at') or '')[:16]} by {entry.get('by')}, exit {entry.get('exit')}"
            + (f" (ran: {entry['ran']})" if entry.get("ran") else ""))
    return text + (f", output ends: {entry['tail']}" if entry.get("tail") else "")


def record(store: Store, actor: Actor, attempts: list[str], release: bool, code: int | None, ran: str | None = None,
           log: str | None = None) -> dict:
    """rl run cleanup ATT-x [..] --record --exit N [--release] [--ran ".."] [--log FILE]: that the cleanup was run, as it
    was run (design 2026-12-08, 4.4). What the manifest does not say is said with --ran."""
    need(actor, "researcher", "scientist", "reviewer", what="recording a cleanup")
    if code is None:
        raise RLError("INVALID", "--record needs --exit <the exit code of what you ran>")
    from . import compute
    from .tasks import absolute_log, log_seen
    located = absolute_log(log)
    tail = None
    if located and located[1]:
        tail = log_seen(located[0]).get("log_tail")
    call = "release" if release else "command"
    said = (ran or "").strip()
    with store.write() as tx:
        stamp = now_utc()
        for a in attempts:
            att = tx.require(a, "Attempt")
            text = (declared(tx, att) or {}).get(call)
            if not text and not said:
                raise RLError("INVALID", f"{a}'s design has no cleanup {call}: say what you ran with --ran \"..\"")
            entry = {"at": stamp, "by": actor.name, "for": call, "exit": int(code)}
            if said and said != text:
                entry["ran"] = said[:500]
            if tail:
                entry["tail"] = tail[-300:]
            tx.update(a, {"cleanups": [*(att.get("cleanups") or []), entry]})
            tx.event("run.cleanup", a, f"{kind(entry)} exit {code}" + (f": {entry['ran'][:120]}" if entry.get("ran") else ""))
        tidy = compute.cleanup_hint(tx, store.project, attempts) if not release else []
    failed = ("; it exited " + str(code) + ", so it does not count as the cleanup of " + ", ".join(attempts)
              + ": look at its output, fix it and run it again, then record that") if code != 0 else ""
    return {"attempts": attempts, "summary": f"recorded the {call} cleanup of {', '.join(attempts)} (exit {code}){failed}"
            + "".join(f"\n{t}" for t in tidy)}


# -- where it is shown --------------------------------------------------------------------------------------------


def artifact_note(att: dict, d: dict | None) -> str:
    """What the check and the result show of an attempt's cleanups: the ones that succeeded (the outputs were deleted on
    purpose), the ones that exited with another code (not counted), and what the manifest says it keeps."""
    done, failed = entries(att, ok_only=True), [c for c in entries(att) if c.get("exit") != 0]
    if not done and not failed:
        return ""
    parts = []
    if done:
        parts.append(f"cleaned by {att['id']}'s cleanup: " + "; ".join(describe(c) for c in done[-3:]))
    if failed:
        parts.append(f"{att['id']}'s cleanup was run and exited with an error, which does not count: "
                     + "; ".join(describe(c) for c in failed[-3:]))
    if done and d and d.get("keep") and not entries(att, "release", True):
        parts.append(f"the manifest keeps: {d['keep']}")
    return "; ".join(parts)


def owed_lines(project, tx: Tx, atts: list[dict], accept: bool = False) -> list[str]:
    """The attempts of a delivery whose cleanup was not recorded (a warning to the one delivering; listed with the
    command to the one accepting)."""
    todo = owing(tx, atts)
    if not todo:
        return []
    ids = ",".join(a["id"] for a in todo)
    if not accept:
        return [(f"no cleanup recorded for {ids}: its design's cleanup deletes its outputs (rl run cleanup {ids} prints it; "
                 "record it with --record); or say in the delivery why the outputs are kept")]
    return [f"no cleanup recorded for {ids}; the command: rl run cleanup {ids}"]


def release_lines(tx: Tx, atts: list[dict]) -> list[str]:
    """What a route's end owes: the files its cleanups kept (keep), for the attempts that have no release recorded, with
    the command for those whose manifest has one."""
    todo = release_owed(tx, atts)
    if not todo:
        return []
    keeps = "; ".join(f"{a['id']}: {declared(tx, a)['keep']}" for a in todo[:5])
    if len(todo) > 5:
        keeps += "; also " + ",".join(a["id"] for a in todo[5:])  # (every attempt is named, its keep text is in its design)
    ids = ",".join(a["id"] for a in todo if declared(tx, a).get("release"))
    how = (f"rl run cleanup {ids} --release prints the manifest's release; " if ids else "") + \
        "record what you did: rl run cleanup <ids> --release --record --exit N [--ran \"..\"]"
    return [(f"{len(todo)} attempt(s) kept files that nothing has released yet ({keeps}): when nothing uses them, release "
             f"them ({how}); files a later route needs stay: say for whom in the delivery")]


def attempts_of(tx: Tx, task_ids: list[str]) -> list[dict]:
    """The attempts of the runs of these tasks."""
    want = set(task_ids)
    runs = [r for r in tx.all("Run") if r["task_id"] in want]
    return [a for r in runs for a in tx.all("Attempt", run_id=r["id"])]


def family(tx: Tx, tid: str) -> list[str]:
    """A task and everything under it (part_of, any depth): a route's own task and the tasks that ran its experiments."""
    seen: list[str] = []
    todo = [tid]
    while todo:
        t = todo.pop()
        if t not in seen:
            seen.append(t)
            todo += [e["id"] for e in tx.inc(t, "part_of")]
    return seen
