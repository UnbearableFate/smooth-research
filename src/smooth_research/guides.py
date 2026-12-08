"""Guides: what to do in one rare situation, looked up with `rl guide [topic]` (design 2026-12-07, 6).

The role cards stay short because a rare situation is not on them: a card ends with the lines "when X: rl guide Y", and
the guide prints when it is wanted. A situation the records show is pointed to by the command output, the pack or the
inbox item that meets it; one only a conversation shows (the user talks about the tree) is the card's line. The texts
live here, in the package, and go with the code version like cards.py: no path to look up, the same in a source checkout
and in a build. The lines of a guide that depend on the host (Claude Code or Codex) are chosen by the calling session's
host. The card's "When:" lines and the list `rl guide` prints are made from the same table (`when_lines`).

A guide only informs: reading one writes no record, and nothing waits for it (AGENTS.md, principle 1)."""

from __future__ import annotations

from dataclasses import dataclass, field

from .schema import ROLES

ALL = (*ROLES, "tree")  # every role (the tree builder is role tree, outside ROLES): a guide for each of them


@dataclass(frozen=True)
class Guide:
    topic: str
    roles: tuple[str, ...]
    when: str  # the situation, as the card's line and the list say it: "<when>: rl guide <topic>"
    text: str
    host: dict[str, str] = field(default_factory=dict)  # lines for one host only: claude, codex


