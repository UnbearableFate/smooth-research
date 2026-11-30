# Smooth Research：llm-opt 问题记录 001–006 的修复设计

2026-11-30 · 已定（决定见第 10 节），未实现；第 9 节还有两项 llm-opt 本地的事待用户决定

来源是 `/home/yu/workspace/llm-opt/docs/bug-report/` 下的六份问题记录（coordinator 与 scientist-H1 在 11-29 至 11-30 写的）。本文先逐条核对代码和 llm-opt 的记录，找出根因，再给修法。001 的修法经与用户讨论，从“给临时 checkout 补子模块”改成了改验收流程本身（第 1 节）。按 AGENTS.md 第 4 条，本文是事前的参考，实现时按实际情况调整，再回写本文。

## 0. 结论一览

| # | 根因（已核实） | 修法 | 主要位置 | 改 schema |
|---|---|---|---|---|
| 001 | 交付和验收的检查跑在 `git worktree add` 出来的临时 checkout 里，它没有子模块，和 agent 实际干活的环境不同 | 不再在临时 checkout 里跑测试。研究者在交付前把主线合进分支、在自己的工作树里测；验收只合并，不跑测试，不因测试拒绝；合并后的提交没测过就留标记，由科学家补测。取消 `--force --reason` | `tasks.py` 的交付与验收、`gitops.py`、`runs.py`、`inbox.py`、角色卡、workflow.md | 否 |
| 002 | `herdr agent prompt` 不带 `--wait`，键入成功就记为 `typed`，不确认 agent 是否开始处理 | 键入时等 herdr 确认进入 working（最多 5 秒）；没确认就不记 told，留给下一次命令或观察者重发，三次后在 `rl status` 报告 | `herdr.prompt`、`sessions.type_items`、`watch.look` | 否 |
| 003 | 状态行写的是 `{state} by {holder}` | 验收人取最后一个 `task.accepted` 事件的 actor，持有人另列 | `verify.task_lines` | 否 |
| 004 | 观察者是常驻进程，只在启动时导入代码；心跳里没有代码版本 | 心跳记下 build 和代码路径；观察者发现自己那份插件的 build-id 变了就原地重新执行；加 `rl watch restart`；`rl status` 显示观察者的 build | `watch.py`、`cli.cmd_watch`、`cli.status_lines` | 否 |
| 005 | 标记是写下的事实，不会消失；显示时也不判断它后来是否已被满足 | 显示时按记录现算“已满足”，已满足的不再出现在 `rl status` 的未完成列表、待办附注和启动包里，`rl show` 仍全部列出并注明 | `flags.py`、`cli.status_lines`、`inbox._with_flags`、`pack.py`、`verify._flag_lines` | 否 |
| 006 | 同 005；另外，已结束的评审轮里的 finding 没有任何办法关闭，后面每次派发、每个证据运行都会再打一次 `open-findings` | 005 的现算规则覆盖 `untested` 和 `open-findings`；新一轮的评审者能看到并关闭同一任务前几轮留下的 finding | `reviews.answer`、`pack._reviewer`、`reviews.review_flags` | 否（见 8.2） |

两点核对中发现、问题记录里没写的：

- **005 的两条标记本身就是 001 造成的。** T-0002 和 T-0006 的 done check 在研究者的工作树里通过（研究者手动初始化了子模块），在 CLI 的临时 checkout 里失败。两个研究者随后都把 `git submodule update --init` 写进了 done check 命令，之后才通过。T-0023 的语义测试命令没有这一步，于是在验收时失败。
- **006 的 `open-findings` 不只是显示噪声。** RV-0026 的 F14/F15 在记录里一直是 open，所以 T-0023 派发时打了一次，RUN-0101 登记证据运行时又打了一次（22:58:18）。以后这个任务的每一步还会继续打。

## 1. 001 验收改为：合并前在研究者的工作树里测，合并不再被测试卡住

### 1.1 核实

