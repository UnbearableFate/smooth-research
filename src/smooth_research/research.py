"""Project setup and the scientific graph: hypotheses, experiments, evidence, decisions and relations (design ch. 10).

Decisions are the only way a hypothesis changes state. A verdict (supported, challenged, inconclusive) or a stop
(paused, retired) starts as a draft and becomes final with `rl decide --final`, normally after a passing conclusion
review of that draft (reviews.py); a route decision (why these hypotheses, why a new experiment, how an answer is
followed) and a phase conclusion are final at once and change no hypothesis.

What is refused here is only what cannot be recorded or would be recorded falsely (design 2026-11-27, 5.1):
unknown or mistyped ids, missing defining parameters, files that do not exist, a decided hypothesis's statement, a
verdict reviewed for another revision of its hypothesis. The rest of the process (who writes what, whether a
conclusion was reviewed, what evidence a verdict cites, which runs evidence cites) is followed with a flag on the
record (flags.py).
"""

from __future__ import annotations

import re

from dataclasses import replace
from pathlib import Path

from . import documents, gitops, labels, roles
from .flags import Flags
from .project import (CONFIG_NAME, MODEL_LISTS, RESEARCH_DIRS, Project, load_config, model_entries,
                      write_default_config)
from .roles import Actor, need
from .schema import ENUMS, LINKABLE, RELATIONS, TASK_DONE
from .store import Store, Tx, _sort_key, label_of
from .upgrade import environment
from .util import RLError, atomic_write, digest_file, now_utc

DEFAULT_PYTHON = "3.13"  # of the project's environment; bin/rl makes it before init (rl init --python)
VERDICTS = ("supported", "challenged", "inconclusive")
STOPS = ("paused", "retired")
STAGE = "stage"  # Hypothesis.kind of a step of a route (design 2026-12-07, 2); a route is any other kind (main, competing, none)
HYPOTHESIS_KINDS = ("main", "competing", STAGE)
GITIGNORE = ("# the database and raw run artifacts stay out of git; sealed documents are kept\nstate/\n"
             "artifacts/\n")


# -- project --------------------------------------------------------------------------------------------------


def ensure_layout(project: Project, skip: list[Path] = ()) -> list[str]:
    """The fixed directories and starter files, created where missing (nothing existing is changed)."""
    made = []

    def write(path: Path, text: str) -> None:
        if not path.exists() and path not in skip:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            made.append(project.rel(path))

    for path in [project.code_root, project.docs_root / "explanations"] + \
            [project.research_root / name for name in RESEARCH_DIRS]:
        if not path.is_dir():
            path.mkdir(parents=True, exist_ok=True)
            made.append(project.rel(path) + "/")
    write(project.research_root / ".gitignore", GITIGNORE)
    write(project.docs_root / ".gitignore", "# drawn by rl view (and the optional observer, rl watch), not tracked\nresearch.html\n")
    write(project.code_root / ".gitignore", "__pycache__/\n*.py[cod]\n")
    return made


def init_config(root: Path) -> dict:
    """rl init (design 2026-11-28, 3.1): the default configuration, for the user to look over before rl start. bin/rl
    has already made the directory a uv project with rl's dependencies. Nothing else is made: no records yet."""
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    existed = (root / CONFIG_NAME).is_file()
    write_default_config(root)
    project = Project(root, load_config(root))
    env_line, _ = environment(project)
    started = project.db_path.exists()
    models = [f"  {role}: {', '.join(model_entries(project.config, role))}" for role in MODEL_LISTS]
    compute = project.config.get("compute") or {}
    lines = [f"{'configuration kept' if existed else 'wrote the default configuration'}: {root / CONFIG_NAME}",
             env_line, "models (the first usable entry of each list is used; tree: the tree builder):",
             *models, f"compute: {', '.join(f'{k}={v}' for k, v in compute.items() if not isinstance(v, (dict, list)))}"
             if isinstance(compute, dict) else "compute: (not a mapping)"]
    nxt = (["rl resume: the project has started already"] if started else
           [f"look over {CONFIG_NAME} (models per role, compute), then: rl start --plan <plan.md> [--prompt "
            "\"<your request for the tree builder>\"]",
            "rl start commits the whole working tree: keep large data out of it or in .gitignore first"])
    return {"project": str(root), "config": str(root / CONFIG_NAME), "started": started,
            "warnings": project.warnings, "summary": "\n".join(lines), "next": nxt}


def set_title(root: Path, title: str) -> str | None:
    """rl start --title: the project's name on the research page, kept in the configuration as its `title` key (design
    12-01, H9). The top-level `title` entry (all the lines of its value: a folded or block scalar goes on over several)
    is replaced, else one is added before a document end marker or at the end; the rest of the file (its comments too)
    stays. What is written is checked first: read back, the configuration must be what it was with the title set, and
    when it is not (or the file cannot be read as it is) nothing is written and the answer says so: the research starts
    all the same, and the title is for the user to set (review point 5). None when the title is set."""
    import json
    import re

    import yaml
    path = root / CONFIG_NAME
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    here = f"the title was not set in {CONFIG_NAME}"
    try:
        before = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        return f"{here}: the file cannot be read as it is ({' '.join(str(exc).split())[:150]}); set `title:` by hand"
    if not isinstance(before, dict):
        return f"{here}: it is not a mapping; set `title:` by hand"
    line = f"title: {json.dumps(title, ensure_ascii=False)}"
    lines = text.split("\n")
    first = next((i for i, x in enumerate(lines) if re.match(r"title\s*:", x)), None)
    if first is not None:
        last = first + 1  # the lines of its value: indented, or empty, up to the next entry, comment or marker
        while last < len(lines) and (lines[last] == "" or lines[last][:1] in (" ", "\t")):
            last += 1
        while last > first + 1 and lines[last - 1] == "":
            last -= 1
        new = lines[:first] + [line] + lines[last:]
    else:
        end = next((i for i, x in enumerate(lines) if re.fullmatch(r"\.\.\.\s*", x)), None)
        if end is not None:
            new = lines[:end] + [line] + lines[end:]
        else:
            body = text.rstrip("\n")
            new = ([*body.split("\n"), line] if body else [line]) + [""]
    candidate = "\n".join(new)
    try:
        after = yaml.safe_load(candidate) or {}
    except yaml.YAMLError:
        after = None
    if after != {**before, "title": title}:
        return f"{here}: the file could not be changed safely; set `title:` by hand"
    atomic_write(path, candidate.encode("utf-8"), shared=True)
    return None


