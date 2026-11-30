# Smooth Research：llm-opt 问题记录 001–006 的修复设计

2026-11-30 · 已定（决定见第 10 节），未实现；第 9 节还有两项 llm-opt 本地的事待用户决定

来源是 `/home/yu/workspace/llm-opt/docs/bug-report/` 下的六份问题记录（coordinator 与 scientist-H1 在 11-29 至 11-30 写的）。本文先逐条核对代码和 llm-opt 的记录，找出根因，再给修法。001 的修法经与用户讨论，从“给临时 checkout 补子模块”改成了改验收流程本身（第 1 节）；004 按用户要求扩大到“一个项目里跑着两份插件代码”（第 4 节）。第一轮评审（`reports/DOING/code_review/gpt-6.2-astra_177b9db_261130-0247.md`）的处理已并入正文，见第 11 节。按 AGENTS.md 第 4 条，本文是事前的参考，实现时按实际情况调整，再回写本文。

## 0. 结论一览

| # | 根因（已核实） | 修法 | 主要位置 |
|---|---|---|---|
| 001 | 交付和验收的检查跑在 `git worktree add` 出来的临时 checkout 里，它没有子模块，和 agent 实际干活的环境不同 | 不再在临时 checkout 里跑测试。研究者在交付前把主线合进分支、在自己的工作树里测；验收只合并，不跑测试，不因测试拒绝；主线移到的提交没测过就留标记，由验收人补测。取消 `--force --reason` | `tasks.py` 的交付与验收、`gitops.py`、`runs.py`、`compute.py`、`inbox.py`、角色卡、workflow.md |
| 002 | 通知用不带 `--wait` 的 `herdr agent prompt` 键入，键入成功就记为 `typed`，不确认 agent 是否开始处理 | 改用已有的 `herdr.submit`（等 working 或 blocked）；没确认就不记 told，hook 和下一次键入照样能送到；同一事项连续三次没确认后，只停止键入 | `sessions.type_items`、`watch.look` |
| 003 | 状态行写的是 `{state} by {holder}` | 显示验收人和验收方式（手动、交付时自动、中断后补完），持有人另列 | `verify.task_lines` |
| 004 | 同一项目里 rl 有三个入口（hook、会话里的命令、终端里的 `rl`），各跑各的副本；观察者又只在启动时导入代码 | 项目记下自己用哪份 rl（由 hook 写），其余入口都跟着它；观察者发现记下的 rl 或其 build 变了就原地重新执行；`rl resume` 替换跟不上的观察者 | `launch.rl_command`、`cli.main`、`hooks.py`、`watch.py` |
| 005 | 标记是写下的事实，不会消失；显示时也不判断它后来是否已被满足 | 显示时按记录现算“已满足”，已满足的不再出现在 `rl status` 的未完成列表、待办附注和启动包里，`rl show` 仍全部列出并注明 | `flags.py`、`tasks.py`、`cli.status_lines`、`inbox._with_flags`、`pack.py`、`verify._flag_lines`、`research.show` |
| 006 | 同 005；另外，已结束的评审轮里的 finding 没有任何办法关闭，后面每次派发、每个证据运行都会再打一次 `open-findings` | 005 的现算规则覆盖 `untested` 和 `open-findings`；后续评审轮的评审者能在结论里关闭同一任务前几轮留下的 finding | `reviews.answer`、`pack._reviewer` |

记录格式有变化（标记的 `about`、finding 的 `closed_in`、合并中记录的含义），所以升级到 schema 7（8.2）。

两点核对中发现、问题记录里没写的：

- **005 的两条标记本身就是 001 造成的。** T-0002 和 T-0006 的 done check 在研究者的工作树里通过（研究者手动初始化了子模块），在 CLI 的临时 checkout 里失败。随后 scientist-H1 把 `git submodule update --init` 写进了两个任务的 done check（`task.prep_changed`，10:23:48、14:13:56），之后才通过。T-0023 的语义测试命令没有这一步，于是在验收时失败。
- **006 的 `open-findings` 不只是显示噪声。** RV-0026 的 F14/F15 在记录里一直是 open，所以 T-0023 派发时打了一次，RUN-0101 登记证据运行时又打了一次（22:58:18）。以后这个任务的每一步还会继续打。

## 1. 001 验收改为：合并前在研究者的工作树里测，合并不再被测试卡住

### 1.1 核实

