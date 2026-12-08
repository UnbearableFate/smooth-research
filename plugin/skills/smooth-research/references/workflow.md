# Smooth Research: formats and recipes

`rl <command> --help` lists every flag. The role cards in `rl pack` say who runs which command; this file holds
the formats and the recipes for runs and compute resources.

## The experiment manifest

The scientist writes it in the design commit, in the task's worktree, and names it with `{{rl}} experiment set
E-x --manifest <path>`. It is sealed with the design when the task is dispatched; a changed manifest is a new
revision of the experiment.

```yaml
arms:
  - name: base
    seeds: [0, 1, 2]
    split: dev
    config: {lr: 0.0001, steps: 200}
  - name: w02
    seeds: [0, 1, 2]
    split: dev
    config: {lr: 0.0001, steps: 200, write: w02}
metrics: [dev_acc]
allowed: [batch_size]       # parameters a run may change without a new design
stop_when: the positive control of the first seed fails
cleanup:                    # how the code that writes the outputs deletes them (below)
  command: python -m e1.clean --run "$SR_RUN_DIR" --arm "$SR_ARM" --keep-final-checkpoint-of w02
  keep: the final checkpoint of w02, for the stage that evaluates it    # optional: what else stays, and for whom
  release: python -m e1.clean --run "$SR_RUN_DIR" --arm "$SR_ARM"       # with keep: lets go of what stayed
```

An evidence run names its arm and seed; the arm's config and split are recorded with it. A run with another
configuration or split is registered as deviating and is not evidence: give `--deviation "<why>"`, or it is
flagged `deviates`. Each run keeps the revision and the arm it was registered against: a later revision of the
experiment does not change how its result is checked. An evidence or prep run is registered at the worktree's
committed head: one with uncommitted changes is refused (commit first).

## A local run, end to end (a researcher in its worktree)

```bash
# 1. register (nothing starts); keep the printed RUN / ATT ids
rl run register --task T-0003 --request-id r-base-0 --arm base --seed 0 --minutes 20
# 2. run it with your own tool, writing a result manifest
python src/e1/run.py --arm base --seed 0 --out research/work/T-0003/base-0.json
# 3. record the end you saw (or let the executor's delivery record it: rl run ended)
rl run record --attempt ATT-0001-1 --state ended --outcome success --source local-shell
# 4. import the result manifest; then evidence from usable results
rl run import-result --attempt ATT-0001-1 --request-id i-base-0 --manifest @research/work/T-0003/base-0.json
rl evidence add --task T-0003 --summary "..." --level screening --results RES-0001,RES-0002
```

Trial runs (smoke, timing) are `--trial --minutes N` and are never evidence. `--minutes` is the run's expected
duration, used only for the overdue reminder; it is no cost estimate. Runs that share one job each give the job's
time, so adding them up gives nothing: cost is the usage record (below), once per job.
A retry of a run is `--run RUN-x` with a new request id; the same request id with the same content returns the
attempt it made.

## Result manifest

```json
{"status": "complete", "attempt_id": "<$SR_ATTEMPT_ID>", "spec_digest": "<$SR_SPEC_DIGEST>",
 "arm": "base", "seed": 0, "commit": "<git rev-parse HEAD>", "split": "dev",
 "config": {"lr": 0.0001, "steps": 200}, "metrics": {"dev_acc": 0.812},
 "artifacts": [{"path": "research/work/T-0003/base-0/metrics.json", "digest": "blake2b:..."},
               {"uri": "cluster:/work/.../ckpt.pt", "role": "checkpoint"}]}