- `gitops.temp_checkout`（`src/smooth_research/gitops.py:243`）只做 `git worktree add --detach`。交付时的 done check（`tasks.py:769`）和验收时的合并测试（`tasks.py:971`）都在这个 checkout 里跑。
- `gitops.make_worktree`（`gitops.py:76`）也不初始化子模块。llm-opt 的 24 个任务工作树里，只有 T-0002、T-0006、T-0007、T-0008、T-0023、T-0024 初始化过子模块，都是 agent 手动做的。
- 这个缺陷一直都在，T-0023 之前没变成合并失败，原因是：hypothesis 任务不跑测试；T-0003/4/5 的测试不用子模块；T-0007 的 e1 测试明确容忍缺少子模块（`tests/e1/test_e1_end_to_end.py:49`）；h0x_p0 的测试不用子模块；T-0002、T-0006 的研究者把子模块初始化写进了 done check。T-0023 是第一个语义测试在收集阶段就要用子模块代码的 execute 任务，它的测试命令属于已封存的设计，没法像 done check 那样临时改，科学家只能 `--force`，又被 Claude Code 的权限分类器拦下，要用户批准。
- 临时 checkout 还有别的问题：每次新建一个约 5 GB 的 `.venv`；测试在 `deliver` 和 `accept` 命令里同步跑，最长 30 分钟，比 agent 工具调用的超时长得多；进程被杀时 `finally` 不执行。`/home/yu/workspace/` 下现在就有三个这样留下的 `sr-accept-*`（11-29 14:17、15:12、19:36），共约 15 GB，仍登记在 `git worktree list` 里。
- `run_check`（`tasks.py:347`）取 `stdout + stderr` 的最后 6 行。uv 的安装日志在 stderr，拼在 pytest 输出之后，所以 T-0002 记下的失败原因是 `+ typing-extensions==4.16.0`，T-0023 是 `Installed 76 packages`，真正的 `ModuleNotFoundError` 没留在记录里。
- llm-opt 的共享 git 配置里，`submodule.vendor/muon-moe-routing.url` 已被某个会话改成 `.git/worktrees/T-0023/modules/vendor/muon-moe-routing`。T-0023 的工作树一旦删掉，所有工作树都初始化不了这个子模块。

### 1.2 新流程

**交付前（研究者）。** 角色卡（`cards.py` 研究者卡里 execute 和 prep 两段，`cards.py:165` 起）改为：提交之后，先把主线合进任务分支（`git merge <mainline>`），再 `rl task test T-x`，通过了再 `rl task deliver`。测试跑在研究者自己的工作树里，有子模块，有现成的 `.venv`，和它平时干活的环境相同。

**交付（`rl task deliver`，`tasks.py:749`）。** 不再跑任何测试，只看记录：

- prep：交付的提交上没有 done check 的通过记录，打 `done-check`（现在 job 模式那一支的做法，改为两种模式共用）。
- execute：交付的提交上没有语义测试的通过记录，打 `untested`（新增，execute 交付以前不查）。
- 交付的提交不含主线时，输出里加一句提示：验收时会再做一次合并，合并后的提交要补测。不打标记。

**验收（`rl task accept`，`tasks.py:863`）。** 只合并，不跑测试：

1. 保留现在的两项检查：读取之后任务没被改过（revision），任务分支的 HEAD 就是交付的提交。这两项属于“记不下来或会是假的”。
2. 照旧用 `gitops.merge_candidate` 做合并提交。有冲突就和现在一样：主线不动，任务回到研究者或交给验收人。冲突时做不出合并提交，也就记不下来。
3. 先记 `merge_state: merging` 和 `merge_commit`（中断时 `_recover` 靠它补完），再快进主线，记 accepted。
4. 判断主线新位置测过没有：任务的测试命令在某个提交上有通过记录，并且那个提交的 tree 和合并提交的 tree 相同（`git rev-parse <c>^{tree}`）。研究者交付前已经合过主线、交付之后主线没动的情况，合并提交的 tree 就等于交付的 tree，算测过。tree 相同，代码就完全相同，所以这个判断不会是假的。
5. 没测过：任务上打 `untested`，`about.commit` 写合并提交，正文写 `the mainline moved to <commit> with no passing test of it recorded`。输出给出下一步：`rl task test T-x`。

hypothesis、tree、phase 任务本来就不跑测试，验收不变。

**合并后的测试。** 验收后 `gitops.follow` 会把任务工作树快进到合并提交（前提是工作树还停在交付点、没有未提交的改动）。

- 默认由科学家自己在那里跑 `rl task test T-x`。测试套件长的，用它自己工具的后台方式跑；要交给研究者，就照现有方式开一个小的 prep 任务，不新增机制。
- `follow` 没能移动工作树时，输出写明原因，让科学家把主线合进任务分支后再测。
- 通过后，第 5 节的 `untested` 规则把这条标记判为已满足。
- 待办（`inbox.py`）：没测过的合并提交给验收人一条 `merge-check` 事项，测试结果记下之前一直在。结果是失败时，事项改为“主线上 <commit> 的测试失败：开修复任务，或者回滚这次合并”。插件不自动回滚。