GUIDES: tuple[Guide, ...] = (
    Guide("plugin-problem", ALL,
          "a plugin problem (an rl error, a wrong refusal or output, hooks, sessions)",
          """Write a file in the directory the pack head names for plugin problems (the project's main checkout, not a
task worktree): `mkdir -p` it, then NNN-<short-english-slug>.md, NNN one above the highest there, created without
overwriting (`set -C; cat > file`; if it exists, take the next number). In it: `# NNN title`, who you are and when, the
symptom (the error type and message, with credentials, tokens and private text removed), what triggered it, the
record ids (T-x, RV-x, ATT-x; unknown is fine), the plugin build and the part that failed, the effect, your
workaround, optionally a suggestion. Keep no index; do not commit it on a task branch. If you cannot write the file,
put the same in your next note or reply. Do not change the plugin: go on with your work. Errors of the research code,
and refusals the rules in your card explain, are not plugin problems; when unsure, record it."""),
    Guide("budget", ("coordinator",),
          "a route needs more than its envelope, or a request asks for budget",
          """A route's tier ceiling (docs/constraints.md) is its task's envelope. More for a running route, or a new route a
scientist proposed: within the total in docs/constraints.md it is yours: answer the request, then `rl task set T-x
--envelope "<new>"`. Past the total, or with no total, ask the user (`rl request --kind approval --task T-x --stuck
..`); their answer: `rl request answer RQ-x --by user --approve|--change --text ..`. Budgets are shown, never
enforced. Your pack's schedule lists every route, its tier and why it waits."""),
    Guide("ask-advisor", ("coordinator", "scientist"),
          "you want the evidence of routes read and new stages or main hypotheses proposed",
          """An advisor reads the evidence of the routes you name, explains why tests passed or failed, and proposes stages
and main hypotheses. It records nothing: the owners decide.
`rl advise ask --question "<the user's words>" --routes H1,H3` (or `--routes all`); a scientist who names no routes
asks about its own. Any other question is a consultation as before: `rl advise ask --question ..`.
The answer comes back to you as an advice item. The scientist of each route still being tested gets one too: the
stages for that route are theirs to adopt. What concerns the rest (new main hypotheses, stages of a route not yet
tested or already decided, a route to retire) is the user's: tell them, and for what they want taken forward run `rl
tree open --from <answer document> --note "<their words>"`; the tree builder drafts only what they ask for."""),
    Guide("subagents", ("scientist", "researcher"),
          "work of minutes goes to a subagent of your own",
          """Work of minutes (a short prep task, a trial run), and reading code, logs or results, may go to a subagent on a
lower model tier: the one the pack head names. Reading needs no task: a read-only subagent. A subagent for part of a
task works alone in the task's worktree (`rl show T-x`; stay out of it meanwhile), commits, merges the task's target (its
route's branch, else the mainline) and runs `rl task test T-x` until the done check passes; you deliver (a scientist
accepts too). A subagent claims no task, writes no record and talks to no other session. The tree is drafted by a session
of its own (the tree builder), not by a subagent.
Several subagents changing code at the same time each get a worktree and a branch of their own, made from the task's
branch; before you deliver, `git merge` their branches into the task's branch, then remove their worktrees and branches
(`git worktree remove <path>`, `git branch -d <name>`). `rl task test` and `rl task deliver` list the ones left.""",
          {"claude": """Claude Code: the Agent tool. Start a fresh subagent with your brief, not `fork`: a fork keeps your model and
rereads your whole conversation. One subagent at a time works in the task's worktree; for several at once give each
`isolation: worktree`, which makes a worktree and branch rl does not know: clear them as above. Its family is the pack
head's `model` (sonnet, opus, haiku, fable), its @effort is `effort`.""",
           "codex": """Codex: start a new subagent with your brief alone, not one that carries your conversation. Give it rl's
absolute path (it is not on PATH) and, for a task's work, the task's worktree. One subagent at a time works there; for
several at once make each a worktree from the task's branch (`git worktree add -b <name> <path>`, run in the task's
worktree). It runs on the model the pack head names, at its @effort."""}),
    Guide("stages", ("scientist",),
          "a stage fails or will not be run, or a different claim comes up",
          """A stage that fails: go on from an earlier one, try another way, or stop. Retire the stages you will not run:
`rl decide --kind stop --targets H-y --status retired --based-on D-x --rationale ..`, then `rl decide --final D-z`. A
review before a costlier stage: `rl review request D-x` on the draft verdict or stop of the stage you are leaving, then
`rl decide --final D-x`. A different claim is no stage: `rl hypothesis add --parent H-x ..` proposes a route of its
own, a candidate in the coordinator's schedule. The envelope is the route's budget: before going past it, `rl request
--stuck "<what more, why>" ..`."""),
    Guide("tree-edits", ("scientist",),
          "the user changes the tree in your pane",
          """What the user decides in your pane, you record with their words ("the user: .." in --reason or --rationale).
- A stage of your route (a new one, a change to one not yet decided, retiring one): `rl hypothesis add --kind stage
  --parent H-x ..`, `rl hypothesis revise H-y ..`, `rl decide --kind stop --targets H-y --status retired ..`; a route
  gets a stage from its scientist alone.
- The statement or the tier of your route while it is untested: `rl hypothesis revise H-x --statement ".." --reason
  "the user: .."` or `--tier ..`; the coordinator is told when the science changes. A tested hypothesis keeps its
  statement: another wording is a new hypothesis.
- A new main hypothesis they want tested: write a page (statement, purpose, the recorded node it hangs under, cost,
  the evidence for it) and run `rl tree open --from <page> --note "<their words>"`; they approve it in the tree
  builder's tab. A main hypothesis they only think of: `rl hypothesis add --parent H-x ..` records a candidate for the
  coordinator's schedule.
- A stage of another route belongs to its scientist: `rl question --to scientist-Hy --on H-y --text "the user: .."`."""),
    Guide("extend-route", ("scientist",),
          "no stage of your route is undecided and the route has no verdict",
          """Your route has no stage left to do. Does the evidence already decide the route (supported or challenged)? Then
decide it as usual: the verdict, a review, `rl task deliver`. If it does not, take stock first:
1. `rl hypothesis evidence H-x` lists your route's stages with their verdicts, the evidence and the results; `rl paper
   search ..` finds the literature (record each paper you use).
2. Write the analysis into research/work/T-x/: what passed, why the tests failed, every claim with its record ids
   (EV-x, RES-x, D-x, P-x), what the evidence shows kept apart from what you infer. Then the stages you propose, each with
   the fields of a tree-draft entry (title, statement = the gate, purpose, cost), the evidence behind it, and what its
   result could change.
3. A plan review comes before the stages are added: `rl decide --kind route --draft --targets H-x --rationale-file
   <analysis> --based-on EV-..,P-..`, then `rl review request D-x`.
4. Passed: `rl decide --final D-x`, then each stage with `rl hypothesis add --kind stage --parent H-x .. --motivated-by
   D-x`, and test on.
5. The review finds no significant need: add no stage. The route then has nothing left to do: stop and report with `rl
   request --stuck "RV-x: <what you found>" --options ".." --recommend ..` (RV-x: the review that did not pass); the
   coordinator forwards it to the user and their answer comes back to you. The options are usually three: decide on
   the present evidence (mostly inconclusive); go on with one stage at the cost you state; take another route.
Only a stage you devised from the evidence takes this review. A stage in the plan document, or one the user asked
for, does not."""),
    Guide("review-talk", ("scientist", "researcher"),
          "you disagree with a finding, or want to talk one through",
          """Disagree with a finding: `rl review reject RV-x#Fn --reason ..` (a finding that could not change the answer nor stop
the runs may be rejected for that reason; low notes need no answer). Discuss one: `rl discuss RV-x#Fn --text ..`;
answer the entries of a discussion with `rl reply MSG-x --text ..`. Rejected or discussed, the round still ends the
way it always does: with a passing review, or with the last one."""),
    Guide("remote-runs", ("researcher",),
          "a run is remote, or has a configuration or a deviation to record",
          """`rl run register --help` lists --config (the whole configuration the run takes), --deviation (what differs from the
manifest) and --resource; for a remote run `rl compute steps --attempt ATT-x` prints the steps to take. `rl run record
--help` lists what a job record says (hpc_job, --exec-id). A job's end that the executor reports (`rl run ended`) is
not recorded again; when something reports a long job's end, end your turn meanwhile."""),
    Guide("artifacts", ("researcher",),
          "after a second dispatch, or files no dispatch note covers",
          """List every raw output, failed attempts' too, under `artifacts` in the result manifest. Then:
1. Run the cleanup command the import (or `rl run handled`) printed, and record it: `rl run cleanup ATT-x --record --exit N`
   (`--ran ".."` when you ran something else, `--log <file>` for its output). A failed attempt you will continue from its
   checkpoint: clean it when the retry ends.
2. Files the cleanup does not cover: handle them as the dispatch note says; after a second dispatch, each batch by its own
   note. Delete only what someone decided on.
3. What neither covers stays as it is. Your delivery says what you kept or deleted under which note, what none covered,
   and where it is. The manifest's format is in the skill's workflow.md, "Result manifest" and "Raw artifact handoff"."""),
    Guide("blockers", ("researcher",),
          "you need another task's output, or a decision that is not yours",
          """Needing another task's output: `rl link T-x depends_on T-y --note ".."`, do what you can; when T-y is accepted,
merge what it was accepted into (the item says) and go on. Blocked on a decision: `rl task block T-x --reason design|mandate|question --note ".."`;
the answer comes back as an item."""),
    Guide("tree-inplace", ("tree",),
          "the approved changes were made in place, not through rl tree record",
          """Record the final route and the approval, then `rl tree complete --request N --route D-x --approval RQ-x
--constraints DOC-x@N`."""),
)