- `gitops.temp_checkout`（`src/smooth_research/gitops.py:243`）只做 `git worktree add --detach`。交付时的 done check（`tasks.py:769`）和验收时的合并测试（`tasks.py:971`）都在这个 checkout 里跑。
- `gitops.make_worktree`（`gitops.py:76`）也不初始化子模块。llm-opt 的 24 个任务工作树里，只有 T-0002、T-0006、T-0007、T-0008、T-0023、T-0024 初始化过子模块，都是 agent 手动做的。
- 这个缺陷一直都在，T-0023 之前没变成合并失败，原因是：hypothesis 任务不跑测试；T-0003/4/5 的测试不用子模块；T-0007 的 e1 测试明确容忍缺少子模块（`tests/e1/test_e1_end_to_end.py:49`）；h0x_p0 的测试不用子模块；T-0002、T-0006 的 done check 被改成了自己初始化子模块。T-0023 是第一个语义测试在收集阶段就要用子模块代码的 execute 任务，它的测试命令属于已封存的设计，没法像 done check 那样临时改，科学家只能 `--force`，又被 Claude Code 的权限分类器拦下，要用户批准。
- 临时 checkout 还有别的问题：每次新建一个约 5 GB 的 `.venv`；测试在 `deliver` 和 `accept` 命令里同步跑，最长 30 分钟，比 agent 工具调用的超时长得多；进程被杀时 `finally` 不执行。`/home/yu/workspace/` 下现在就有三个这样留下的 `sr-accept-*`（11-29 14:17、15:12、19:36），共约 15 GB，仍登记在 `git worktree list` 里。
- `run_check`（`tasks.py:347`）取 `stdout + stderr` 的最后 6 行。uv 的安装日志在 stderr，拼在 pytest 输出之后，所以 T-0002 记下的失败原因是 `+ typing-extensions==4.16.0`，T-0023 是 `Installed 76 packages`，真正的 `ModuleNotFoundError` 没留在记录里。
- llm-opt 的共享 git 配置里，`submodule.vendor/muon-moe-routing.url` 已被某个会话改成 `.git/worktrees/T-0023/modules/vendor/muon-moe-routing`。T-0023 的工作树一旦删掉，所有工作树都初始化不了这个子模块。

### 1.2 测试结果怎么算：一条选择规则，到处共用

现在 `tasks.passed_at` 按“同一提交、同一命令（execute 还要同一设计修订）的最近一次结果”判断，同一秒的失败优先（`tasks.py:467`）。新流程要用“tree 相同的另一提交上的结果”，所以把它扩成 `test_state(tx, project, task, commit) -> (outcome, tested_sha, inferred)`：

- 候选结果：任务现在的测试命令（execute 加上适用的设计修订）在 `commit` 上，或在 tree 与 `commit` 相同的提交上的记录。
- 取最近的一次；同一时刻有失败就算失败。`commit` 本身上的失败，优先于借自同 tree 其他提交的通过。
- `inferred` 表示结果借自另一个提交：显示时写成 `same tree as <sha>, which passed`，表明这是推断。tree 相同只说明受版本控制的内容相同，子模块、未跟踪文件、git 父提交都可能不同。
- 取不到 git 对象（例如只恢复了记录的快照）时返回 `unknown`，显示 `unknown from these records`，不报错，标记和待办照常可读。

交付、验收、第 5 节的“已满足”判断、待办和 check lines 都用这一个函数。

### 1.3 新流程

**交付前（研究者）。** 角色卡（`cards.py` 研究者卡里 execute 和 prep 两段，`cards.py:165` 起）改为：提交之后，先把主线合进任务分支（`git merge <mainline>`），再 `rl task test T-x`，通过了再 `rl task deliver`。测试跑在研究者自己的工作树里，有子模块，有现成的 `.venv`，和它平时干活的环境相同。

**交付（`rl task deliver`，`tasks.py:749`）。** 不再跑任何测试，只按 `test_state` 看记录：

- prep：交付的提交上不是通过，打 `done-check`（现在 job 模式那一支的做法，改为两种模式共用）。
- execute：交付的提交上不是通过，打 `untested`（新增，execute 交付以前不查）。
- 交付的提交不含主线时，输出里加一句提示：验收时会再做一次合并，合并后的提交要补测。不打标记。

**验收（`rl task accept`，`tasks.py:863`）。** 只合并，不跑测试：

1. 保留现在的两项检查：读取之后任务没被改过（revision），任务分支的 HEAD 就是交付的提交。这两项属于“记不下来或会是假的”。
2. 主线已经包含这次交付：主线不动，直接记 accepted，不打标记（保留现在的 contained 路径，`gitops.py:184`）。
3. 否则照旧用 `gitops.merge_candidate` 做合并提交 M。有冲突就和现在一样：主线不动，任务回到研究者或交给验收人。冲突时做不出合并提交，也就记不下来。
4. 先记 `merge_state: merging` 和 `merge_commit: M`（新的标记：主线正在移动），再快进主线，然后在同一个写事务里重读测试命令和结果，算 `test_state(M)`，记 accepted；不是通过就在同一事务里打 `untested`，`about` 写 `{kind: "merge", commit: M}`。
5. 中断恢复：`merge_state: merging` 且 M 已在主线上，就按 M 记 accepted（即使主线之后又前进了，也保留 M），不看任何测试 job。M 不在主线上，就从记下的交付重新开始，仍受 revision 检查。

hypothesis、tree、phase 任务本来就不跑测试，验收不变。

**合并后的补测（`merge-check` 待办）。** 主线移到的 M 没有通过记录时，验收人（`decider`）有一条待办，主题是原任务，内容写明 M：

- 什么时候结束：原任务的测试命令在一个**包含 M 的提交**上有了通过结果（M 本身、tree 与 M 相同的提交，或之后主线上的提交）。修复任务合进主线后再测、或者回滚之后再测，都能结束它；一个失败的历史提交永远不会变成通过，所以不要求 M 本身通过。
- local 模式：验收后 `gitops.follow` 会把原任务工作树快进到 M。没能快进时（工作树动过或有未提交的改动），待办写明：任务已验收，工作树不再有人用，`git -C <worktree> checkout --detach <mainline>` 之后 `rl task test T-x`。`rl task test` 记的是工作树实际所在的提交，记录是真的。
- job 模式：`rl run register --task T-x --purpose design-test --commit <mainline 的提交> ...`，再 `rl task test T-x --record ... --attempt ...`，结果绑在 run 和原任务上。
- 测试失败时，待办换成另一种类型 `merge-failed`（“主线上 <sha> 的测试失败：开修复任务，或者回滚这次合并”），这样它对接收者是新事项，不会因为已告知过而不再送到。插件不自动回滚。结束条件同上。
- `rl doctor` 的 `leftovers`（`inbox.py:913` 起）把这两种事项排除在“已结束任务上还有待办”的检查之外。

