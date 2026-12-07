# Claude Code notes

- `rl` is this plugin's `bin/rl`. Claude Code puts the plugin's `bin/` on the Bash PATH, and the sessions rl
  opens get its absolute path in `SMOOTH_RESEARCH_RL` and in their pack.
- A session rl opens is started with `--model`, `--effort`, `--session-id` (or `--resume` with its earlier
  conversation) and `-n <session name>`, rl's status line (it reports the subscription windows),
  `--disallowedTools Edit,Write,NotebookEdit` for a reviewer, and `agents.args.claude` from `smooth-research.yaml`
  (default `--permission-mode auto`).
- Hooks: SessionStart (who you are, read the pack), Stop (hands a session the items it was not told of when it ends
  its turn) and UserPromptSubmit (adds new items to the user's message in the coordinator's and the tree builder's
  panes).
- Claude Code asks whether to trust a new worktree's folder: rl answers that question for the folder it opened the
  session in. Every other dialog is recorded for the coordinator (`rl agent dialog`, `rl agent answer`).
- Subagents (Agent tool) run on the model the pack head names, the first claude entry of `models.researcher`: its
  family is `model` (sonnet, opus, haiku, fable) and its @effort is `effort`. Start a fresh one, not `fork`: a fork
  keeps your model and rereads your whole conversation. For a task's work, point it at the task's worktree (`rl show
  T-x`), one subagent per worktree, without `isolation: worktree` (that makes a worktree rl does not know). The tree
  is drafted by a session of its own (the tree builder, `models.tree`), not by a subagent.
