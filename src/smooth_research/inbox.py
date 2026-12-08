"""The rules table: who has to act now, computed from the records' states (design 8.7, 8.8).

There is no inbox of stored messages. Each rule reads states and yields to-do items: (type, recipient, subject,
ask, the command that does it, since when, a note). An item leaves the list when the state changes, so nothing is
acknowledged and nothing piles up. The same table feeds `rl inbox`, the packs, the watcher (which opens or wakes the
recipient's session) and `rl doctor` (every unfinished record waits on someone, or on a dated external event, or on
another record someone waits on).

A record a role holds is not on its list while part of it waits on someone else or on something external (49):
a job before its expected end, a review round waiting for its reviewer, a task in a researcher's hands, a decision
request waiting for the coordinator or the user, a task whose prerequisites are not accepted yet. When that ends,
the item that says so comes to the holder. So a session has items only for what it can do now: that is what opens
it, wakes it, and lists it as "work but no open session" (ownership design 3.5).

Recipients are session names (coordinator, scientist-H1, researcher-T-0042, reviewer-RV-0036, advisor-AD-0003; in
older records scientist-T-0040) and "user".
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import gitops
from .project import limit, reviews_per_round
from .research import STAGE, began_as_draft, covering, task_design
from .reviews import (decided, ended, open_issues, open_notes, pass_key, round_author, round_ended, same_hypotheses,
                      target_text)
from .roles import scientist_of, session_name, task_of
from .runs import attempt_status, executing, hears, settled
from .schema import TASK_DONE
from .store import Tx
from .tasks import dispatch_wait
from .util import RLError, now_utc, parse_time


@dataclass
class Item:
    type: str
    to: str
    subject: str
    ask: str
    cmd: str
    since: str
    note: str | None = None
    frm: str | None = None
    extra: dict = field(default_factory=dict)

    def key(self) -> str:
        """The item's identity for the sessions' told record; a review item carries its pass, so a recheck on the
        same ticket is news to the reviewer and its verdict to the author; an item about a task its revision, so a
        task delivered again or returned again is news to the one it goes to.

        The rule for every key (design 2026-12-01, C1): two causes of the same topic are two items, so the key carries
        the instance of the cause (the event, decision, revision or pass that made it), and one cause is one key,
        whatever is booked meanwhile (more usage on a line already crossed, a reminder, a notice, a redrawn dialog)."""
        base = f"{self.type}:{self.subject}:{self.to}"
        resumed = f"+wait:{self.extra['dispatch_wait']}" if self.extra.get("dispatch_wait") else ""
        if "pass" in self.extra:
            return f"{base}#{self.extra['pass']}{resumed}"
        base = f"{base}@{self.extra['rev']}" if self.extra.get("rev") is not None else base
        came = self.extra.get("prerequisites")  # the prerequisites that came in while it was held: news once
        base += "" if not came else "+prerequisites" if came == "in" else f"+prerequisites:{came}"
        base += f"+gone:{self.extra['gone']}" if self.extra.get("gone") else ""  # one cancelled: news too
        base += f"+retry:{self.extra['retry']}" if self.extra.get("retry") else ""
        return base + resumed + (f"!{self.extra['msg']}" if self.extra.get("msg") else "")  # each message its own item

    def told_in(self, told: dict) -> bool:
        """Whether a session's told record (item key -> when) says it was told of this item: of its key; or, for an
        envelope line, of the key an older build gave the same line (without the instance of the crossing), when that
        notice was told after the crossing began: it covered it, and an upgrade does not tell it again. A crossing that
        began after that notice, or in the same second (the records say no more than seconds), is news: a notice told
        twice is the smaller loss (design 2026-12-01, C1; review point 2, second round)."""
        if self.key() in told:
            return True
        rev = str(self.extra.get("rev") or "")
        if self.type != "usage-line" or ":" not in rev:
            return False
        stamp = told.get(f"{self.type}:{self.subject}:{self.to}@{rev.split(':')[0]}")
        try:
            return bool(stamp) and parse_time(self.since) < parse_time(stamp)
        except (RLError, TypeError, ValueError):
            return False


TEST_PURPOSES = ("merge-test", "design-test", "review-test")  # runs that are not the task's evidence


def pass_of(r: dict) -> dict:
    """A review item's pass number (Item.key)."""
    return {"pass": len(r.get("passes") or [])}


def _ts(value: str | None) -> datetime:
    return parse_time(value) if value else datetime.now(timezone.utc)


def mentions(text: str | None, ref: str) -> bool:
    """Whether a text names a record id as a whole: AD-0004 is not D-0004, and RV-0002#F1 names RV-0002."""
    return re.search(rf"(?<![A-Za-z0-9-]){re.escape(ref)}(?![0-9])", text or "") is not None


def minutes_since(at: str | None, now: datetime | None = None) -> float:
    return ((now or datetime.now(timezone.utc)) - _ts(at)).total_seconds() / 60


# Events that do not change what is waited on: the watcher's own notices and reminders, and session bookkeeping.
# An item's age counts from the last change of its records, so a reminder never restarts its deadline.
QUIET_EVENTS = ("notice", "session.opened", "session.closed", "session.cleared", "session.failed",
                "session.trusted", "session.answered")


def _last_event(tx: Tx, ids: list[str]) -> str | None:
    times = [e["created_at"] for i in ids for e in tx.events(entity_id=i) if e["type"] not in QUIET_EVENTS]
    return max(times) if times else None