**公共准备任务**（协调者建的 prep，交付时由 CLI 自动验收，`tasks.py:792`）：

- 交付的提交上 done check 是通过，就自动验收，走上面同一套验收步骤：主线动过也照样合并，合并提交没测过就打 `untested`，`merge-check` 交给协调者。没有特殊分支。
- 不是通过：留在 delivered。
- 待办（`inbox.py:319` 起）：一个公共准备任务处在 delivered、且不在 `merge_state: merging`，就给协调者一条“接受或退回”的事项，不再看它有没有 `done-check` 标记。交付已记下、自动验收还没开始时进程被杀，协调者也会收到这条事项，所以 `reconcile_merges` 里重启公共任务验收的那段可以删掉。

**子模块。** 不在 `make_worktree` 里自动初始化：它在 store 的写事务里被调用（`_claim_changes`，`tasks.py:209`；create、claim、release、dispatch 和验收后的交接都会走到），一次慢的网络克隆会占住写锁，别的命令 60 秒后就报 `LOCKED`（`store.py:27`），这会让组件卡住研究（原则 3）。改为：claim、dispatch、release 和交接的输出里，若该提交有 gitlink 而工作树里的子模块未初始化（本地的 `git submodule status`，在事务之外），加一句下一步 `git -C <worktree> submodule update --init --recursive`。研究者卡里也写一句。

**`run_check` 的输出。** 改成 `stderr=subprocess.STDOUT`，两个流按实际输出顺序合在一起，再取末尾。pytest 的汇总行是最后输出的，就会留在末尾。`rl task test` 仍用它。

### 1.4 删掉的东西

- `gitops.temp_checkout`，以及交付时在它里面跑 done check 的那一段。
- 合并测试，包括 local 和 job 两种模式：新写入的 task 状态 `merging`、`merge_proc`、`_local_merge_running`、`STALE_MERGE_MINUTES`、`finish_merge`、`_round_jobs`、`_failed`、`_failed_tests`、旧的 `_recover`（由 1.3 第 5 步代替）、`reconcile_merges` 里收尾测试 job 和重启公共任务验收的部分、新登记的 `--purpose merge-test`（`runs.py:36`、`:71` 起）、`inbox.py:513` 起的 merge-test 事项、启动包里 "merge-test jobs" 的字样（`pack.py:302`）。
- 候选分支 `sr-accept/<tag>/T-x`：不再新建。`repair_candidates` 和 `compute._push_candidates`（`compute.py:445` 起）保留，在旧的 merging 记录处理完之后，它们只做清理：删掉本地和远端残留的候选分支（远端仍按项目前缀、带租约删除）。
- `rl task accept` 的 `--force` 和 `--reason`，以及 `FORCED`。
- `workflow.md:206-211` 里讲合并测试和 `--force` 的那一段，改写为交付前测试、合并后补测。

`compute.tests: job` 仍然有效：研究者交付前的测试、验收人合并后的补测，都可以作为 `--purpose design-test` 的 job 跑，再 `rl task test --record`。`merge-test`、`review-test` 等测试用途的 run 照旧不算证据（`inbox.TEST_PURPOSES`）。

### 1.5 旧记录（AGENTS.md 第 4 条）

升级到 schema 7（8.2）。旧的值都保留在枚举里：task_state 的 `merging`、merge_state 的 `merging`、run purpose 的 `merge-test`、flag code 的 `force`。

- **schema 6 下正在验收的任务**（`state: merging`，或 `delivered` 且 `merge_state: merging`）：
  - 待办：这样的任务给 `decider` 一条事项“这是旧式验收，`rl task accept T-x` 按新流程完成”；`rl doctor` 不再把 `merging` 状态排除在“每个未完成记录都有人等”的检查之外（`inbox.py:191`、`:893`）。
  - `rl task accept` 先看旧候选：`merge_commit` 已在主线上，就按它记 accepted，保留这个 SHA，不看旧测试 job 的结果。否则把它当作 delivered，从记下的交付按新流程重新合并；外层检查和写锁内的检查（`tasks.py:945`）都接受 `merging`，仍受 revision 检查。
  - 旧的 merge-test job 之后结束时，`rl run ended` / `rl run record` 照常记下它的结束、照常发运行结束的通知，只是不再移动主线（`runs.py` 里对 `finish_merge` 的回调去掉）。同一个旧登记请求重发时，仍按请求 id 幂等。
- **旧的已验收任务**：local 合并测试的结果从来没写进 `Task.tests`，contained 的旧交付也可能没测过。check lines 对这些写 `merge test result not recorded (older acceptance)`，不推断。
- 旧的 `force` 标记照样显示。

### 1.6 记下但这次不修

`rl compute steps` 用 `git archive` 打包源码，也不含子模块内容。llm-opt 迁到 Miyabi（P2/P3）时会遇到同样的问题。这次只加一条提示：该提交有 gitlink 时，`rl compute steps` 打印“git archive 不含子模块 <path>，在计算端另行准备”。真正的打包方案等实际迁移时再定（原则 5：还没有观察到损失）。