def start_project(project: Project, plan: str | None = None, title: str | None = None) -> dict:
    """rl start (design 2026-11-28, 3.2): the fixed directories, the records, and the plan sealed as docs/plan.md.
    A new project starts from its plan; a started one keeps the plan it holds (a different one is refused)."""
    root = project.root
    ensure_layout(project)
    title_warning = None
    if title and title.strip() and project.config.get("title") != title.strip():  # asked for: kept in the configuration
        title_warning = set_title(root, title.strip())
        if title_warning is None:
            project.config["title"] = title.strip()
    created = not project.db_path.exists()
    if created and not plan:
        raise RLError("INVALID", "a new project starts from its plan: rl start --plan <plan.md>")
    prep = None
    if plan:
        source = Path(plan).expanduser().resolve()
        if not source.is_file():
            raise RLError("NOT_FOUND", f"plan not found: {plan}")
        try:
            source.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise RLError("INVALID", f"the plan {plan} is not UTF-8 text: {exc}") from exc
    if created:
        try:
            Store.create(project, title)
        except RLError as exc:
            if exc.code != "CONFLICT":
                raise
            created = False  # another start made the records first: this one goes on with them (the plan check below)
    env_line, _ = environment(project)
    store = Store(project, "coordinator")
    if plan:
        snapshot = project.plan_path
        with store.read() as tx:
            sealed = tx.meta().get("plan_ref")
            sealed_digest = tx.require(sealed, "DocRevision")["digest"] if sealed else None
        held = sealed_digest or (digest_file(snapshot) if snapshot.exists() and snapshot.resolve() != source else None)
        if held and held != digest_file(source):
            raise RLError("CONFLICT", f"the project already holds a different plan ({sealed or 'not sealed'}); a new "
                                      "direction comes as another document: rl tree prompt --from <document>")
        # sealed from this call's own file, as docs/plan.md: the call that registers the plan, under the lock, is the one
        # that writes the visible snapshot, and what it writes is the object it sealed (a start that is refused, or that
        # lost the race to another plan, leaves the plan as it is)
        prep = replace(documents.prepare(project, source, "plan"), source_path=project.rel(snapshot))
    with store.write() as tx:
        held = tx.meta().get("plan_ref")  # the project may hold a plan by now (another start made the records meanwhile)
        if prep and held:
            sealed = tx.require(held, "DocRevision")["digest"]
            if sealed != prep.digest:
                raise RLError("CONFLICT", f"the project already holds a different plan ({held}); a new direction comes "
                                          "as another document: rl tree prompt --from <document>")
        plan_ref = held if prep and held else documents.register(tx, prep, documents.PROJECT) if prep else \
            tx.meta().get("plan_ref")
        if prep and not held:
            tx.set_meta(plan_ref=plan_ref, plan_source=str(Path(plan).expanduser().resolve()))
            if project.plan_path.resolve() != source:
                atomic_write(project.plan_path, project.abs(prep.object_path).read_bytes(), shared=True)
        tx.event("project.init" if created else "project.reinit", None, f"plan {plan_ref}; {env_line}")
    warn = [] if not plan or str(plan).lower().endswith((".md", ".markdown")) else \
        [f"{plan} is not a Markdown file: it was sealed as it is"]
    warn += [title_warning] if title_warning else []
    return {"project": str(root), "created": created, "plan_ref": plan_ref, "warnings": project.warnings + warn,
            "summary": (f"{'started' if created else 'already started'} {root}"
                        + (f"; plan {plan_ref} ({project.rel(project.plan_path)})" if plan_ref else "; no plan yet")
                        + f"\n{env_line}")}


def init_project(root: Path, plan: str | None = None, title: str | None = None) -> dict:
    """The configuration and the records in one step, without opening any session (tests, and projects made by an
    older plugin)."""
    init_config(root)
    return start_project(Project(root.resolve(), load_config(root.resolve())), plan, title)


def _flags(actor: Actor | None, *roles: str, what: str) -> Flags:
    """The flags one command collects, with a role flag when the caller is not of the roles the process names; only a
    command without any session identity is refused (roles.need)."""
    fl = Flags(actor.name if actor else "?")
    need(actor, *roles, what=what, flags=fl)
    return fl


def _result(rid: str | None, summary: str, fl: Flags | None = None, **more) -> dict:
    out = {"id": rid, "summary": summary, **{k: v for k, v in more.items() if v}}
    if fl:
        out["flags"] = fl.items
    return out


def _task_of(tx: Tx, actor: Actor) -> dict | None:
    """The task the calling session is on (scientist-H1: the hypothesis task testing H1; researcher-T-x: T-x)."""
    return roles.task_of(tx, actor)


# -- hypotheses -----------------------------------------------------------------------------------------------


def add_hypothesis(store: Store, actor: Actor, title: str, statement: str, purpose: str, scope: str | None = None,
                   source: str | None = None, parent: str | None = None, assumes: list[str] = (),
                   cost: str | None = None, candidate: bool = False, motivated_by: list[str] = (),
                   tier: str | None = None, reason: str | None = None, kind: str | None = None) -> dict:
    """One hypothesis: the coordinator adds one (the initial tree comes through rl tree record, 7.2), or a scientist
    proposes one: a question a verdict raised (7.3). Either is a candidate the coordinator schedules as a route of its
    own. No task is needed. The primary parent edge places it in the tree; ASSUMES edges name its premises (4.7). The
    reason goes into the event. Composite hypotheses are no longer made (the field stays for older records).

    kind stage (design 2026-12-07, 2): a step of the route its parent belongs to, added by that route's scientist (or
    the coordinator) while it tests the route. Its statement is the step's gate; it is active at once, whoever adds
    it, takes no tier (the route's budget covers it) and tells nobody; it hangs under the route or under another stage
    of the same route, so --parent is needed."""
    fl = _flags(actor, "coordinator", "scientist", what="adding a hypothesis")
    if not (purpose or "").strip():
        raise RLError("INVALID", "a hypothesis needs --purpose: one sentence on what testing it answers (the "
                                 "research page shows it)")
    if kind is not None and kind not in HYPOTHESIS_KINDS:
        raise RLError("INVALID", f"--kind is one of {', '.join(HYPOTHESIS_KINDS)}, not {kind!r}")
    stage = kind == STAGE
    if stage and not parent:
        raise RLError("INVALID", "a stage hangs under its route or the stage it follows: --parent H-x")
    _tier(tier)
    warnings = []
    if stage and tier:
        warnings.append("stages take no tier: the route's budget covers them (the tier was not recorded)")
        tier = None
    with store.write() as tx:
        task = _task_of(tx, actor)
        if parent:
            tx.require(parent, "Hypothesis")
        for ref in list(assumes):
            tx.require(ref, "Hypothesis")
        for ref in list(motivated_by):
            tx.require(ref, "Paper", "Decision")
        label = labels.for_hypothesis(tx, [parent] if parent else [], parent)
        hid = tx.next_id("Hypothesis")
        # the coordinator's (and an old tree task's) hypotheses are to be tested; a scientist's is a proposal; a stage
        # is its route's own step, tested at once
        active = stage or (not candidate and (actor.role == "coordinator" or (task or {}).get("kind") == "tree"))
        tx.create("Hypothesis", {"id": hid, "label": label, "title": title, "statement": statement, "scope": scope,
                                 "source": source, "purpose": purpose.strip(), "evidence_status": "untested",
                                 "disposition": "active" if active else "candidate", "revision": 1, "cost": cost,
                                 "tier": tier, "origin": task["id"] if task else None, "kind": kind})
        if parent:
            tx.link("derived_from", hid, parent, primary=True)
        for premise in assumes:
            tx.link("assumes", hid, premise)
        for m in motivated_by:
            tx.link("motivated_by", hid, m)
        route = route_of(tx, hid) if stage else None
        of = f"stage of route {labels.name(tx.require(route))} ({route})" if route else "stage"
        fl.write(tx, hid)
        tx.event("hypothesis.added", hid, f"{label}: {title}" + (f" ({of})" if stage else "")
                 + (f" (tier {tier})" if tier else "") + (f"; why: {reason.strip()}" if (reason or "").strip() else ""))
    return _result(hid, f"{label} ({hid}) {'active' if active else 'candidate'}: {title}"
                   + (f" · {of}" if stage else f" · tier {tier or 'undecided'}"), fl, label=label, warnings=warnings)


def _tier(tier: str | None) -> None:
    if tier is not None and tier not in ENUMS["tier"]:
        raise RLError("INVALID", f"--tier is one of {', '.join(ENUMS['tier'])}, not {tier!r} (the ceilings are in "
                                 "docs/constraints.md, Resource ceiling)")


def revise_hypothesis(store: Store, actor: Actor, hid: str, reason: str, statement: str | None = None,
                      scope: str | None = None, title: str | None = None, purpose: str | None = None,
                      source: str | None = None, cost: str | None = None, tier: str | None = None) -> dict:
    """A hypothesis not yet decided changes its statement or scope as a new revision; title, purpose, source, cost
    and tier change in place. A decided one keeps its statement: what was judged stays recorded (5.1)."""
    fl = _flags(actor, "scientist", "coordinator", what="revising a hypothesis")
    _tier(tier)
    with store.write() as tx:
        h = tx.require(hid, "Hypothesis")
        changes = {k: v for k, v in (("title", title), ("purpose", purpose), ("source", source), ("cost", cost),
                                     ("tier", tier)) if v is not None}
        scientific = {k: v for k, v in (("statement", statement), ("scope", scope)) if v is not None and v != h.get(k)}
        if scientific:
            if h["evidence_status"] != "untested":
                raise RLError("INVALID", f"{hid} is {h['evidence_status']}: a decided hypothesis keeps its statement; "
                                         "propose a new hypothesis under it instead (rl hypothesis add --parent "
                                         f"{hid} ..)")
            changes.update(scientific, revision=h["revision"] + 1)
        if not changes:
            return _result(hid, f"{hid} unchanged")
        tx.update(hid, changes)
        fl.write(tx, hid)
        tx.event("hypothesis.revised", hid, reason)
    return _result(hid, f"{hid} revised: {reason}", fl, wake=["coordinator"] if tier or scientific else None)