```

`attempt_id` and `spec_digest` say which run wrote it: a manifest naming another attempt or spec is refused.
`arm`, `seed`, `commit` and `config` (and `split` when the arm has one) say what ran; a result without them is
kept but marked unverified and cannot be evidence, and one that differs from its registration or from the sealed
arm is marked deviating. `commit` is the commit the run ran at (the one it was registered at), not a later commit
of its outputs; `config` is the configuration the run actually ran with, as registered (the arm's, or with an
allowed override); it is checked against the registration, and the registration against the arm (keys shared by
all arms are written into each arm of the manifest). Local paths are read and digested (relative to the project, or to the task's worktree);
remote URIs are only registered. `{{rl}} run
reject-result RES-x --reason ..` when the result itself is wrong: what rests on it is named in the output, shown
by `{{rl}} show` as "rests on what no longer holds" (read from the records, so it goes away when the basis is
corrected), put before the conclusion reviewer, and flagged (`basis-broken`) when such a decision is finalized.

### Raw artifact handoff

What happens to the raw files of a run is written down when the work is dispatched, not asked about at every
delivery.

- Code that writes outputs brings the code that deletes them, in the same commit: it touches only the run directory it
  is given and the caches the generating code wrote, keeps the statistics (metrics, evaluation tables, the result
  manifest) and the key logs (training log, end observation, source check) and deletes checkpoints and other large
  intermediates, lists what it would delete and keep before it does (a dry run), gives the same result when run twice,
  prints what it deleted, kept and freed, and deletes files only: it never rewrites a file that was imported (`{{rl}}
  doctor` records a changed file as "changed since import"). The manifest's `cleanup` calls it; it is part of the design
  the reviewers see, and a cleanup that deletes what the analysis needs is a method finding.
  - `command` is one shell command, run where the run directory is, in the project's code directory. `{{rl}} run cleanup
    ATT-x` prints it as a subshell with `SR_RUN_DIR` (the run directory rl planned for the attempt), `SR_ATTEMPT_ID`,
    `SR_ARM` and `SR_SEED` exported, wrapped as the resource's connection runs commands; `cleanup: "<command>"` is the
    same as a mapping with only a command. `keep` names what stays beyond the statistics and logs and for whom;
    `release` lets go of what `keep` left (usually the same code with other arguments).
  - The experimenter runs it after importing a result, or after `{{rl}} run handled` for a failed attempt that has
    nothing to import (the output of both prints it), and records it: `{{rl}} run cleanup ATT-x --record --exit N
    [--ran "<what was run, when it is not the manifest's text>"] [--log <file>]`. The records then say the files were
    deleted on purpose, by whom and when: `{{rl}} task check` and `{{rl}} show RES-x` show it beside the artifacts. One
    that exited with another code than 0 is recorded and does not count. A failed attempt that will be continued from
    its checkpoint is cleaned when the retry ends.
  - What `keep` left is released when the route ends: the scientist's delivery of the route lists the attempts and the
    `release` commands (`{{rl}} run cleanup ATT-x --release`, then `--record`), and `{{rl}} doctor` lists the routes that
    ended without one. A later route that still needs the files is told in the delivery, and the release waits.
  - A delivery warns of attempts whose cleanup is not recorded, and the acceptance lists them with the command. Nothing
    is refused. A staged source of an attempt that has a cleanup is offered for removal only after the cleanup is
    recorded (the cleanup runs in it).
- A design without a `cleanup` is dispatched all the same: the dispatch note then says what to do with the raw
  outputs, as below.
- The scientist's dispatch note (`{{rl}} task dispatch T-x --note ..`) says what to keep and for what, and what may be
  deleted once the data is recorded; with a `cleanup` in the manifest it says only the exceptions (what to keep beyond
  it). A trial of the scientist's own follows `docs/constraints.md`: nobody is asked; its cleanup is the same one.
- The experimenter records the experiment data and lists every raw file in `artifacts`, failed attempts' too, each
  with its absolute local or shared `path` or its resource `uri` (keep raw files out of Git; an unsuccessful attempt
  that leaves files gets a partial result imported before a retry or `{{rl}} run handled`). It handles them as the
  note says. A file the note does not cover stays as it is, and the delivery says where it is. Nothing is deleted
  unless someone decided on those files. `{{rl}} task check` shows the recorded addresses and each dispatch note, whole,
  with the batch registered after it; what was registered before the first dispatch has no note: check it, keep the
  originals.
- The scientist replies only on the files the note did not cover (`{{rl}} question --to <scientist> --on RES-x [--ref
  RES-y,RES-z] --text ..` to ask; `{{rl}} reply MSG-x --text ..` to answer; the experimenter closes it once it has
  carried the decision out). For a retained large file, record its address and the concrete follow-up that needs it.
- A decision covers the files, the scope and the purpose it names, no more. What it leaves to someone with the
  authority goes to them: another copy on a remote resource, space beyond a storage quota, files someone else may
  need to replay, and what `docs/constraints.md` keeps for the user (the coordinator asks them). When it is not clear
  who allowed what, keep the originals: the analysis goes on without deleting anything.
- The same applies when a task is cancelled and leaves files. Resolve the disposition of raw files in a worktree
  before removing it, and record the new address of anything preserved elsewhere.

## Compute resources and remote runs

`compute` in `smooth-research.yaml` names where experiments run; `{{rl}} compute` lists the resources and
checks what it can see locally (ssh, the git remote, whether a commit is pushed as of the last push or fetch):

```yaml
compute:
  default: cluster                    # used unless a task or the coordinator says otherwise
  resources:
    local: {kind: local}             # this machine: code from the task's worktree
    cluster:
      host: cluster-login                 # the ssh alias, or pi-env-mcp's host name
      connect: pi-env-mcp:cluster-login   # ssh, or pi-env-mcp:<MCP server name>
      jobs: mcp:cluster-jobs           # shell (a background process), mcp:<server> or skill:<name>
      workspace: /work/<group>/<user>/<project>   # absolute shared cluster workspace
      code: git                      # git: push, the host fetches (git_remote: origin, git_url: <URL there>)
                                     # archive: git archive, uploaded