class Rules:
    """One pass over the records (read once, kept in memory) that yields every to-do item."""

    def __init__(self, tx: Tx, config: dict | None = None):
        self.tx = tx
        self.config = config or {}
        self.reports = gitops.REPORTS.get()  # False: only the work (gitops.work_only)
        self.tasks = tx.all("Task")
        self.by_id = {t["id"]: t for t in self.tasks}
        self.tickets = tx.all("Ticket")  # in id order, as reviews.latest_round reads them
        self.rounds: dict[tuple, list[dict]] = {}  # (task, review kind) -> its rounds in id order
        for t in self.tickets:
            if t["kind"] == "review" and t.get("task_id"):
                self.rounds.setdefault((t["task_id"], t.get("review_kind")), []).append(t)
        self._decided: dict[str, set[str]] = {}
        self.asks = tx.all("Ask")
        self.attempts = tx.all("Attempt")
        self.runs = {r["id"]: r for r in tx.all("Run")}
        self._work_attempts: dict[str, list[str]] = {}
        self._work_sequence: dict[str, int] = {}
        for attempt in self.attempts:
            run = self.runs.get(attempt["run_id"]) or {}
            if run.get("task_id") and run.get("purpose") not in TEST_PURPOSES:
                self._work_attempts.setdefault(run["task_id"], []).append(attempt["id"])
        self.test_attempts = {x["attempt"] for t in self.tasks for x in t.get("tests") or [] if x.get("attempt")}
        self.decisions = tx.all("Decision")
        self.messages = tx.all("Message")
        self.sessions = tx.all("Session")
        self.project = getattr(tx, "project", None)
        self.now = datetime.now(timezone.utc)
        self.items: list[Item] = []
        self._attempt_by_id: dict[str, dict] | None = None
        self._results: list[dict] | None = None
        self._usage_log: list[tuple[dict, dict, list[tuple[str | None, bool]]]] | None = None
        self._holders: dict[str, list[dict]] | None = None
        self._resumed: set[str] = set()

    # -- shared facts -------------------------------------------------------------------------------------------

    def ready(self, task: dict) -> bool:
        """Nothing it depends on is still to come: each is accepted or cancelled (tasks.waits_on)."""
        return not self.unfinished_deps(task)

    def children(self, tid: str) -> list[dict]:
        return [self.by_id[e["id"]] for e in self.tx.inc(tid, "part_of") if e["id"] in self.by_id]

    def scientist_for(self, task: dict) -> str:
        """Who answers for an execute or prep task: the one who made it (its scientist; the coordinator for a prep
        task of its own, or in older records the scientist such a task was handed to)."""
        if task["creator"] == "coordinator":
            return task.get("scientist_session") or "coordinator"
        return task["creator"]

    def task_jobs(self, tid: str) -> list[dict]:
        """The jobs of a task's runs with an executor (runs.executing: queued, running, unknown) before their expected end."""
        return [a for a in self.attempts if executing(a) and (a["execution_state"] == "queued"
                                     or (a.get("expected_end") and _ts(a["expected_end"]) > self.now))
                and (self.runs.get(a.get("run_id")) or {}).get("task_id") == tid]

    def elsewhere(self, who: str, task: dict, note: str | None) -> str | None:
        """A session kept open across tasks started in another checkout: the handoff names the one to work in."""
        s = next((x for x in reversed(self.sessions) if x["name"] == who and x["status"] == "open"), None)
        if not s or not s.get("cwd") or not task.get("worktree") or self.project is None:
            return note
        try:
            here = str(gitops.checkout_in(self.project, task["id"]))
        except RLError:  # no repository to say where (a project restored elsewhere): nothing to add
            return note
        if s["cwd"] == here:
            return note
        return f"work in {here} (your pane started in {s['cwd']})" + (f" · {note}" if note else "")

    def running_jobs(self, submitter: str) -> list[dict]:
        out = []
        for a in self.attempts:
            if a.get("submitted_by") != submitter or not executing(a):
                continue
            if a["execution_state"] == "queued" or (a.get("expected_end") and _ts(a["expected_end"]) > self.now):
                out.append(a)
        return out

    def waiting_rounds(self, task_ids: list[str]) -> list[dict]:
        return [t for t in self.tickets if t["kind"] == "review" and t["status"] == "waiting"
                and (t.get("task_id") in task_ids)]

    def open_asks(self, tid: str) -> list[dict]:
        return [a for a in self.asks if a.get("task_id") == tid and a["kind"] == "decision"
                and a["state"] in ("open", "forwarded")]

    def scientist_children_ready(self, kids: list[dict], holder: str | None) -> list[dict]:
        return [k for k in kids if k["state"] == "active" and k.get("holder") == holder
                and not self.unfinished_deps(k) and not self.waiting_rounds([k["id"]]) and not self.task_jobs(k["id"])
                and not self.dispatch_pending(k)]

    def scientist_waits(self, task: dict) -> str | None:
        """Why a scientist's task waits on someone else or on something external (None: it waits on the scientist).
        A task under it that the scientist does itself and that can go on is work for it now, whatever else waits."""
        kids = self.children(task["id"])
        holder = task.get("holder")
        if self.scientist_children_ready(kids, holder):
            return None
        own_wait = dispatch_wait(self.tx, task)
        if own_wait and own_wait.pending:
            return own_wait.text
        waiting = self.unfinished_deps(task)
        if waiting:
            return f"its prerequisites: {', '.join(d['id'] for d in waiting)}"
        for k in kids:
            if k.get("holder") == holder and self.dispatch_pending(k):
                return f"{k['id']} is waiting to resume dispatch work"
        held = [k for k in kids if k["state"] in ("open", "active") and k.get("holder") == holder
                and self.unfinished_deps(k)]  # a task of its own that waits on tasks outside the hypothesis (C7)
        if held:
            return f"prerequisites of {held[0]['id']}: {', '.join(d['id'] for d in self.unfinished_deps(held[0]))}"
        mine = [task["id"]] + [k["id"] for k in kids]
        with_researchers = [k["id"] for k in kids if k["state"] in ("active",) and k.get("holder", "").startswith(
            "researcher-")]
        if with_researchers:
            return f"tasks with researchers: {', '.join(with_researchers)}"
        rounds = self.waiting_rounds(mine) + [t for t in self.tickets if t["kind"] == "review"
                                              and t["status"] == "waiting"
                                              and t.get("review_kind") in ("conclusion", "plan")
                                              and t.get("task_id") == task["id"]]
        if rounds:
            return f"review {rounds[0]['id']} with its reviewer"
        if self.open_asks(task["id"]):
            return f"decision request {self.open_asks(task['id'])[0]['id']}"
        consult = [t for t in self.tickets if t["kind"] == "advice" and t["status"] == "waiting"
                   and t.get("requested_by") == holder]
        if consult:
            return f"advice {consult[0]['id']}"
        jobs = self.running_jobs(holder) if holder else []
        if jobs:
            return f"job {jobs[0]['id']} {attempt_status(jobs[0])}"
        return None

    def unfinished_deps(self, task: dict) -> list[dict]:
        """The prerequisites a task still waits on (a cancelled one will never come: it is not waited on)."""
        return [d for d in self.deps(task) if d["state"] not in TASK_DONE]

    def behind(self, task: dict) -> str | None:
        """The accepted prerequisites whose merge commit is not in the task's branch (it was made before they were
        accepted, however it changed hands since): its holder merges what they were accepted into (the mainline, or the
        route's branch). Read from git, so a claim, a
        dispatch or an answer on the way changes nothing (design 11, item 15). None when they are all in."""
        deps = [d for d in self.deps(task) if d["state"] == "accepted" and d.get("merge_commit")]
        if not deps or not task.get("branch") or self.project is None:
            return None
        # does the branch, where it is now, hold each merge commit: asked outside the lock, nothing is claimed unsaid
        late = [d["id"] for d in deps if gitops.holds_known(self.project, d["merge_commit"], task["branch"]) is False]
        return ",".join(sorted(late)) or None

    def researcher_waits(self, task: dict) -> str | None:
        wait = dispatch_wait(self.tx, task)
        if wait and wait.pending:
            return wait.text
        waiting = self.unfinished_deps(task)
        if waiting:
            return f"its prerequisites: {', '.join(d['id'] for d in waiting)}"
        rounds = self.waiting_rounds([task["id"]])
        if rounds:
            return f"review {rounds[0]['id']}"
        jobs = self.task_jobs(task["id"])
        if jobs and all(a["execution_state"] != "queued" for a in jobs):
            return f"job {jobs[0]['id']} {attempt_status(jobs[0])}"
        return None

    def queued_work(self, task: dict) -> tuple[str, list[str]]:
        queued = [a for a in self.task_jobs(task["id"]) if a["execution_state"] == "queued"]
        if not queued:
            return "", []
        relevant = [self.runs[a["run_id"]] for a in self.attempts if a["run_id"] in self.runs
                    and self.runs[a["run_id"]].get("task_id") == task["id"]
                    and (executing(a) or a["outcome"] == "success")]
        occupied = {(r.get("arm"), r.get("seed")) for r in relevant}
        exp = task_design(self.tx, task["id"]) if task["kind"] == "execute" else None
        arms = ((exp or {}).get("manifest") or {}).get("arms") or []
        free = [f"{arm.get('name')} seed {seed}" for arm in arms for seed in (arm.get("seeds") or [None])
                if (str(arm["name"]), str(seed)) not in occupied and (str(arm["name"]), None) not in occupied]
        note = ", ".join(f"{a['id']} (run {a['run_id']}, arm {self.runs[a['run_id']].get('arm')}, "
                         f"seed {self.runs[a['run_id']].get('seed')})" for a in queued)
        return f"observe the queued attempts: {note}", free

    def since(self, ids: list[str], fallback: str | None = None) -> str:
        return _last_event(self.tx, ids) or fallback or now_utc()

    def add(self, **kw) -> None:
        self.items.append(Item(**kw))

    def dispatch_pending(self, task: dict) -> bool:
        wait = dispatch_wait(self.tx, task)
        return bool(wait and wait.pending)

    def task_action(self, task: dict | None, **kw) -> None:
        wait = dispatch_wait(self.tx, task) if task and kw["to"] == task.get("holder") else None
        if wait:
            if wait.pending:
                return
            kw["extra"] = {**kw.get("extra", {}), "dispatch_wait": wait.instance}
            kw["since"] = max(kw["since"], wait.since)
            kw["note"] = " · ".join(filter(None, (kw.get("note"), wait.text)))
            self._resumed.add(task["id"])
        self.add(**kw)

    def dispatch_wait_items(self) -> None:
        for task in self.tasks:
            wait = dispatch_wait(self.tx, task)
            if not wait or not task.get("holder") or task["id"] in self._resumed:
                continue
            self.add(type="dispatch-wait" if wait.pending else "dispatch-resumed", to=task["holder"],
                     subject=task["id"], since=wait.since, extra={"dispatch_wait": wait.instance},
                     ask=wait.text if wait.pending else f"check {wait.target} before continuing {task['id']}",
                     cmd=f"rl show {wait.target}", note=wait.text if not wait.pending else None)

    def attempt_by_id(self) -> dict[str, dict]:
        """The attempts by id, built once for a pass (a rule that looks one up per task builds none of its own)."""
        if self._attempt_by_id is None:
            self._attempt_by_id = {a["id"]: a for a in self.attempts}
        return self._attempt_by_id

    def results(self) -> list[dict]:
        """Every result, read once for a pass."""
        if self._results is None:
            self._results = self.tx.all("Result")
        return self._results

    def holders(self) -> dict[str, list[dict]]:
        """The tasks by the session that holds them, built once for a pass from the tasks it has read (roles.task_of asks
        for a session's other tasks: a rule that asks it per task and session scans no label of its own)."""
        if self._holders is None:
            self._holders = {}
            for t in self.tasks:
                if t.get("holder"):
                    self._holders.setdefault(t["holder"], []).append(t)
        return self._holders

    def usage_log(self) -> list[tuple[dict, dict, list[tuple[str | None, bool]]]]:
        """Every run.usage event in log order with the Usage record it is about and what that record covers: for each
        attempt, the task its run belongs to and whether it ran on this machine (it counts no usage). Read once for a
        pass: the replay of each hypothesis task (usage) filters this, it does not read the records again (design
        2026-12-01, A5, C1)."""
        if self._usage_log is None:
            from .usage_view import on_this_machine
            local: dict[str, bool] = {}
            log = []
            for e in self.tx.events("run.usage"):
                u = self.tx.get(e["entity_id"], "Usage")
                if u is None:
                    continue
                covered = []
                for c in self.tx.out(u["id"], "covers"):
                    att = self.attempt_by_id().get(c["id"]) or self.tx.get(c["id"], "Attempt")
                    if att is None:
                        covered.append((None, False))
                        continue
                    if att["id"] not in local:
                        local[att["id"]] = on_this_machine(self.tx, att)
                    covered.append(((self.runs.get(att["run_id"]) or {}).get("task_id"), local[att["id"]]))
                log.append((e, u, covered))
            self._usage_log = log
        return self._usage_log

    # -- the rules ----------------------------------------------------------------------------------------------

    def run(self) -> list[Item]:
        for rule in (self.scientist_tasks, self.researcher_tasks, self.task_results, self.reviews, self.advice,
                     self.jobs, self.coordinator, self.user, self.asks_answered, self.upstream, self.usage,
                     self.dialogue, self.sessions_blocked, self.stopped, self.other_worktrees,
                     self.dispatch_wait_items, self.session_closures):
            rule()
        return self.items

    def other_worktrees(self) -> None:
        """The worktrees of accepted hypothesis (and older tree and phase) tasks, and of cancelled tasks of any kind:
        reported like an execute task's once nothing under them needs them (5.3; 2026-12-08, 3.4)."""
        for t in self.tasks:
            if (t["state"] == "accepted" and t["kind"] not in ("execute", "prep")) or t["state"] == "cancelled":
                self.cleanup_worktree(t)

    def scientist_tasks(self) -> None:
        """Hypothesis tasks, on the list of the scientist of their hypothesis unless they wait on others (and, in
        older records, phase and tree tasks and public prep tasks handed to a scientist)."""
        for t in self.tasks:
            if t["kind"] in ("hypothesis", "tree", "phase"):
                who = scientist_of(t)
                if t["state"] == "open" and not t.get("holder") and t.get("released_at") and self.ready(t):
                    # released before its prerequisites were accepted, and not handed on since (older records, or
                    # a worktree that could not be made): its session takes it
                    self.add(type=f"{t['kind']}-task", to=who, subject=t["id"], ask=f"claim {t['id']}, then work on it",
                             cmd=f"rl task claim {t['id']}", since=t.get("released_at") or now_utc(),
                             frm="coordinator", note=t.get("reason"))
                elif t["state"] == "active" and t.get("holder") == who:
                    if self.dispatch_pending(t):
                        for child in self.scientist_children_ready(self.children(t["id"]), who):
                            self.task_action(child, type="task-card", to=who, subject=child["id"],
                                             ask=f"continue {child['id']}: {child['title']}",
                                             cmd=f"rl show {child['id']}", since=self.since([child["id"]]),
                                             extra={"rev": child["revision"]})
                        continue
                    waits = self.scientist_waits(t)
                    if waits:
                        continue
                    targets = ', '.join(e['id'] for e in self.tx.out(t['id'], 'targets'))
                    ask = {"hypothesis": f"test {targets}", "tree": "an older tree task: deliver or ask the "
                           "coordinator to cancel it", "phase": "write the phase conclusion"}[t["kind"]]
                    kids = self.children(t["id"])
                    ended = [k for k in kids if k["state"] in TASK_DONE]
                    if kids and len(ended) == len(kids) and t["kind"] == "hypothesis":
                        ask = (f"its tasks have ended: design the next one, or write the verdict on {targets} "
                               "(rl decide --kind verdict ..), have it reviewed, deliver")
                    # each return is news, and so is each of its tasks ending: a scientist that ended its turn
                    # after accepting the last one is woken for the verdict (Codex trial, 11-25)
                    rev = t["revision"] if t.get("return_note") else f"done{len(ended)}" if ended else None
                    # and so is the end of a wait on its prerequisites (accepted or cancelled): the scientist that
                    # waited is woken (design 11, item 15)
                    came = ",".join(sorted({d["id"] for x in [t] + [k for k in kids if k.get("holder") == who]
                                            for d in self.deps(x) if d["state"] in TASK_DONE}))
                    self.task_action(t, type=f"{t['kind']}-task" if not t.get("return_note") else "returned", to=who,
                             subject=t["id"], ask=ask, cmd=f"rl task deliver {t['id']}",
                             extra={**({"rev": rev} if rev is not None else {}),
                                    **({"prerequisites": came} if came else {})},
                             since=self.since([t["id"]] + [k["id"] for k in self.children(t["id"])]),
                             frm="coordinator", note=self.elsewhere(who, t, self.with_flags(t, t.get("return_note"))))
            elif t["kind"] == "prep" and t["creator"] == "coordinator" and t.get("scientist_session") \
                    and t["state"] not in TASK_DONE:
                if t["state"] == "blocked":
                    self.add(type="prep-to-scientist", to=t["scientist_session"], subject=t["id"],
                             extra={"rev": t["revision"]},
                             ask="answer the blocker, change the requirement or done check, or cancel",
                             cmd=f"rl task answer {t['id']} | rl task cancel {t['id']}", since=self.since([t["id"]]),
                             frm="coordinator", note=t.get("block_note"))

    def with_flags(self, rec: dict, note: str | None) -> str | None:
        """A to-do note with the record's process flags after it, those not settled since (5.1; llm-opt bugfix
        design 5.3): the receiver sees what still stands."""
        from .flags import short
        found = short(rec, self.tx, self.project)
        return " · ".join(x for x in (note, found) if x) or None

    def merge_check(self, t: dict) -> None:
        """An accepted task whose merge commit nobody tested (llm-opt bugfix design 1.3): its acceptor tests the
        mainline or its route's branch (merge-check), or, when that failed its tests, repairs or reverts it
        (merge-failed)."""
        from .tasks import acceptance_made_merge, decider, merge_flag, merge_state, refuted, target_label
        if self.project is None:
            return
        lab = target_label(t.get("merge_into"))  # what the acceptance merged into: the mainline, or its route's branch
        owed = merge_flag(t)
        if owed:  # a check is owed: what it may need of git is all named now, in the first pass of the warm-up
            self.want_git_for_merge_check(t, owed["about"]["commit"])
        state = merge_state(self.tx, self.project, t)
        if state is None or state.outcome in ("pass", "unknown"):
            return
        to = decider(t)
        m = merge_flag(t)["about"]["commit"] if merge_flag(t) else t["merge_commit"]
        if state.outcome == "fail":
            made = acceptance_made_merge(self.tx, t)  # two facts: whether this acceptance moved the mainline, and
            if made is False:  # what the commit tests as; a mainline that held the delivery has no merge to take back
                ask = (f"{lab} at {state.commit[:12]} fails {t['id']}'s tests, but {t['id']}'s acceptance did "
                       f"not move {lab} (it held the delivery already): open a repair task")
            else:
                ask = (f"{lab} at {state.commit[:12]} fails {t['id']}'s tests: open a repair task, or take "
                       f"the change back off {lab}")
            cmd = f"rl task create .. | {revert_command(self.project, t, m, made)}"
            self.add(type="merge-failed", to=to, subject=t["id"], extra={"rev": state.key}, ask=ask, cmd=cmd,
                     since=self.since([t["id"]]), frm=(state.record or {}).get("by") or "cli",
                     note=f"{state.text()}: {(state.record or {}).get('detail') or ''}"[:300])
            return
        # a check due again because a source check took back a result's credit (a later report of the same job:
        # task.test-source) is news again (010-012, 4.4); a result refuted from the start never had credit
        withdrawn = [e["summary"].split(":", 1)[0] for e in self.tx.events("task.test-source", t["id"])
                     if refuted((e.get("summary") or "").split(": ", 1)[-1])]
        self.add(type="merge-check", to=to, subject=t["id"], extra={"rev": withdrawn[-1]} if withdrawn else {},
                 ask=f"test {lab}: {t['id']}'s merge commit "
                 f"{m[:12]} has no passing test", cmd=f"rl task test {t['id']}", since=self.since([t["id"]]),
                 frm="cli", note=merge_check_steps(self.project, t, m))

    def want_git_for_merge_check(self, t: dict, merge_commit: str) -> None:
        """Everything a merge check that is owed can come to need of git, asked for in one pass (design 2026-12-01, A3): the
        tree of the merge commit and of every commit a test of the task was recorded at (which results count is decided
        by comparing them), where the mainline is, and the worktree's head and changes. Each is known, or collected for the
        warm-up to ask outside the lock, or answered unknown: the rule does not find them one link of the chain per
        pass, so a cold command computes the to-do list twice, not three times."""
        from .project import tests_mode
        gitops.tree_of(self.project, merge_commit)
        for done in t.get("tests") or []:
            if done.get("commit"):
                gitops.tree_of(self.project, done["commit"])
        gitops.mainline_known(self.project, t.get("merge_into"))
        if tests_mode(self.project.config) != "job" and gitops.worktree_path(self.project, t["id"]).is_dir():
            gitops.head_known(self.project, t["id"])
            gitops.dirty_known(self.project, t["id"])

    def cleanup_worktree(self, t: dict) -> None:
        """An ended (accepted or cancelled) task's worktree that the records need nothing from any more (design
        2026-11-30 bugfix 010-012, 5.3; 2026-12-08, 3.4): reported to the one who decides (to the coordinator when that
        one's session is closed); it leaves once the directory is gone or a reason to keep it appears. It is only
        listed (DELIVERY). The commands that delete its branch, locally and on the remote, come with it where git has
        said the merge target holds it."""
        from . import branches, gitops
        from .tasks import _holder_note, _results_in, branch_lines, cleanup_waits, decider, ended_target, removal_text
        if self.project is None or not t.get("worktree") or not self.reports:
            return
        path = gitops.worktree_path(self.project, t["id"])
        if not path.is_dir() or cleanup_waits(self.tx, self.project, t):
            return
        here, maybe = _results_in(self.tx, self.project, t, path, self.runs, self.attempt_by_id(), self.results())
        if here or maybe:  # the acceptance's own hint asks the acceptor to look at those
            return
        to = decider(t)
        if to != "coordinator" and not any(s["name"] == to and s["status"] == "open" for s in self.sessions):
            to = "coordinator"
        branch = t.get("branch") or gitops.branch_name(self.project, t["id"])
        facts = branches.facts_known(self.project, branch, ended_target(self.tx, t))
        nested = branches.nested_known(self.project, path)  # inside it: removing this one takes them along
        unsaved = branches.unsaved_known(self.project, t["id"])  # a detached commit no branch has ("": none)
        if nested is None or unsaved is None:  # git has not said: no removal command from half an answer (rl doctor asks again)
            return
        where = branches.merge_where_known(self.project, t)
        what = "accepted" if t["state"] == "accepted" else "cancelled"
        remove = [f"git worktree remove {e.name}" for e in nested] + [f"git worktree remove {path}"]  # (nested ones first)
        self.add(type="cleanup-worktree", to=to, subject=t["id"], ask=f"remove {t['id']}'s worktree if nothing in "
                 "it is needed", cmd=" && ".join(remove),
                 since=self.accepted_at(t) if what == "accepted" else self.since([t["id"]]), frm="cli",
                 note=removal_text(t["id"], path, branch_lines(self.tx, self.project, t, facts), _holder_note(t),
                                   branches.extra_lines(self.project, nested, where, limit=None), unsaved or None))

    def accepted_at(self, t: dict) -> str:
        """When a task was accepted, by its task.accepted event (the last one: a task accepted again after an interrupted
        acceptance); else the latest change of its records."""
        said = self.tx.events("task.accepted", t["id"])
        return said[-1]["created_at"] if said else self.since([t["id"]])

    def researcher_tasks(self) -> None:
        for t in self.tasks:
            if t["kind"] not in ("execute", "prep"):
                continue
            who = session_name("researcher", t["id"])
            if t["state"] == "open" and t["creator"] == "coordinator" and t.get("released_at") and not t.get("holder") \
                    and self.ready(t):
                # released before its prerequisites were accepted and not handed on since: its session takes it
                self.add(type="prep-task", to=who, subject=t["id"], ask=f"claim {t['id']}, write the code, run it "
                         "until the done check passes, deliver", cmd=f"rl task claim {t['id']}",
                         since=t["released_at"], frm="coordinator", note=t.get("requirement"))
            holder = t.get("holder") or ""
            if t["state"] == "active" and holder.startswith("researcher-") and not self.researcher_waits(t):
                who = holder
                kind = "returned" if t.get("return_note") else "merge-conflict" if t.get("merge_state") == "conflict" \
                    else "task-card"
                note = t.get("return_note") or t.get("merge_note") or t.get("answer_note") or t.get("dispatch_note")
                extra = {"rev": t["revision"]}  # an answer to its blocker or a return is news on the same card
                gone = [d["id"] for d in self.deps(t) if d["state"] == "cancelled"]
                came = self.behind(t)
                if came:  # its branch was made before they were in (a dependency found later, a task taken early)
                    from .tasks import target_label
                    into = " and ".join(sorted({target_label(d.get("merge_into")) for d in self.deps(t)
                                                if d["id"] in came.split(",")}))
                    note = (f"{came.replace(',', ', ')} is accepted and not in the branch: merge {into} into it"
                            + (f" · {note}" if note else ""))
                ended = ",".join(sorted(d["id"] for d in self.deps(t) if d["state"] in TASK_DONE))
                if ended:  # news to a researcher that waited on them, whether or not its branch has them already
                    extra = {**extra, "prerequisites": ended}
                note = self.elsewhere(who, t, note)
                if gone:
                    note = (f"{', '.join(gone)}, which it depended on, was cancelled: go on without it, or block"
                            + (f" · {note}" if note else ""))
                    extra = {**extra, "gone": ",".join(gone)}
                queued, free = self.queued_work(t)
                if queued:  # told in the ask and the note, not in the key: the researcher's own queue does not renew the card
                    note = " · ".join(filter(None, [queued, note]))
                    ask = queued + (f"; continue independent work on {', '.join(free)}" if free else "")
                else:
                    ask = ("fix engineering findings, run, deliver" if t["kind"] == "execute"
                           else "write the code, pass the done check, deliver")
                self.task_action(t, type=kind, to=who, subject=t["id"], extra=extra,
                         ask=ask,
                         cmd=f"rl pack --for {who}" if queued else f"rl task deliver {t['id']}", since=self.since([t["id"]]), frm=t["creator"],
                         note=self.with_flags(t, note))

    def task_results(self) -> None:
        """What comes back to the one who made a task: its conclusion, a merge conflict, a blocker, its
        prerequisites accepted."""
        from .tasks import decider
        for t in self.tasks:
            if t["kind"] not in ("execute", "prep"):
                continue
            sci = self.scientist_for(t)
            public = t["creator"] == "coordinator"
            if t["state"] in ("delivered", "merging") and t.get("merge_state") == "merging":
                # an acceptance that did not finish, of this version or an older one (llm-opt bugfix design 1.3,
                # step 6): the one who accepts finishes it; it lasts seconds when nothing is interrupted
                self.add(type="acceptance-unfinished", to=decider(t), subject=t["id"], extra={"rev": t["revision"]},
                         ask=f"the acceptance of {t['id']} did not finish: rl task accept {t['id']} finishes it",
                         cmd=f"rl task accept {t['id']}", since=self.since([t["id"]]), frm="cli",
                         note=f"merge commit {(t.get('merge_commit') or '?')[:12]}")
            elif t["state"] == "delivered":
                conflict = t.get("merge_state") == "conflict"
                # a public preparation task waits on the coordinator whatever its flags say (its automatic
                # acceptance may have stopped before it began)
                to = decider(t) if public else sci
                ask = f"accept {t['id']} (it merges) or return it"
                if conflict:
                    from .tasks import merge_target, target_label
                    lab = target_label(merge_target(self.tx, t))  # what the acceptance merges into
                    if not (t.get("merge_note") or "").startswith("merge conflict"):  # the target could not move: not the code's
                        ask = (f"{t['id']} did not merge ({lab} could not move, as the note says): clear what the note "
                               "names, then accept it again (rl task accept), or return it")
                    else:
                        ask = (f"its researcher merges {lab} into the branch and delivers again, or open a small "
                               "task to resolve it" if not public else
                               f"{t['id']} did not merge: accept it again or return it")
                elif t["kind"] == "execute":
                    ask += "; check the raw artifacts the dispatch note does not cover"
                self.add(type="merge-conflict" if conflict else "task-conclusion", to=to, subject=t["id"],
                         extra={"rev": t["revision"]}, ask=ask,
                         cmd=f"rl task accept {t['id']} | rl task return {t['id']} --reason ..",
                         since=t.get("delivered_at") or now_utc(), frm=t.get("holder"),
                         note=self.with_flags(t, t.get("merge_note") if conflict else t.get("state_note")
                                              or t.get("conclusion")))
            elif t["state"] == "accepted":
                self.merge_check(t)
                self.cleanup_worktree(t)
            elif t["state"] == "blocked":
                self.add(type=f"{t.get('block_reason') or 'design'}-block", to=sci, subject=t["id"],
                         extra={"rev": t["revision"]},  # blocked again later: news again
                         ask="answer, change the design or mandate, or cancel",
                         cmd=f"rl task answer {t['id']} --text .. | rl task cancel {t['id']} --reason ..",
                         since=self.since([t["id"]]), frm=t.get("holder"), note=t.get("block_note"))
            elif t["state"] == "open" and not public and not t.get("worktree") and self.ready(t):
                # its prerequisites are in (or cancelled) and nobody works on it yet: its creator starts it. One
                # dispatched while it waited normally went to its researcher at the acceptance (tasks._after_accept)
                deps = self.deps(t)
                gone = [d["id"] for d in deps if d["state"] == "cancelled"]
                note = f"{', '.join(gone)}, which it depended on, was cancelled" if gone else None
                if t.get("holder"):
                    self.add(type="prerequisites-accepted", to=t["creator"], subject=t["id"],
                             ask=f"dispatch {t['id']} again so its researcher starts, or cancel it",
                             cmd=f"rl task dispatch {t['id']} | rl task cancel {t['id']} --reason ..",
                             since=self.since([d["id"] for d in deps], t.get("created_at")), frm="cli", note=note)
                else:
                    self.add(type="prerequisites-accepted", to=t["creator"], subject=t["id"],
                             ask=f"claim {t['id']}, write its code or dispatch it",
                             cmd=f"rl task claim {t['id']} | rl task dispatch {t['id']}",
                             since=self.since([d["id"] for d in deps], t.get("created_at")), frm="cli", note=note)

    def reviews(self) -> None:
        """Review rounds (2026-11-27, chapter 6). The reviewer has the review that waits. The author has the verdict
        while the round waits on it (findings open after the first review: fix and ask for the recheck, or go on).
        When a round ends, its next step is an item on the work it reviewed (the task, or the draft): dispatch, go
        on, or finalize, until the author moves on; the ended round itself is on no list (4). Nothing of a round is
        on anyone's list once its task ended or a newer round on the same work was opened, nor once its author went
        on (dispatched, ran, delivered, wrote a newer draft): those rounds rest until their task ends (self.resting,
        which rl doctor reads)."""
        self.resting: set[str] = set()
        decisions = {d["id"]: d for d in self.decisions}
        for r in self.tickets:
            if r["kind"] != "review":
                continue
            task = self.by_id.get(r.get("task_id") or "")
            if task and task["state"] in TASK_DONE:
                self.resting.add(r["id"])
                continue
            reviewer = session_name("reviewer", r["id"])
            p = (r.get("passes") or [{}])[-1]
            if r["status"] == "waiting":
                tests = [a for a in self.attempts if self.runs.get(a["run_id"], {}).get("ticket_id") == r["id"]]
                running = [a for a in tests if executing(a)  # with an executor: a job registered and not submitted holds
                           and a.get("expected_end") and _ts(a["expected_end"]) > self.now]  # nobody (C2)
                if running:
                    continue
                at, n = target_text(p), len(r.get("passes") or [])
                note = p.get("question")
                moved = (p.get("retargeted") or [{}])[-1]
                if p.get("retargeted"):
                    diff = f"git diff {moved['commit'][:12]} {p['commit'][:12]}" if moved.get("commit") and \
                        p.get("commit") else f"rl show {p.get('target')}"
                    note = f"moved from {target_text(moved)} to {at} by {moved.get('by')}: {diff}" + (
                        f" · {note}" if note else "")
                self.add(type="review-request", to=reviewer, subject=r["id"],
                         ask=f"{'recheck' if n > 1 else 'review'} {r.get('target_id')} at {at} (review {n} of "
                             f"{reviews_per_round(self.config)})",
                         cmd=f"rl review answer {r['id']} --at {at} --verdict pass|fail ..",
                         since=p.get("retargeted_at") or p.get("requested_at") or r["created_at"],
                         frm=p.get("requested_by"), note=self.with_flags(r, note), extra={"pass": pass_key(r)})
                continue
            if r.get("review_kind") not in ("design", "conclusion", "plan") or r["status"] == "escalated":
                self.resting.add(r["id"])  # older records: tree rounds, escalated rounds
                continue
            d = decisions.get(p.get("target") or r.get("target_id") or "") if r["review_kind"] != "design" else None
            if self.superseded(r, d, decisions):
                self.resting.add(r["id"])  # a newer round on the same work says what comes next
                continue
            author = round_author(self.tx, r)
            if task and task.get("holder") == author and self.dispatch_pending(task):
                self.resting.add(r["id"])
                continue
            left = open_issues(r)  # medium or high: a low note asks for no recheck (design 12-01, F10)
            notes = open_notes(r)
            over = ended(r, task, reviews_per_round(self.config))
            how = (f"{r['id']} passed" if r["status"] == "passed" and not left else
                   f"{r['id']} ended ({r['status']}) with {len(left)} finding(s) open, flagged on it")
            how += f" ({len(notes)} low note(s): the author may skip them)" if notes else ""

            def listed(found: list[dict]) -> str | None:
                return "; ".join(f"F{f['n']} {f['category']}/{f['severity']}/{f['status']}: {f['text'][:80]}"
                                 for f in [*found[:4], *(notes[:2] if len(found) < 4 else [])]) or None
            since = r.get("answered_at") or now_utc()
            if r["review_kind"] == "design":
                if not task or task["state"] != "active" or task.get("holder") != author \
                        or self.went_on(task["id"], r["id"]):
                    self.resting.add(r["id"])  # its author went on (or the task is with someone else now)
                    continue
                work = task["id"]
                if not over:
                    self.task_action(task, type="review-verdict", to=author, subject=r["id"], frm=reviewer, since=since,
                             ask=(f"{len(left)} finding(s) open: fix them (or reject one with its reason: rl review "
                                  f"reject {r['id']}#Fn --reason ..; rl guide review-talk), then ask for the recheck; "
                                  "or go on, and they stay on the record") if left else
                             "it failed with only low notes (which may be skipped): read the answer, then ask for "
                             "the recheck or go on" if notes and not left else
                             "it failed without findings: read the answer, fix, then ask for the recheck",
                             cmd=f"rl review request {work} --recheck-of {r['id']}",
                             note=self.with_flags(r, listed(left)), extra={"pass": pass_key(r)})
                elif author.startswith("scientist-"):
                    self.task_action(task, type="review-verdict", to=author, subject=work, frm=reviewer, since=since,
                             ask=f"{how}: dispatch {work}", cmd=f"rl task dispatch {work} --note ..",
                             note=self.with_flags(r, listed(left) if dispatch_wait(self.tx, task) else None),
                             extra={"pass": f"{r['id']}.{pass_key(r)}"})
                else:
                    self.task_action(task, type="review-verdict", to=author, subject=work, frm=reviewer, since=since,
                             ask=f"{how}: go on with {work} ("
                                 + ("run, then deliver)" if task["kind"] == "execute" else "pass the done check, "
                                                                                          "deliver)"),
                             cmd="rl pack", note=self.with_flags(r, listed(left) if dispatch_wait(self.tx, task) else None),
                             extra={"pass": f"{r['id']}.{pass_key(r)}"})
                continue
            kinds = ("route",) if r["review_kind"] == "plan" else ("verdict", "stop")
            newer = [x for x in self.decisions if r.get("task_id") and x.get("task_id") == r["task_id"] and d
                     and x["id"] != d["id"] and x["kind"] in kinds and x["created_at"] > since
                     and (r["review_kind"] != "plan" or began_as_draft(self.tx, x))  # a choice recorded at once is no plan
                     and same_hypotheses(self.draft_targets(x["id"]), self.draft_targets(d["id"]))]
            if not d or d["state"] != "draft" or newer or (task and task["state"] not in ("active", "blocked")):
                self.resting.add(r["id"])  # finalized, superseded by a newer draft, or its task delivered
                continue
            if r["review_kind"] == "plan":
                self.plan_verdict(r, d, task, author, reviewer, since, left, notes, over, how, listed)
                continue
            if not over:
                self.task_action(task, type="review-verdict", to=author, subject=r["id"], frm=reviewer, since=since,
                         ask=(f"{len(left)} finding(s) open: write the revised draft (rl decide ..) and ask for the "
                              f"recheck, or reject a finding with its reason (rl review reject {r['id']}#Fn --reason "
                              "..; rl guide review-talk); or go on, and they stay on the record") if left else
                             "it failed with only low notes (which may be skipped): read the answer, then write the "
                             "revised draft and ask for the recheck, or go on",
                         cmd=f"rl review request D-y --recheck-of {r['id']}",
                         note=self.with_flags(r, listed(left)), extra={"pass": pass_key(r)})
            else:
                self.task_action(task, type="review-verdict", to=author, subject=d["id"], frm=reviewer, since=since,
                         ask=f"{how}: finalize {d['id']}" + ("" if r["status"] == "passed" and not left else
                                                             " (the flags go with it), or write a new draft and "
                                                             "open a new round"),
                         cmd=f"rl decide --final {d['id']}", note=self.with_flags(r, None),
                         extra={"pass": f"{r['id']}.{pass_key(r)}"})

    def plan_verdict(self, r: dict, d: dict, task: dict | None, author: str, reviewer: str, since: str, left: list[dict],
                     notes: list[dict], over: bool, how: str, listed) -> None:
        """The author's item on a plan review (design 2026-12-07, 5.2): when it passed, finalize the route decision and
        add its stages; when it did not, revise the proposal and ask again, or add no stage and report to the user that
        the route has nothing left to do (rl guide extend-route)."""
        route = next(iter(sorted(self.draft_targets(d["id"]))), "H-x")
        asking = f'rl request --stuck "{r["id"]}: .." --options .. --recommend ..'  # the review's id says what it is about
        report = f"add no stage and report: {asking} (rl guide extend-route)"
        if r["status"] != "passed" and self.reported(author, task, since, (r["id"], d["id"])):
            self.resting.add(r["id"])  # it did what the item says: its report is with the coordinator and the user
            return
        if r["status"] == "passed":  # (the last review of a round passes it with findings still open: flagged)
            self.task_action(task, type="review-verdict", to=author, subject=d["id"], frm=reviewer, since=since,
                     ask=f"{how}: rl decide --final {d['id']}" + (" (the flags go with it)" if left else "")
                         + f", then add its stages: rl hypothesis add --kind stage --parent {route} .. "
                           f"--motivated-by {d['id']}",
                     cmd=f"rl decide --final {d['id']}", note=self.with_flags(r, listed(left) if left else None),
                     extra={"pass": f"{r['id']}.{pass_key(r)}"})
        elif not over:
            what = f"{len(left)} finding(s) open" if left else "no finding, but it did not pass"
            self.task_action(task, type="review-verdict", to=author, subject=r["id"], frm=reviewer, since=since,
                     ask=f"the plan review did not pass ({what}): write the revised draft (rl decide --kind route "
                         f"--draft ..) and ask for the recheck, or {report}",
                     cmd=f"rl review request D-y --recheck-of {r['id']}",
                     note=self.with_flags(r, listed(left)), extra={"pass": pass_key(r)})
        else:
            self.task_action(task, type="review-verdict", to=author, subject=d["id"], frm=reviewer, since=since,
                     ask=f"{how}: the stages are not accepted as proposed. {report[0].upper() + report[1:]}; or "
                         f"finalize {d['id']} (the flags go with it) and add them all the same",
                     cmd=asking, note=self.with_flags(r, listed(left)), extra={"pass": f"{r['id']}.{pass_key(r)}"})

    def reported(self, author: str, task: dict | None, since: str, refs: tuple[str, ...]) -> bool:
        """Whether the author put a request to the coordinator on its task since `since` that names the review or its
        draft (rl request --stuck "RV-x: .."): the report a failed plan review asks for. Another request on the task is
        about something else."""
        return bool(task) and any(a["by"] == author and a.get("task_id") == task["id"] and a["created_at"] >= since
                                  and any(mentions(a.get("stuck"), ref) for ref in refs) for a in self.asks)

    def draft_targets(self, decision_id: str) -> set[str]:
        """The hypotheses a draft decides (its decides edges), read once for a pass."""
        if decision_id not in self._decided:
            self._decided[decision_id] = decided(self.tx, decision_id)
        return self._decided[decision_id]

    def superseded(self, r: dict, d: dict | None, decisions: dict[str, dict]) -> bool:
        """Whether a newer round of the same task is on the same work. A design round's work is the task. A conclusion
        round's is the hypotheses its draft decides: a task holds several stages, and a round on one stage's draft says
        nothing of another's (review point 1, finding 1)."""
        same_task = self.rounds.get((r.get("task_id"), r.get("review_kind")), [])
        later = same_task[[x["id"] for x in same_task].index(r["id"]) + 1:] if r.get("task_id") else []
        if r["review_kind"] not in ("conclusion", "plan"):
            return bool(later)
        if not d:
            return False
        mine = self.draft_targets(d["id"])
        for x in later:
            theirs = decisions.get((x.get("passes") or [{}])[-1].get("target") or x.get("target_id") or "")
            if theirs and same_hypotheses(mine, self.draft_targets(theirs["id"])):
                return True
        return False

    def went_on(self, task_id: str, rv: str) -> bool:
        """A non-test attempt was registered or first bound to a scheduler job after the last answer."""
        # review.settled: older records (an escalated finding settled by the scientist)
        answered = [e["seq"] for kind in ("review.answered", "review.settled")
                    for e in self.tx.events(kind, rv)]
        if not answered:
            return False
        if task_id not in self._work_sequence:
            last = 0
            for att in self._work_attempts.get(task_id, ()):
                registered = self.tx.events("run.register", att)
                last = max(last, registered[-1]["seq"] if registered else 0, self.first_submission(att))
            self._work_sequence[task_id] = last
        return self._work_sequence[task_id] > max(answered)

    def first_submission(self, att: str) -> int:
        """A corrected job number keeps the first binding's place in the log."""
        tx = self.tx
        recorded = tx.events("run.record", att)
        if not recorded:
            return 0
        bound = tx.out(att, "bound_to")
        if not bound or not bound[0].get("observation"):
            return 0
        ref = tx.get(bound[0]["id"], "ExecRef")
        if not ref or ref["kind"] != "hpc_job":
            return 0
        edge = bound[0]
        source = edge.get("first_observation") or edge["observation"]
        obs = tx.get(source, "Observation")
        if edge.get("first_observation"):
            if edge.get("first_kind") != "hpc_job":
                return 0
        else:
            # Older edges only kept the latest observation. Every rebound must be traceable through the log.
            for event in reversed(tx.events("run.rebound", att)):
                binding, _, reason = (event.get("summary") or "").partition(": ")
                original = (obs or {}).get("correction_of")
                if not original or reason != f"{source} corrects {original}":
                    return 0
                ref = tx.get(binding.partition(" -> ")[0], "ExecRef")
                source, obs = original, tx.get(original, "Observation")
            if not ref or ref["kind"] != "hpc_job":
                return 0
        if not obs or obs["attempt_id"] != att or obs["execution_state"] not in ("queued", "running") \
                or obs["effect"] not in ("applied", "correction"):
            return 0
        if edge.get("first_event"):
            return next((e["seq"] for e in recorded if e["id"] == edge["first_event"]), 0)
        summary = f"{source} {obs['execution_state']}/{obs['outcome']} -> {obs['effect']}"
        return next((e["seq"] for e in recorded if e.get("summary") == summary), 0)

    def advice(self) -> None:
        """A consultation waits on its advisor; its advice waits on whoever asked until it decides after it. Ruling
        tickets are older records only (schema 6 closed the ones that waited)."""
        for t in self.tickets:
            if t["kind"] != "advice" or t.get("advice_kind") == "ruling":
                continue
            if t["status"] == "waiting":
                self.add(type="consultation", to=session_name("advisor", t["id"]), subject=t["id"], ask="advise",
                         cmd=f"rl advise answer {t['id']} --doc ..", since=t["created_at"], frm=t["requested_by"],
                         note=self.with_flags(t, t.get("question")))
            elif t["status"] == "closed" and t.get("advice_kind") == "consult":
                later = [d for d in self.decisions if d.get("author") == t["requested_by"]
                         and d["created_at"] > (t.get("answered_at") or "")]
                task = self.by_id.get(t.get("task_id") or "")
                live = bool(task) and task["state"] not in TASK_DONE + ("delivered",)
                if task is None and not t.get("task_id"):
                    pending = not self.based_on(t, t["requested_by"]) and not self.taken_forward(t)
                elif t.get("routes"):  # on routes, whoever asked: until a decision rests on it, as for the others
                    pending = live and not self.based_on(t, t["requested_by"])
                else:
                    pending = not later and live
                if pending:
                    self.add(type="advice", to=t["requested_by"], subject=t["id"], ask="read the advice and decide "
                             "(a short route decision)", cmd=f"rl show {t['answer_ref']}",
                             since=t.get("answered_at") or now_utc(), frm=session_name("advisor", t["id"]))
                if t.get("routes"):
                    self.route_advice(t)

    def based_on(self, t: dict, who: str) -> bool:
        """Whether a decision of this session rests on the advice (rl decide --based-on AD-x): one that stood after the
        answer, not one written while the answer was awaited ("wait for this consultation")."""
        return any((d := self.tx.require(e["id"], "Decision")).get("author") == who and self.stood_after(d, t)
                   for e in self.tx.inc(t["id"], "based_on"))

    def stood_after(self, d: dict, t: dict) -> bool:
        """Whether a decision stood after the consultation was answered: later by the clock; in the same second, later
        in the log (its `decision` or `decision.draft` event after the answer's)."""
        answered, when = t.get("answered_at") or "", d.get("final_at") or d["created_at"]
        if when != answered:
            return when > answered
        answer = max((v["seq"] for v in self.tx.events("advice.answered", t["id"])), default=0)
        return max((v["seq"] for kind in ("decision", "decision.draft") for v in self.tx.events(kind, d["id"])),
                   default=0) > answer

    def taken_forward(self, t: dict) -> bool:
        """Whether the advisor's answer went to the tree builder: a tree request names its document (rl tree open
        --from <the answer>), which is what the user taking it forward comes to. Only an opening after the consultation
        was asked for counts (the request's `opened_seq`): the file's earlier use was about something else."""
        from . import documents, tree
        try:
            path = documents.resolve(self.tx, t["answer_ref"])["source_path"]
        except (RLError, KeyError):
            return False
        asked = max((v["seq"] for v in self.tx.events("advice.requested", t["id"])), default=0)
        return any(path in (r.get("documents") or []) and (r.get("opened_seq") or 0) > asked
                   for r in tree.requests(self.tx))

    def route_advice(self, t: dict) -> None:
        """Advice on routes reaches the scientist of each route still being tested (design 2026-12-07, 3.4): the stages it
        proposes for that route are theirs to adopt or decline. Their item stays until they record a decision that rests
        on the advice (a route decision, --based-on), or their task is over. The asker, when it is one of them, has its
        item above."""
        from . import evidence_view
        for who, routes in evidence_view.route_scientists(self.tx, t["routes"]).items():
            if who == t["requested_by"] or self.based_on(t, who):
                continue
            first = routes[0]
            self.add(type="advice", to=who, subject=t["id"], frm=session_name("advisor", t["id"]),
                     ask=f"advice on your route {', '.join(routes)}: decide which of its stage proposals you adopt, "
                         f"and why: rl decide --kind route --targets {first} --based-on {t['id']} --rationale .., then "
                         "rl hypothesis add --kind stage .. --motivated-by D-x for each one adopted",
                     cmd=f"rl show {t['answer_ref']}", since=t.get("answered_at") or now_utc(),
                     note=f"asked by {t['requested_by']}: {' '.join(str(t.get('question') or '').split())[:120]}")

    def jobs(self) -> None:
        for a in self.attempts:
            run = self.runs.get(a["run_id"]) or {}
            who = hears(a, run, self.by_id.get(run.get("task_id")))
            if not who:
                continue
            if a["execution_state"] == "ended":  # an older merge-test job too: it decides nothing now (1.5)
                if not settled(a, self.test_attempts, run):
                    # each end is its own item: one after a correction is news again, told or handled before
                    again = {"rev": a["last_record_id"]} if a.get("last_record_id") else {}
                    ask = "analyse (import results) or retry within the mandate"
                    if not run.get("purpose") and not run.get("ticket_id") and a["outcome"] != "success":
                        submitter = a.get("submitted_by")
                        record = f"have {submitter} record" if submitter and submitter != who else "record"
                        ask = f"{record} any leftover raw files in a partial result before retrying or marking it handled"
                    self.add(type="test-job-ended" if run.get("ticket_id") else "job-ended", to=who,
                             subject=a["id"], extra=again, ask=ask,
                             cmd=f"rl run import-result --attempt {a['id']} .. | rl run handled {a['id']} ..",
                             since=a.get("closed_at") or now_utc(), frm="executor",
                             note=a.get("ended_note") or a["outcome"])
            elif a.get("expected_end") and _ts(a["expected_end"]) <= self.now \
                    and a["execution_state"] in ("running", "unknown"):
                # queued waits on the executor and prepared on its submitter: neither is overdue (bugfix 010-012,
                # 3.2); a moved expected end is a new item, the same one is not, however often it is looked at
                self.add(type="job-overdue", to=who, subject=a["id"], extra={"rev": a["expected_end"]},
                         ask="check it with the executor and record what you find (or rl run handled: still "
                             "running, expected later)",
                         cmd=f"rl run record --attempt {a['id']} .. | rl run handled {a['id']} --note ..",
                         since=a["expected_end"], frm="cli")

    def coordinator(self) -> None:
        for t in self.tasks:
            if t["state"] != "delivered" or t["kind"] not in ("hypothesis", "tree", "phase"):
                continue
            kind = {"hypothesis": "hypothesis-conclusion", "tree": "tree", "phase": "phase-conclusion"}[t["kind"]]
            report = next((a["id"] for a in self.asks if a["kind"] == "report" and a.get("task_id") == t["id"]
                           and a["state"] == "open"), None)
            self.add(type=kind, to="coordinator", subject=t["id"], ask=f"receive {t['id']} or return it",
                     extra={"rev": t["revision"]},  # each delivery (or a changed acceptance) is news
                     cmd=f"rl task accept {t['id']} | rl task return {t['id']} --reason ..",
                     since=t.get("delivered_at") or now_utc(), frm=t.get("holder"), note=self.with_flags(t, (
                         t.get("state_note") or t.get("conclusion") or "") + (
                         f" · the user reads its report ({report}); record what they say: rl request answer "
                         f"{report} --by user --text .." if report else "")))
        for t in self.tasks:  # an older tree task still open: the tree builder drafts the tree now (7.2)
            if t["kind"] == "tree" and t["state"] in ("queued", "open"):
                self.add(type="old-tree-task", to="coordinator", subject=t["id"], ask=f"cancel {t['id']}: the tree "
                         "is drafted by the tree builder now (rl tree open)", cmd=f"rl task cancel {t['id']} --reason "
                         "\"the tree builder drafts the tree\"", since=t.get("created_at") or now_utc(), frm="cli")
        self.tree_item()
        for a in self.asks:
            if a["state"] == "open" and a["kind"] == "decision":
                self.add(type="decision-request", to="coordinator", subject=a["id"], ask="decide, or forward to "
                         "the user", cmd=f"rl request answer {a['id']} --by coordinator .. | rl request forward "
                         f"{a['id']}", since=a["created_at"], frm=a["by"], note=a["stuck"])
        from .tasks import phase_ended
        for ph in self.tx.all("Phase"):
            if phase_ended(self.tx, ph["id"]):
                done = [t for t in self.tasks if t["kind"] == "phase" and t["state"] != "cancelled"
                        and any(e["id"] == ph["id"] for e in self.tx.out(t["id"], "targets"))]  # older records
                concluded = any(d["kind"] == "phase" and any(e["id"] == ph["id"] for e in self.tx.out(d["id"], "decides"))
                                for d in self.decisions)
                if not concluded and (not done or all(t["state"] == "queued" for t in done)):
                    self.add(type="phase-ended", to="coordinator", subject=ph["id"],
                             ask="write the phase conclusion from its verdicts: what the phase found, what next",
                             cmd=f"rl decide --kind phase --targets {ph['id']} --rationale ..", since=self.since(
                                 [t["id"] for t in self.tasks if self.tx.out(t["id"], "in_phase")
                                  and self.tx.out(t["id"], "in_phase")[0]["id"] == ph["id"]]), frm="cli")
        for h in self.tx.all("Hypothesis"):  # composite hypotheses of older records
            if not h.get("composite") or h["evidence_status"] != "untested" or h["disposition"] in ("paused",
                                                                                                    "retired"):
                continue
            kids = [self.tx.require(e["id"]) for e in self.tx.inc(h["id"], "derived_from") if e.get("primary")]
            settled = [k for k in kids if k["evidence_status"] != "untested" or k["disposition"] in ("paused",
                                                                                                    "retired")]
            busy = [k for k in kids + [h] if any(t["state"] not in TASK_DONE for t in self.hyp_tasks(k["id"]))]
            if settled and not busy:
                self.add(type="children-settled", to="coordinator", subject=h["id"],
                         ask="conclude it now (a hypothesis task) or schedule the rest of its children",
                         cmd=f"rl task create --kind hypothesis --targets {h['id']} ..",
                         since=self.since([k["id"] for k in kids]), frm="cli",
                         note=f"undecided children: {', '.join(k['id'] for k in kids if k not in settled) or 'none'}")

    def hyp_tasks(self, hid: str) -> list[dict]:
        return [self.by_id[e["id"]] for e in self.tx.inc(hid, "targets") if self.by_id.get(e["id"], {}).get("kind")
                == "hypothesis"]

    def user(self) -> None:
        for a in self.asks:
            if a["kind"] == "approval" and a["state"] == "forwarded":
                self.add(type="approval", to="user", subject=a["id"], ask="approve or change: "
                         + (a.get("stuck") or ""), cmd="tell the coordinator", since=a["created_at"],
                         frm="coordinator", note=a.get("recommend"))
            elif a["kind"] == "decision" and a["state"] == "forwarded":
                self.add(type="decision-request", to="user", subject=a["id"], ask="decide",
                         cmd="tell the coordinator", since=a.get("forwarded_at") or a["created_at"],
                         frm="coordinator", note=a["stuck"])
            elif a["kind"] == "report" and a["state"] == "open":
                self.add(type="phase-report", to="user", subject=a["id"], ask="read the phase report on the "
                         "research page; say in the coordinator's pane that you read it, or what to change",
                         cmd=f"tell the coordinator (it records your words: rl request answer {a['id']} --by user "
                         "--text ..)", since=a["created_at"], frm="cli",
                         note=f"{a['stuck']} ({a.get('task_id') or a.get('decision_id')})")

    def asks_answered(self) -> None:
        """An answer stays with the scientist until it writes a decision citing the task after it (52)."""
        for a in self.asks:
            if a["kind"] != "decision" or a["state"] != "answered":
                continue
            task = self.by_id.get(a.get("task_id"))
            if not task or task["state"] in TASK_DONE or not task.get("holder"):
                continue
            if task["kind"] == "tree" and task["state"] == "delivered":
                continue
            done = [d for d in self.decisions if d["created_at"] >= a["answered_at"]
                    and any(e["id"] == task["id"] for e in self.tx.out(d["id"], "based_on"))]
            if not done:
                self.add(type="request-answered", to=task["holder"], subject=a["id"],
                         ask="go on as answered: a short decision citing the task (--based-on "
                             f"{task['id']}); a stop answer is a stop conclusion",
                         cmd=f"rl decide --kind route|stop .. --based-on {task['id']}", since=a["answered_at"],
                         frm=a.get("answered_by"), note=a.get("answer"))

    def upstream(self) -> None:
        """A final decision changed a hypothesis that an undecided one assumes (4.7). A stage is answered for by the open
        hypothesis tasks whose range covers it (research.covering: a task on the stage, on any stage above it, or on its
        route): their holders are told, with the stage named. One change is told once to a task, whichever of its stages
        assume it. The item, a route's or a stage's, is handled by a later decision of the task that decides the hypothesis
        or the top of the task's range, or cites the changed decision: a decision on another stage is no answer to it."""
        finals = [d for d in self.decisions if d["state"] == "final" and d["kind"] in ("verdict", "stop")]
        found: dict[tuple[str, str], tuple[dict, dict, list[tuple[dict, str]]]] = {}
        for d in finals:
            since = d.get("final_at") or d["created_at"]
            for e in self.tx.out(d["id"], "decides"):
                for dep in self.tx.inc(e["id"], "assumes"):
                    h = self.tx.require(dep["id"])
                    if h["evidence_status"] != "untested" or h["disposition"] in ("paused", "retired"):
                        continue
                    stage = h.get("kind") == STAGE
                    chain = covering(self.tx, h["id"])  # the nodes whose task answers for it: itself, the stages above
                    for t in {x["id"]: x for n in chain for x in self.hyp_tasks(n)}.values():
                        if t["state"] != "active" or not t.get("holder") or (stage and d.get("task_id") == t["id"]):
                            continue  # (a stage assuming another stage of the route: its scientist made that decision)
                        # the task answers for the hypothesis and the top of its own range: a decision on either
                        mine = {x["id"] for x in self.tx.out(t["id"], "targets")} & set(chain) | {h["id"]}
                        later = [x for x in self.decisions if x.get("task_id") == t["id"] and x["created_at"] >= since
                                 and self.answers(x, mine, d["id"])]
                        if not later:
                            found.setdefault((t["id"], d["id"]), (t, d, []))[2].append((h, e["id"]))
        for t, d, hits in found.values():
            changed = ", ".join(dict.fromkeys(e for _, e in hits))
            staged = [f"{h['id']} (stage {h['label']})" for h, _ in hits if h.get("kind") == STAGE]
            self.add(type="upstream-changed", to=t["holder"], subject=t["id"], cmd="rl decide --kind route|stop ..",
                     ask=f"{changed} changed ({d['id']}): " + (
                         f"{', '.join(staged)} assume(s) it: continue, change the design, retire the stage or stop"
                         if staged else "continue, change the design or stop"),
                     since=d.get("final_at") or now_utc(), frm="cli",
                     note="; ".join(f"{h['id']} assumes {e}" for h, e in hits),
                     extra={"rev": d["id"]})  # each decision that changed it is news (C1)

    def answers(self, x: dict, nodes: set[str], upstream: str) -> bool:
        """Whether a decision answers a change of the upstream decision for these hypotheses: it decides one of them, or
        cites the upstream decision."""
        return bool(self.draft_targets(x["id"]) & nodes) or any(e["id"] == upstream
                                                                 for e in self.tx.out(x["id"], "based_on"))

    def usage(self) -> None:
        """Envelope lines (design 2026-12-01, C1): the item is about one crossing of a line, the instance being the
        usage event that brought the usage to it from below, after the latest change of the envelope; more usage on a
        line already crossed is the same item, a usage record revised back below the line and up again, or an envelope
        changed and reached again, a new one. Order is that of the event log (ids), never of the clock: two events of
        one second keep theirs."""
        from .usage_view import envelope, lines_crossed, task_ids, unit_key
        shares = limit(self.config, "envelope_lines")
        made: dict[str, int] = {}  # a decision -> where in the log it was made
        for kind in ("decision.draft", "decision"):
            for e in self.tx.events(kind):
                made[e["entity_id"]] = min(made.get(e["entity_id"], e["seq"]), e["seq"])
        by_task: dict[str, list[int]] = {}  # a hypothesis task -> where in the log its decisions were made
        for d in self.decisions:
            if d.get("task_id") and d["id"] in made:
                by_task.setdefault(d["task_id"], []).append(made[d["id"]])
        for t in self.tasks:
            if t["kind"] != "hypothesis" or t["state"] not in ("active", "delivered") or not t.get("envelope"):
                continue
            crossed = lines_crossed(self.tx, t, shares)
            if not crossed:
                continue
            top = max(s for s, _ in crossed)
            units = [unit for share, unit in crossed if share == top]
            mine = set(task_ids(self.tx, t))  # charges of this hypothesis's work only: another task's charge
            envelopes = self.tx.events("task.envelope", t["id"])  # does not reopen a handled warning
            reset = envelopes[-1]["seq"] if envelopes else 0
            began, seen = self._crossing(t, mine, top, units, reset, envelope(t["envelope"]), unit_key)
            last_usage = max((e["seq"] for e in self.tx.events("run.usage") if e["seq"] in seen), default=0)
            instance = began or (envelopes[-1] if envelopes else None)
            line = {"rev": f"{top:g}" + (f":{instance['id']}" if instance else "")}  # a higher line, or the next crossing
            since = (instance or {}).get("created_at") or t["created_at"]
            made_after = any(seq > (instance["seq"] if instance else last_usage) for seq in by_task.get(t["id"], ()))
            env_changed = bool(envelopes) and envelopes[-1]["seq"] > last_usage
            if not made_after and not env_changed and t["state"] == "active":
                self.add(type="usage-line", to=t["holder"], subject=t["id"], ask="adjust the plan, or make a "
                         "decision request", cmd="rl decide --kind route .. | rl request ..", since=since,
                         frm="cli", note=f"past {top:.0%} of the envelope", extra=line)
            if top >= shares[-1] and not env_changed:
                self.add(type="usage-line", to="coordinator", subject=t["id"], ask="look at the envelope (rl guide budget)",
                         cmd=f"rl task set {t['id']} --envelope ..", since=since, frm="cli",
                         note=f"past {top:.0%} of the envelope", extra=line)

    def _crossing(self, t, mine, top, units, reset, caps, unit_key):
        """(the usage event that brought the usage to the line top of the units from below, after the envelope event
        numbered `reset`; every usage event of this task's work, as its set of seqs). The records are replayed in log
        order (usage_log, read once for the pass): a record revised later replaces the one before it (same accounting
        reference), as the amount used does; a revision that no longer covers this hypothesis's work takes what the
        earlier one added off the table, and is an event of its work too, so that the line crossed again after the
        bill came back is a new crossing (design 2026-12-01, C1)."""
        active: dict[str, tuple[str, float]] = {}  # accounting reference -> (unit, quantity) as of the event
        above: dict[str, bool] = {u: False for u in units}
        began: dict[str, dict | None] = {u: None for u in units}
        seen: set[int] = set()
        for e, u, covered in self.usage_log():
            ours = [local for task, local in covered if task in mine]
            if ours and not all(ours):  # this hypothesis's work, not all of it on this machine (which counts no usage)
                active[u["accounting_ref"]] = (unit_key(u["unit"]), u["quantity"])
            elif u["accounting_ref"] in active:
                del active[u["accounting_ref"]]  # revised away from this work: what the earlier version added is undone
            else:
                continue  # not this hypothesis's work
            seen.add(e["seq"])
            for unit in units:
                spent = sum(q for un, q in active.values() if un == unit)
                now = e["seq"] > reset and caps.get(unit, 0) > 0 and spent >= top * caps[unit]
                if now and not above[unit]:
                    began[unit] = e
                elif not now:
                    began[unit] = None  # back below the line (or before the envelope's change): the next time is new
                above[unit] = now
        found = [e for e in began.values() if e is not None]
        return (max(found, key=lambda e: e["seq"]) if found else None), seen

    def dialogue(self) -> None:
        """Questions, review discussion and consultations: an entry waits for its addressee's reply (8.7); an answer
        waits for whoever asked to read it and close the question. Discussion in a round that has ended, or whose
        task ended, is on nobody's list: the same condition under which rl reply and rl discuss tell nobody (4)."""
        from .messages import question_of
        rounds = {t["id"]: t for t in self.tickets}
        by_id = {m["id"]: m for m in self.messages}
        replied = {m["in_reply_to"] for m in self.messages if m.get("in_reply_to")}
        for m in self.messages:
            if m["id"] in replied:
                continue
            if m["kind"] == "answer":
                if not m.get("closed_at"):
                    asked = question_of(by_id, m)  # the question, whatever the answerer added to its answer since
                    self.add(type="answer", to=m["to_role"], subject=m["subject"], ask="read the answer, then close "
                             "the question", cmd=f"rl question --close {(asked or {}).get('id') or m['in_reply_to']}",
                             since=m["created_at"], frm=m["from_role"], note=m["text"][:300], extra={"msg": m["id"]})
                continue
            if m.get("closed_at"):
                continue
            r = rounds.get(m["subject"].split("#")[0]) if m["kind"] == "discussion" else None
            if r and ended(r, self.by_id.get(r.get("task_id") or ""), reviews_per_round(self.config)):
                continue
            self.add(type={"question": "question", "discussion": "review-discussion",
                           "consult": "consultation"}[m["kind"]], to=m["to_role"],
                     subject=m["subject"] + (m.get("finding") or ""), ask="reply",
                     cmd=f"rl reply {m['id']} --text .." + (f" | rl question --close {m['id']}"
                                                            if m["kind"] == "discussion" else ""),
                     since=m["created_at"], frm=m["from_role"], note=m["text"][:300], extra={"msg": m["id"]})

    def sessions_blocked(self) -> None:
        """A session at a dialog is an item for the coordinator (the user, for the coordinator's own). Each dialog is an
        instance of its own (Session.needs_decision_id: the event that noted it), so the second dialog of the same
        session is news, not "told already"; a dialog noted before schema 9 has no instance and keeps its old key."""
        for s in self.sessions:
            if s["status"] == "open" and s.get("needs_decision"):
                to = "user" if s["role"] == "coordinator" else "coordinator"
                instance = s.get("needs_decision_id")
                noted = self.tx.get(instance, "Event") if instance else None
                self.add(type="session-needs-decision", to=to, subject=s["name"], ask=f"answer {s['name']}'s dialog",
                         cmd=f"rl agent answer {s['name']} \"<option>\" " + (f"--dialog {instance} " if instance else "")
                         + "--reason ..",
                         since=(noted or {}).get("created_at") or s.get("last_active_at") or now_utc(), frm="watch",
                         note=s["needs_decision"][:300], extra={"rev": instance} if instance else {})

    def deps(self, task: dict) -> list[dict]:
        return [d for d in (self.by_id.get(e["id"]) for e in self.tx.out(task["id"], "depends_on")) if d]

    def tree_item(self) -> None:
        """Show current drafting work and durable approval handoffs (one item per approval, whatever it covers: the
        routes are in the schedule table, not items)."""
        from . import tree
        from .roles import TREE_BUILDER
        req = tree.current_request(self.tx)
        state = (req or {}).get("state")
        draft = tree.has_draft(self.project, self.tx) if self.project else False
        words = (req or {}).get("words") or []
        said = f"{words[-1]['by']}: {' '.join(words[-1]['text'].split())[:200]}" if words else None
        if state == "open":
            rev = {"rev": f"{req['n']}.{len(words)}.{len(req.get('documents') or [])}"}  # new words are news
            since = req.get("opened_at") or now_utc()
            if draft:
                self.add(type="tree-draft", to=TREE_BUILDER, subject="tree", extra=rev, since=since, frm="cli",
                         ask="go through the draft with the user in your pane (rl view draws it); change it as they "
                             "say; record it once they approve",
                         cmd="rl tree record --approval \"<the user's words>\"",
                         note=f"the user's newest words, {said}" if said else None)
            else:
                self.add(type="tree-build", to=TREE_BUILDER, subject="tree", extra=rev, since=since, frm="cli",
                         ask="draft the hypothesis tree and the constraints: run rl tree prompt and do what it says",
                         cmd="rl tree prompt", note=f"the user's request, {said}" if said else None)
        hypotheses = self.tx.all("Hypothesis")
        registered = self.tx.events("tree.recorded")
        if state == "asked" or (not hypotheses and not registered and state not in ("open", "recorded")):
            note = (f"the user asked (rl start --prompt): {said}" if state == "asked" and said else
                    "a draft is waiting in research/tree-draft/: the tree builder goes through the draft with the user"
                    if draft else "it drafts the tree from docs/plan.md; the user talks to it in its tab")
            self.add(type="build-tree", to="coordinator", subject="tree", since=(req or {}).get("at") or now_utc(),
                     frm="cli", ask="open the tree builder in its own tab",
                     cmd="rl tree open [--from <document>...] [--note \"<the user's words>\"]", note=note,
                     extra={"rev": req["n"]} if req else {})

        for d in self.decisions:
            handoff = d.get("tree_handoff") or {}
            if handoff.get("approval") and not handoff.get("received"):
                ask = self.tx.get(handoff["approval"], "Ask")
                if not ask or not tree.approved_ask(ask):
                    continue
                revisions = ", ".join(f"{e['id']}@{e['revision']}" for e in self.tx.out(d["id"], "decides")
                                      if e["label"] == "Hypothesis" and e.get("revision") is not None)
                self.add(type="tree-approval", to="coordinator", subject=d["id"],
                         ask=f"take over user approval {ask['id']} this turn with rl tree receive {d['id']}",
                         cmd=f"rl tree receive {d['id']}", since=ask["answered_at"] or d["created_at"],
                         frm=TREE_BUILDER, note=f"{ask.get('answer') or ''} · {revisions or 'no hypotheses retained'}")

        self.candidates(hypotheses)

    def candidates(self, hypotheses: list[dict]) -> None:
        """A candidate whose novelty or feasibility doubt the user has not decided is the user's item, whenever there is one
        (the coordinator records what they say with rl hypothesis keep|drop, which only settles a doubt). Every other
        route, a candidate nobody doubts too, is a row of the schedule table (tree.schedule_rows): that is where the
        coordinator schedules from, and no item wakes it (design 2026-12-07, 3.2). A candidate deferred, or left out, is
        nobody's."""
        for h in hypotheses:
            if h["disposition"] != "candidate" or h["evidence_status"] != "untested" or h.get("defer_reason"):
                continue
            doubt = h.get("flag")
            if doubt and not doubt.get("settled"):
                self.add(type="candidate-doubt", to="user", subject=h["id"], frm=doubt.get("by") or "cli",
                         ask=f"decide on the {doubt.get('lack')} doubt of {h['id']} ({h.get('title')}): test it anyway, "
                             "or leave it out", since=self.since([h["id"]], h.get("created_at")),
                         cmd=f"tell the coordinator (it records your words: rl hypothesis keep|drop {h['id']} "
                             "--answer \"<your words>\")", note=f"{doubt.get('basis')} · options: {doubt.get('options')}")

    def stopped(self) -> None:
        """A session still open on a task cancelled, or taken from it (3.2): told once to stop working on it; the
        item leaves when its session closes."""
        open_names = {s["name"] for s in self.sessions if s["status"] == "open"}
        told = {s["name"]: s.get("told") or {} for s in self.sessions if s["status"] == "open"}
        for t in self.tasks:
            if t["state"] not in ("cancelled", "active", "blocked"):
                continue
            # its researchers: the one named after it and those that held it (a follow-up a researcher recorded is
            # held by that researcher); its scientist: of its hypothesis; on a prep task, the one it was handed to
            # (older records)
            scientist = scientist_of(t) if t["kind"] in ("hypothesis", "tree", "phase") else t.get("scientist_session")
            researchers = [session_name("researcher", t["id"])] + [
                h for h in [t.get("holder")] + [x.get("holder") for x in t.get("holders") or []]
                if (h or "").startswith("researcher-")]
            for role, who in [("researcher", r) for r in dict.fromkeys(researchers)] + [("scientist", scientist)]:
                if not who or who not in open_names:
                    continue
                now_on = task_of(self.tx, who, self.holders())
                moved_on = bool(now_on and now_on["id"] != t["id"] and now_on["state"] not in TASK_DONE
                                and now_on.get("holder") == who)
                if role == "scientist" and t["kind"] == "hypothesis" and moved_on and (
                        not any(h.get("holder") == who for h in t.get("holders") or [])
                        or f"task-cancelled:{t['id']}:{who}" in told.get(who, {})):
                    continue  # it works on another task of the hypothesis: one it never held, or told already
                if t["state"] == "cancelled":
                    if role == "researcher" and who not in (t.get("holder"), session_name("researcher", t["id"])):
                        continue  # it was taken from that one before: told then
                    rest = f"; go on with {now_on['id']}" if moved_on else "; you may end your turn"
                    self.add(type="task-cancelled", to=who, subject=t["id"], ask=f"stop working on {t['id']}: it was "
                             f"cancelled{rest}", cmd=f"rl show {t['id']}", since=self.since([t["id"]]),
                             frm="cli", note=t.get("cancel_reason"))
                elif t["state"] in ("active", "blocked") and t.get("holder") and t["holder"] != who and any(
                        h.get("holder") == who for h in t.get("holders") or []) and not (
                        role == "scientist" and t["kind"] in ("execute", "prep")):
                    self.add(type="task-taken", to=who, subject=t["id"], ask=f"stop working on {t['id']}: "
                             f"{t['holder']} holds it now; you may end your turn", cmd=f"rl show {t['id']}",
                             since=self.since([t["id"]]), frm=t["holder"], extra={"rev": t["revision"]})

    def session_closures(self) -> None:
        """An ended delegation's original author can close its session once the session's work is done."""
        opened = {s["name"]: s for s in self.sessions if s["status"] == "open"
                  and s["role"] in ("researcher", "reviewer")}
        busy = {i.to for i in has_work(self.items)}
        from .roles import TREE_BUILDER
        from .tree import closing_handoff, has_draft
        builder = next((s for s in reversed(self.sessions)
                        if s["name"] == TREE_BUILDER and s["status"] == "open"), None)
        if builder and TREE_BUILDER not in busy and (route := closing_handoff(self.tx, builder)) \
                and not (self.project and has_draft(self.project, self.tx)):
            did = route["id"]
            retry = builder.get("tree_close_retry") or 0
            self.add(type="close-session", to="coordinator", subject=did, frm=TREE_BUILDER,
                     ask=f"retry rl tree receive {did} to close its tree builder when ready",
                     cmd=f"rl tree receive {did}", since=route["tree_handoff"]["received"],
                     extra={"rev": builder["id"], "retry": retry})
        if not opened:
            return
        busy.update(t["holder"] for t in self.tasks if t.get("holder") and t["state"] not in TASK_DONE)
        for att in self.attempts:
            if att["execution_state"] == "ended":
                continue
            busy.add(att.get("submitted_by"))
            ticket = (self.runs.get(att["run_id"]) or {}).get("ticket_id")
            if ticket:
                busy.add(session_name("reviewer", ticket))
        tickets = {r["id"]: r for r in self.tickets if r["kind"] == "review"}
        delegates = []
        for name, s in opened.items():
            subject = s["subject"]
            if s["role"] == "researcher":
                task = self.by_id.get(subject)
                if not task or task["state"] not in TASK_DONE or name != session_name("researcher", subject):
                    continue
                events = self.tx.events("task.dispatched", subject)
                if not events and task["kind"] == "prep" and task["creator"] == "coordinator":
                    events = self.tx.events("task.released", subject)
                owner = events[-1].get("actor") if events else None
                ends = self.tx.events(f"task.{task['state']}", subject)
            else:
                r = tickets.get(subject)
                if not r or not round_ended(self.tx, r):
                    continue
                owner = round_author(self.tx, r)
                if not r.get("author"):
                    requested = self.tx.events("review.requested", subject)
                    owner = requested[0].get("actor") if requested else None
                task = self.by_id.get(r.get("task_id"))
                ends = self.tx.events("review.answered", subject)
                if task and task["state"] in TASK_DONE:
                    ends += self.tx.events(f"task.{task['state']}", task["id"])
            if not owner or owner in ("cli", "user", name):
                continue
            latest = max(ends, key=lambda e: e["seq"], default={})
            delegates.append((s, owner, latest.get("created_at") or s["created_at"]))
        busy.update(owner for _, owner, _ in delegates)
        for s, owner, since in delegates:
            name, subject = s["name"], s["subject"]
            if name not in busy:
                self.add(type="close-session", to=owner, subject=subject,
                         ask=f"close {name} when idle; its work on {subject} ended",
                         cmd=f"rl session close {name} --expect {s['id']}", since=since, frm=name, extra={"rev": s["id"]})