**公共准备任务**（协调者建的 prep，交付时由 CLI 自动验收，`tasks.py:792`）：

- 交付的提交上有 done check 的通过记录，并且合并提交的 tree 等于交付的 tree（主线自研究者合并后没动），就自动合并。
- 没有通过记录：和现在一样，留在 delivered，由协调者接受或退回。
- 主线动过：不自动合并，按现有的公共任务冲突路径退回研究者，`return_note` 写“交付后主线动过：合并主线，测试，再交付”。这样公共准备任务进入主线时总是测过的，也不给协调者添事。

**子模块。** `gitops.make_worktree` 新建工作树后执行 `git submodule update --init --recursive`（该提交没有 gitlink 时跳过，超时 600 秒），失败只作为 warning 出现在 claim/dispatch/accept 的输出里，不拒绝命令。URL 用 `.gitmodules` 和共享配置里已有的值，不改共享配置。合并主线时子模块指针变了的情况很少，这次不处理。

**`run_check` 的输出。** 改成 `stderr=subprocess.STDOUT`，两个流按实际输出顺序合在一起，再取末尾。pytest 的汇总行是最后输出的，就会留在末尾。`rl task test` 仍用它。

### 1.3 删掉的东西

- `gitops.temp_checkout`，以及交付时在它里面跑 done check 的那一段。
- 合并测试，包括 local 和 job 两种模式：task 状态 `merging` 的写入、`merge_proc`、`_local_merge_running`、`STALE_MERGE_MINUTES`、`finish_merge`、`_round_jobs`、`_failed`、`_failed_tests`、`reconcile_merges` 里收尾测试 job 和重启公共任务验收的部分，`runs.py` 里新登记的 `--purpose merge-test`（`runs.py:36`、`:71` 起），`inbox.py:513` 起的 merge-test 事项，启动包里 "merge-test jobs" 的字样（`pack.py:302`）。
- 候选分支 `sr-accept/<tag>/T-x`：不再新建。保留 `repair_candidates`，它在没有任何 merging 记录时会把残留的候选分支删掉。
- `rl task accept` 的 `--force` 和 `--reason`，以及 `FORCED`。
- `workflow.md:206-211` 里讲合并测试和 `--force` 的那一段，改写为交付前测试、合并后补测。

`compute.tests: job` 仍然有效：研究者交付前的测试、科学家合并后的补测，都可以作为 `--purpose design-test` 的 job 跑，再 `rl task test --record`。

### 1.4 兼容（AGENTS.md 第 4 条）

不改 schema。枚举里的 `merging`（task_state 和 merge_state）、`merge-test`（run purpose）、`force`（flag code）都保留，旧记录照样能读、能显示。

- 升级时还在 `merging` 状态（job 模式在等合并测试）的任务：再执行 `rl task accept` 时，把它当作 delivered，按新流程从交付的提交重新合并。事件写明“旧的合并测试验收作废，按新流程合并”。已经结束的旧 merge-test job 不再左右结果。
- 已经移动了主线、但记录没写完的旧验收：`_recover` 保留，照旧补完。
- 旧的 `force` 标记照样显示。

### 1.5 记下但这次不修

`rl compute steps` 用 `git archive` 打包源码，也不含子模块内容。llm-opt 迁到 Miyabi（P2/P3）时会遇到同样的问题。这次只加一条提示：该提交有 gitlink 时，`rl compute steps` 打印“git archive 不含子模块 <path>，在计算端另行准备”。真正的打包方案等实际迁移时再定（原则 5：还没有观察到损失）。

### 1.6 代价

- 两个任务各自都通过、合在一起才坏的情况，可能先进入主线，要等合并后的补测才发现。只有交付之后主线又动过才会出现。
- 依赖它的任务会在验收后马上从主线建分支，可能建在一个暂时坏掉的主线上。它们自己的测试会暴露问题，代价是返工一次。
- 研究者交付前多一步合并主线。

### 1.7 原则 5

