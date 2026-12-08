---
name: smooth-research
description: Evidence-driven ML research that starts from a research plan, with an evidence record. Use to start, run or resume a research project from a research plan - a coordinator, scientists, researchers, reviewers and advisors work as herdr sessions on one record of hypotheses, experiments, runs, evidence and decisions. Not for ordinary coding outside a research project.
---

# Smooth Research

A research project runs as a team of agent sessions in herdr, each one role on one thing: the coordinator on the
project (the user talks to it), a scientist on a hypothesis (its whole test), a researcher on a task, a reviewer on a
review round, an advisor on a consultation. They share one record kept by the CLI; nothing is passed by chat. The
plugin only guides and records: it never refuses work for the process's sake and never schedules anyone.

Work moves by the agents' own commands. The command that hands work on tells the next session: it types a
one-line notice into its idle pane, its Stop hook hands it the new items when it ends its turn, or the command
opens its session. A notice is only a pointer; the facts are in the records, so a missed one loses nothing.

## The CLI

{{cli_note}}
- In a project it runs on the project's `.venv` (made by `init`); elsewhere on its own (`{{rl}} setup` rebuilds).
- `{{rl}} setup --link` (once) puts `rl` on PATH for terminals: `~/.local/bin/rl` runs the installed plugin's rl.
- A project runs on one rl, the one in `research/state/rl`: every rl and hook forwards to it. `<plugin>/bin/rl
  upgrade --use-this` switches the project to that plugin (the user's choice).
- Commands print a short summary; `--json` the full records; `{{rl}} <command> --help` every flag.
- After a plugin update the records are upgraded on first use (a copy of the old database is kept); `{{rl}}
  upgrade` lists what to adjust. Projects made before the 2026-11 redesign (record format below 5) are not
  opened: continue them with the plugin version that made them, or start a new project from their plan.

## In a session rl opened

`SMOOTH_RESEARCH_SESSION` names you (for example `scientist-H1`). Run `{{rl}} pack` first and work from what
it prints: your role card, your task or round, what waits on you, the material. Do not reread this skill; the
pack replaces it, also after your conversation is compressed. When nothing waits on you, you may end your turn:
work handed to you is announced to you, and `{{rl}} inbox` lists it any time; or go on with independent work.

## Starting a project (the user, in a terminal)

Needs uv, and herdr (`HERDR_ENV=1` in the pane) for the team of sessions.

The user starts a project with two commands in a terminal; no agent session takes part, so none is left beside the
coordinator:

1. `rl init` in the project directory: makes it a uv project with rl's dependencies and writes the default
   `smooth-research.yaml` (model lists per role, `models.tree` for the tree builder, compute, the observer's
   times: [references/workflow.md](references/workflow.md)). It prints the models to look over.
2. `rl start --plan <plan.md> [--prompt "<request>"]` once the configuration is right: creates the records, seals
   the plan (one Markdown file) as `docs/plan.md`, keeps the user's request for the tree builder (`--prompt`),
   commits the whole working tree (task branches start from the mainline), then opens the coordinator and the
   observer. In herdr the coordinator opens in its own tab, brought to the front; outside
   herdr it runs in that terminal.

Asked in a session to set up a project here: make sure `rl` works in a terminal (run `{{rl}} setup --link` once:
it writes `~/.local/bin/rl`, which runs the installed plugin's rl), run `{{rl}} init`, show the user the models
and compute it printed, and ask them to run `rl start --plan <their plan.md> [--prompt "<what they want from the
tree>"]` in a terminal (a herdr pane) when
the configuration is right. Leave `rl start` to the user: run from your session it opens the coordinator beside
you (in herdr) or only prints its command (outside herdr), and you are not the coordinator.

The coordinator's first step is the hypothesis tree: `{{rl}} tree open` opens the tree builder (`tree-builder`,
on `models.tree`) in its own herdr tab. It drafts the tree and the constraints (`docs/constraints.md`: goal, data
and compute, resource ceiling, what needs the user's decision) from the plan and the user's request
(`{{rl}} tree prompt`). A plan's gated stages become stage nodes (`kind: stage`) under their route, a
preparation stage several hypotheses share becomes the root of their routes, and each route gets a resource tier
(low, mid, high or undecided, valued in the constraints' resource ceiling) that becomes its task's envelope; the
route's scientist adds and retires its stages as it tests. The user reads both drafts on the research
page and talks to the tree builder in its tab until they are right, and approves them together; the tree builder
records them (`{{rl}} tree record`), the coordinator is told and releases the first hypothesis task.

`{{rl}} resume` does its work once and can be run again whenever something seems stuck. `{{rl}} status` shows the
state without starting anything: what waits on the user, what was not done by the process (flags), sessions with
work but none open, sessions whose work ended, dialogs, compute used per phase. `docs/research.html` is the research page (`{{rl}} view`
draws it; the observer redraws it while it runs).

## Sessions by hand

- `{{rl}} session open NAME` opens a session (or tells an open one what waits on it); `--print` prints the
  command to start it in a terminal without herdr.
- `{{rl}} session close NAME [--expect S-x | --force]` closes one; `{{rl}} session list` lists them. A task or
  review's original delegator receives the closing instruction. Use the command with `--expect` from the inbox
  to close that idle session once its work is done.
- `{{rl}} watch` is the optional observer (`{{rl}} resume` starts it): it redraws the research page, delivers
  notices that did not get through to open idle sessions, reminds once of what waits longer than
  `agents.deadlines`, reports sessions at a dialog, and opens the session of one whose work did not reach it (not
  the coordinator or the tree builder, not one closed with `{{rl}} session close`). It changes no research record;
  research goes on without it.

## Where things are

- `docs/`: what the user reads: `plan.md` (sealed), `constraints.md`, `research.html`, `explanations/`,
  `glossary.md`.
- `src/`: experiment code. `research/`: the records (`research/state/`, never edited by hand), sealed documents,
  task work directories (`research/work/T-x/`), the tree draft before it is recorded (`research/tree-draft/`).
- Each task has a branch (`sr/<project id>/T-x`; `sr/T-x` in a project made before 0.8) and a worktree next to the
  repository (`<repository>-worktrees/` plus the branch without `sr/`), made when the task gets its holder. The branch starts from where the task will merge: the branch of the route (its hypothesis task) it is part of, else
  the mainline. The researcher merges that target into it and tests (`{{rl}} task test`) before delivering. A target
  moves only when the CLI accepts a task: a merge commit on the task branch, then a fast-forward (a task goes into its
  route's branch, in the scientist's worktree; the route goes into the mainline when the coordinator accepts it); no
  test runs there, and a merge commit no test covers is flagged and tested afterwards by the acceptor (a `merge-check`
  item). rl never removes a worktree: the accept output says how, the acceptor decides.

## References

- Formats and recipes (manifest, result, observation, compute resources, cluster jobs): [references/workflow.md](references/workflow.md).
- Sessions, notices, the pack, models, dialogs, the observer, subagents and how to report a plugin problem: [references/team.md](references/team.md).
- Host notes: [references/host.md](references/host.md).