def flag_hypothesis(store: Store, actor: Actor, hid: str, lack: str, basis: str, options: str) -> dict:
    """A hypothesis whose novelty or feasibility falls short (its `flag`, a doubt for the user, not a process flag);
    it stays a candidate until the user decides (4.8). A stage is its scientist's own step: its doubt is stored, and
    it keeps its disposition (the tree draft does the same); nobody is asked."""
    fl = _flags(actor, "scientist", "coordinator", what="flagging a hypothesis")
    if lack not in ("novelty", "feasibility"):
        raise RLError("INVALID", "--lack is novelty or feasibility")
    with store.write() as tx:
        h = tx.require(hid, "Hypothesis")
        stage = h.get("kind") == STAGE
        tx.update(hid, {"flag": {"lack": lack, "basis": basis, "options": options, "by": actor.name},
                        "disposition": "candidate" if h["disposition"] == "active" and not stage else h["disposition"]})
        fl.write(tx, hid)
        tx.event("hypothesis.flagged", hid, f"{lack}: {basis}")
    if stage:
        return _result(hid, f"{hid} flagged ({lack}); the stage stays {h['disposition']}", fl,
                       warnings=["a doubt usually goes on the route; kept on the stage"])
    return _result(hid, f"{hid} flagged ({lack}); it stays a candidate until the user decides", fl)


def settle_flag(store: Store, actor: Actor, hid: str, outcome: str, answer: str | None = None) -> dict:
    """The coordinator records the user's decision on a flagged hypothesis (keep it active, or leave it out), with
    their words when given (tree stages design 5: a decision given in the conversation is quoted)."""
    fl = _flags(actor, "coordinator", what="settling a flagged hypothesis")
    if outcome not in ("keep", "drop"):
        raise RLError("INVALID", "the outcome is keep or drop; narrowing or another test is a revision of the "
                                 "hypothesis (rl hypothesis revise)")
    with store.write() as tx:
        h = tx.require(hid, "Hypothesis")
        if not h.get("flag"):
            raise RLError("INVALID", f"{hid} has no novelty or feasibility doubt to settle")
        words = (answer or "").strip()
        # this settlement replaces an earlier one (a decision recorded with the tree, say), kept as `previous`
        earlier = {k: h["flag"][k] for k in ("settled", "settled_at", "decision", "answer", "previous")
                   if k in h["flag"]}
        doubt = {k: v for k, v in h["flag"].items() if k not in earlier}
        tx.update(hid, {"flag": {**doubt, "settled": outcome, "settled_at": now_utc(),
                                 **({"answer": words} if words else {}),
                                 **({"previous": earlier} if earlier.get("settled") else {})},
                        "disposition": "active" if outcome == "keep" else "retired"})
        fl.write(tx, hid)
        tx.event("hypothesis.flag_settled", hid, outcome + (f": {words[:300]}" if words else ""))
    return _result(hid, f"{hid}: doubt settled ({outcome})", fl)


def defer_hypothesis(store: Store, actor: Actor, hid: str, reason: str | None) -> dict:
    """The coordinator marks a candidate 'not now' (or clears it with reason None); scheduling only (7.1)."""
    fl = _flags(actor, "coordinator", what="deferring a hypothesis")
    with store.write() as tx:
        h = tx.require(hid, "Hypothesis")
        if h["evidence_status"] != "untested":
            raise RLError("INVALID", f"{hid} is already {h['evidence_status']}: nothing is left to defer")
        tx.update(hid, {"defer_reason": reason})
        fl.write(tx, hid)
        if reason or h.get("defer_reason"):
            tx.event("hypothesis.deferred" if reason else "hypothesis.undeferred", hid, reason or "")
    return _result(hid, f"{hid} {'not now: ' + reason if reason else 'back among the candidates'}", fl,
                   wake=["coordinator"] if not reason and h.get("defer_reason") else None)


# -- experiments ----------------------------------------------------------------------------------------------


def add_experiment(store: Store, actor: Actor, title: str, question: str, hypotheses: list[str],
                   motivated_by: str | None = None, manifest_path: str | None = None, protected: list[str] = (),
                   semantic_tests: str | None = None, brief: str | None = None, estimate: str | None = None) -> dict:
    """A new experiment, a draft until a task carrying it is dispatched (the design commit is sealed then). The test
    plan is the scientist's own (7.3): --motivated-by is optional, and when given links the decision (usually a route
    decision) or paper behind it."""
    fl = _flags(actor, "scientist", what="adding an experiment")
    if not hypotheses:
        raise RLError("INVALID", "an experiment tests at least one hypothesis (--hypotheses H-0001)")
    prep = documents.prepare(store.project, brief, "brief") if brief else None
    with store.write() as tx:
        if motivated_by:
            tx.require(motivated_by, "Decision", "Paper")
        for hid in hypotheses:
            tx.require(hid, "Hypothesis")
        label = labels.for_experiment(tx, list(hypotheses))
        eid = tx.next_id("Experiment")
        tx.create("Experiment", {"id": eid, "label": label, "title": title, "question": question, "revision": 1,
                                 "manifest_path": manifest_path, "protected": list(protected) or None,
                                 "semantic_tests": semantic_tests, "estimate": estimate})
        if prep:
            tx.update(eid, {"brief_ref": documents.register(tx, prep, eid)})
        for hid in hypotheses:
            tx.link("tests", eid, hid, revision=tx.require(hid)["revision"])
        if motivated_by:
            tx.link("motivated_by", eid, motivated_by)
        fl.write(tx, eid)
        tx.event("experiment.added", eid, f"{label}: {title}")
    return _result(eid, f"{label} ({eid}) draft: {title}", fl, label=label)


DESCRIPTIVE = ("title", "estimate")  # what an experiment is called and what it is expected to cost: not its design


def update_experiment(store: Store, actor: Actor, eid: str, reason: str | None = None, **fields) -> dict:
    """Change an experiment's design fields. A draft (not sealed) changes freely; a sealed one becomes a new
    revision with a reason, and the next dispatch seals it again (4.6). Only the title or the estimate (DESCRIPTIVE)
    is no change of design (design 12-01, F6): the revision, the edit count, the design key and the seal stay."""
    fl = _flags(actor, "scientist", what="changing an experiment")
    brief = fields.pop("brief", None)
    prep = documents.prepare(store.project, brief, "brief") if brief else None
    with store.write() as tx:
        exp = tx.require(eid, "Experiment")
        changes = {k: v for k, v in fields.items() if v is not None}
        if changes and not prep and all(k in DESCRIPTIVE for k in changes):
            tx.update(eid, changes)
            fl.write(tx, eid)
            tx.event("experiment.described", eid, ", ".join(f"{k}: {v}" for k, v in changes.items())[:300])
            return _result(eid, f"{eid} updated ({', '.join(changes)} only: the design, its revision and its seal are "
                                "unchanged)", fl)
        if prep:
            changes["brief_ref"] = documents.register(tx, prep, eid)
        if exp.get("design_commit"):
            if not reason:
                raise RLError("INVALID", f"{eid}@{exp['revision']} is sealed (design {exp['design_commit'][:12]}): a "
                                         "change is a new revision; give --reason")
            first = first_evidence_run(tx, eid)
            changes.update(revision=exp["revision"] + 1, revision_reason=reason, design_commit=None, sealed_at=None,
                           manifest=None, manifest_digest=None)
            tx.event("experiment.revised", eid, f"@{exp['revision'] + 1} "
                                                f"{'after' if first else 'before'} the first evidence run: {reason}")
        # every edit counts, so a clearance never carries over an edit and its undoing (design_key)
        changes["edit_seq"] = (exp.get("edit_seq") or 0) + 1
        tx.update(eid, changes)
        fl.write(tx, eid)
    return _result(eid, f"{eid} updated" + (f" (new revision: {reason})" if reason else ""), fl)