防的损失：正常交付被判为合并失败，只能找用户批准 `--force`（T-0023）；两条无效的 done-check 标记（T-0002、T-0006）；15 GB 残留；同步测试被工具超时杀掉。这次是删掉一个组件，而不是加规则：插件里唯一一处因流程原因的拒绝没有了，测试回到原则 2 的“提醒并留标记”。新增的只有一条待办事项（合并后的补测），它代替了被删掉的 merge-test 事项。

## 2. 002 通知键入后未被处理

### 2.1 核实

scientist-H1 的 Claude Code 会话记录（`~/.claude/projects/-home-yu-workspace-llm-opt-worktrees-T-0001/757c777a-….jsonl`）里，11:44 没有任何用户消息进来。会话从 12:04 的 `away_summary` 一直空闲到 13:00 用户问“你在为什么停止了”。agent 运行 `rl inbox` 后自己说：“T-0004 was redelivered 76 minutes ago, but the notification never reached me”。

所以 herdr 接受了这次提交，文字却没有进入对话。`herdr.prompt`（`herdr.py:78`）调用 `herdr agent prompt` 时不带 `--wait`，`sessions.type_items`（`sessions.py:374`）只要命令没报错，就记为 told（`typed`）。观察者之后只看 told，要等到 `agents.deadlines` 才提醒。当时默认值是 240 分钟，cb5e84d 已改为 20 分钟。

herdr 0.9.5 的 `--wait` 语义是：提交被接受后，若 5000 ms 内没有观察到 working 或 blocked，就返回 `agent_prompt_stalled`。现在的代码把 `agent_prompt_stalled` 当作成功，原因是斜杠命令不会进入 working 状态。

### 2.2 修法

- `herdr.prompt` 加参数 `confirm`。通知类调用传 `--wait --until working --until blocked --timeout 8000`，结果分三种：确认（进入 working 或 blocked）、`stalled`、出错。斜杠命令仍按现在的方式调用。
- `type_items` 遇到 `stalled` 时不写 told，只写 notice 事件 `<type> to <name>: typed, not taken up`。如实记录，且不阻塞：命令最多多等 5 秒，结果照样成功，输出写“typed but not taken up; the observer or the next command types it again”。
- 没写 told，这些事项在下一次通知时仍算“新事项”。下一个交出工作的命令或观察者的下一拍会再键入一次。不需要新的状态字段。
- 次数上限：观察者从事件里数同一会话同一事项的 `not taken up` 次数，满 3 次后不再键入，改写 told（事件写 `not taken up 3 times, stopped typing`）。`rl status` 在 sessions 部分列出“<name> did not take up notices: look at its pane”。这不是调度上限，只是不再往一个可能坏掉的窗格里反复键入。
- `agents.deadlines` 的提醒保持不变。

### 2.3 要在实现时验证

- herdr 对 Claude Code 和 Codex 的 working 判定依赖各自的 integration hook。实现时在真实 herdr 里（见记忆 demo-rl-without-herdr：先 unset `HERDR_*`，开一个临时会话）分别验证：确认、stalled，以及 agent 已经在 working 时的行为。
- 11:44 那次文字为什么没进入对话，从现有记录查不出来。可能是 TUI 当时处于某个界面，回车被吞掉。这个修法不依赖具体原因。

### 2.4 原则 5

防的损失：交付后 76 分钟无人验收（T-0004）。用 herdr 现成的确认和一次重发就能解决，不加命令、不加字段。

## 3. 003 状态行显示验收人

`verify.task_lines`（`verify.py:29`）的头一行是 `f"{tid} {task['state']} by {task['holder']}"`。改成：

- 状态是 accepted 时：`T-0004 accepted by scientist-H1 (13:00, merged 95f9f27cd6fe) · held by researcher-T-0004`。验收人和时间取该任务最后一个 `task.accepted` 事件（Event 记录有 actor）。旧记录没有这个事件时只写 `accepted`。
- 其他状态：`T-0023 active · held by researcher-T-0023`。

check lines 里再加一行 `mainline`，说明主线移到的提交测过没有：`same tree as the tested delivery`、`merge not tested (flag untested)` 或 `tested pass at 01:46 by scientist-H1`。

`hypothesis_lines` 里的 `H by holder` 指的是假设任务的科学家，意思没错，不改。

## 4. 004 观察者跑旧代码

### 4.1 核实