# What each to-do item does to the session it is for (design 2026-12-07, 3.1): the one place that says what wakes a
# model.
#   handoff  work given to a session: its Stop hook hands it over once, an idle session is typed it (by a command or the
#            observer), a session that is not open gets opened, and the observer reminds once when it waits long. The
#            user's own items (approval, phase-report, candidate-doubt) belong to no session: they wake nobody and are
#            listed in rl status and rl inbox.
#   stop     told once to a session that lives, no work: it opens nothing, and a session with only these has finished.
#   listed   only in rl inbox, the pack and rl status (close-session is handed to its owner by the observer when its
#            target is idle).
# A type missing here counts as handoff, so the inbox never breaks on one; tests/test_delivery.py fails until it is added.
DELIVERY = {
    **dict.fromkeys((
        "hypothesis-task", "tree-task", "phase-task", "prep-task", "task-card", "returned", "merge-conflict",
        "prerequisites-accepted", "dispatch-resumed", "design-block", "mandate-block", "question-block",
        "prep-to-scientist", "task-conclusion", "hypothesis-conclusion", "tree", "phase-conclusion",
        "acceptance-unfinished", "merge-check", "merge-failed", "review-request", "review-verdict", "question",
        "answer", "review-discussion", "consultation", "advice", "decision-request", "request-answered",
        "upstream-changed", "usage-line", "job-ended", "test-job-ended", "job-overdue", "session-needs-decision",
        "build-tree", "tree-build", "tree-draft", "tree-approval", "phase-ended", "children-settled",
        "old-tree-task", "approval", "phase-report", "candidate-doubt"), "handoff"),  # the last three are the user's
    **dict.fromkeys(("task-cancelled", "task-taken"), "stop"),
    **dict.fromkeys(("cleanup-worktree", "dispatch-wait", "close-session"), "listed"),
}
REPORT_TYPES = frozenset(t for t, how in DELIVERY.items() if how == "listed")
STOP_TYPES = frozenset(t for t, how in DELIVERY.items() if how == "stop")
# Items that wait on the user, not on the session they are for: the observer does not remind that session of them (C7).
WAIT_ON_USER = frozenset({"tree-draft"})