### 1.7 代价

- 两个任务各自都通过、合在一起才坏的情况，可能先进入主线，要等合并后的补测才发现。只有交付之后主线又动过才会出现。
- 依赖它的任务会在验收后马上从主线建分支，可能建在一个暂时坏掉的主线上。它们自己的测试会暴露问题，代价是返工一次。
- 研究者交付前多一步合并主线。

### 1.8 原则 5

防的损失：正常交付被判为合并失败，只能找用户批准 `--force`（T-0023）；两条无效的 done-check 标记（T-0002、T-0006）；15 GB 残留；同步测试被工具超时杀掉。这次是删掉一个组件，而不是加规则：插件里唯一一处因流程原因的拒绝没有了，测试回到原则 2 的“提醒并留标记”。新增的只有合并后补测的待办，它代替了被删掉的 merge-test 事项。

## 2. 002 通知键入后未被处理

### 2.1 核实

scientist-H1 的 Claude Code 会话记录（`~/.claude/projects/-home-yu-workspace-llm-opt-worktrees-T-0001/757c777a-….jsonl`）里，11:44 没有任何用户消息进来。会话从 12:04 的 `away_summary` 一直空闲到 13:00 用户问“你在为什么停止了”。agent 运行 `rl inbox` 后自己说：“T-0004 was redelivered 76 minutes ago, but the notification never reached me”。

所以 herdr 接受了这次提交，文字却没有进入对话。`sessions.type_items`（`sessions.py:374`）用 `herdr.prompt`（`herdr.py:78`），它不带 `--wait`，只要命令没报错，就记为 told（`typed`）。观察者之后只看 told，要等到 `agents.deadlines` 才提醒。当时默认值是 240 分钟，cb5e84d 已改为 20 分钟。

`herdr.py:55` 已经有一个 `submit`：带 `--wait --until working --until blocked`，把结果分成 delivered、refused、unconfirmed 三种。通知没有用它。

### 2.2 修法

- `type_items` 改用 `herdr.submit`。delivered 时照旧写 told（`typed`）。refused 时照旧不写，返回原因。
- unconfirmed 时不写 told，写 notice 事件，摘要带完整的事项 key：`<key> to <name>: typed, not taken up`。命令照样成功，最多多等 5 秒，输出写“typed but not taken up; the observer or the next command types it again”。
- 没写 told，这些事项仍在 `sessions.untold` 里：下一个交出工作的命令或观察者的下一拍会再键入，Stop hook 和 UserPromptSubmit hook（`hooks.py:121`、`:145`）也照样会在 agent 结束回合或用户说话时把它交出去。
- 次数上限只管键入这一个渠道：键入前按完整 key 数 `not taken up` 事件，同一会话同一事项满 3 次就不再键入，`rl status` 在 sessions 部分列出“<name> did not take up notices: look at its pane”。told 不动，hook 不受影响。用完整 key 计数，同一任务的新一次交付（key 里的 revision 不同）不会被旧的次数拖累。
- `agents.deadlines` 的提醒保持不变。

### 2.3 要在实现时验证

- herdr 对 Claude Code 和 Codex 的 working 判定依赖各自的 integration hook。实现时在真实 herdr 里（见记忆 demo-rl-without-herdr：先 unset `HERDR_*`，开一个临时会话）分别验证：确认、stalled，以及 agent 已经在 working 时的行为。
- 11:44 那次文字为什么没进入对话，从现有记录查不出来。可能是 TUI 当时处于某个界面，回车被吞掉。这个修法不依赖具体原因。

### 2.4 原则 5

防的损失：交付后 76 分钟无人验收（T-0004）。用已有的 `herdr.submit` 和一次重发就能解决，不加命令、不加字段。

## 3. 003 状态行显示验收人

`verify.task_lines`（`verify.py:29`）的头一行是 `f"{tid} {task['state']} by {task['holder']}"`。改成：

- 状态是 accepted 时，取该任务最后一个 `task.accepted` 事件，按它的摘要区分：
  - 手动验收：`T-0004 accepted by scientist-H1 (13:03, merged 95f9f27cd6fe) · held by researcher-T-0004`（T-0004 在 13:00:21 开始验收，13:03:27 记下 accepted）。
  - 公共准备任务交付时自动验收：`accepted automatically on delivery (13:03, merged …)`，不写成交付它的研究者验收的。
  - 中断后补完：`accepted (finished after an interruption by <actor>, …)`。
  - 旧记录没有这个事件时只写 `accepted`。
- 其他状态：`T-0023 active · held by researcher-T-0023`。

check lines 里再加一行 `mainline`，用 `test_state` 写主线移到的提交测过没有：`same tree as <sha>, which passed`、`merge not tested (flag untested)`、`tested pass at <time> by <who>`，或 1.5 的 `merge test result not recorded (older acceptance)`。

只改显示。后续工作发给谁，仍由 `answerer` / `decider` 决定，与事件里记的执行者无关。`hypothesis_lines` 里的 `H by holder` 指的是假设任务的科学家，意思没错，不改。

## 4. 004 一个项目里跑着两份插件代码

### 4.1 核实

同一个项目里，rl 有三个入口，各自决定跑哪份代码：