```

The jobs MCP server is reached through `connect`, never on a connection of its own. With
`connect: pi-env-mcp:<server>`, pi-env-mcp runs it on the host over the connection it already holds: its tools are
among that pi-env-mcp server's tools, named `<prefix>__<tool>`, where the prefix is the jobs server's name with
characters other than letters, digits and `_` turned into `_` (`mcp:cluster-jobs` → `cluster_jobs__job_submit`).
There is no separate server for it. With `connect: ssh` it is a server of your host started over ssh; with
`connect: local`, one of your host on the login node. `{{rl}} compute steps` names the tools.

A remote run executes one commit, staged read-only as a detached worktree `<workspace>/src/<commit>` (with its
submodules) made from `repo.git` (code: git) or, on a shared filesystem (`connect: local`), from the project's own
repository: the branch or worktree it came from does not matter, and a branch that moves on cannot change a
queued job. The attempts of one commit share it; each notes its use in `<src>.users/<ATT>`, its job releases it at
the end, and a printed script removes it once no attempt in the records needs it (`{{rl}} compute steps --cleanup`
lists them). Workspace layout: `repo.git` (a bare clone the host fetches into; every stage depends on it, never
move or delete it), `src/<commit>` with its `.ready`/`.staging` markers and `.users/`, `runs/<project id>/<ATT>/`
(one directory per attempt; `runs/<ATT>/` for an attempt of an older version); `snapshots/<commit>/` only for an explicit
`code: archive` over ssh or pi-env-mcp. The executor owns its own ledger and scheduler logs; do not edit them. Projects
may share a workspace: what an attempt has there (its run directory, its use of a stage, its request key) carries its
project's id, and a source stage is shared by commit.

The project's GitHub repository: once the user has approved the tree, the coordinator runs `{{rl}} compute repo` (the
output of `{{rl}} tree receive` and the coordinator's pack say so while it is due). With `compute.repository: github-private` (what `{{rl}} init` writes) and no git
remote yet, it uses `gh repo create --private` to make a private repository named after the project directory, adds
it as the git remote (`origin`, or the one the `code: git` resources name) and pushes the current branch. A remote
that is there stays; `none` makes nothing. What it cannot do (no `gh` on PATH, gh not logged in, the name taken, no
commit yet, a project that is part of a larger repository, `git_url` set) it says as a warning: the coordinator
tells the user, whose to handle it is, and the research goes on. Every outcome is a `compute.repository` event.

Code by git, once the repository is there: the coordinator runs `{{rl}} compute sync`. For the resources
with `code: git` it pushes the current branch to their git remote. When that remote is still missing and
`compute.repository` is `github-private`, it creates the private repository itself, as above. It creates none for a project
that is part of a larger repository, when `git_url` is set, or with `none` (then ask the user where the code
goes). It then prints, per resource, a script that clones the repository into `<workspace>/repo.git` (or
fetches it) and checks that the host has the pushed commit: run it at once through that resource's connection,
so a host that cannot read the repository shows up before the first run (it needs `gh auth login` there, or a
deploy key). Before a run, a researcher runs `{{rl}} compute sync` in its worktree to push its task branch.

1. Commit the code (sources only: no `__pycache__`, outputs or data), then register with `--resource <name>`:
   the run is the task's committed head (the review covers that commit).
2. `{{rl}} compute steps --attempt ATT` prints the steps for that attempt's commit and resource: push your task
   branch (code: git, `{{rl}} compute sync`; the host needs read access to the repository and its submodules),
   then one script for the host that fetches the commit into `repo.git` and stages it as a read-only detached
   worktree; or (explicit code: archive over ssh or pi-env-mcp) `git archive` streamed over ssh, or written
   locally and uploaded with pi-env-mcp, then extracted. Run them with Bash, ssh or the pi-env-mcp tools as
   printed; each is safe to repeat, and a failed fetch fails the script (nothing else is used). The job wrapper
   it prints checks the stage before the program starts, releases its use and writes the end observation
   (below) however the job ends. rl runs none of it.

### Python environments: one pyproject.toml and one uv.lock for every resource

Keep a single committed `pyproject.toml` and `uv.lock` for this machine and every remote resource. Never keep a
second copy for a host, and never edit or re-lock them there. A run's staged commit carries the lock it pinned,
which is what ties the run to its package versions.

- What differs between resources (a CPU build here, a CUDA build on the GPU nodes, another architecture) goes into
  that one file. uv's lock covers every platform, so `uv lock` here also locks what an aarch64 host installs.
  Check each host first: architecture (`uname -m`), CUDA driver and modules (`nvidia-smi`, `module avail`). The
  variants of one package (torch for CPU or for a CUDA version) are mutually exclusive extras, each from its index:

  ```toml
  [project.optional-dependencies]
  cpu = ["torch==2.11.*"]      # this machine
  cuda = ["torch==2.11.*"]   # the GPU nodes: the same version as here
  [tool.uv]
  conflicts = [[{ extra = "cpu" }, { extra = "cuda" }]]
  # uv lock fails here, not on the host, when a package has no build for it
  required-environments = ["sys_platform == 'linux' and platform_machine == 'aarch64'"]
  [tool.uv.sources]
  torch = [{ index = "pytorch-cpu", extra = "cpu" }, { index = "pytorch-cu128", extra = "cuda" }]
  [[tool.uv.index]]
  name = "pytorch-cu128"       # the CUDA version the nodes support
  url = "https://download.pytorch.org/whl/cu128"
  explicit = true
  # pytorch-cpu likewise: https://download.pytorch.org/whl/cpu
  ```

  Pin the same version in every variant. Each index has its own newest version (on 2026-10-31 the cu128 index
  stopped at torch 2.11 for aarch64 while the CPU index had 2.15), and different versions here and there make a
  local check say nothing about the remote run. Read the versions the lock chose before you commit it.
- Change dependencies only here: edit `pyproject.toml`, run `uv lock`, commit both; this machine uses
  `uv sync --extra cpu`. rl's own dependencies (added by `{{rl}} init`) stay in the list.
- On the host, build the environment where the site permits package installation, from the staged commit, outside it, keyed by the lock: the same
  lock reuses the environment, a new lock gets a new one, and queued jobs keep theirs. After loading the modules
  the job loads: `UV_PROJECT_ENVIRONMENT=<workspace>/envs/<lock id>-<extra> uv sync --frozen --extra <extra>
  --no-install-project --project <workspace>/src/<sha>`, where `<lock id>` is the first 12 characters of
  `git rev-parse <sha>:uv.lock` (the same for every commit with the same lock). The job script loads the same
  modules, runs that environment's `python`, and writes the torch and CUDA versions it sees into its manifest.
- Record it: `{{rl}} run register ... --param environment="uv.lock <lock id>, extra <extra>, modules <list>"`,
  and have the job write the same into its result manifest.
- Exception: a package that must match the site's own build (mpi4py for the site's MPI, a torch the site compiled
  for its CUDA) stays out of the lock. Use the site's module or prepared environment, read-only, and name it and
  its versions in the environment parameter.

### Coordinator on a cluster login node

Set the dedicated `compute.coordinator: login` option before registering runs. This is an explicit policy,
not hostname detection: check the current shell using the site's tool, and recheck after changing shells.
The CLI refuses resources that execute from the caller's checkout or use `jobs: shell`, and requires an
explicit `--resource` when registering. Invalid coordinator values use login restrictions, never local fallback.

```yaml
compute:
  coordinator: login
  default: cluster
  repository: none
  tests: job            # implied by login: nothing, tests included, runs on the login host
  resources:
    cluster:
      kind: remote
      connect: local
      jobs: mcp:cluster-jobs
      workspace: /shared/user/project
      code: archive
