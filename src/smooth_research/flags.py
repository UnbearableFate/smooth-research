"""Process flags (design 2026-11-27, chapter 5).

The CLI refuses only what it cannot record, or what would be recorded falsely. Every other rule of the process (in
which order, whether the user approved, whether tests and reviews were done, how long a note is) is followed by
printing a reminder and writing a flag {code, text, at, by} on the record. Who does a step is no rule: it is on the
event (Event.actor) and is never flagged (ownership design 2026-11-28, 3.7); the role, not-holder and prerequisite
flags of older records are still shown as they were written. A flag stops no later
command: the reviewer, the coordinator and the user see it (rl show and the check lines, the receiver's pack and
to-do notes, the research page, and the "not done by the process" part of rl status) and judge it.
"""

from __future__ import annotations

import re

from .schema import FINDING_CLOSED, FLAGGED
from .store import Tx, label_of
from .util import now_utc

# The codes, with what each one says was skipped (the list grew out of sorting every refusal of the old CLI; the
# design's appendix A lists where each one is written).
CODES = {
    "parent-not-supported": "a hypothesis task released while its hypothesis's parent was not supported (a stage "
                            "started before the one before it; no longer recorded since 2026-12-07: the schedule says it)",
    "unapproved": "released or recorded without the user's approval, or against their answer",
    "untested": "handed on without a passing test of the commit",
    "unreviewed": "handed on, run or finalized without a review that covers it",
    "open-findings": "handed on, run or finalized with review findings still open",
    "no-evidence": "delivered or decided without the evidence the process asks for",
    "no-verdict": "delivered without a final verdict or stop on each of its hypotheses",
    "open-children": "delivered with tasks under it still open",
    "outside-work-dir": "a scientist's task branch changed files outside its work directory",
    "long-note": "a note longer than 300 characters (notices show its first 300)",
    "not-evidence": "evidence that cites a trial, a deviating run or another task's run",
    "unsealed": "an evidence run registered before its design was sealed, or after it was revised",
    "deviates": "an evidence run that does not match the sealed manifest, registered as deviating",
    "done-check": "delivered while its done check fails",
    "no-basis": "a stop without the upstream decision or the answered request behind it",
    "basis-broken": "a decision finalized while evidence or a result it rests on no longer holds",
    # force: older records only (--force is gone with the tests at acceptance, llm-opt bugfix design 1.4)
    "force": "the mainline moved although the tests on the merge commit failed (--force --reason)",
    "round-ended": "a review asked for again after its round ended (a new round was opened instead)",
    "category": "an engineering finding inside the protected scope, without the reason it is not a method finding",
    "no-executor": "a run registered without --resource in a project whose compute goes through an executor",
    "source-unverified": "a test job run in the task worktree recorded before its source check could be read",
}


def entry(code: str, text: str, by: str, about: dict | None = None) -> dict:
    """A flag; about says what it is about for the reader that judges later whether it was settled (schema 7: the
    commit an untested or done-check flag is on, the findings an open-findings flag names)."""
    return {"code": code, "text": text, "at": now_utc(), "by": by, **({"about": about} if about else {})}


def add(tx: Tx, rec_id: str, code: str, text: str, by: str, about: dict | None = None) -> dict:
    """Write one flag on a record (its own flags list; the event log names it too)."""
    rec = tx.require(rec_id)
    f = entry(code, text, by, about)
    if rec["_label"] in FLAGGED:
        tx.update(rec_id, {"flags": list(rec.get("flags") or []) + [f]})
    tx.event("flag", rec_id, f"[{code}] {text}"[:500])
    return f


class Flags:
    """The flags one command collects before it writes its record, then writes on that record."""

    def __init__(self, by: str):
        self.by = by
        self.items: list[dict] = []

    def add(self, code: str, text: str, about: dict | None = None) -> None:
        if not any(i["code"] == code and i["text"] == text for i in self.items):
            self.items.append(entry(code, text, self.by, about))

    def __bool__(self) -> bool:
        return bool(self.items)

    def write(self, tx: Tx, rec_id: str) -> list[dict]:
        rec = tx.require(rec_id)
        if rec["_label"] in FLAGGED and self.items:
            tx.update(rec_id, {"flags": list(rec.get("flags") or []) + self.items})
        for f in self.items:
            tx.event("flag", rec_id, f"[{f['code']}] {f['text']}"[:500])
        return self.items


def line(f: dict, settled_by: str | None = None) -> str:
    return (f"[{f['code']}] {f['text']} ({f.get('by') or '?'}, {(f.get('at') or '')[:16]})"
            + (f" (settled: {settled_by})" if settled_by else ""))