def first_evidence_run(tx: Tx, eid: str) -> str | None:
    runs = [r for r in tx.all("Run", experiment_id=eid) if r["category"] == "evidence"]
    return runs[0]["id"] if runs else None


# -- evidence -------------------------------------------------------------------------------------------------


def add_evidence(store: Store, actor: Actor, task_id: str, summary: str, level: str, results: list[str] = (),
                 attempts: list[str] = (), scope: str | None = None, artifacts: list[str] = (),
                 doc: str | None = None) -> dict:
    """A fact drawn from results, without direction (10.2 rule 4). Evidence counts when it cites evidence runs of its
    own execute task that do not deviate from the design and whose results check out (9.1); anything else is
    recorded as said, flagged not-evidence, for the reviewer and the verdict to weigh (5.2)."""
    fl = _flags(actor, "researcher", what="writing evidence")
    if not results and not attempts:
        raise RLError("INVALID", "evidence is drawn from results or attempts: --results RES-x or --attempts ATT-x")
    prep = documents.prepare(store.project, doc, "analysis") if doc else None
    with store.write() as tx:
        task = tx.require(task_id, "Task")
        if task["kind"] != "execute":
            fl.add("not-evidence", f"drawn from {task['kind']} task {task_id}, not an execute task (a preparation "
                                   "task's outputs are not evidence)")
        exp = task_experiment(tx, task_id)
        runs = []
        for res_id in results:
            res = tx.require(res_id, "Result")
            if not res.get("usable", True):
                why = (f"differs from its run's registration ({res['mismatches']})" if res.get("mismatches") else
                       f"is {res['status']}" if res["status"] == "rejected" else
                       f"cannot be checked against its run ({res.get('verification_scope')})")
                fl.add("not-evidence", f"cites {res_id}, which {why}")
            runs.append(tx.require(tx.require(res["attempt_id"])["run_id"]))
        for att_id in attempts:  # an attempt is one execution: what is known of the code it ran is its own
            ran = recorded_source(tx, att_id)
            if ran:
                fl.add("not-evidence", f"cites {att_id}, whose source check says {ran}: the code it ran was not "
                                       "its commit")
            runs.append(tx.require(tx.require(att_id, "Attempt")["run_id"]))
        for run in {r["id"]: r for r in runs}.values():
            if run["category"] != "evidence":
                fl.add("not-evidence", f"cites {run['id']}, a {run['category']} run (only evidence runs count)")
            if run.get("deviates"):
                fl.add("not-evidence", f"cites {run['id']}, which deviates from the design ({run.get('deviation')})")
            if run["task_id"] != task_id:
                fl.add("not-evidence", f"cites {run['id']} of {run['task_id']}, not of {task_id}")
        evid = tx.next_id("Evidence")
        tx.create("Evidence", {"id": evid, "summary": summary, "validity": "valid", "evidence_level": level,
                               "scope": scope, "artifact_refs": list(artifacts) or None, "task_id": task_id})
        if prep:
            tx.update(evid, {"doc_ref": documents.register(tx, prep, evid)})
        for att_id in attempts:
            tx.link("from_attempt", evid, att_id)
        for res_id in results:
            tx.link("from_result", evid, res_id)
        if exp:
            tx.link("about", evid, exp["id"])
        fl.write(tx, evid)
        tx.event("evidence.added", evid, f"{level}: {summary}")
    return _result(evid, f"{evid} {level}: {summary}", fl)


def set_evidence(store: Store, actor: Actor, evid: str, validity: str, reason: str) -> dict:
    """Retraction marks what rests on the evidence for re-checking."""
    fl = _flags(actor, "researcher", "scientist", what="changing evidence validity")
    with store.write() as tx:
        ev = tx.require(evid, "Evidence")
        tx.update(evid, {"validity": validity, "validity_reason": reason})
        flagged = dependents(tx, evid) if validity == "invalid" and validity != ev["validity"] else []
        fl.write(tx, evid)
        tx.event("evidence.validity", evid, f"{validity}: {reason}")
    return _result(evid, f"{evid} -> {validity}" + (f"; re-check {', '.join(flagged)}" if flagged else ""), fl)


def recorded_source(tx: Tx, attempt: str) -> str | None:
    """A refutation of the code an attempt ran, as recorded on one of its results (a `source` mismatch)."""
    return next((m.get("actual") for r in tx.all("Result", attempt_id=attempt)
                 for m in r.get("mismatches") or [] if m.get("field") == "source"), None)


def dependents(tx: Tx, source: str) -> list[str]:
    """What rests on a record: the hypotheses an evidence supports or challenges and the decisions based on it; for a
    result, also what rests on the evidence drawn from it. Read from the records, nothing is written (design 12-01,
    F1): that a basis no longer holds is computed when it is read (broken_basis), so it stays true when the basis is
    corrected again."""
    sources = [source] + ([e["id"] for e in tx.inc(source, "from_result")] if label_of(source) == "Result" else [])
    found: list[str] = []
    for sid in sources:
        rests = [e["id"] for e in tx.out(sid) if e["rel"] in ("supports", "challenges")]
        for rid in rests + [e["id"] for e in tx.inc(sid, "based_on")]:
            if rid not in found:
                found.append(rid)
    return found


def _result_trouble(res: dict | None) -> str | None:
    """Why a result no longer holds: it was rejected, or its run's source check refuted the code it ran (the result is
    kept and is not usable)."""
    if not res:
        return None
    if res.get("status") == "rejected":
        return f"{res['id']} was rejected: {res.get('rejected_reason') or 'no reason given'}"
    if not res.get("usable"):
        source = next((m.get("actual") for m in res.get("mismatches") or [] if m.get("field") == "source"), None)
        if source:
            return f"{res['id']}: its run's source check says {source}"
    return None


def _evidence_trouble(tx: Tx, ev: dict, itself: bool = True) -> list[str]:
    """Why an evidence record no longer holds: it was retracted, a result it is drawn from was rejected or refuted by its
    run's source check, or an attempt it cites ran other code than its commit."""
    out = []
    if itself and ev.get("validity") == "invalid":
        out.append(f"{ev['id']} is invalid: {ev.get('validity_reason') or 'no reason given'}")
    for e in tx.out(ev["id"], "from_result"):
        trouble = _result_trouble(tx.get(e["id"], "Result"))
        if trouble:
            out.append(trouble)
    for e in tx.out(ev["id"], "from_attempt"):
        ran = recorded_source(tx, e["id"])
        if ran:
            out.append(f"{e['id']}: its run's source check says {ran}")
    return list(dict.fromkeys(out))


def broken_basis(tx: Tx, rec: dict) -> list[str]:
    """What this record rests on that no longer holds, read from the records as they are now (design 12-01, F1): for
    a hypothesis the evidence that supports or challenges it, for a decision the evidence and results it is based
    on, for an evidence record its results and attempts. Empty when all of it holds, also when it was corrected."""
    label = rec["_label"]
    if label == "Evidence":
        return _evidence_trouble(tx, rec, itself=False)
    out: list[str] = []
    if label == "Hypothesis":
        cited = [e["id"] for rel in ("supports", "challenges") for e in tx.inc(rec["id"], rel)]
    elif label == "Decision":
        cited = [e["id"] for e in tx.out(rec["id"], "based_on")] + list(rec.get("supports") or []) \
            + list(rec.get("challenges") or [])
    else:
        return []
    for cid in dict.fromkeys(cited):
        found = tx.get(cid)
        if found is None:
            continue
        if found["_label"] == "Evidence":
            out += _evidence_trouble(tx, found)
        elif found["_label"] == "Result":
            out += [t for t in [_result_trouble(found)] if t]
        elif found["_label"] == "Attempt" and recorded_source(tx, found["id"]):
            out.append(f"{found['id']}: its run's source check says {recorded_source(tx, found['id'])}")
    return list(dict.fromkeys(out))