- **hook**：Claude Code 按 `${CLAUDE_PLUGIN_ROOT}/bin/rl` 调用。llm-opt 各会话的 SessionStart 输出都写着 `CLI: /home/yu/workspace/smooth-research/dist/.../bin/rl`，所以 hook 跑的是 dist（marketplace 是 directory 源，指向 `dist/claude`）。
- **会话里的命令**：用 tab 环境里的 `SMOOTH_RESEARCH_RL`，由打开会话的那个 rl 写入（`launch.new_tab`，`launch.py:179`；`sessions.py:253`）。
- **终端里敲的 `rl`**：`~/.local/bin/rl`（`rl setup --link` 写的）读 `installed_plugins.json` 的 `installPath`，即 `~/.claude/plugins/cache/smooth-research/smooth-research/0.5.0`。这份是 11-29 07:09 安装时复制的，之后 dist 重建了多次，它没有跟着变：现在和 dist 相比，`cards.py`、`cli.py`、`flags.py`、`inbox.py`、`pack.py` 等都不同。

`bin/rl` 总把 `SMOOTH_RESEARCH_RL` 设成自己（`plugin/bin/rl:26`）。所以从终端 `rl resume` 启动的观察者、打开的会话，全都跟着跑缓存那份；从 dist 启动的则跑 dist。004 里那个观察者（pid 1979465）就是这样跑了缓存的 0.5.0，而会话跑 dist，两边按不同的 `reviews_per_round` 工作。观察者又是常驻进程，代码只在启动时导入，`rl watch start` 在心跳新鲜时直接返回，心跳里也没有 build，`rl status` 看不出它跑的是哪份。

此外，心跳里的 pid 是最后一个写入者的：启动器建好窗格后写一次，`rl watch once` 也会写，然后退出（`watch.py:219`、`:282`）。所以按心跳里的 pid 去找观察者，可能找到一个已经退出的一次性进程。

### 4.2 修法：项目记下自己用哪份 rl，其余入口都跟着它

- **由 hook 记下。** hook 跑的是宿主（Claude Code 或 Codex）实际加载的那份插件，宿主更新插件时它跟着变，所以以它为准。hook 每次运行时，若 `research/state/rl.json` 里记的 rl 和自己不是同一份源码（用现有的 `upgrade.same_source` 比较 build id，它把同一源码的 Claude 和 Codex 构建视为相同），就把自己的路径写进去（`{rl, set_at, by}`，原子写）。只在不同时写，平时不产生写入。这是状态文件，和 `observer.json` 一样，不是研究记录，不涉及 schema；`research/state/` 在项目的 `.gitignore` 里。
- **其余入口都用它。**
  - `launch.rl_command()` 先读这个文件：记下的 rl 存在且可执行，就返回它，否则照旧返回自己。这一处改动覆盖了会话 tab 的环境、观察者的启动命令、状态栏、启动包和角色卡里的命令。
  - CLI 入口（`hook` 子命令除外）发现自己和记下的 rl 不是同一份源码时，在读 stdin 之前 `os.execv` 到记下的 rl，参数不变。用环境变量 `SMOOTH_RESEARCH_DELEGATED=1` 防止来回执行。这样从终端敲 `rl resume`，跑的也是项目那份代码；旧的缓存副本碰到新 schema 的项目，也不会因为“新版本写的项目，只读不写”而卡住。
  - 记下的 rl 不在了（目录被删、版本被清理），就跑自己，`rl status` 提示一句。
- **观察者自己跟上。** 每拍结束时，比较“记下的 rl 及其插件目录里当前的 `.build-id`”和自己启动时的 rl、build。连续两拍不同，就打印一行，再 `os.execvp(记下的 rl, [rl, "watch", "run"])` 原地重新执行。连读两拍是为了避开构建写到一半的情况。重新执行仍在同一个 herdr 窗格里，进程号不变。dist 重建（同一路径，build-id 变了）和换了一份代码（路径变了）都走这一条。源码 checkout 的 build 是 `dev`，不按 build-id 比较。
- **心跳只由常驻的观察者写自己的身份。** `rl watch run` 每拍写 `{pid, proc_start, build, rl, pane}`；启动器只写 `tab`、`pane` 和 `launched_at`，`rl watch once` 只写页面相关的字段，都不写 pid。`rl status` 的 observer 一行写 `running (build <id>, <rl>)`，再写一行 `project rl: <path> (build <id>)`，两者不一致时加一句说明。
- **`rl resume` 替换跟不上的观察者。** 心跳没有 build（本修复之前的观察者），或 build 和项目记下的 rl 不一致、且超过两拍还没跟上时：用心跳里的 pid 和 `proc_start`，加上现有的 `_an_rl_watcher`、`_of_project` 确认它是本项目还活着的 `rl watch run`，发 SIGTERM，等它退出（最多 10 秒），再用记下的 rl 启动新的观察者（心跳里有窗格就在原窗格里），不再看旧心跳是否新鲜。确认不了就只提示，不杀进程。初稿担心两份 rl 互相替换、来回抢；现在所有入口都认同一个记录，这个顾虑没有了（第 10 节第 4 条随之修订）。
- 不加 `rl watch restart`：观察者会自己跟上，旧观察者由 `rl resume` 替换一次就够了（原则 5）。

### 4.3 局限

同一项目里同时有 Claude 和 Codex 会话，而两边的插件不是同一份源码时，两边的 hook 会轮流改写这个文件。`rl status` 在发现记录最近被另一份源码改过时提示“Claude 和 Codex 的插件不是同一版本，请都更新”。这种情况还没有观察到，不再多做。