def work(items: list[Item]) -> list[Item]:
    """What is typed to a session and handed at its Stop hook: everything but what only reports."""
    return [i for i in items if i.type not in REPORT_TYPES]


def has_work(items: list[Item]) -> list[Item]:
    """What makes a session need to exist: the work, not the notices that tell one to stop."""
    return [i for i in work(items) if i.type not in STOP_TYPES]


_TODO: dict[tuple, list[Item]] = {}  # (project, data_version, epoch) -> the complete computation made in this epoch


def all_items(tx: Tx, config: dict) -> list[Item]:
    """Every to-do item, computed once per command (design 2026-12-01, A3): a complete computation (every git fact
    it needed was answered) is kept with the version of the records it read and the epoch (gitops.new_epoch: a
    command, a beat of the observer), and the next reader of the same version gets it. Only a read transaction is
    kept: a write transaction reads what it has not committed. The records changed since (a reopening, a typed
    notice noted) have a new version: they are computed again, on demand."""
    key = None
    if not tx.writable and tx.project is not None:
        key = (str(tx.project.root), tx.meta().get("data_version"), gitops.EPOCH[0], gitops.REPORTS.get())
        kept = _TODO.get(key)
        if kept is not None:
            return list(kept)
    before = gitops.UNASKED[0]
    items = Rules(tx, config).run()
    if key is not None and gitops.UNASKED[0] == before:  # nothing was left to be asked outside the lock: complete
        for old in [k for k in _TODO if k[0] == key[0]]:
            del _TODO[old]  # an earlier version of this project's records is over
        _TODO[key] = items
    return list(items)