def task_experiment(tx: Tx, task_id: str) -> dict | None:
    found = [e for e in tx.out(task_id, "targets") if e["label"] == "Experiment"]
    return tx.require(found[0]["id"]) if found else None


DESIGN_FIELDS = ("id", "revision", "edit_seq", "question", "manifest_path", "manifest", "manifest_digest",
                 "design_commit", "semantic_tests", "protected", "brief_ref", "label")


def task_design(tx: Tx, task_id: str) -> dict | None:
    """The experiment as a dispatched task was given it: the revision sealed at its dispatch, kept on the task, so
    a later revision of the experiment does not change what its runs, results and packs are checked against.
    Before dispatch, the experiment as it stands (a draft)."""
    task = tx.require(task_id, "Task")
    return task.get("sealed_design") or task_experiment(tx, task_id)


KEY_FIELDS = ("id", "revision", "edit_seq", "question", "manifest_path", "semantic_tests", "protected", "brief_ref")


def design_key(exp: dict | None) -> str | None:
    """What a review pass and a test record clear: the experiment revision and its contents (E-x@n#digest), so a
    new revision, or a draft edited after its review (another manifest in the same commit), needs its own (9.1).
    Sealing adds the design commit and the parsed manifest, which the commit and the path already fix."""
    if not exp:
        return None
    from .util import digest_json
    # a field a record has never had (edit_seq on one from before it existed) is left out, so the key such a record
    # was cleared under stays the same
    fields = {k: exp.get(k) for k in KEY_FIELDS if not (k == "edit_seq" and exp.get(k) is None)}
    return f"{exp['id']}@{exp['revision']}#{digest_json(fields)}"


def design_id(tx: Tx, task_id: str) -> str | None:
    """The key of the experiment as it stands now for a task (design_key). A preparation task has none: its tests are
    recorded under no design (tasks.test_target), whatever experiment it names."""
    if tx.require(task_id, "Task")["kind"] == "prep":
        return None
    return design_key(task_experiment(tx, task_id))


def sealed_copy(exp: dict) -> dict:
    return {k: exp.get(k) for k in DESIGN_FIELDS}


# -- decisions ------------------------------------------------------------------------------------------------


def decide(store: Store, actor: Actor, kind: str, targets: list[str], rationale: str | None, based_on: list[str] = (),
           status: str | None = None, supports: list[str] = (), challenges: list[str] = (), did: str | None = None,
           means: str | None = None, highlights: list[dict] = (), rationale_file: str | None = None,
           draft: bool = False) -> dict:
    """A decision: verdicts and stops usually by a scientist, route decisions by a scientist or the coordinator, the
    phase conclusion by the coordinator (ownership design 2026-11-28, 3.1). verdict and stop are drafts until rl
    decide --final, normally after a passing conclusion review; route and phase decisions are final now and change no
    hypothesis. A route decision with draft=True waits for its plan review the same way (design 2026-12-07, 5.4): the
    stages a scientist proposes from the evidence are added once it passes. A phase conclusion opens the phase report
    for the user (it is on the research page)."""
    fl = _flags(actor, *(("scientist", "coordinator") if kind == "route" else ("coordinator",) if kind == "phase"
                         else ("scientist",)), what=f"writing a {kind} decision")
    warnings = []
    if kind not in ("verdict", "stop", "route", "phase"):
        raise RLError("INVALID", "--kind is verdict, stop, route or phase")
    if not targets:
        raise RLError("INVALID", "a decision targets a hypothesis, an experiment or a phase (--targets)")
    if kind == "verdict" and status not in VERDICTS:
        raise RLError("INVALID", f"a verdict sets --status {'|'.join(VERDICTS)}")
    if kind == "stop" and status not in STOPS:
        raise RLError("INVALID", f"a stop sets --status {'|'.join(STOPS)} (the hypothesis is not judged)")
    if kind in ("route", "phase") and status:
        raise RLError("INVALID", f"a {kind} decision changes no hypothesis state")
    if draft and kind == "phase":
        raise RLError("INVALID", "--draft is for a route decision that waits for its plan review (a verdict and a stop "
                                 "are drafts already); a phase conclusion is final at once")
    if kind == "verdict" and not (did and means):
        raise RLError("INVALID", "a verdict carries the interpretation in two parts, --did (what was done) and "
                                 "--means (what it means), three sentences at most together, no copied numbers")
    if supports or challenges:
        if kind != "verdict":
            raise RLError("INVALID", "--supports/--challenges are written with a verdict")
    rationale = rationale if rationale and rationale.strip() else None
    prep = None
    if rationale_file:
        try:
            prep = documents.prepare(store.project, rationale_file, "rationale")
            body = documents.read(store.project, {"id": rationale_file, "object_path": prep.object_path,
                                                  "digest": prep.digest})
        except OSError as exc:
            raise RLError("INVALID", f"cannot read rationale file {rationale_file}: {exc}") from exc
        heading = r"(?m)^ {0,3}(?:#{1,6}[ \t]+[^\n]+|[^\n]+\n {0,3}(?:=+|-+)[ \t]*)$"
        paragraphs = [" ".join(p.split()) for p in re.split(r"\n\s*\n", re.sub(heading, "\n", body))
                      if p.strip()]
        title = next((line.strip().strip("#").strip() for line in body.splitlines() if line.strip()), "")
        if not paragraphs and not title:
            raise RLError("INVALID", f"rationale file {rationale_file} is empty")
        if not rationale:
            rationale = (paragraphs[0] if paragraphs else title)[:300]
    if not rationale:
        raise RLError("INVALID", "give --rationale or --rationale-file")
    with store.write() as tx:
        recs = [tx.require(t, "Hypothesis", "Experiment", "Phase") for t in targets]
        if kind in ("verdict", "stop") and any(r["_label"] != "Hypothesis" for r in recs):
            raise RLError("INVALID", f"a {kind} decides hypotheses only")
        if kind == "phase" and (len(recs) != 1 or recs[0]["_label"] != "Phase"):
            raise RLError("INVALID", "a phase conclusion decides exactly one phase")
        refs = list(based_on) + list(supports) + list(challenges)
        for ref in refs:
            tx.require(ref)
        for ev in list(supports) + list(challenges):
            if tx.require(ev)["_label"] != "Evidence":
                raise RLError("INVALID", f"{ev} is not evidence")
        if kind == "phase":
            phase_of = {e["id"] for e in tx.inc(recs[0]["id"], "in_phase")}
            for h in highlights:
                d = tx.require(h.get("decision", ""), "Decision")
                if d.get("task_id") not in phase_of:
                    warnings.append(f"highlight {d['id']} is not a decision of {recs[0]['id']}'s hypothesis tasks; "
                                    "recorded as given")
        task = _task_of(tx, actor)
        dec = tx.next_id("Decision")
        final = kind in ("route", "phase") and not draft
        tx.create("Decision", {"id": dec, "kind": kind, "state": "final" if final else "draft",
                               "rationale": rationale, "evidence_status_set": status if kind == "verdict" else None,
                               "disposition_set": status if kind == "stop" else None, "did": did, "means": means,
                               "highlights": list(highlights) or None, "task_id": task["id"] if task else None,
                               "supports": list(supports) or None, "challenges": list(challenges) or None,
                               "author": actor.name, "final_at": now_utc() if final else None})
        if prep:
            tx.update(dec, {"rationale_ref": documents.register(tx, prep, dec)})
        for r in recs:
            tx.link("decides", dec, r["id"], revision=r.get("revision"))
        for ref in dict.fromkeys(refs):
            tx.link("based_on", dec, ref)
        if kind == "phase":  # the user reads it: one open report at a time
            for old in tx.all("Ask", kind="report"):
                if old["state"] == "open":
                    tx.update(old["id"], {"state": "closed"})
                    tx.event("ask.closed", old["id"], f"superseded by phase report {dec}")
            tx.create("Ask", {"id": tx.next_id("Ask"), "kind": "report", "decision_id": dec, "state": "open",
                              "by": "cli", "stuck": f"the phase report of {recs[0]['id']} is on the research page"})
        fl.write(tx, dec)
        tx.event("decision.draft" if not final else "decision", dec, f"{kind} {', '.join(targets)}: {rationale}")
        from .reviews import live_rounds  # a round open on this work goes on with a revised draft (rl review request --recheck-of)
        live = live_rounds(tx, "conclusion", task["id"] if task else None, dec) if kind in ("verdict", "stop") else []
    staged = kind in ("verdict", "stop") and all(r.get("kind") == STAGE for r in recs)  # a stage is its scientist's own step
    if final:
        nxt = []
    elif kind == "route":
        nxt = [f"rl review request {dec} (a plan review of the stages you propose: the reviewer checks that they are "
               f"needed); when it passes, rl decide --final {dec}, then add the stages: rl hypothesis add --kind stage "
               f"--parent H-x .. --motivated-by {dec}"]
    elif staged:
        nxt = [f"rl decide --final {dec}; a review (rl review request {dec}) is yours to ask for, and due before a "
               "costlier stage"]
    elif live:
        nxt = [f"rl review request {dec} --recheck-of {live[-1]['id']} ({live[-1]['id']} is open on this work: it goes on "
               f"with this draft); when it passes, rl decide --final {dec}"]
    else:
        nxt = [f"rl review request {dec} --kind conclusion; when it passes, rl decide --final {dec}"]
    return _result(dec, f"{dec} {kind} {'final' if final else 'draft'} on {', '.join(targets)}", fl,
                   warnings=warnings, next=nxt)