### 4.4 原则 5

防的损失：观察者和会话按两套规则工作（reviews_per_round），用户只能手动 kill 再重启；旧副本碰到新 schema 的项目会写不进去。一个状态文件加一次 exec 就能让所有入口跑同一份代码，比靠用户记住用哪个 rl、何时重启更短。

## 5. 005/006 已满足的标记不再列为未完成

### 5.1 做法：显示时现算，不改记录

标记是写下的事实，按原则 2 不改写。新增 `flags.settled(tx, project, rec, f) -> str | None`：按记录的现状判断这条标记说的情况现在是否已被满足，满足就返回一句说明（由谁、何时、凭哪条记录，借自同 tree 提交时注明），否则返回 None。取不到 git 对象时返回 None，显示 `unknown from these records`。

现算的好处：不写新记录，升级后 llm-opt 现有的 T-0002、T-0006、T-0023 标记会直接按新规则显示。

### 5.2 规则（只覆盖已观察到的三种）

都用 1.2 的 `test_state`，按“现在的最近结果”判断，不和标记的时间比先后（job 的结果按执行端的结束时间记，CLI 的时间精确到秒，按时间先后比较不可靠）。

| code | 判为已满足的条件 | llm-opt 上的结果 |
|---|---|---|
| `done-check` | `test_state(任务现在的 delivered commit)` 是通过 | T-0002：5aaff796 上最近一次是 10:27 的通过 → 满足；T-0006：b40ea4a1 上最近一次是 14:27 的通过 → 满足 |
| `untested`（派发时打的） | `test_state(标记里的提交)` 是通过。提交取 `about.commit`，旧标记从正文 `at <12 位 hex>` 解析 | T-0023：014bb3e5 上 23:05 通过 → 满足 |
| `untested`（验收时打的，`about.kind: merge`） | 与 `merge-check` 的结束条件相同：在包含 M 的提交上有了通过结果 | 新标记，llm-opt 上还没有 |
| `open-findings` | 标记点名的 finding 现在全部处于 `FINDING_CLOSED`。名单取 `about.findings`，旧标记从正文用 `RV-\d+#F\d+` 解析 | T-0023、RUN-0101：F14/F15 仍是 open → 不满足 |

其他 code 一律不判为满足。`unreviewed` 也可以按“之后有覆盖该提交的评审通过”来判，但这次没有观察到这种噪声，不加（原则 5）。

### 5.3 显示

- `rl status` 的 “not done by the process” 只列未满足的标记，末尾加一行 `N settled later: rl show <id>`。
- `rl show` 和 check lines（`verify._flag_lines`）照旧列出全部标记，已满足的在后面注明 `(settled: passed at 23:05 by scientist-H1)`。任务以外的记录（如 `rl show RUN-0101`）走 `research.show` 的通用字段输出（`research.py:682`），那里的 flags 也加同样的注明。
- 待办附注（`inbox._with_flags`）和启动包（`pack.py:180`、`:248`）只带未满足的标记。
- `inbox.py:328` 现在依据 `done-check` 标记做判断，随 1.3 的公共准备任务规则一起改掉，不再看标记。

## 6. 006 之二：关闭前几轮留下的 finding

### 6.1 核实

- 一轮评审到了 `limits.reviews_per_round` 就结束，没关的 finding 留在记录上（`reviews.answer`，`reviews.py:564` 起）。`--close` 只接受本轮的编号 `n`（`reviews.py:525`）。
- RV-0027 的评审者其实看到了 F14/F15：scientist-H1 在请求里提了它们，RV-0027 的第一份答复（DOC-0048@1）逐条核对了 F14、F15、F16，并就 F15 剩下的问题另提了一条，复审时（DOC-0049@1）作为 RV-0027 F3 关闭。但 RV-0027 没法关闭 RV-0026 的 finding，所以 F14/F15 在记录里仍是 open。缺的是跨轮关闭，不是可见性。
- `reviews.review_flags` 统计任务所有设计轮的 open finding，所以只要 F14/F15 不关，这个任务以后每次派发、每个证据运行都会打 `open-findings`。

### 6.2 修法

- **评审者关得了。** `reviews.answer` 的 `--close`（JSON 列表）里的一项，除了 `{"n": 3, "status": "fixed"}`，也可以写 `{"ref": "RV-0026#F14", "status": "fixed"}`。只接受同一任务、已结束的设计轮里未关的 finding，并且本轮也必须是该任务的设计轮；否则以 INVALID 拒绝（引用的记录不对，属于原则 2 的“记不下来”）。被关的 finding 照常写 status、`closed_at`、`closed_by`，另加 `closed_in: <本轮 id>`。两张 ticket 的改动和 `finding.closed` 事件在同一个写事务里完成。关闭必须由评审者在结论里明确写出；后续一轮的笼统通过不会自动关闭旧 finding。
- **评审者知道能关哪些。** `pack._reviewer` 加几行：同一任务已结束设计轮里未关的 finding，每条一行 `RV-x#Fn category/severity: text`，后面附上 `--close` 的写法示例。`cli.py:991` 的帮助文字也补上 `ref` 的写法。
- 关闭之后，第 5 节的 `open-findings` 规则会把旧标记判为已满足，`review_flags` 也不再打新的。

### 6.3 已经结束的 T-0023