`bin/rl` 把 `SMOOTH_RESEARCH_RL` 设成自己的路径，`SMOOTH_RESEARCH_BUILD` 设成自己插件目录的 `.build-id`。所以观察者跑哪份代码，取决于是哪份 rl 执行了 `rl watch start` 或 `rl resume`。`watch.run` 每拍会重读配置，代码却只在启动时导入一次。`watch.start` 在心跳新鲜时直接返回 `the observer runs`。心跳 `observer.json` 里没有 build 和代码路径，所以 `rl status` 也看不出观察者跑的是哪份代码。

### 4.2 修法

- **心跳记下代码来源。** `write_heartbeat` 加 `build`（`upgrade.build()`）、`rl`（`launch.rl_command()`）和 `pane`。心跳是状态文件，不是研究记录，不涉及 schema。
- **观察者自己重载。** 每拍结束时，读自己那份插件的 `.build-id`（`SMOOTH_RESEARCH_RL` 所在目录的上一级）。连续两拍读到同一个、且不同于启动时的 build-id，就打印一行，再 `os.execvp(rl, [rl, "watch", "run"])` 原地重新执行。连读两拍，是为了避开构建写到一半的情况。重新执行仍在同一个 herdr 窗格里，进程号不变，心跳的 tab 也不变。源码 checkout 的 build 是 `dev`，没有 build-id，不重载。
- **`rl watch restart`。** 先停掉心跳里那个进程：用现有的 `_an_rl_watcher` 和 `_of_project` 确认它是本项目的 `rl watch run`，再发 SIGTERM。然后按 `start` 的方式，用执行这条命令的 rl 启动新的观察者，心跳里有窗格就在原窗格里运行。观察者只做观察和提醒，替换它不影响研究。
- **`rl status` 显示来源。** observer 一行写 `running (build <id>, <rl>)`。与当前 rl 的 build 不同时加一句 `— not this rl's build <id>: rl watch restart`。`rl resume` 的输出也带这句提示，但不自动替换：同一项目可能有两份 rl（dist 和插件缓存）同时在用，自动替换会让两边来回抢（第 10 节）。

### 4.3 原则 5

防的损失：观察者和会话按两套规则工作（reviews_per_round），用户只能手动 kill 再重启。schema 升级后，旧观察者还会写不进新格式的项目。一个命令加一个自检，比让用户记得重启更短。

## 5. 005/006 已满足的标记不再列为未完成

### 5.1 做法：显示时现算，不改记录

标记是写下的事实，按原则 2 不改写。新增 `flags.settled(tx, rec, f) -> str | None`：按记录的现状判断这条标记说的情况后来是否已被满足，满足就返回一句说明（何时、由谁、凭哪条记录），否则返回 None。

现算的好处：不写新记录、不改 schema，升级后 llm-opt 现有的 T-0002、T-0006、T-0023 标记会直接按新规则显示。

### 5.2 规则（只覆盖已观察到的三种）

| code | 判为已满足的条件 | llm-opt 上的结果 |
|---|---|---|
| `done-check` | 任务现在的 done check 在任务现在的 delivered commit 上有一条通过记录，时间晚于这条标记 | T-0002：10:27 在 5aaff796 通过 → 满足；T-0006：14:27 在 b40ea4a1 通过 → 满足 |
| `untested` | 标记里的提交（新标记写在 `about.commit` 里，旧标记从正文 `at <12 位 hex>` 解析）上，或 tree 与它相同的提交上，按 `tasks.passed_at` 判定通过，且最近一次通过晚于这条标记。第 1 节验收时打的 `untested` 也按这条判 | T-0023：23:05 在 014bb3e5 通过 → 满足 |
| `open-findings` | 标记点名的 finding（新标记写在 `about.findings` 里，旧标记从正文用 `RV-\d+#F\d+` 解析）现在全部处于 `FINDING_CLOSED` | T-0023、RUN-0101：F14/F15 仍是 open → 不满足 |

其他 code 一律不判为满足。`unreviewed` 也可以按“之后有覆盖该提交的评审通过”来判，但这次没有观察到这种噪声，不加（原则 5）。

新标记的 `about` 是写在 flags JSON 列表里那条标记上的可选键。旧 CLI 读标记只用 code/text/at/by，会忽略它；新 CLI 读不到时从正文解析。是否需要因此升级 schema，见 8.2。

### 5.3 显示