def finalize(store: Store, actor: Actor, dec: str) -> dict:
    """A draft verdict or stop becomes final. The hypothesis state changes now; evidence directions are written;
    dependents learn through the rules table that an upstream conclusion changed (4.7). Without a passing conclusion
    review, a verdict without evidence, or a stop without the decision or answer behind it, it is final all the same,
    flagged (unreviewed, no-evidence, no-basis: 5.2). A draft reviewed for another revision of its hypothesis is not
    finalized: the verdict would be recorded on a statement nobody judged."""
    fl = _flags(actor, "scientist", what="finalizing a decision")
    from .reviews import conclusion_flags, conclusion_judgement
    with store.write() as tx:
        d = tx.require(dec, "Decision")
        if d["state"] == "final":
            return _result(dec, f"{dec} is already final")
        if d["kind"] == "route":  # a route decision that waited for its plan review: no hypothesis changes with it
            return _finalize_route(tx, store, fl, d)
        edges = [e for e in tx.out(dec, "decides") if e["label"] == "Hypothesis"]
        hyps = [tx.require(e["id"]) for e in edges]
        moved = [f"{e['id']} is at revision {h['revision']}, the draft decides revision {e.get('revision')}"
                 for e, h in zip(edges, hyps) if e.get("revision") is not None and e["revision"] != h["revision"]]
        if moved:
            raise RLError("INVALID", f"{dec} was written for another statement: {'; '.join(moved)}. Write a new "
                                     "draft for the revised hypothesis (rl decide ..)")
        judged = conclusion_judgement(tx, dec)  # the flags below and the based_on edge read this one judgement
        review = judged["round"]
        staged = bool(hyps) and all(h.get("kind") == STAGE for h in hyps)  # a stage's verdict is its scientist's own step
        for code, text in conclusion_flags(tx, dec, judged):
            if not (staged and code == "unreviewed"):  # (a review is asked before a costlier stage, not required)
                fl.add(code, f"finalized: {text}")
        broken = broken_basis(tx, d)
        if broken:  # recorded and not refused: the decision rests on something that no longer holds
            fl.add("basis-broken", f"finalized while it rests on what no longer holds: {'; '.join(broken)}")
        cited = [tx.require(e["id"]) for e in tx.out(dec, "based_on")]
        supports, challenges = d.get("supports") or [], d.get("challenges") or []
        if d["kind"] == "verdict":
            if not (supports or challenges or any(c["_label"] == "Evidence" for c in cited)):
                fl.add("no-evidence", f"{dec} cites no evidence (--based-on EV-x, --supports/--challenges EV-x)")
        elif not any(c["_label"] == "Decision" or (c["_label"] == "Task" and _answered(tx, c["id"])) for c in cited):
            fl.add("no-basis", f"{dec} stops {', '.join(h['id'] for h in hyps)} citing neither the upstream decision "
                               "that changed (--based-on D-x) nor the task whose decision request was answered "
                               "(--based-on T-x)")
        for h in hyps:
            changes = {"evidence_status": d["evidence_status_set"]} if d["kind"] == "verdict" else \
                {"disposition": d["disposition_set"]}
            if d["kind"] == "verdict" and h["disposition"] == "candidate":
                changes["disposition"] = "active"
            tx.update(h["id"], changes)
            for ev in supports:
                tx.link("supports", ev, h["id"], revision=h["revision"])
            for ev in challenges:
                tx.link("challenges", ev, h["id"], revision=h["revision"])
        if review and review["id"] not in [c["id"] for c in cited]:
            tx.link("based_on", dec, review["id"])
        tx.update(dec, {"state": "final", "final_at": now_utc()})
        fl.write(tx, dec)
        tx.event("decision", dec, f"{d['kind']} final: {', '.join(h['id'] for h in hyps)} "
                                  f"{d.get('evidence_status_set') or d.get('disposition_set')}")
        idle = [r for r in dict.fromkeys(route_of(tx, h["id"]) for h in hyps if h.get("kind") == STAGE)
                if r and route_idle(tx, r)]  # (the last stage was decided or retired just now)
    from .inbox import recipients
    with store.read() as tx:  # the holders of tasks on hypotheses that assume these (3.2: upstream changed)
        tell = recipients(tx, store.project.config, ("upstream-changed",))
    failed = [h["id"] for h in hyps if h.get("kind") == STAGE] if d.get("evidence_status_set") == "challenged" else []
    return _result(dec, f"{dec} final; {', '.join(h['id'] for h in hyps)} -> "
                        f"{d.get('evidence_status_set') or d.get('disposition_set')}", fl, wake=tell,
                   next=[IDLE_NEXT.format(route=r) for r in idle]
                   + ([f"{', '.join(failed)} failed: go on from an earlier stage, try another way, or stop and retire "
                       "the stages you will not run: rl guide stages"] if failed else []))


def _finalize_route(tx: Tx, store: Store, fl: Flags, d: dict) -> dict:
    """A draft route decision becomes final: its plan review's verdict stands, and a review that did not pass it, or no
    review, is flagged all the same (unreviewed, open-findings). No hypothesis changes; the stages it brought are added
    by the scientist with --motivated-by (design 2026-12-07, 5.2)."""
    from .reviews import conclusion_flags, conclusion_judgement
    dec = d["id"]
    judged = conclusion_judgement(tx, dec, "plan")
    for code, text in conclusion_flags(tx, dec, judged, "plan"):
        fl.add(code, f"finalized: {text}")
    broken = broken_basis(tx, d)
    if broken:
        fl.add("basis-broken", f"finalized while it rests on what no longer holds: {'; '.join(broken)}")
    review = judged["round"]
    cited = {e["id"] for e in tx.out(dec, "based_on")}
    if review and review["id"] not in cited:
        tx.link("based_on", dec, review["id"])
    tx.update(dec, {"state": "final", "final_at": now_utc()})
    fl.write(tx, dec)
    targets = [e["id"] for e in tx.out(dec, "decides") if e["label"] == "Hypothesis"]
    tx.event("decision", dec, f"route final: {', '.join(targets)}")
    where = targets[0] if targets else "H-x"
    return _result(dec, f"{dec} final (route decision on {', '.join(targets)})", fl,
                   next=[f"add the stages it brought, each with rl hypothesis add --kind stage --parent {where} .. "
                         f"--motivated-by {dec}; a stage it declined is not added"])