T-0023 已验收，F14/F15 在记录里仍是 open，它们的 `open-findings` 标记会一直显示为未满足。这与记录相符：没有评审者关过这两条，虽然 DOC-0048 里核对过。不加绕过评审结论直接关闭的命令（第 10 节）。以后同类情况，由下一轮评审在结论里关闭。

### 6.4 原则 5

防的损失：同一对 finding 反复给后续每一步打标记，验收人把它们当成未解决的问题（T-0023、RUN-0101、T-0024 的 inbox 摘要）。现有的 `--close` 扩展一种引用方式，启动包加几行，不新增命令。

## 7. 不做的事

- 给临时 checkout 补子模块、清理残留 checkout（初稿的修法）：临时 checkout 整个删掉了，这些都不需要。
- 在 `make_worktree` 里自动初始化子模块（1.3：会占住写锁），以及它的配置开关。
- 合并后测试失败时自动回滚主线（1.3：交给验收人决定）。
- 主线动过时把公共准备任务退回研究者（初稿的做法）：等于强制重新交付，是一道流程关卡，改为照样合并、补测。
- `unreviewed` 的已满足规则（5.2）。
- 把“已满足”写回记录，例如在标记上加 `settled` 字段（5.1：现算即可，也不改已写下的事实）。
- `rl compute steps` 的子模块打包方案（1.6，只加提示）。
- `rl watch restart`（4.2）。
- 不经评审结论关闭已结束轮的 finding（6.3）。

## 8. 测试与升级

### 8.1 测试

- 001：
  - 交付前已合主线并测过：验收直接合并，不打 `untested`，check lines 写 `same tree as <sha>, which passed`。
  - contained 交付：主线不动，不打标记。
  - 交付后主线动过：验收照样合并，打 `untested`（`about.commit` 是 M），出现 `merge-check` 待办；在任务工作树里 `rl task test` 通过后，标记判为已满足，待办消失。
  - `follow` 没能快进、主线随后又前进：按待办的说明 detach 到主线再测，通过结果在包含 M 的提交上，待办结束；在不包含 M 的提交上测，不结束。
  - 已告知过的 `merge-check` 随后测试失败：变成 `merge-failed`，作为新事项送到；修复合进主线并测过后结束。每种状态下 `rl doctor` 都不报问题。
  - 结果选择：同 tree 的两个提交先通过后失败、设计修订变了但命令不变、job 的结果晚到。
  - 验收不再调用任何测试命令（打桩确认），`--force` 参数已不存在。合并冲突时行为与现在相同。
  - 公共准备任务：有通过记录就自动验收（主线动过也合并并打 `untested`）；交付已记下、自动验收前进程被杀，协调者收到“接受或退回”的事项。
  - execute 交付时没有测试记录，打 `untested`；prep 交付时没有 done check 通过记录，打 `done-check`。
  - 中断恢复：主线移动之后、记录之前被杀，再次 `accept` 按 M 记 accepted，主线之后前进了也保留 M。
  - 旧记录：用 schema 6 样例造 `state: merging`（带一个未结束的 merge-test job，并有一个依赖它的任务）和 `delivered + merge_state: merging`（M 已在主线上）两种任务，观察者关闭。升级后 decider 收到事项；`rl task accept` 分别按新流程合并、按旧 M 记 accepted；之后旧 job 结束，记下结束、发通知、主线不动；依赖任务照常被交接。
  - 子模块提示：带本地子模块（`file://`，测试里用 `-c protocol.file.allow=always`）的仓库，claim 后的输出有初始化提示，命令不访问网络。
  - `run_check` 的合流顺序：先往 stderr 写、再往 stdout 写，末尾是 stdout 的最后一行。
  - 只恢复记录、没有 git 对象的快照：check lines、标记、待办都能读，显示 `unknown from these records`。
- 002：用 tests 里现有的 `FakeHerdr`（`tests/test_watch.py`）让 `submit` 返回 unconfirmed：不写 told，写带完整 key 的事件；观察者重发；第三次之后不再键入，`rl status` 报告；此时 Stop hook 仍把事项交给 agent；同一任务新的一次交付会被键入。
- 003：手动、交付时自动、中断后补完三种验收的显示；验收人与持有人不同时两者都显示；`mainline` 行的各种情况。
- 004：hook 只在源码不同时写 `rl.json`；`rl_command()` 返回记下的 rl；CLI 入口转交一次且不来回（打桩 exec）；记下的 rl 不在时跑自己并提示；观察者连续两拍检测到变化后 exec（打桩）；`start → once → resume` 在同一新鲜期内，resume 找到的是常驻观察者而不是 once 的进程，替换后有新观察者的心跳；没有 pane 的旧心跳。
- 005：用 llm-opt 三个任务的形状造记录，覆盖表 5.2 的每一行，包括只能从正文解析的旧标记；`rl show RUN-0101` 的注明。
- 006：RV-a 结束时留下 open finding，RV-b 用 `{"ref": "RV-a#Fn"}` 关闭后，两张 ticket 都有记录，`review_flags` 不再打 `open-findings`，旧标记判为满足；引用别的任务、未结束的轮或从结论评审里关闭，都被拒绝。

### 8.2 schema 7

记录格式变了：标记多了 `about`，finding 多了 `closed_in`，`merge_state: merging` 在新流程里的含义（主线正在移动，不再有测试 job）也和旧流程不同，旧 CLI 看到新写的这种记录会按旧规则判断。按 AGENTS.md 第 4 条：