def for_recipient(tx: Tx, config: dict, who: str) -> list[Item]:
    """The recipient's items, the work first and what only reports after it."""
    mine = [i for i in all_items(tx, config) if i.to == who]
    return sorted(mine, key=lambda i: i.type in REPORT_TYPES)


def recipients(tx: Tx, config: dict, types: tuple[str, ...]) -> list[str]:
    """The sessions that have items of these types now (a command tells them: 3.2)."""
    return sorted({i.to for i in all_items(tx, config) if i.type in types and i.to != "user"})


def revert_command(project, task: dict, m: str, made: bool | None) -> str:
    """How to take a task's change back off the mainline. When its acceptance made the merge commit (the delivery
    first, the mainline it merged second): revert it to its second parent (-m 2), the mainline's own work stays.
    When the mainline held the delivery already there is no merge of it to revert; when an older record does not
    say who made the commit, the acceptor looks first."""
    from . import gitops
    from .tasks import target_label
    into = task.get("merge_into")
    lab = target_label(into)
    look = f"git log <{lab} before the acceptance>..{m[:12]}"
    if made is False:
        return f"{look} ({lab} held the delivery: no merge of it to revert)"
    parents = gitops.parents_of(project, m) or []
    if made and len(parents) == 2 and parents[0] == task.get("delivered_commit"):
        if not into:  # the mainline: the main checkout
            return f"git -C {shlex.quote(str(gitops.top(project)))} revert -m 2 {m[:12]}"
        held = gitops.checked_out_known(project, into)  # a route's branch: where it is checked out, else a worktree for it
        if held is None:
            return f"{look} (git cannot say here where {into} is checked out: revert -m 2 {m[:12]} there)"
        if held[0] is not None:
            return f"git -C {shlex.quote(str(held[0]))} revert -m 2 {m[:12]}"
        spot = gitops.branch_worktree(project, into)
        if spot.exists():  # (its directory has another branch checked out now: this one is for the revert)
            spot = spot.with_name(spot.name + "-revert")
        where = shlex.quote(str(spot))
        return f"git worktree add {where} {into} && git -C {where} revert -m 2 {m[:12]} (no worktree has {into} now)"
    return f"{look} (the records do not say whether the acceptance made {m[:12]}: look before reverting)"