IDLE_NEXT = ("no stage of {route} is left to do and it has no verdict: if the evidence decides it, write the verdict "
             "as usual; if it does not, rl guide extend-route")


def route_idle(tx: Tx, route: str) -> bool:
    """A route being tested whose stages are all decided or retired, with no verdict, no draft decision and no unfinished
    task under its hypothesis task: nothing is left to do but to conclude it or to take stock and propose stages
    (design 2026-12-07, 5.1). A route that had no stages is tested by experiments on itself: never idle."""
    r = tx.require(route, "Hypothesis")
    if r.get("kind") == STAGE or r["evidence_status"] != "untested" or r["disposition"] != "active":
        return False
    stages = stages_of(tx, route)
    if not stages or open_stages(tx, route):
        return False
    for hid in [route] + [k["id"] for _, k in stages]:
        decisions = [tx.require(e["id"], "Decision") for e in tx.inc(hid, "decides")]
        plans = [d for d in decisions if d["kind"] == "route"]
        if any(d["state"] == "draft" and (d["kind"] != "route" or not any(
                p.get("author") == d.get("author") and _sort_key(p["id"]) > _sort_key(d["id"]) and began_as_draft(tx, p)
                for p in plans)) for d in decisions):
            return False  # a verdict, a stop or a plan is being worked on (a plan its author put forward again is history,
            # not a record of a choice, which is final at once)
    for e in tx.inc(route, "targets"):
        if e["label"] != "Task":
            continue
        t = tx.require(e["id"], "Task")
        if t["kind"] == "hypothesis" and t["state"] not in TASK_DONE and any(
                tx.require(k["id"], "Task")["state"] not in TASK_DONE for k in tx.inc(t["id"], "part_of")):
            return False  # a task is still running under it
    return True


def _answered(tx: Tx, task_id: str) -> bool:
    return any(a["state"] == "answered" for a in tx.all("Ask", task_id=task_id))


def children(tx: Tx, hid: str) -> list[dict]:
    return [tx.require(e["id"]) for e in tx.inc(hid, "derived_from") if e.get("primary")]


def parent_of(tx: Tx, hid: str) -> str | None:
    found = [e["id"] for e in tx.out(hid, "derived_from") if e.get("primary")]
    return found[0] if found else None


def last_final(tx: Tx, hid: str, kinds: tuple[str, ...] = ("verdict", "stop"), keep=None) -> dict | None:
    """The final decision of one of these kinds on a hypothesis that was finalized last (what stands): by where its
    `decision` event is in the log, then final_at, then id; keep says which decisions count (a stop that paused, say).
    Not the highest number: a draft written later can be finalized earlier."""
    found = [d for e in tx.inc(hid, "decides") if (d := tx.require(e["id"], "Decision"))["kind"] in kinds
             and d["state"] == "final" and (keep is None or keep(d))]
    return max(found, key=lambda d: finalized_key(tx, d), default=None)


def finalized_key(tx: Tx, d: dict) -> tuple:
    """Where a final decision stands among the ones finalized: by where its `decision` event is in the log, then
    final_at, then id."""
    return (max((v["seq"] for v in tx.events("decision", d["id"])), default=0), d.get("final_at") or "", d["id"])


def began_as_draft(tx: Tx, d: dict) -> bool:
    """Whether a decision was put forward as a draft (a plan for review, a conclusion to be reviewed), as against a
    record of a choice that was final at once."""
    return d["state"] == "draft" or bool(tx.events("decision.draft", d["id"]))


def route_of(tx: Tx, hid: str) -> str | None:
    """The route a hypothesis belongs to (design 2026-12-07, 2): itself when it is no stage, else the first node that is
    none on the way up its primary parents. None for a stage with no route above it."""
    seen: set[str] = set()
    cur: str | None = hid
    while cur and cur not in seen:
        seen.add(cur)
        if tx.require(cur, "Hypothesis").get("kind") != STAGE:
            return cur
        cur = parent_of(tx, cur)
    return None


def stages_of(tx: Tx, route: str) -> list[tuple[int, dict]]:
    """The stages of a route in tree order, each with its depth (1 under the route): its stage children, theirs in turn.
    A route that hangs under a stage is a route of its own: its stages are its own."""
    out: list[tuple[int, dict]] = []

    def walk(node: str, depth: int) -> None:
        for k in sorted(children(tx, node), key=lambda h: _sort_key(h["label"])):
            if k.get("kind") == STAGE:
                out.append((depth, k))
                walk(k["id"], depth + 1)
    walk(route, 1)
    return out


def range_of(tx: Tx, hid: str) -> list[tuple[int, dict]]:
    """What a hypothesis task on this target answers for, in tree order with depth: a route's stages (the route's own
    judgement is the task's target); for a stage, that stage and the stages under it. The pack's own stages, the delivery
    warning and the upstream-changed recipients all read it (review point 1, new series)."""
    h = tx.require(hid, "Hypothesis")
    if h.get("kind") == STAGE:
        return [(1, h)] + [(depth + 1, k) for depth, k in stages_of(tx, hid)]
    return stages_of(tx, hid)


def covering(tx: Tx, hid: str) -> list[str]:
    """The nodes a hypothesis task may be on and so answer for this one: itself and, for a stage, the stages above it up
    to its route (the converse of range_of)."""
    out, cur = [hid], hid
    while tx.require(cur, "Hypothesis").get("kind") == STAGE:
        cur = parent_of(tx, cur)
        if not cur or cur in out:
            break
        out.append(cur)
    return out


def open_stages(tx: Tx, route: str) -> list[dict]:
    """The stages of a route not tested and not retired: what its scientist has still to judge or retire."""
    return [k for _, k in stages_of(tx, route) if k["evidence_status"] == "untested" and k["disposition"] != "retired"]


def link(store: Store, source: str, rel: str, target: str, note: str | None = None, locator: str | None = None,
         assessment: str | None = None) -> dict:
    if rel not in LINKABLE:
        raise RLError("INVALID", f"relation must be one of {', '.join(LINKABLE)}")
    with store.write() as tx:
        source_rec, target_rec = tx.require(source), tx.require(target)
        props = {"note": note, "locator": locator, "assessment": assessment}
        if RELATIONS[rel].revision_bound:
            props["revision"] = target_rec.get("revision")
            props["source_revision"] = source_rec.get("revision") if target_rec["_label"] == "Paper" else None
        tx.link(rel, source, target, **props)
        tx.event("link", source, f"{source} {rel} {target}")
    nxt = []
    if rel == "depends_on" and source_rec["_label"] == "Task" and target_rec["state"] not in ("accepted",
                                                                                              "cancelled"):
        # a researcher that found a missing prerequisite (ownership design 3.6): nobody is woken now
        nxt.append(f"{source} waits on {target}: do what you can without it (you may end your turn: when {target} is "
                   f"accepted its holder is told, and merges what it was accepted into then)")
    return {"summary": f"{source} {rel} {target}", "next": nxt} if nxt else {"summary": f"{source} {rel} {target}"}


# -- reading --------------------------------------------------------------------------------------------------