HEX12 = re.compile(r"\bat ([0-9a-f]{12})\b")
FINDING_REF = re.compile(r"\b(RV-\d+)#F(\d+)\b")
DISPATCH_TEXT = re.compile(r"no passing test of `(.+?)` at [0-9a-f]{12}")


def settled(tx: Tx, project, rec: dict, f: dict) -> str | None:
    """Whether what a flag says is no longer so, by the records as they are now (llm-opt bugfix design 5): one
    sentence saying by whom, when and from which record, or None. Computed, never written: a flag is a fact. Only
    the codes seen settling later are judged (done-check, untested, open-findings); git that cannot say leaves it
    unsettled."""
    code, about = f.get("code"), f.get("about") or {}
    try:
        if code in ("done-check", "untested") and rec.get("_label") == "Task":
            from .tasks import merge_state, test_state
            if code == "untested" and about.get("kind") == "merge":
                state = merge_state(tx, project, rec)
                return state.settled_text() if state and state.outcome == "pass" else None
            commit = rec.get("delivered_commit") if code == "done-check" else about.get("commit")
            if not commit:
                found = HEX12.search(f.get("text") or "")  # flags of older records name their commit in the text
                commit = found[1] if found else None
            commit = _full_commit(project, rec, commit)
            # a dispatch flag names the design it sealed: only a pass of that design's tests settles it
            target = (about["command"], about.get("design")) if about.get("command") else None
            named = DISPATCH_TEXT.search(f.get("text") or "")
            if target is None and named:  # an older dispatch flag names its command in the text
                target = (named[1], None)
            if about.get("kind") == "dispatch" and target is None:
                return None  # which design it sealed is not recorded: no pass can be credited to it
            state = test_state(tx, project, rec, commit, target) if commit else None
            return state.settled_text() if state and state.outcome == "pass" else None
        if code == "source-unverified" and about.get("attempt"):
            found = [t for t in rec.get("tests") or [] if t.get("attempt") == about["attempt"]]
            check = (found[-1].get("source_check") if found else None) or "unverified"
            return None if check == "unverified" else f"source check of {about['attempt']} read later: {check}"
        if code == "open-findings":
            refs = about.get("findings") or [f"{m[1]}#F{m[2]}" for m in FINDING_REF.finditer(f.get("text") or "")]
            if not refs:
                return None
            closed = []
            for ref in refs:
                rv, _, n = ref.partition("#F")
                ticket = tx.get(rv, "Ticket")
                finding = next((x for x in (ticket or {}).get("findings") or [] if str(x.get("n")) == n), None)
                if not finding or finding.get("status") not in FINDING_CLOSED:
                    return None
                closed.append(f"{ref} {finding['status']}" + (f" by {finding['closed_by']}" if finding.get(
                    "closed_by") else "") + (f" in {finding['closed_in']}" if finding.get("closed_in") else ""))
            return "; ".join(closed)
    except Exception:  # an advisory reading: what cannot be worked out stays unsettled
        return None
    return None


def _full_commit(project, rec: dict, commit: str | None) -> str | None:
    """A commit named by a prefix (older flag texts) as the full id a test record has, else as git knows it: asked of
    git outside the records' lock (gitops.rev_known: the readers that settle flags run under it), so a flag whose
    short id git has not been asked about yet stays unsettled for that reading."""
    if not commit or len(commit) >= 40:
        return commit
    for t in rec.get("tests") or []:
        if (t.get("commit") or "").startswith(commit):
            return t["commit"]
    if project is None:
        return None
    from .gitops import rev_known
    try:
        return rev_known(project, commit)
    except Exception:
        return None


def open_flags(tx: Tx, project, rec: dict) -> list[dict]:
    """The flags of a record that are not settled: what the receiver's notes and packs carry."""
    return [f for f in rec.get("flags") or [] if not settled(tx, project, rec, f)]


def short(rec: dict, tx: Tx | None = None, project=None) -> str | None:
    """The flags of a record in one note (None when it has none), for to-do notes and packs; with tx only the ones
    not settled."""
    found = open_flags(tx, project, rec) if tx is not None else rec.get("flags") or []
    return "flags: " + "; ".join(f"[{f['code']}] {f['text']}" for f in found) if found else None


def flagged(tx: Tx) -> list[tuple[dict, dict]]:
    """(record, flag) for every flag on every record, oldest first: what rl status shows the user."""
    out = []
    for label in FLAGGED:
        for rec in tx.all(label):
            for f in rec.get("flags") or []:
                out.append((rec, f))
    return sorted(out, key=lambda rf: rf[1].get("at") or "")


def is_flaggable(rec_id: str) -> bool:
    try:
        return label_of(rec_id) in FLAGGED
    except Exception:
        return False