- `rl status` 的 “not done by the process” 只列未满足的标记，末尾加一行 `N settled later: rl show <id>`。
- `rl show` 和 check lines（`verify._flag_lines`）照旧列出全部标记，已满足的在后面注明 `(settled: passed at 23:05 by scientist-H1)`。
- 待办附注（`inbox._with_flags`）和启动包（`pack.py:180`、`:248`）只带未满足的标记。
- `inbox.py:328` 现在依据 `done-check` 标记做判断，改用同一个 `settled`，避免已满足的旧标记继续影响判断。改之前要先读懂这处的用途，确认按“已满足”跳过是对的。（`tasks.py:1197` 那一处随 `reconcile_merges` 的那部分一起删掉，见 1.3。）

## 6. 006 之二：关闭前几轮留下的 finding

### 6.1 核实

- 一轮评审到了 `limits.reviews_per_round` 就结束，没关的 finding 留在记录上（`reviews.answer`，`reviews.py:564` 起）。`--close` 只接受本轮的编号 `n`（`reviews.py:525`）。
- 新一轮（RV-0027，不带 `--recheck-of`）的评审者在启动包里只看到本轮的 findings（`pack._reviewer`，`pack.py:401`），看不到 RV-0026 的 F14/F15，也关不了它们。
- `reviews.review_flags` 统计任务所有设计轮的 open finding，所以只要 F14/F15 不关，这个任务以后每次派发、每个证据运行都会打 `open-findings`。
- 问题记录说 F14/F15 “由 RV-0027 核实”，记录里查不到。RV-0027 的五条 finding 都是它自己的，它的评审者也没看到过 F14/F15。scientist-H1 在 22:58 给 reviewer-RV-0026 发了三条讨论（MSG-0015..17），那一轮当时已经结束。

### 6.2 修法

- **评审者看得到。** `pack._reviewer` 加一节 “Open findings of earlier rounds on this task”，列出同一任务已结束设计轮里未关的 finding（`RV-x#Fn category/severity/status: text`），附一句：在本次的提交上核对，修好了就用 `--close RV-x#Fn` 关闭，否则不动。
- **评审者关得了。** `reviews.answer` 的 `--close` 项除了 `{n, status, conditions}`，也接受 `{ref: "RV-x#Fn", status, conditions}`。只接受同一任务、已结束的设计轮里未关的 finding，否则以 INVALID 拒绝（引用的记录不对，属于原则 2 的“记不下来”）。被关的 finding 照常写 status、`closed_at`、`closed_by`，另加 `closed_in: <本轮 id>`。原轮和本轮都写一条 `finding.closed` 事件，摘要写明是哪一轮关的。
- 关闭之后，第 5 节的 `open-findings` 规则会把旧标记判为已满足，`review_flags` 也不再打新的。

### 6.3 已经结束的 T-0023

T-0023 已验收，F14/F15 在记录里仍是 open，它们的 `open-findings` 标记会一直显示为未满足。这与记录相符：没有评审者关过这两条。不加绕过评审结论直接关闭的命令（第 10 节）。以后同类情况，由下一轮评审在结论里关闭。

### 6.4 原则 5

防的损失：同一对 finding 反复给后续每一步打标记，验收人把它们当成未解决的问题（T-0023、RUN-0101、T-0024 的 inbox 摘要）。现有的 `--close` 扩展一种引用方式，启动包加一节，不新增命令。

## 7. 不做的事

- 给临时 checkout 补子模块、清理残留 checkout（初稿的修法）：临时 checkout 整个删掉了，这些都不需要。
- 子模块初始化的配置开关。
- 合并后测试失败时自动回滚主线（1.2：交给科学家决定）。
- `unreviewed` 的已满足规则（5.2）。
- 把“已满足”写回记录，例如在标记上加 `settled` 字段（5.1：现算即可，也不改已写下的事实）。
- `rl compute steps` 的子模块打包方案（1.5，只加提示）。
- `rl resume` 自动替换 build 不同的观察者（4.2）。
- 不经评审结论关闭已结束轮的 finding（6.3）。

## 8. 测试与升级

### 8.1 测试