BY_TOPIC = {g.topic: g for g in GUIDES}


def for_role(role: str | None) -> list[Guide]:
    """The guides of a role; every guide when the role is not known (a person at a shell)."""
    return [g for g in GUIDES if role is None or role in g.roles]


def when_lines(role: str) -> str:
    """The "When:" part that ends a role's card: the same list `rl guide` prints for that role."""
    return "When:\n" + "\n".join(f"- {g.when}: rl guide {g.topic}" for g in for_role(role))


def listing(role: str | None, lead: str = "") -> str:
    head = lead or ("Guides" + (f" for the {role} role" if role else "") + " (rl guide <topic> prints one):")
    return head + "\n" + "\n".join(f"- {g.topic}: {g.when}" for g in for_role(role))


def text_of(guide: Guide, host: str | None) -> str:
    """The guide as printed: its text, then the lines of the caller's host (both hosts' when it is not known)."""
    extra = [guide.host[host]] if host in guide.host else [f"{h}: {t}" for h, t in guide.host.items()] if not host else []
    body = "\n".join([guide.text.strip(), *(e.strip() for e in extra)])
    return f"# guide: {guide.topic} (for {', '.join(guide.roles)})\nWhen: {guide.when}.\n\n{body}\n"


def show(topic: str | None, role: str | None, host: str | None) -> str:
    """What `rl guide [topic]` prints. A topic that does not exist, or none, prints the list (never an error)."""
    guide = BY_TOPIC.get((topic or "").strip())
    if guide:
        return text_of(guide, host)
    lead = f"No guide {topic!r}. " if topic else ""
    return lead + listing(role)