```

`kind: remote` means the workload executes elsewhere, not that SSH is required. `connect: local` means the
agent already has access to the shared filesystem. The workspace must be visible at the same absolute path
from both login and compute nodes. No host, SSH connection, upload, Git remote or push is needed. This access
mode requires a job MCP or skill, and `code: archive` (also its default); it never starts a local shell workload.
If files are not shared, use `connect: ssh` or `pi-env-mcp:<server>` instead.

The login shell is for coordination: edits, records, bounded inspection and small source-only snapshots.
Tests, smoke checks, builds, data analysis and experiment programs go through the configured executor,
including work delegated to subagents or sessions on the same host. A smaller input does not permit running
on the login node. Check site instructions for environment setup: prebuilt packages may be allowed there;
source builds and application imports belong in an allocation. `rl` bookkeeping is control work. It is not a
sandbox and cannot stop arbitrary shell commands; agents must follow this policy. If the MCP is unavailable,
report the missing executor and continue independent control work; do not silently run the workload locally.

With `compute.tests: job` a task's tests are jobs too. Register one with `{{rl}} run register --task T-x
--request-id <new id> --purpose design-test --minutes N` (and `--resource <name>` where the project runs through an
executor); its run keeps the test command, commit and experiment revision of that moment. Run the command at that
commit, then `{{rl}} task test T-x --record pass|fail --attempt <ATT>` (once per job). A command or revision changed
afterwards needs a new job.

Delivery and acceptance run no test. A task is merged into the branch of the route (hypothesis task) it is part of,
else into the mainline: its branch starts from that target and `Task.merge_into` records it. Before delivering, the
researcher merges the target into the task branch and runs `{{rl}} task test T-x` in its own worktree (submodules initialized there:
`git -C <worktree> submodule update --init --recursive`). `{{rl}} task accept T-x` only merges: it is never refused
for a test, and there is no `--force`. When the target it moves holds a commit no test record covers (an
untested delivery, or the target moved since), the task is flagged `untested` and its acceptor gets a
`merge-check` item: test that target commit as the item says (in the worktree, or as a design-test job with
`--commit`), then `{{rl}} task test T-x`. A failure is a `merge-failed` item: fix it on the target (a new task or a
fix) and test again. A merge conflict is never merged: resolve it on the branch and deliver again (`{{rl}} task
deliver` replaces a delivery that is not accepted yet, every delivery stays in the task's record; `{{rl}} task return`
is not needed). What an acceptance merges is the delivered commit, the one that was reviewed and tested; commits the
branch got after it are not in it, and the output says how many. An acceptance
interrupted after its merge is an `acceptance-unfinished` item; running `{{rl}} task accept T-x` again finishes it.
After the acceptance, its output says what the records still need from the task's worktree, or how to remove it;
rl never removes a worktree: whether nobody works there and nothing in it is needed is the acceptor's call.

### Jobs through an external executor

With `jobs: mcp:<server>` or `skill:<name>`, the external integration owns scheduler semantics, site policy,
allocation checks, cancellation, usage accounting and notifications. Read its actual tool schema and
instructions; the names and fields below describe the information to pass, not a required MCP API. Keep
server registration, launcher paths, queue names, account names and site-specific scripts in the user's
project, host or pi-env-mcp configuration, outside this plugin. Do not bypass the configured executor using raw
scheduler commands. Submit only within the user's authorized resources and budget. Under pi-env-mcp, when the
jobs tools are missing, its `hosts` tool shows the server's state and the end of its stderr, and `hosts` with
`connect: true` starts it again. Report a server missing from pi-env-mcp's configuration as a setup problem; do
not register it over ssh instead. Pass the resource's workspace as the executor's project when its tools take
one.

3. `{{rl}} compute steps --attempt ATT` stages the registered commit read-only. With `connect: local`, run its
   staging script directly on the shared filesystem (it makes a detached worktree from the project's repository;
   use an allocation if staging is large). Never submit a mutable checkout or replace the run's commit with
   current HEAD; the one exception is a test job of the task worktree's HEAD on a shared filesystem, which runs in
   the task worktree with a check of its HEAD and its uncommitted changes at the start and at the end
   (`source_check.start`/`.end` in its run directory; `{{rl}} task test --record` reads them). That check samples
   two moments only: a test that needs isolation, or of a commit that is not the HEAD, runs from a staged worktree.
   The job script runs from the staged code and writes only to its run directory (`<workspace>/runs/<project id>/$SR_ATTEMPT_ID/`
   for an attempt registered by a version that records the project's id, `<workspace>/runs/$SR_ATTEMPT_ID/` for an older
   one; `{{rl}} compute steps --attempt ATT` prints it), ending with
   `manifest.json` (format below). Supply `SR_ATTEMPT_ID`; use `blake2b:<hex>` for artifact
   digests (Python: `hashlib.blake2b(data, digest_size=32)`). Verify the actual compute allocation inside the
   job before running the workload. A check on the login-side MCP server cannot verify the job's shell.
4. Submit through the configured executor, using its plan/dry-run and commit flow when supported. Pass the
   snapshot script and workdir, output directory, environment, full commit and attempt correlation. Where
   supported, use the request key `{{rl}} compute steps --attempt ATT` prints (`sr:<project id>:<ATT>`; `sr:<ATT>` for an
   attempt of an older version: the key it was first submitted with) as the idempotency key and the attempt id as the
   client reference. An uncertain submission must be reconciled using the same key before retrying; a new attempt gets
   a new key.
5. Record observed scheduler facts. Import a compatible observation export with
   `{{rl}} run record --observation @<export.jsonl>`; otherwise translate verified facts into the observation
   format below. Use `hpc_job`, the executor namespace and the full job id, never the login process PID; take the
   id from the executor's output, never from memory (`{{rl}} run record --exec-id` reminds you on such a resource).
   Queued is not running. Import measured usage once; unknown usage is not zero.
6. Do not wait in a pane for a long job. Configure the executor's completion notification with its `command` delivery
   running `rl run ended --namespace <executor namespace>` in the project (the notification JSON on stdin): rl
   finds the attempts by the job ids bound to them in that namespace and ends each job by its own status row; a job whose row says it is still running or unknown
   stays pending, and a state-unknown notice ends nothing. The wrapper `{{rl}} compute steps` prints writes the
   whole end observation to `<run_dir>/end.observation.json` (`attempt_id`, `record_id` end-<ATT>, source, when it
   ended, `ended`, outcome) however the job ends, then sends it where rl runs (`{{rl}} run record --observation
   @<file>`, retried while the store is busy; it records as no session, so the submitter is told of it even when
   the job inherited the submitter's environment); a host without rl brings the file back with the results and
   you send it. Sending the
   same file again records nothing new. The submitter then has a `job-ended` item, and
   `{{rl}} run ended` tells its session (it types into the pane, or the Stop hook hands it over, or it opens the
   session). While a task's runs are queued or running, its session has nothing to do and ends its turn; a short
   job it may wait for. Without a completion notification or a wrapper that can run rl, nothing reports the end:
   look at the job yourself and record it when you see it (the observer reminds you once the job is overdue).
7. Verify application outputs after completion: scheduler success alone is insufficient. With a shared
   filesystem, import `@<workspace>/runs/<ATT>/manifest.json` directly; use absolute shared paths for artifacts, so no download is needed.
   Relative artifact paths are always resolved from the research project root, not the manifest directory. Otherwise fetch the manifest and its small files into
   `research/work/<T-x>/<ATT>/` before `{{rl}} run import-result`. Large unfetched outputs may be recorded as
   `{"uri": "<resource>:<absolute path>"}` (not read).

## Observation (flags, or `--observation` with one JSON object, a JSON array or JSON Lines)

```json
{"record_id": "cluster-jobs:3731052.opbs:2", "attempt_id": "ATT-0003-1", "source": "cluster-executor",
 "observed_at": "2026-10-30T05:43:10+09:00", "occurred_at": "2026-10-30T05:42:26+09:00", "source_sequence": 2,
 "execution_state": "running", "outcome": "unknown", "raw_state": "R", "source_ref": "qstat -ll @cluster-login1",
 "execution_ref": {"kind": "hpc_job", "executor_namespace": "cluster-jobs", "opaque_id": "3731052.opbs",
                   "locator": "<cluster-executor record>"}}