- `SCHEMA_VERSION` 升到 7，走现有的备份和迁移路径（`upgrade.py:118` 起）。迁移本身不改任何记录，只记 `project.upgrade` 事件：可选键缺省即可，旧的验收中记录在第一次使用时按 1.5 处理。
- 现有的 schema 6 冻结样例保持不变，新增一份 schema 7 样例（`tests/test_upgrade.py:55` 要求）。
- 验证：旧 CLI 能读升级后的项目、但不写（`store.py:396` 起的检查）；旧的 merge-test attempt 能记下实际结束；旧登记请求重发仍然幂等。

### 8.3 发布

- AGENTS.md 原则 2 最后一条改为“例外由用户逐条决定，并写进设计文档的决定记录。目前没有。”，与第 1 节的代码同一个提交。
- 角色卡（研究者：交付前合主线、测试、初始化子模块；科学家和协调者：合并后补测）、`workflow.md`、`SKILL.md` 里讲验收的部分一起改。
- 改完重新构建 dist，插件版本升一个次版本号（schema 变了）。
- llm-opt：第一次运行新版本的 hook 会写下 `rl.json`，之后 `rl resume` 会替换现在那个旧观察者，不用手动操作。

## 9. 待用户决定（llm-opt 本地的事，插件不动）

1. **llm-opt 的子模块 URL。** 共享配置里的 `submodule.vendor/muon-moe-routing.url` 指向 `.git/worktrees/T-0023/modules/...`。要不要恢复成 `.gitmodules` 里的 GitHub 地址？如果本机访问 GitHub 不稳定，也可以改成一个不随任务删除的本地镜像。研究者按 1.3 的提示初始化子模块时会用这个 URL，所以最好在上线前定下来。
2. **llm-opt 的三个残留 checkout（约 15 GB）。** 新流程不再建临时 checkout，也就没有自动清理。要清理就手动执行一次 `git worktree remove --force` + `rm -rf` + `git worktree prune`。要现在做吗？

## 10. 决定记录

用户 2026-11-30：

1. 验收不再在新建的临时 checkout 里跑测试。测试放在合并之前，由研究者在自己的工作树里跑（交付前把主线合进分支再测）。
2. 合并不再被测试卡住。主线移到的提交没测过就打 `untested`，由验收人补测；默认科学家自己跑，不专门开研究者。
3. 取消 AGENTS.md 原则 2 里唯一的例外“合并提交上的测试失败了仍要移动主线，要加 `--force --reason`”，删掉 `--force` 和 `--reason`。
4. ~~`rl resume` 遇到 build 不同的观察者只提示，不自动替换。~~ 同日修订：用户要求把“观察者和插件主体不是同一版本”一并修掉（第 4 节）。所有入口都认同项目记下的 rl 之后，原来担心的“两份 rl 来回替换”不再存在，改为 `rl resume` 替换跟不上的观察者。
5. 不加绕过评审结论、直接关闭已结束评审轮 finding 的命令。

## 11. 评审处理

第一轮：`reports/DOING/code_review/gpt-6.2-astra_177b9db_261130-0247.md`（gpt-6.2-astra xhigh），结论 request changes。

| 发现 | 处理 |
|---|---|
| High：公共准备任务交付后、自动验收前被杀，以及 schema 6 的验收中记录，会没人负责 | 修。公共准备任务在 delivered 时总有协调者的事项，不看标记（1.3）；旧验收中记录有事项、doctor 不再豁免、`accept` 先认已落到主线的旧候选（1.5）。主线动过时不再退回研究者，改为照样合并（7） |
| High：同 tree 的通过会掩盖实际合并提交上的失败；`done-check` 的“存在一次通过”会掩盖之后的失败 | 修。一条结果选择规则 `test_state`，最近结果为准、本提交的失败优先、借来的结果标为推断，验收在写事务里重读（1.2、5.2） |
| High：`merge-check` 可能让人测了另一个提交；doctor 会把它当问题；失败不会作为新事项送到 | 修。结束条件改为“包含 M 的提交上通过”，local 和 job 两种做法写明，失败换类型，doctor 排除（1.3） |
| High：在 `make_worktree` 里初始化子模块会在写锁里等网络 | 修。改为事务外的本地检查加一句提示（1.3） |
| High：不升 schema 的结论不成立 | 修。升到 7（8.2） |
| High：002 第三次后写 told 会挡住 hook；按摘要计数会把新交付算进旧次数 | 修。改用 `herdr.submit`，从不在未确认时写 told，按完整 key 只限制键入（2.2） |
| Medium：003 自动验收和中断补完的执行者不是验收人；T-0004 的时间 | 修（3） |
| Medium：004 心跳 pid 是最后写入者的，替换可能找错进程，旧心跳新鲜会让 start 不启动新的 | 修。心跳身份只由常驻观察者写，替换时等旧进程退出、不看旧心跳（4.2）。`rl watch restart` 随第 4 节重写已不再需要 |
| Medium：006 的诊断错了，RV-0027 看到并核对过 F14/F15 | 修。诊断改为缺少跨轮关闭；关闭在同一事务里写两张 ticket，必须明确写出；写明 `--close` 的 JSON 写法（6） |
| 其他：T-0002 的 done check 是 scientist-H1 改的；`compute._push_candidates` 的去留；`rl show RUN-0101` 的显示；只恢复记录的快照 | 修（0、1.4、5.3、1.2/8.1） |