def merge_check_steps(project, task: dict, m: str) -> str:
    """How the acceptor tests what the task merged into (the mainline, or its route's branch) for its merge check (1.3; 009
    design 2.3 when the worktree is gone): in its worktree when tests run here, else as a design-test job at the target's
    commit. Written from what git answered outside the lock (gitops.probe): what it has not said yet reads as unknown,
    never starts git here."""
    from . import gitops
    from .project import tests_mode
    from .tasks import target_label
    tid = task["id"]
    into = task.get("merge_into")
    lab = target_label(into)
    held = "a mainline commit" if not into else f"a commit of {into}"
    try:
        path = gitops.worktree_path(project, tid)
        inner = gitops.checkout_in(project, tid)
    except RLError:
        return f"merge commit {m[:12]}; test {held} that holds it (git cannot say more here)"
    known = gitops.mainline_known(project, into)
    changed = at = None
    if tests_mode(project.config) != "job" and path.is_dir():  # asked with the mainline: one round of asking
        changed, at = gitops.dirty_known(project, tid), gitops.head_known(project, tid)
    if known is None:
        return f"merge commit {m[:12]}; test {held} that holds it (git cannot say more here)"
    tip, links = known
    if tests_mode(project.config) == "job":
        return (f"rl run register --task {tid} --request-id <new id> --purpose design-test --commit {tip[:12]} "
                f"--minutes N [--resource R], then rl task test {tid} --record pass|fail --attempt <ATT>")
    if not path.is_dir():  # (its branch may be deleted too: the check needs the target's commit, not the branch)
        return (f"its worktree is gone: git worktree add --detach {path} {tip[:12]}"
                + (f"; git -C {path} submodule update --init --recursive" if links else "")
                + f"; then rl task test {tid} (in {inner})")
    if changed:
        return (f"its worktree has uncommitted changes ({', '.join(changed[:5])}): deal with them before testing "
                f"there (checking out {lab} would carry or clobber them), or test it as a design-test job")
    if at != tip:
        return (f"the task is accepted: git -C {path} checkout --detach {tip[:12]}"
                + (f"; git -C {path} submodule update --init --recursive" if links else "")
                + f", then rl task test {tid}")
    return f"its worktree is at {lab} ({tip[:12]}): rl task test {tid}"