```

States: prepared, queued (optional), running, ended, unknown. Outcomes: success, failed, cancelled,
unknown (only `ended` carries an outcome). `observed_at` is when the tool looked; `occurred_at` (optional) is
the event time the source itself reports, kept as evidence. The attempt's state is derived from the
observations: within one source the `source_sequence` orders them, otherwise `observed_at`; an older
`running` never overrides a recorded end; a failed lookup after the end only adds an issue; conflicting ends
mark the attempt for checking. Correct a wrong record explicitly with `--correction-of <record_id> --note
"<evidence>"`. An attempt is bound to one execution: the first observation with an execution ref binds it. A job
id recorded by mistake is corrected with `--correction-of <the observation that bound it> --exec-id <the right
id> --note ..`, which moves the binding (an event records the move); any other observation naming another job is
refused, since a re-execution is a new attempt. Several attempts may share one execution ref (one job running
several seeds). A batch is
recorded in order; records already received are skipped, so re-sending a whole export is safe, and flags such
as `--attempt` fill in or override every record.

## Usage

Runs on this machine count no usage: record none for them. For a job on a remote resource, record what its
scheduler accounted (an executor export records it for you): `{{rl}} run usage --accounting-ref "<scheduler>:<job
id>" --quantity 0.17 --unit node_hours --resource-type compute --hardware "<node type>" --basis measured --attempts
ATT-0001-1`. A shared job: one accounting ref, several `--attempts`, counted once; never split it into invented
per-run numbers, and never read the runs' `--minutes` as its cost. Different units are never added, and unreported usage is not zero. When the recorded use of a
hypothesis task crosses a line of its envelope (`limits.envelope_lines`), its holder is told; at the last line the
coordinator too. Nothing is stopped for it. A hypothesis task's envelope is the budget of its route (a route is the
hypothesis the task tests; its stages, `kind: stage`, take no tier of their own): unless given, the route's tier
ceiling (low, mid, high), read from the lines `- low: up to 10 node·h` of the Resource ceiling section of
docs/constraints.md; the tier is a ceiling, the `cost` an estimate. The route's scientist decides within it and adds,
tests and retires the route's stages itself (`{{rl}} hypothesis add --kind stage --parent H-x ..`). For more, it asks
(`{{rl}} request`): within the project's total in docs/constraints.md the coordinator answers and runs `{{rl}} task set
T-x --envelope ..`; past the total, or with no total, the user decides.

## After a plugin update

The records are upgraded in place the first time a newer CLI opens them, with a copy of the old database in
`research/state/backups/`. `{{rl}} upgrade` shows the format, the plugin build, what this version reads
differently in `smooth-research.yaml`, and what may be adjusted; `{{rl}} upgrade --note "<what and why>"` records
the adjustment. Recorded facts and sealed documents are never rewritten.