def brief(rec: dict) -> str:
    label = rec["_label"]
    if label == "Hypothesis":
        flag = " FLAGGED" if rec.get("flag") and not rec["flag"].get("settled") else ""
        kind = " competing" if rec.get("kind") == "competing" else " stage" if rec.get("kind") == STAGE else ""
        return f"{labels.name(rec)} [{rec['disposition']}/{rec['evidence_status']}{kind}{flag}] {rec['title']}"
    if label == "Experiment":
        sealed = f"sealed {rec['design_commit'][:10]}" if rec.get("design_commit") else "draft"
        return f"{labels.name(rec)}@{rec['revision']} [{sealed}] {rec['title']}"
    if label == "Evidence":
        return f"{rec['id']} [{rec['evidence_level']}/{rec['validity']}] {rec['summary']}"
    if label == "Decision":
        status = rec.get("evidence_status_set") or rec.get("disposition_set")
        return f"{rec['id']} [{rec['kind']}/{rec['state']}{' -> ' + status if status else ''}] {rec['rationale'][:160]}"
    if label == "Task":
        holder = f" held by {rec['holder']}" if rec.get("holder") else ""
        return f"{rec['id']} [{rec['kind']}/{rec['state']}{holder}] {rec['title']}"
    if label == "Paper":
        ident = rec.get("arxiv_id") or rec.get("doi") or "no-id"
        return f"{rec['id']} [{ident}, {rec['metadata_status']}] {rec['title']}"
    if label == "Ticket":
        what = rec.get("review_kind") or rec.get("advice_kind")
        return f"{rec['id']} [{rec['kind']}:{what}/{rec['status']}] {rec.get('task_id') or rec.get('target_id') or ''}"
    if label == "Attempt":
        return f"{rec['id']} [{rec['execution_state']}/{rec['outcome']}/result:{rec['result_status']}]"
    if label == "Phase":
        return f"{rec['id']} [phase] {rec['title']}"
    if label == "Ask":
        return (f"{rec['id']} [{rec['kind']}/{rec['state']} on {rec.get('task_id') or rec.get('decision_id')}] "
                f"{rec['stuck'][:160]}")
    return f"{rec['id']} [{label}]"


def show(store: Store, entity_id: str) -> dict:
    with store.read() as tx:
        try:
            label = label_of(entity_id.split("#")[0])
        except RLError:  # an id the caller chose: an observation's record_id (end-ATT-x, an executor's export)
            if not tx.get(entity_id, "Observation"):
                raise
            label = "Observation"
        if label in ("Document", "DocRevision"):
            rev = documents.resolve(tx, entity_id)
            text = documents.read(store.project, rev)
            return {"record": rev, "summary": f"{rev['id']} {rev['source_path']}\n\n{text}"}
        rec = tx.require(entity_id.split("#")[0], label)
        out, inc = tx.out(rec["id"], label=rec["_label"]), tx.inc(rec["id"], label=rec["_label"])
        lines = [brief(rec)] + ([f"  id: {rec['id']}"] if rec.get("label") else [])
        if rec["_label"] == "Task" and rec["kind"] not in ("execute", "prep") and rec.get("dispatch_wait_on"):
            from .tasks import dispatch_wait
            wait = dispatch_wait(tx, rec)
            if wait:
                lines.append(f"  dispatch wait: {wait.text}")
        for key, value in rec.items():
            if key == "flags" and value:  # each with whether it was settled since (llm-opt bugfix design 5.3)
                from .flags import line, settled
                lines.append("  flags:")
                lines += [f"    {line(f, settled(tx, store.project, rec, f))}" for f in value]
            elif key not in ("id", "_label", "title", "label", "dispatch_wait_on") and value not in (None, "", []):
                lines.append(f"  {key}: {value}")
        for e in out:
            lines.append(f"  -> {e['rel']} {e['id']}" + (" (primary)" if e.get("primary") else ""))
        for e in inc:
            lines.append(f"  <- {e['rel']} {e['id']}")
        if rec["_label"] == "Result":  # what the attempt's cleanup did to the files it lists
            from . import cleanups
            att = tx.get(rec["attempt_id"], "Attempt")
            note = cleanups.artifact_note(att, cleanups.declared(tx, att)) if att else ""
            if note:
                lines.append(f"  cleanup: {note}")
        broken = broken_basis(tx, rec) if rec["_label"] in ("Hypothesis", "Decision", "Evidence") else []
        if broken:
            lines.append("  rests on what no longer holds (read now): " + "; ".join(broken))
        for m in tx.all("Message", subject=rec["id"]):  # a round's discussion is printed whole by rl show (cmd_show)
            if rec["_label"] != "Ticket":
                lines.append(f"  {m['id']} {m['kind']} {m['from_role']} -> {m['to_role']}: {m['text'][:300]}")
    return {"record": rec, "out": out, "in": inc, "summary": "\n".join(lines)}


def history(store: Store, entity_id: str | None = None, limit: int = 30) -> dict:
    with store.read() as tx:
        events = tx.all("Event", entity_id=entity_id) if entity_id else tx.all("Event")
    events = events[-limit:]
    # who ran each command is on its event (ownership design 3.7: it is recorded, never flagged)
    return {"events": events, "summary": "\n".join(f"{e['created_at']} {e.get('actor') or '-'} {e['type']} "
                                                   f"{e.get('entity_id') or ''} {e.get('summary') or ''}".rstrip()
                                                   for e in events)}


def tree_lines(tx: Tx, mark: dict[str, str] | None = None, fold_stages: bool = False) -> list[str]:
    """The hypothesis tree, one line each, indented by the primary parent edges (mark: id -> a note at the end). With
    fold_stages the stages of a route are one note on the route's line ("+3 stages"): its scientist reads them apart."""
    hyps = {h["id"]: h for h in tx.all("Hypothesis")}
    parent = {hid: parent_of(tx, hid) for hid in hyps}
    kids: dict[str | None, list[str]] = {}
    for hid, p in parent.items():
        kids.setdefault(p, []).append(hid)
    folded: dict[str, int] = {}
    if fold_stages:
        for hid, h in hyps.items():
            if h.get("kind") != STAGE:
                continue
            up, seen = hid, set()  # the route above it: route_of, from what is read already
            while up and up not in seen and hyps[up].get("kind") == STAGE:
                seen.add(up)
                up = parent.get(up)
            if up and up not in seen:
                folded[up] = folded.get(up, 0) + 1
    out: list[str] = []

    def walk(node: str | None, depth: int) -> None:
        for hid in sorted(kids.get(node, []), key=lambda h: _sort_key(hyps[h]["label"])):
            h = hyps[hid]
            if fold_stages and h.get("kind") == STAGE:
                walk(hid, depth)  # a route under it stays in sight, at the stage's depth
                continue
            status = h["evidence_status"] if h["evidence_status"] != "untested" else h["disposition"]
            m = (mark or {}).get(hid)
            out.append(f"{'  ' * depth}{h['label']} {hid} [{status}] {h['title']}"
                       + (f" · tier {h['tier']}" if h.get("tier") else "") + (" · stage" if h.get("kind") == STAGE else "")
                       + (f" · +{folded[hid]} stage{'s' if folded[hid] > 1 else ''}" if folded.get(hid) else "")
                       + (f"  <- {m}" if m else ""))
            walk(hid, depth + 1)
    walk(None, 0)
    return out


def commit_user_docs(store: Store, actor: Actor, paths: list[str], message: str) -> dict:
    """The coordinator's explanations and glossary (docs/explanations/, docs/glossary.md), committed to the mainline
    by the CLI (7.7). Only these paths: code reaches the mainline through a task and its acceptance."""
    fl = _flags(actor, "coordinator", what="committing explanations")
    for p in paths:
        rel = store.project.rel(store.project.abs(p))
        if not (rel == "docs/glossary.md" or (rel.startswith("docs/explanations/") and rel.endswith(".md"))):
            raise RLError("INVALID", f"{p}: only docs/glossary.md and docs/explanations/*.md are committed this way")
        if not store.project.abs(p).is_file():
            raise RLError("NOT_FOUND", f"{p} does not exist")
    commit = gitops.commit_paths(store.project, paths, message)
    with store.write() as tx:
        for f in fl.items:  # no record to carry it: the event log keeps it
            tx.event("flag", None, f"[{f['code']}] {f['text']}")
        tx.event("docs.committed", None, f"{', '.join(paths)} at {commit[:12]}: {message}")
    return _result(None, f"committed {', '.join(paths)} on the mainline ({commit[:12]})", fl, commit=commit)