def age(minutes: float) -> str:
    if minutes < 1:
        return "just now"
    if minutes < 90:
        return f"{minutes:.0f} min"
    if minutes < 48 * 60:
        return f"{minutes / 60:.1f} h"
    return f"{minutes / 1440:.1f} d"


def render(items: list[Item], who: str, full: bool = False) -> str:
    """At most four lines per item: type and subject, ask, from whom and how long, a note (8.11); the note is cut at 300
    characters in a list, and whole in the view of one item (full): its next command is shown there, and what the note says
    to do first may be past the cut."""
    lines = [f"inbox · {who} · {len(items)} item(s)"]
    for n, it in enumerate(items, 1):
        lines.append(f"{n} {it.type}  {it.subject}")
        lines.append(f"  ask   {it.ask}")
        lines.append(f"  from  {it.frm or '-'} · {age(minutes_since(it.since))}")
        if it.note:
            lines.append(f"  note  {' '.join(str(it.note).split())[:None if full else 300]}")
    return "\n".join(lines)


def unwatched(tx: Tx, config: dict) -> list[str]:
    """The invariant of 8.8 for rl doctor: every unfinished record waits on a role, on a dated external event, or
    on another record someone waits on. What waits on nobody was missed."""
    rules = Rules(tx, config)
    items = rules.run()
    subjects = {i.subject for i in items}
    out = []
    for t in rules.tasks:
        if t["state"] in TASK_DONE or rules.dispatch_pending(t) or t["id"] in subjects:
            continue
        if t["state"] == "queued":
            continue  # on the coordinator's schedule
        if t["state"] in ("active",) and t.get("holder", "").startswith("scientist-") and rules.scientist_waits(t):
            continue
        if t["state"] == "active" and t.get("holder", "").startswith("researcher-") and rules.researcher_waits(t):
            continue
        if t["state"] == "open":
            deps = [rules.by_id.get(e["id"]) for e in tx.out(t["id"], "depends_on")]
            if any(d and d["state"] != "accepted" for d in deps):
                continue  # waits on its prerequisites
        if t["state"] == "active" and t.get("holder") and t["holder"] in {i.to for i in items}:
            continue
        out.append(f"{t['id']} {t['kind']}/{t['state']} waits on nobody")
    resting = getattr(rules, "resting", set())
    for r in rules.tickets:
        if r["status"] not in ("waiting", "answered") or r["id"] in subjects:
            continue
        if r["id"] in resting:
            continue  # its task ended, a newer round took over, or its author went on: it ends with its task (3.3)
        if r["status"] == "waiting":
            continue  # a running test job on the round; an older ruling (schema 6 closed those)
        out.append(f"{r['id']} {r['status']} waits on nobody")
    for a in rules.asks:
        if a["state"] in ("open", "forwarded") and a["id"] not in subjects and a.get("task_id") not in subjects:
            out.append(f"{a['id']} {a['state']} waits on nobody")
    return out


