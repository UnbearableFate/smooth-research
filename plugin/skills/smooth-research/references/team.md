# Sessions in herdr

A session is one role on one thing, named `<role>-<subject>`: `coordinator`, `scientist-H1` (a scientist is
named after its hypothesis's label and stays with it from its release to its verdict), `researcher-T-0003`,
`reviewer-RV-0004`, `advisor-AD-0001`, and `tree-builder` (the hypothesis tree's draft, opened by the coordinator
with `{{rl}} tree open`). Each runs in its own herdr tab of the project's workspace with
`SMOOTH_RESEARCH_SESSION` set; a scientist works in its hypothesis task's worktree, a researcher in its task's. herdr's
agent name for it is the session name in lower case behind a short tag of the project, so two projects keep apart.
Commands outside a pane name the session with `--as <name>`.

## Who tells whom

The command that hands work on tells the session that takes it, and opens that session when it has none:

| Command | Tells |
| --- | --- |
| `{{rl}} task release T-x` | the scientist of its hypothesis (`scientist-H1`) |
| `{{rl}} task dispatch` / `answer` | `researcher-T-x` (a task dispatched before its prerequisites are accepted: nobody yet) |
| `{{rl}} task block --reason` | the task's creator |
| `{{rl}} task deliver` | the task's creator |
| `{{rl}} task return` | the holder |
| `{{rl}} task accept` | the holders of the tasks that waited on it (a dispatched one gets its branch now), or their creators |
| `{{rl}} task cancel` / `claim` | the holder, when it is busy (cancel) or the task was taken from it (claim) |
| `{{rl}} review request` / `answer` | the reviewer (a recheck wakes the same session) / the author |
| `{{rl}} discuss`, `reply`, `question` | the other party |
| `{{rl}} request` / `request answer` | the coordinator / the scientist that asked and holders of tasks explicitly waiting for the answer |
| `{{rl}} advise ask` / `answer` | the advisor / the scientist |
| `{{rl}} run ended` | the submitter |
| `{{rl}} run usage` | the hypothesis task's holder at an envelope line; the coordinator too at the last one |
| `{{rl}} decide --final` | the holders of the tasks of hypotheses that depend on it |

How a session is told depends on its state: idle, one `[smooth-research]` line per item is typed into its pane;
working, its Stop hook hands it the new items when it ends its turn (once each); at a dialog, nothing is typed and
the coordinator gets the dialog; no open session, it is opened (going on with its earlier host conversation) and
its first prompt tells it to run `{{rl}} pack`. Opening waits for the agent to start, up to about 90 seconds. The
coordinator's and the tree builder's panes are the user's too: while the user typed there in the last `agents.user_quiet_minutes`, nothing
is typed; the UserPromptSubmit hook adds the items to the user's next message, the Stop hook hands them over.

When telling fails (no herdr, a timeout) the command still succeeds and prints `could not notify X: ...; remedy:
{{rl}} session open X or {{rl}} resume`. The item stays in X's inbox. Without herdr, `{{rl}} session open X --print`
prints the command that starts the session in a terminal.

## The pack

`{{rl}} pack` is the head, the role's card and its sections, counted whole against one cap (the card's limit plus the
section budget). What the role must keep is never cut: the task card with its design, the stages and decisions of a
route, the test records at the commit a reviewer is reviewing, the open medium and high findings, the first six
inbox items. What is useful goes after what can be dropped. A cut says how many lines, whose records (whole ids, a finding with its
severity) and the command that brings them back, e.g. `(cut 12 lines: H-0003..H-0009 H-0014 …; rl tree)`; consecutive
ids are a range and a long list is the first ten and "+N more". When what must be kept is
over the budget alone, its lines are shortened (the record id stays first) and then folded the same way. A list cut at an
entry (protected paths, arms, seeds) says "+N more" and the command that shows the version it is about. A section that
cannot be built is one line with the error and the command that reads the same; the rest of the pack is there.

## Holders and sessions

- Release writes the holder (the scientist of the hypothesis) and makes the task's branch and worktree; a
  scientist holds the execute and prep tasks it makes, and dispatch hands them to a researcher (the norm: they run
  on cheaper models). Opening a session claims nothing.
- A session opens only for work that can start now. A task that depends on tasks not yet accepted
  (`--depends-on`, or `{{rl}} link T-x depends_on T-y` when its researcher finds the need) is nobody's to-do while
  it waits: dispatched before then, it records its researcher and opens nothing, and `{{rl}} task accept` of the
  last prerequisite makes its branch from the mainline and tells the researcher; one already worked on is told to
  merge the mainline. To start earlier: `{{rl}} task claim T-x` makes the branch now, or `{{rl}} session open
  researcher-T-x`.