- 001：
  - 交付前已合主线并测过：验收直接合并，不打 `untested`，主线 tree 等于交付的 tree。
  - 交付后主线动过：验收照样合并，打 `untested`（`about.commit` 是合并提交），出现 `merge-check` 待办；在任务工作树里 `rl task test` 通过后，标记判为已满足，待办消失；测试失败时待办改为“测试失败”。
  - 验收不再调用任何测试命令（打桩确认），`--force` 参数已不存在。
  - 合并冲突时行为与现在相同。
  - 公共准备任务：有通过记录且主线未动，自动合并；主线动过，退回研究者。
  - execute 交付时没有测试记录，打 `untested`；prep 交付时没有 done check 通过记录，打 `done-check`。
  - 兼容：用冻结的 schema 6 样例造一个 `state: merging`、带 merge-test run 的任务，新 CLI 的 `rl task accept` 按新流程合并；旧的 `force` 标记照样显示；残留的候选分支被 `repair_candidates` 删掉。
  - 子模块：建一个带本地子模块（`file://`，测试里用 `-c protocol.file.allow=always`）的临时仓库，新建的任务工作树里有子模块；URL 不可达时命令成功并给出 warning。
  - `run_check` 的合流顺序：先往 stderr 写、再往 stdout 写，末尾是 stdout 的最后一行。
- 002：用 tests 里现有的 `FakeHerdr`（`tests/test_watch.py`）返回 `agent_prompt_stalled`：不写 told，写 `not taken up` 事件；观察者重发；第三次之后停止，`rl status` 报告。返回确认时行为与现在相同。
- 003：验收人与持有人不同时，两者都显示；`mainline` 行三种情况。
- 004：观察者每拍检测 build-id 变化，连续两拍后调用 exec（打桩，不真的 exec）；`rl watch restart` 只杀本项目的 `rl watch run`；`rl status` 显示 build。
- 005：用 llm-opt 三个任务的形状造记录，覆盖表 5.2 的每一行，包括只能从正文解析的旧标记。
- 006：RV-a 结束时留下 open finding，RV-b 用 `--close RV-a#Fn` 关闭后，`review_flags` 不再打 `open-findings`，旧标记判为满足；引用别的任务或未结束的轮被拒绝。

### 8.2 schema

这次的改动都不新增记录字段，也不删枚举值。只有两处在 JSON 字段里加可选键：标记的 `about`，finding 的 `closed_in`。旧 CLI 忽略它们，新 CLI 不依赖它们存在，所以本文认为不必升级 `SCHEMA_VERSION`。如果评审认为这也算第 4 条说的“记录格式变了”，就升到 7，写一个空迁移（只记事件），并冻结一份不含这两个键的 schema 6 样例。

### 8.3 发布

- AGENTS.md 原则 2 最后一条改为“例外由用户逐条决定，并写进设计文档的决定记录。目前没有。”，与第 1 节的代码同一个提交。
- 角色卡（研究者：交付前合主线、测试；科学家：合并后补测）、`workflow.md`、`SKILL.md` 里讲验收的部分一起改。
- 改完重新构建 dist，插件版本升一个补丁号。
- llm-opt 那边需要手动 `rl watch restart` 一次，之后的构建观察者会自己重载。

## 9. 待用户决定（llm-opt 本地的事，插件不动）

1. **llm-opt 的子模块 URL。** 共享配置里的 `submodule.vendor/muon-moe-routing.url` 指向 `.git/worktrees/T-0023/modules/...`。要不要恢复成 `.gitmodules` 里的 GitHub 地址？如果本机访问 GitHub 不稳定，也可以改成一个不随任务删除的本地镜像。第 1 节的 `make_worktree` 会用这个 URL 初始化子模块，所以最好在上线前定下来。
2. **llm-opt 的三个残留 checkout（约 15 GB）。** 新流程不再建临时 checkout，也就没有自动清理。要清理就手动执行一次 `git worktree remove --force` + `rm -rf` + `git worktree prune`。要现在做吗？

## 10. 决定记录

用户 2026-11-30：

1. 验收不再在新建的临时 checkout 里跑测试。测试放在合并之前，由研究者在自己的工作树里跑（交付前把主线合进分支再测）。
2. 合并不再被测试卡住。主线移到的提交没测过就打 `untested`，由科学家在任务工作树里补测；默认科学家自己跑，不专门开研究者。
3. 取消 AGENTS.md 原则 2 里唯一的例外“合并提交上的测试失败了仍要移动主线，要加 `--force --reason`”，删掉 `--force` 和 `--reason`。
4. `rl resume` 遇到 build 不同的观察者只提示 `rl watch restart`，不自动替换。
5. 不加绕过评审结论、直接关闭已结束评审轮 finding 的命令。