ABOUT_SESSIONS = ("task-cancelled", "task-taken", "session-needs-decision", "close-session")
AFTER_ACCEPTANCE = ("merge-check", "merge-failed", "cleanup-worktree")  # items on an accepted task (1.3; 010-012, 5.3)


def leftovers(tx: Tx, config: dict) -> list[str]:
    """The reverse check of rl doctor (4): no to-do item on a record that has ended (a task accepted or cancelled,
    a round passed or closed, a request answered or closed)."""
    out = []
    for i in all_items(tx, config):
        if i.type in ABOUT_SESSIONS + AFTER_ACCEPTANCE:
            continue
        try:
            rec = tx.get(i.subject.split("#")[0])
        except RLError:  # a subject that names no record (the tree, a session)
            rec = None
        if rec is None:
            continue
        normal = i.type == "advice" and rec["_label"] == "Ticket" and bool(rec.get("answer_ref"))  # a consultation that
        ended = (rec["_label"] == "Task" and rec["state"] in TASK_DONE) or \
            (rec["_label"] == "Ticket" and rec["status"] in ("passed", "closed") and not normal) or \
            (rec["_label"] == "Ask" and rec["state"] in ("answered", "closed") and i.type != "request-answered")  # was answered
        if ended:
            out.append(f"{i.type} for {i.to} on {i.subject}, which is {rec.get('state') or rec.get('status')}")
    return out