- `{{rl}} task claim T-x` also takes a task back: its creator or the coordinator becomes the holder and the earlier
  holder is told.
- A holder can pause work on a design with `{{rl}} task block T-x --waits-on RQ-y|T-y --note ".."`. The holder
  keeps the task, and the review or next step returns when the request or prerequisite ends. Use
  `{{rl}} task block T-x --clear-wait` to resume early. A task dependency stays on the graph.
- An author who accepts or cancels a task they dispatched also tries to close its idle researcher. Automatic
  acceptance and cancellation by someone else leave that instruction with the delegator. A review's author
  receives the closing instruction when the round ends. Follow the inbox's `{{rl}} session close NAME --expect S-x`
  instruction when the target is idle and has finished its work. The observer can remind the delegator in an
  already-open idle pane. `{{rl}} status` and `{{rl}} session list` show other sessions to close by hand.
- Waiting: when nothing waits on a session it ends its turn; a command tells it when something does. Waiting for
  its own short job is fine.

## Models

Each role takes the first available entry of its list in `smooth-research.yaml` (`models.coordinator`,
`models.scientist`, `models.researcher`, `models.reviewer`, `models.advisor`; entries
`<claude|codex|pi>:<model>[@effort]`). A host whose subscription window is nearly used up
(`usage.switch_left_percent`) is tried last. The model is chosen once, when the session opens; an open session
keeps it. The configuration is read by every command, so a change applies to the next session opened.
`agents.args.<host>` holds extra arguments for each host's sessions (for Claude Code `--permission-mode auto` by
default). rl adds no sandbox or permission-bypass flags of its own.

## Dialogs

rl answers the folder trust question for the folder it opened a session in. Any other dialog (an approval, a
question in the pane) is recorded as needing a decision: the coordinator answers another session's with
`{{rl}} agent dialog <name>` (it shows the dialog and the command that answers it) and `{{rl}} agent answer <name>
"<option>" --dialog <the instance it names> --reason ..`: it presses nothing when the session has gone on to another
dialog than the one you were told of. The coordinator's own is the user's, listed in `{{rl}} status`.

## The observer (optional)

`{{rl}} resume` starts it in its own tab (`{{rl}} watch run`); `{{rl}} watch once` runs one beat by hand. Every
`agents.beat_seconds` it redraws `docs/research.html` when the records changed (or every `agents.page_minutes`),
types into open idle sessions the items they were not told of (a notice that did not get through, items the
coordinator's pane held back, a job past its expected end), reminds once of an item waiting longer than
`agents.deadlines`, and records sessions at a dialog. It opens a session only when work did not reach it (no
session open and the oldest untold work item two beats old). It also restores a missing coordinator when a recorded
tree approval awaits receipt and can reopen a tree request that arrived during its previous session's close. Sessions
closed by hand stay closed. The observer leaves closing to the session that receives the instruction. When it is not running, nothing stops: `{{rl}} view` draws the page, `{{rl}} inbox` shows what waits.

## Subagents

Any session may start its host's own subagents for parts of its work, on a lower model tier (Anthropic:
Fable → Opus or below, Opus → Sonnet or Haiku, Sonnet → Haiku; OpenAI: a smaller model or a lower effort).
Subagents do not claim tasks, write records or talk to other sessions. The coordinator answers the user's
questions about code, logs and outputs through a read-only subagent, so the material stays out of its context.
The hypothesis tree is drafted by a session, not a subagent: the tree builder (`tree-builder`, role `tree`, on
`models.tree`: claude opus at effort high by default, then codex at xhigh), which the coordinator opens with `{{rl}} tree open`
and the user talks to in its tab until they approve the draft (`{{rl}} tree prompt` tells it how). The coordinator
runs `{{rl}} tree receive D-x` to acknowledge the approval and close its bound builder when it is idle. Retry the
same command when the inbox reports a pending close.

## Plugin problems

An rl error or traceback, a refusal or output that is plainly wrong, a hook, the observer, notices and sessions,
acceptance and merging: any session that meets one writes a file in the directory the pack head names for plugin
problems (in the project's main checkout, not a task worktree): make the directory (`mkdir -p`), then
`NNN-<short-english-slug>.md`, NNN one above the highest there, created without overwriting (`set -C; cat > file`;
if it exists, take the next number). Write: `# NNN title`, who you are and when, the symptom (error type and message,
with credentials, tokens and private text removed), what triggered it, the record ids (T-x, RV-x, ATT-x; unknown is
fine), the plugin build and the part that failed, the effect, your workaround, optionally a suggestion. Keep no index;
do not commit it on a task branch. If you cannot write the file, put the same in your next note or reply. Do not
change the plugin; go on with your work. Errors of the research code, and refusals the rules in your card explain, are
not plugin problems; when unsure, record it.
