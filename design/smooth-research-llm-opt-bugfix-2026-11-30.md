# Smooth Research：llm-opt 问题记录 001–006 的修复设计

2026-11-30 · 已定（决定见第 10 节），未实现；第 9 节还有两项 llm-opt 本地的事待用户决定

来源是 `/home/yu/workspace/llm-opt/docs/bug-report/` 下的六份问题记录（coordinator 与 scientist-H1 在 11-29 至 11-30 写的）。本文先逐条核对代码和 llm-opt 的记录，找出根因，再给修法。001 的修法经与用户讨论，从“给临时 checkout 补子模块”改成了改验收流程本身（第 1 节）；004 按用户要求扩大到“一个项目里跑着几份插件代码”（第 4 节）。两轮评审的处理已并入正文，见第 11 节。llm-opt 之后又记了 007–010：008（测试期间工作树被改）和 010（残留的临时 checkout）并入第 1 节，007 和 009 不在本文范围（第 7 节）。按 AGENTS.md 第 4 条，本文是事前的参考，实现时按实际情况调整，再回写本文。

## 0. 结论一览

| # | 根因（已核实） | 修法 | 主要位置 |
|---|---|---|---|
| 001 | 交付和验收的检查跑在 `git worktree add` 出来的临时 checkout 里，它没有子模块，和 agent 实际干活的环境不同 | 不再在临时 checkout 里跑测试。研究者在交付前把主线合进分支、在自己的工作树里测；验收只合并，不跑测试，不因测试拒绝；主线移到的提交没测过就留标记，由验收人补测。取消 `--force --reason` | `tasks.py` 的交付与验收、`gitops.py`、`runs.py`、`compute.py`、`inbox.py`、角色卡、workflow.md |
| 002 | 通知用不带 `--wait` 的 `herdr agent prompt` 键入，键入成功就记为 `typed`，不确认 agent 是否开始处理 | 改用已有的 `herdr.submit`（等 working 或 blocked）；没确认就不记 told，hook 和下一次键入照样能送到；同一事项连续三次没确认后，只停止键入 | `sessions.type_items`、`watch.look` |
| 003 | 状态行写的是 `{state} by {holder}` | 显示验收人和验收方式（手动、交付时自动、中断后补完），持有人另列 | `verify.task_lines` |
| 004 | 同一项目里 rl 有好几个入口（Claude 的 hook、Codex 的 hook、会话里的命令、终端里的 `rl`），各跑各的副本；观察者又只在启动时导入代码 | 项目记下自己用哪份 rl（只由 `rl start` 和 `rl upgrade --use-this` 写），每个 `bin/rl` 在开头转交给它；观察者跟上选定的 rl；`rl resume` 替换跟不上的观察者 | `plugin/bin/rl`、`launch.rl_command`、`upgrade.py`、`watch.py`、`rl setup --link` |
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

- 先看 `commit` 本身上的记录（任务现在的测试命令，execute 加上适用的设计修订），取最近一次；同一时刻有失败就算失败。有记录就以它为准。
- `commit` 本身没有记录时，才看 tree 与它相同的提交，同样取最近一次。这时 `inferred` 为真，显示写成 `same tree as <sha>, which passed`，表明这是推断。tree 相同只说明受版本控制的内容相同，子模块、未跟踪文件、git 父提交都可能不同。所以 `commit` 本身上的失败永远不会被同 tree 提交上的通过盖过。
- 返回值带上选中的那条记录（谁、何时），显示时引用它。
- 取不到 git 对象（例如只恢复了记录的快照）时返回 `unknown`，显示 `unknown from these records`，不报错。

交付、验收、第 5 节的“已满足”判断、待办和 check lines 都用这一个函数。

**`rl task test` 只记下能归到提交上的结果**（llm-opt 008）。现在它在开始前取一次 HEAD，结束后只重查测试命令和设计（`tasks.py:404` 起）。T-0024 在 2337e06 上登记过一次失败，原因是测试运行中科学家改了同一个工作树。改为：结束后再查一次 HEAD 和受跟踪文件的改动，与开始时不同就不记录，输出说明“测试期间工作树变了，这次结果归不到 <sha>，重新测试”。这属于原则 2 的“记下来会是假的”。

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
4. 先记 `merge_state: merging` 和 `merge_commit: M`（新的标记：主线正在移动），再快进主线，然后在同一个写事务里重读测试命令和结果，算 `test_state(M)`，记 accepted；不是通过就在同一事务里打 `untested`，`about` 写 `{kind: "merge", commit: M}`。`task.accepted` 事件的摘要写明方式：`merged by hand`、`merged automatically on delivery` 或 `finished after an interruption`。
5. 中断恢复：在检查任务 HEAD、重做合并之前，先看 `merge_state: merging` 记下的 M 是否已在主线上。在，就按 M 记 accepted（即使主线之后又前进了，也保留 M），不看任何测试 job。不在，就从记下的交付重新开始，仍受 revision 检查。
6. 待办：任何处在 `merge_state: merging` 的任务（新流程中断的，和 schema 6 留下的，见 1.5），都给 `decider` 一条事项，文字不分新旧：“验收没有完成：`rl task accept T-x` 完成它”。`rl doctor` 不再把这种状态排除在“每个未完成记录都有人等”的检查之外（`inbox.py:191`、`:893`）。正常验收里这个状态只持续几秒，事项随即消失。

hypothesis、tree、phase 任务本来就不跑测试，验收不变。

**合并后的补测（`merge-check` 待办）。** 主线移到的 M 没有通过记录时，验收人（`decider`）有一条待办，主题是原任务，内容写明 M：

- 看哪些提交：M 本身，以及之后**确实当过主线最新提交**、并且包含 M 的提交：记录里其他任务验收时的 `merge_commit`，和测试记录时的主线最新提交（`rl task test` 记下结果时顺带记下当时的主线 SHA，相等才算）。只看祖先关系不够：修复分支合进主线后，分支上的提交也成了主线的祖先，但合并后的 tree 可能不同（llm-opt 里 T-0006 的交付 b40ea4a 成为主线祖先时，合并后的提交和它差 35 个文件）。所以修复分支上的测试，合并之前和之后都不算，要在合并后的主线提交上再测。
- 怎么判断（`merge_state(tx, project, task)`，标记、`merge-check` 和 `merge-failed` 共用）：M 本身按 1.2 的 `test_state`（M 上的失败优先于同 tree 提交上的通过）；之后的主线提交只认它们自己上的记录。所有这些结果里取最近的一次：通过就结束，失败就是 `merge-failed`，没有就是 `merge-check`。修复合进主线后再测、或者回滚之后再测，都能结束它；一个失败的历史提交永远不会变成通过，所以不要求 M 本身通过。
- local 模式：验收后 `gitops.follow` 会把原任务工作树快进到 M。工作树干净但没在主线上时，待办写明：任务已验收，`git -C <worktree> checkout --detach <mainline>` 之后 `rl task test T-x`。工作树有未提交的改动时，待办列出这些文件，不建议 detach（会覆盖或带走改动），由验收人决定先处理这些改动，或者改用 job 模式。`rl task test` 记的是工作树实际所在的提交，并在结束时复查（1.2），记录是真的。
- job 模式：`rl run register --task T-x --purpose design-test --commit <主线上的提交> ...`，再 `rl task test T-x --record ... --attempt ...`，结果绑在 run 和原任务上。
- 测试失败时，待办换成另一种类型 `merge-failed`（“主线上 <sha> 的测试失败：开修复任务，或者回滚这次合并”），这样它对接收者是新事项，不会因为已告知过而不再送到。记下这次失败的 `rl task test` 若不是验收人执行的，结果里带 `wake: [decider]`，不靠观察者也能送到。插件不自动回滚。
- `rl doctor` 的 `leftovers`（`inbox.py:913` 起）把这两种事项排除在“已结束任务上还有待办”的检查之外。

**公共准备任务**（协调者建的 prep，交付时由 CLI 自动验收，`tasks.py:792`）：

- 交付的提交上 done check 是通过，就自动验收，走上面同一套验收步骤：主线动过也照样合并，合并提交没测过就打 `untested`，`merge-check` 交给协调者。没有特殊分支。
- 不是通过：留在 delivered。
- 待办（`inbox.py:319` 起）：一个公共准备任务处在 delivered、且不在 `merge_state: merging`，就给 `decider`（协调者）一条“接受或退回”的事项，不再看它有没有 `done-check` 标记。交付已记下、自动验收还没开始时进程被杀，协调者也会收到这条事项；记下 M 之后、主线移动之前被杀，由第 6 步的事项接手。所以 `reconcile_merges` 里重启公共任务验收的那段可以删掉。
- `_deliver_work` 交付公共准备任务时唤醒 `decider`，和待办的接收者一致（现在唤醒的是 `answerer`，旧的委派式公共准备任务上两者可能不同，`tasks.py:484`）。

**子模块。** 不在 `make_worktree` 里自动初始化：它在 store 的写事务里被调用（`_claim_changes`，`tasks.py:209`；create、claim、release、dispatch 和验收后的交接都会走到），一次慢的网络克隆会占住写锁，别的命令 60 秒后就报 `LOCKED`（`store.py:27`），这会让组件卡住研究（原则 3）。改为：claim、dispatch、release 和交接的输出里，若该提交有 gitlink 而工作树里的子模块未初始化（本地的 `git submodule status`，在事务之外），加一句下一步 `git -C <worktree> submodule update --init --recursive`。研究者卡里也写一句。

**`run_check` 的输出。** 改成 `stderr=subprocess.STDOUT`，两个流按实际输出顺序合在一起，再取末尾。pytest 的汇总行是最后输出的，就会留在末尾。`rl task test` 仍用它。

### 1.4 删掉的东西

- `gitops.temp_checkout`，以及交付时在它里面跑 done check 的那一段。
- 合并测试，包括 local 和 job 两种模式：新写入的 task 状态 `merging`、`merge_proc`、`_local_merge_running`、`STALE_MERGE_MINUTES`、`finish_merge`、`_round_jobs`、`_failed`、`_failed_tests`、旧的 `_recover`（由 1.3 第 5 步代替）、`reconcile_merges` 里收尾测试 job 和重启公共任务验收的部分、新登记的 `--purpose merge-test`（`runs.py:36`、`:71` 起）、`inbox.py:513` 起的 merge-test 事项、启动包里 "merge-test jobs" 的字样（`pack.py:302`）。
- 候选分支 `sr-accept/<tag>/T-x`：不再新建。`repair_candidates` 和 `compute._push_candidates`（`compute.py:445` 起）保留，`_wanted` 改为：还有没结束的旧 merge-test attempt 的任务，保留它那次 attempt 的候选提交（计算端可能还要按分支取它）；其余的候选分支删掉（远端仍按项目前缀、带租约删除）。旧 attempt 都结束后，它们只做清理。
- `rl task accept` 的 `--force` 和 `--reason`，以及 `FORCED`。
- `workflow.md:206-211` 里讲合并测试和 `--force` 的那一段，改写为交付前测试、合并后补测。

`compute.tests: job` 仍然有效：研究者交付前的测试、验收人合并后的补测，都可以作为 `--purpose design-test` 的 job 跑，再 `rl task test --record`。`merge-test`、`review-test` 等测试用途的 run 照旧不算证据（`inbox.TEST_PURPOSES`）。

### 1.5 旧记录（AGENTS.md 第 4 条）

升级到 schema 7（8.2）。旧的值都保留在枚举里：task_state 的 `merging`、merge_state 的 `merging`、run purpose 的 `merge-test`、flag code 的 `force`。

- **schema 6 下正在验收的任务**（`state: merging`，或 `delivered` 且 `merge_state: merging`）：
  - 待办：和新流程中断的验收用同一条规则、同一段文字（1.3 第 6 步），按记录的形状认，不分新旧。
  - `rl task accept` 按 1.3 第 5 步：先看记下的 `merge_commit` 是否已在主线上，在就按它记 accepted，保留这个 SHA，不看旧测试 job 的结果。否则从记下的交付按新流程重新合并；外层检查和写锁内的检查（`tasks.py:945`）都接受 `merging`，仍受 revision 检查。
  - **还在运行的旧进程**：一个 schema 6 的 local 验收可能正跑着最长 30 分钟的测试，跑完会用同一个 Store 调 `_conflict` 或 `_advance`。`Store.write` 只在加锁前看缓存的版本（`store.py:396` 起），所以它会写进已升级的项目。迁移把每个 `merge_state: merging` 任务的 `revision` 加一（记事件说明原因），旧进程的 `_same()` 检查（`tasks.py:1001`）随之失败，它什么都不写、主线不动。delivery、`merge_commit` 和待办都保留，供新流程恢复。新的 `Store.write` 在拿到写锁之后再查一次 schema 版本，以后的升级不再依赖这种围栏。
  - 旧的 merge-test job 之后结束时，`rl run ended` / `rl run record` 照常记下它的结束，只是不再移动主线（`runs.py` 里对 `finish_merge` 的回调去掉）。`inbox.py:533` 起现在跳过已结束的 merge-test attempt，改为和其他测试用途一样给提交者一条运行结束的事项。
  - `rl run register --purpose`：命令行的选项检查（`cli.py:1034`）在查重复请求（`runs.py:49`）之前。仍接受 `merge-test` 这个写法，使旧的同一请求重发时照样按请求 id 返回原结果；新的 `merge-test` 登记以 INVALID 拒绝，说明改用 `design-test`。
- **旧的已验收任务**：local 合并测试的结果从来没写进 `Task.tests`，contained 的旧交付也可能没测过。check lines 对这些写 `merge test result not recorded (older acceptance)`，不推断。旧的 `task.accepted` 摘要分不出手动验收和交付时自动验收（都写 `merged at <sha>`），显示为中性的 `accepted (merged at <sha>), recorded by <actor>`。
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
- 观察者在 `watch.look` 挑“新事项”之前就把这些停止键入的事项滤掉，否则它们一直算新事项，会挡住同一会话其他事项的截止提醒（`watch.py:173` 起）。
- 调 `submit` 时显式传 `timeout_ms=8000`（它的默认值是 20 秒，`herdr.py:16`）。herdr 本身在 5 秒内看不到 working 就返回 stalled。
- `agents.deadlines` 的提醒保持不变。

### 2.3 要在实现时验证

- herdr 对 Claude Code 和 Codex 的 working 判定依赖各自的 integration hook。实现时在真实 herdr 里（见记忆 demo-rl-without-herdr：先 unset `HERDR_*`，开一个临时会话）分别验证：确认、stalled，以及 agent 已经在 working 时的行为。
- 11:44 那次文字为什么没进入对话，从现有记录查不出来。可能是 TUI 当时处于某个界面，回车被吞掉。这个修法不依赖具体原因。

### 2.4 原则 5

防的损失：交付后 76 分钟无人验收（T-0004）。用已有的 `herdr.submit` 和一次重发就能解决，不加命令、不加字段。

## 3. 003 状态行显示验收人

`verify.task_lines`（`verify.py:29`）的头一行是 `f"{tid} {task['state']} by {task['holder']}"`。改成：

- 状态是 accepted 时，取该任务最后一个 `task.accepted` 事件，按它的摘要（1.3 第 4 步写明了方式）区分：
  - 手动验收：`T-0004 accepted by scientist-H1 (13:03, merged 95f9f27cd6fe) · held by researcher-T-0004`（T-0004 在 13:00:21 开始验收，13:03:27 记下 accepted）。
  - 公共准备任务交付时自动验收：`accepted automatically on delivery (13:03, merged …)`，不写成交付它的研究者验收的。
  - 中断后补完：`accepted (finished after an interruption by <actor>, …)`。旧的 `merged after its test job …` 摘要照原样显示。
  - 旧的 `merged at <sha>` 分不出方式，显示中性的 `accepted (merged at <sha>), recorded by <actor>`（1.5）。
  - 没有这个事件时只写 `accepted`。
- 其他状态：`T-0023 active · held by researcher-T-0023`。

check lines 里再加一行 `mainline`，用 `test_state` 写主线移到的提交测过没有：`same tree as <sha>, which passed`、`merge not tested (flag untested)`、`tested pass at <time> by <who>`，或 1.5 的 `merge test result not recorded (older acceptance)`。

只改显示。后续工作发给谁，仍由 `answerer` / `decider` 决定，与事件里记的执行者无关。

依赖 git 的各行（分支、提交数、受保护范围、主线）各自降级：取不到 git 对象时那一行写 `unknown from these records`，其余行照常输出。现在 `verify.task_lines:31` 在第一处 git 调用就失败，`rl show` 会把整段换成“not available”，`rl task check` 和展开的 inbox（`cli.py:531`、`pack.py:451`）直接报错。`hypothesis_lines` 里的 `H by holder` 指的是假设任务的科学家，意思没错，不改。

## 4. 004 一个项目里跑着几份插件代码

### 4.1 核实

同一个项目里，rl 有这些入口，各自决定跑哪份代码：

- **Claude Code 的 hook**：按 `${CLAUDE_PLUGIN_ROOT}/bin/rl` 调用。llm-opt 里 Claude 会话的 SessionStart 输出写着 `CLI: /home/yu/workspace/smooth-research/dist/claude/.../bin/rl`（marketplace 是 directory 源，指向 `dist/claude`），build 源码前缀 `eddb706f8862c61d`。
- **Codex 的 hook**：llm-opt 里 Codex 会话（评审者）的 SessionStart 输出写着 `~/.codex/plugins/cache/smooth-research/smooth-research/0.5.0/bin/rl`，源码前缀 `f5790f98d98629be`，`upgrade.same_source` 判为不同源码。SessionStart 告诉 agent 用这个 rl，所以评审者执行的命令也跑这份旧代码。
- **会话里的命令**：用 tab 环境里的 `SMOOTH_RESEARCH_RL`，由打开会话的那个 rl 写入（`launch.new_tab`，`launch.py:179`；`sessions.py:253`），但 SessionStart 的提示可能让 agent 改用 hook 那份。
- **终端里敲的 `rl`**：`~/.local/bin/rl`（`rl setup --link` 写的）读 `installed_plugins.json` 的 `installPath`，即 `~/.claude/plugins/cache/smooth-research/smooth-research/0.5.0`。这份是 11-29 07:09 安装时复制的，之后 dist 重建了多次，它没有跟着变：现在和 dist 相比，`cards.py`、`cli.py`、`flags.py`、`inbox.py`、`pack.py` 等都不同。

每个 `bin/rl` 都把 `SMOOTH_RESEARCH_RL` 设成自己（`plugin/bin/rl:26`）。所以谁启动观察者、谁打开会话，后面就跟着跑谁的代码。004 里那个观察者（pid 1979465）就是这样跑了缓存的 0.5.0，而 Claude 会话跑 dist，两边按不同的 `reviews_per_round` 工作。观察者又是常驻进程，代码只在启动时导入，`rl watch start` 在心跳新鲜时直接返回，心跳里也没有 build，`rl status` 看不出它跑的是哪份。

此外，心跳里的 pid 是最后一个写入者的：启动器建好窗格后写一次，`rl watch once` 也会写，然后退出（`watch.py:219`、`:282`）。现在 llm-opt 那个观察者（pid 2886434）的心跳只有 `tab, at, pid, generation, page_seq, page_at`。

### 4.2 修法：项目记下自己用哪份 rl，所有入口在启动时转到它

**记录。** `research/state/rl` 是一行文本：项目选定的 `bin/rl` 的路径。纯文本是为了让 shell 包装脚本不靠 Python 就能读。它在 `research/state/` 下，被项目的 `.gitignore` 忽略，是状态文件，不是研究记录，不涉及 schema。

**谁写。** 只在明确的动作里写，平常的 hook 和命令只读：

- `rl start`：写成启动项目的那个 rl。
- `rl upgrade --use-this`（给现有的 `rl upgrade` 加一个选项）：写成执行这条命令的 rl。用户更新了插件、或者要在 dist 和安装版之间切换时用。
- 这两条命令**不转交**：由被直接调用的那份 rl 执行，迁移也由它做。否则从 A 切到 B 时，B 会先把命令转给 A，迁移就由 A 做了。
- 记录缺失或指向的东西不可用时，项目里第一个**会写记录的**命令把自己的 rl 写进去；`--read-only` 的调用从不写它（只读调用连锁文件都不建，`cli.py:35`）。只有这时才自动写；之后两个宿主的 hook 都不会改它，Claude 和 Codex 的版本不同也不会来回改写。
- 指向的必须是一个插件的 `bin/rl`：可执行，并且按包装脚本自己找包的规则（`plugin/bin/rl:19-23`：包装脚本上一级有 `pyproject.toml` 就是它，否则再上一级，源码 checkout 的 `plugin/bin/rl` 就是这种）能找到 `src/smooth_research/cli.py`。否则视为不可用，`rl status` 说明原因。

**谁读：`bin/rl` 在做任何事之前转交。** 在 `plugin/bin/rl` 的最前面，在检查或构建 Python 环境、解析版本相关的参数之前：

1. 找项目：直接用包装脚本里现有的 `find_project`（`plugin/bin/rl:80-96`）：`--project`，否则 `SMOOTH_RESEARCH_PROJECT`，否则先把 linked worktree 映射到主 checkout 里对应的目录，再向上找 `smooth-research.yaml`。先映射再找很重要：llm-opt 的 `smooth-research.yaml` 是提交了的，任务工作树里也有一份，先在工作树里找就会停在那里，给每个工作树各建一份选择。生成的 PATH 链接用同一段代码。找不到项目就不转交。
2. 读 `research/state/rl`。选定的 rl 可用、与自己的真实路径不同、并且不是同一份源码（比较两边的 `.build-id`，用 `same_source` 的规则；两边都是 `dev` 时只比路径）时，`exec` 到它，参数原样。exec 保留 stdin、stdout 和退出码，hook 的事件 JSON、状态栏的输入、`run ended` 的管道输入都没被读过。
3. 防止来回：转交前设 `SMOOTH_RESEARCH_FORWARDED_FROM=<自己的路径>`。到达的一方先读出它再立即 unset，所以子进程（比如 `sessions.exec_coordinator` 把 `os.environ` 传给宿主进程，`sessions.py:245`）不会继承。带着这个变量到达时不再转交第二次。
4. 选定的 rl 不可用时跑自己，输出照旧（`--json` 的输出不加杂文字），`rl status` 提示。

hook 也走这一步，所以 Claude 和 Codex 的 hook 都按选定那份代码的规则算待办、写 told。`hook --host codex` 的处理在同一份 `src` 里（`hooks.py` 不分宿主，宿主差别只在 `hosts/*` 的清单），转到 Claude 构建的 rl 也能处理。hook 的项目按进程的环境和当前目录找；插件打开的会话的 tab 环境里有 `SMOOTH_RESEARCH_PROJECT`。事件里的 `cwd` 和进程当前目录不同时，可能找不到项目，这时 hook 跑自己那份，仍然可用。

**Python 这边。** `launch.rl_command(project)` 返回项目选定的 rl（已经有 project 的调用方传进来：会话 tab 的环境、观察者的启动命令、状态栏、启动包和角色卡里的命令）。hook 输出的 `CLI: …` 也写选定的 rl。转交过来的进程知道自己是从哪份转来的；当这个来源和选定的 rl 不是同一份源码时，SessionStart 的输出加一句：“这个宿主的插件是 <来源>（build X），项目用的是 <选定>（build Y）；要改用这个宿主的版本，运行 `<来源> upgrade --use-this`”。是否切换由用户决定。

**观察者。**

- 心跳的身份只由常驻的 `rl watch run` 写：每拍写 `{pid, proc_start, build, rl, argv, pane, at}`，`proc_start` 取自 `/proc`。启动器只写另一个文件 `observer-launch.json`（`tab`、`pane`、`launched_at`）；`rl watch once` 把页面的新鲜度写进 `page.json`。三个文件各有一个写入者，不会互相覆盖字段。`alive()` 只看常驻观察者的心跳；`start()` 在最近两分钟内已经启动过、还没等到心跳时不再启动第二个。
- 跟上选定的 rl：每拍结束时比较“选定的 rl 及其当前 `.build-id`”和自己启动时的 rl、build。连续两拍不同，就打印一行，`os.execv(选定的 rl, [选定的 rl] + 原来的参数)`，参数里的 `--project` 保留。exec 失败就继续跑旧代码并打印原因。dist 重建（同一路径，build-id 变了）和换了一份代码（路径变了）都走这一条。

**`rl resume` 替换跟不上的观察者。** 只在不一致超过两拍时动手，而且要能确认对象：

- 新式心跳：pid 和 `proc_start` 与 `/proc` 一致，命令行是本项目的 `rl watch run`（现有的 `_an_rl_watcher`、`_of_project`），并且进程环境里的 `SMOOTH_RESEARCH_BUILD`（`/proc/<pid>/environ`，包装脚本在 exec 时设的）仍不是选定的那份。只看命令行不够：dist 原地重建后再 exec，命令行、pid 和启动时间都不变；环境里的 build 会变，所以已经自己跟上的观察者不会被误杀。
- 旧式心跳（没有 build，比如 llm-opt 现在那个）：按心跳里的 pid 检查；pid 不对（例如被 `watch once` 覆盖过）时，在 `/proc` 里找本项目的 `rl watch run`。恰好找到一个就是它；找到零个就当作没有观察者；多于一个就不动手，`rl resume` 输出要手动结束的 pid。
- 确认后发 SIGTERM，最多等 10 秒确认它退出，再用选定的 rl 启动新的观察者（原窗格还在就用原窗格），记下启动。下一次 `rl resume` 或 `rl status` 若还没有新观察者的心跳，就报告出来。替换失败不影响 `rl resume` 的其他工作，也不影响各命令自己的交接通知。

不加 `rl watch restart`：观察者会自己跟上，旧观察者由 `rl resume` 替换一次就够了（原则 5）。

### 4.3 上线时第一个入口还是旧代码

旧的副本里没有转交这一步，所以上线时要把每个入口换一次。整个切换不要求关掉任何会话，也不打断正在工作的 agent：

- 找一个安静的时刻做：`rl status` 和 herdr 里没有会话处在 working（空闲的会话可以开着）。有会话在工作就等它这一回合结束，不关它。
- 按顺序：重建 dist；用新版本运行一次 `rl setup --link`（新的链接脚本先按上面的规则找项目和选定的 rl，找不到再用已安装的插件）；升版本号后 Claude 和 Codex 各自更新插件（Claude 的 marketplace 是 dist 目录，版本号不变时缓存不会刷新）；最后在 llm-opt 里用 dist 的 rl 执行 `rl upgrade --use-this`，它写下选择并迁移到 schema 7。
- 之后，tab 环境里记着 dist 路径的会话，下一条命令就跑新代码（dist 是原地重建的）。记着旧缓存路径的会话（llm-opt 里的 Codex 评审者），若那个旧目录还在，下一次写入会得到旧代码自己的“项目由更新的插件写过，只读”的报错，不会写错。协调者在它们空闲时关掉，`rl resume` 再按有没有工作重开，重开后用选定的 rl。
- 在安静时刻之外切换的残余风险：一个已经过了打开数据库这一步的 schema 6 进程（例如正在跑的 `rl task test`，或在临时 checkout 里跑 done check 的 prep 交付），还会按旧规则写一次。这些写入在 schema 7 下仍是格式正确的记录（schema 7 只加可选键），只是带着旧规则的语义：测试期间工作树被改的问题（008）在旧代码里本来就有；验收中的任务由迁移的 revision 围栏挡住（1.5）。这是一次性的切换，用安静时刻来避开，不为它另造机制。

### 4.4 局限

- Claude 和 Codex 的插件不是同一份源码时，两边都跑选定的那份；没被选定的那份只有包装脚本在起作用。这正是想要的结果。
- 不在插件打开的会话里、又在项目目录之外调用 hook，可能找不到项目，那次 hook 跑自己那份。

### 4.5 原则 5

防的损失：观察者、Codex 评审者和 Claude 会话按不同版本的规则工作（reviews_per_round），用户只能手动 kill 再重启；旧副本碰到新 schema 的项目会写不进去。一个状态文件、包装脚本开头的一次 exec、`rl upgrade` 的一个选项，就能让所有入口跑同一份代码。哪份代码是对的，插件判断不了（同一版本号下内容可能不同），所以切换交给用户的明确动作，不自动选。

### 4.6 实现时的调整（2026-11-30）

- **不转交的命令**：除了 `start` 和 `upgrade --use-this`，`init` 和 `setup` 也不转交。`init` 时还没有项目；`setup` 重建的是被调用的那份插件自己的环境、写的是它自己的链接，转交没有意义。命令词按跳过全局选项（`--project X`、`--as X`、`--json` 等）后的第一个词判断。
- **来源怎么交给 CLI**：包装脚本读出 `SMOOTH_RESEARCH_FORWARDED_FROM` 后立即 unset，再导出 `SMOOTH_RESEARCH_ARRIVED_FROM` 给 Python；`cli.main` 一开始就把它从 `os.environ` 里取走（`launch.take_arrived`），子进程都不会继承。
- **共用的找项目代码**：`option`、`flag`、`find_project`、`subcommand`、`forwardable`、`pinned_rl` 放在包装脚本里一段有标记的代码中，`rl setup --link` 写链接时把这一段原样复制进去，所以链接和包装脚本按同一套规则找项目和选定的 rl。链接在项目里直接 exec 选定的 rl（被选定的那份不会再转交给自己），找不到再用已安装的插件；`start`、`upgrade --use-this` 照旧走已安装的插件。
- **“第一个会写记录的命令”**：按 `--read-only` 会拒绝的那些命令算（`cli._writes`），在命令成功之后写；`rl status`、`rl show` 这类只读命令即使不加 `--read-only` 也不写。
- **`rl resume` 的“超过两拍”**：按选定记录和选定插件 `.build-id` 两个文件的修改时间算，距现在超过 `2 × beat_seconds + 30` 秒才替换新式心跳的观察者；旧式心跳（没有 build）的代码不会自己跟上，确认进程后直接替换。旧式心跳只有 `tab`，原窗格按 `pane list` 里该 tab 的窗格找。
- **心跳文件**：`watch once` 和 `beat()` 不再写 `observer.json`，所以 `rl watch once` 之后 `alive()` 为假（原来为真，测试相应改了）。`page.json` 由重画页面的那一步写，`run` 和 `once` 都经过它，但只写页面的两个字段。
- 测试在 `tests/test_pin.py`：包装脚本的测试用真实的 `plugin/bin/rl` 副本，每份的 Python 环境换成一个打印启动参数和环境的替身（放在 `bin/rl` 会 exec 的位置并标记 ready），不构建环境。

### 4.7 001、002、005、006 实现时的调整（2026-11-30）

- **open-findings 的名单**：不写 `about.findings`，新旧标记都从正文用 `RV-\d+#F\d+` 解析（新标记的正文本来就点名了 finding），少一个要写对的字段。
- **测试记录的 `mainline`**：每条本地或 job 测试结果都记下登记时的主线 tip；`merge_state` 只把 `mainline` 等于自己 `commit` 的记录当作“这个提交确实当过主线 tip”的证据。
- **002 的提醒**：截止提醒（已告知、超时）也走 `submit`，没被接收时同样写 `not taken up` 事件、不记 `reminded`，计入同一个 3 次上限；所以一个总不接收的会话，提醒也只键入 3 次。`rl status` 的会话部分单列一节 “not typed any more (typed and not taken up)”。
- **002 的计数单位**：问题类事项的 key 不含消息 id（`question:T-x:<to>`），同一任务上的新问题与旧问题同 key，停止键入后新问题也不再键入；hook 照样交出。这与 told 的既有语义一致，没有另加。
- **006**：引用关闭只在当前轮是设计评审时可用，被关的轮必须是同一任务、已结束（passed/closed）的设计评审轮；在同一事务里写两张 ticket，被关的 ticket 记 `finding.closed` 事件。评审者的启动包列出这些 finding 和 `--close` 的写法。
- **schema 7 的测试**：已在没有 git 的恢复项目里核对迁移和待办；在那里 `rl task accept` 因为找不到工作树而拒绝（记不下来），新流程的合并在有 git 的测试里覆盖。

## 5. 005/006 已满足的标记不再列为未完成

### 5.1 做法：显示时现算，不改记录

标记是写下的事实，按原则 2 不改写。新增 `flags.settled(tx, project, rec, f) -> str | None`：按记录的现状判断这条标记说的情况现在是否已被满足，满足就返回一句说明（由谁、何时、凭哪条记录，借自同 tree 提交时注明），否则返回 None。取不到 git 对象时返回 None，显示 `unknown from these records`。

现算的好处：不写新记录，升级后 llm-opt 现有的 T-0002、T-0006、T-0023 标记会直接按新规则显示。

### 5.2 规则（只覆盖已观察到的三种）

都用 1.2 的 `test_state`，按“现在的最近结果”判断，不和标记的时间比先后（job 的结果按执行端的结束时间记，CLI 的时间精确到秒，按时间先后比较不可靠）。

| code | 判为已满足的条件 | llm-opt 上的结果 |
|---|---|---|
| `done-check` | `test_state(任务现在的 delivered commit)` 是通过 | T-0002：5aaff796 上最近一次是 10:27 的通过 → 满足；T-0006：b40ea4a1 上最近一次是 14:27 的通过 → 满足 |
| `untested`（派发或交付时打的） | `test_state(标记里的提交)` 是通过。提交取 `about.commit`，旧标记从正文 `at <12 位 hex>` 解析 | T-0023：014bb3e5 上 23:05 通过 → 满足 |
| `untested`（验收时打的，`about.kind: merge`） | `merge_state` 是通过（1.3：只看主线上包含 M 的提交，M 上的失败优先） | 新标记，llm-opt 上还没有 |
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
- llm-opt 的 007（派发前检查实验的测试臂）和 009（验收后删除任务工作树）：新问题，不在本文范围。009 要和 1.3 的合并后补测一起考虑（补测要用原任务工作树）。

## 8. 测试与升级

### 8.1 测试

- 001：
  - 交付前已合主线并测过：验收直接合并，不打 `untested`，check lines 写 `same tree as <sha>, which passed`。
  - contained 交付：主线不动，不打标记。
  - 交付后主线动过：验收照样合并，打 `untested`（`about.commit` 是 M），出现 `merge-check` 待办；在任务工作树里 `rl task test` 通过后，标记判为已满足，待办消失。
  - `follow` 没能快进、主线随后又前进：工作树干净时按待办的说明 detach 到主线再测，待办结束；工作树有改动时待办列出文件、不建议 detach。
  - 修复分支（从 M 派生）上测试通过：合并之前不结束；合并之后，在主线又独立前进过的情况下，待办仍不结束；在合并后的主线提交上测过才结束。
  - 交付的提交通过、M 本身失败（同 tree）：`merge-failed`，不被交付上的通过盖过。
  - 已告知过的 `merge-check` 随后测试失败：变成 `merge-failed`；由别人记下的失败带 `wake` 送到验收人，观察者关闭时也能送到。每种状态下 `rl doctor` 都不报问题。
  - 结果选择：同 tree 的两个提交先通过后失败、设计修订变了但命令不变、job 的结果晚到。
  - `rl task test` 期间改动工作树（或 HEAD 变了）：不记录结果，输出说明；开始时就有改动照旧拒绝。
  - 验收不再调用任何测试命令（打桩确认），`--force` 参数已不存在。合并冲突时行为与现在相同。
  - 公共准备任务：有通过记录就自动验收（主线动过也合并并打 `untested`）；交付已记下、自动验收前进程被杀，协调者收到“接受或退回”的事项；记下 M 之后、主线移动前后被杀，`decider` 收到“验收没有完成”的事项；交付唤醒的人和事项的接收者相同（包括旧的委派式公共准备任务）。都在观察者关闭时检查接收者。
  - execute 交付时没有测试记录，打 `untested`；prep 交付时没有 done check 通过记录，打 `done-check`。
  - 中断恢复：主线移动之后、记录之前被杀，再次 `accept` 按 M 记 accepted，主线之后前进了也保留 M。
  - 旧记录：用 schema 6 样例造 `state: merging`（带一个未结束的 merge-test job，并有一个依赖它的任务）和 `delivered + merge_state: merging`（M 已在主线上）两种任务，观察者关闭。升级后 decider 收到事项；`rl task accept` 分别按新流程合并、按旧 M 记 accepted；之后旧 job 结束，记下结束、提交者收到运行结束的事项、主线不动；依赖任务照常被交接；新流程验收之后在计算端按旧候选分支取提交仍然可行（分支在旧 attempt 结束前保留）。
  - 正在运行的旧进程：让一个 schema 6 的 local 验收停在记下候选之后，迁移，再放它走成功和失败两条路：主线不动、任务状态不被改写、依赖任务的交接照常。
  - `rl run register --purpose merge-test`：旧请求 id 重发返回原结果，新登记被拒绝；用真实命令行检查。
  - 子模块提示：带本地子模块（`file://`，测试里用 `-c protocol.file.allow=always`）的仓库，claim 后的输出有初始化提示，命令不访问网络。
  - `run_check` 的合流顺序：先往 stderr 写、再往 stdout 写，末尾是 stdout 的最后一行。
  - 只恢复记录、没有 git 对象的快照：`rl show`、`rl task check` 和展开的 inbox 都能输出，依赖 git 的行各自写 `unknown from these records`，其余事实照常。
- 002：用 tests 里现有的 `FakeHerdr`（`tests/test_watch.py`）让 `submit` 返回 unconfirmed：不写 told，写带完整 key 的事件；观察者重发；第三次之后不再键入，`rl status` 报告；此时 Stop hook 仍把事项交给 agent；同一任务新的一次交付会被键入；被停止键入的事项不挡住同一会话其他事项的截止提醒。
- 003：手动、交付时自动、中断后补完三种验收的显示，以及旧的 `merged at` 摘要的中性显示；验收人与持有人不同时两者都显示；`mainline` 行的各种情况。
- 004（用真实的包装脚本，不只打桩 exec）：
  - 两份构建不同的 `bin/rl` 轮流作为 Claude 和 Codex 的 hook 入口：记录不变，两边都跑选定的那份；同一源码、不同宿主打包的两份不转交。
  - 旧的 PATH 链接和新的链接：新链接在项目里转到选定的 rl。
  - `--project` 在子命令前和子命令后两种位置；管道输入的 `run ended` 和状态栏；hook 的事件 JSON 原样送到、只读一次；退出码和 stdout 原样。
  - 转交过的进程再启动一个子 rl（选定的 rl 在此期间变了）：子进程能正常转交，说明防循环的变量没有被继承。
  - 选定的 rl 不可用、不是插件布局、两边都是 `dev`：跑自己，`--json` 输出不受影响。
  - 只有 `rl start`、`rl upgrade --use-this` 和“记录缺失时第一个会写记录的命令”会写记录；`--read-only` 作为第一个调用时记录仍不存在。
  - 已选定 A，用 B 执行 `rl upgrade --use-this`：命令不被转交，迁移由 B 做，记录变成 B。
  - 任务工作树里（`smooth-research.yaml` 被提交、没有 `SMOOTH_RESEARCH_PROJECT`）调用：找到的是主 checkout，跑项目选定的那份，工作树里不出现第二份记录（扩展 `tests/test_setup.py:144` 的工作树测试）。
  - 观察者：两种启动方式（herdr 窗格、在项目外带 `--project` 前台运行）都能在选定的 rl 变了之后 exec 并保留 `--project`；exec 失败时继续跑；`start → once → resume` 在同一新鲜期内，resume 找到的是常驻观察者；旧式心跳（llm-opt 现在的形状）、pid 被 once 覆盖、窗格已被回收；dist 原地重建后：旧 build 还在跑的观察者被替换，已经 exec 过、还没写下一次心跳的观察者不被替换；替换失败时各命令的交接通知照常。
- 005：用 llm-opt 三个任务的形状造记录，覆盖表 5.2 的每一行，包括只能从正文解析的旧标记；`rl show RUN-0101` 的注明。
- 006：RV-a 结束时留下 open finding，RV-b 用 `{"ref": "RV-a#Fn"}` 关闭后，两张 ticket 都有记录，`review_flags` 不再打 `open-findings`，旧标记判为满足；引用别的任务、未结束的轮或从结论评审里关闭，都被拒绝。

### 8.2 schema 7

记录格式变了：标记多了 `about`，finding 多了 `closed_in`，`merge_state: merging` 在新流程里的含义（主线正在移动，不再有测试 job）也和旧流程不同，旧 CLI 看到新写的这种记录会按旧规则判断。按 AGENTS.md 第 4 条：

- `SCHEMA_VERSION` 升到 7，走现有的备份和迁移路径（`upgrade.py:118` 起）。迁移只做一件事：把每个 `merge_state: merging` 任务的 `revision` 加一，挡住还在运行的旧验收进程（1.5），并记事件说明。可选键缺省即可，旧的验收中记录在第一次使用时按 1.5 处理。
- 新的 `Store.write` 在拿到写锁之后再查一次 schema 版本（`store.py:396` 起现在只在加锁前看缓存）。
- 现有的 schema 6 冻结样例保持不变，新增一份 schema 7 样例（`tests/test_upgrade.py:55` 要求）。
- 验证：旧 CLI 能读升级后的项目、但不写（`store.py:396` 起的检查）；旧的 merge-test attempt 能记下实际结束；旧登记请求重发仍然幂等。

### 8.3 发布

- AGENTS.md 原则 2 最后一条改为“例外由用户逐条决定，并写进设计文档的决定记录。目前没有。”，与第 1 节的代码同一个提交。
- 角色卡（研究者：交付前合主线、测试、初始化子模块；科学家和协调者：合并后补测）、`workflow.md`、`SKILL.md` 里讲验收的部分一起改。
- 改完重新构建 dist，插件版本升一个次版本号（schema 变了）。
- 按 4.3 在安静时刻把每个入口换一次：重建 dist；`rl setup --link`；Claude 和 Codex 各自更新插件；llm-opt 在 dist 下执行 `rl upgrade --use-this`；记着旧路径的会话在空闲时关掉重开。之后 `rl resume` 会替换现在那个旧观察者。

## 9. 待用户决定（llm-opt 本地的事，插件不动）

1. ~~llm-opt 的子模块 URL~~：11-30 再查时，共享配置里指向 T-0023 工作树的那条 URL 已被去掉，初始化时会用 `.gitmodules` 里的地址。不再需要决定。
2. **llm-opt 的三个残留 checkout（约 15 GB）。** llm-opt 的 010 记下了它们，绕过办法写的是确认没有进行中的验收后删除，但 11-30 再查时它们还在。新流程不再建临时 checkout，也就没有自动清理。要清理就手动执行一次 `git worktree remove --force` + `rm -rf` + `git worktree prune`。要现在做吗？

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

第二轮：`reports/DOING/code_review/gpt-6.2-astra_e4de491_recheck_261130-0302.md`，结论 request changes。第一轮的处理大多确认有效。

| 发现 | 处理 |
|---|---|
| High：Claude 和 Codex 的 hook 在 llm-opt 里已经是不同源码，由 hook 写记录会来回改写；`hook` 子命令不转交，旧宿主仍按旧规则算待办 | 修。记录只由 `rl start`、`rl upgrade --use-this` 和“记录缺失时的第一个 rl”写；hook 也转交（4.2） |
| High：旧的 PATH 入口没有转交代码；包装脚本在导入 Python 之前就检查和构建环境；防循环变量会被子进程继承 | 修。转交放在 `bin/rl` 最前面；上线时把每个入口换一次（4.3）；变量到达即 unset |
| High：llm-opt 现在的观察者心跳没有 `proc_start`，按设计无法替换；exec 后 pid 不变，可能误杀已跟上的观察者；心跳多个写入者 | 修。旧式心跳走 `/proc` 查找分支；按命令行里的 rl 路径判断是否已跟上；三个文件各一个写入者；exec 保留 `--project`（4.2） |
| High：新流程记下 M 之后、主线移动之前被杀，公共准备任务没人负责；唤醒的人和事项接收者不一致 | 修。所有 `merge_state: merging` 用同一条规则给 `decider` 事项；先认已落到主线的 M；交付唤醒 `decider`（1.3） |
| High：修复分支上的通过会结束 `merge-check`；“任意同 tree 通过”会把 M 上的失败盖过；别人记下的失败送不到；`rl task test` 在活动工作树里跑（llm-opt 008） | 修。只看主线上包含 M 的提交，M 按 `test_state`；失败带 `wake`；`test_state` 先看本提交；`rl task test` 结束时复查 HEAD 和改动，变了就不记录（1.2、1.3） |
| High：正在运行的 schema 6 验收会在升级后写入 | 修。迁移把验收中任务的 revision 加一作为围栏；新 `Store.write` 在锁内查版本（1.5、8.2） |
| 其余：旧 attempt 还需要候选分支；`--purpose merge-test` 的解析与查重顺序；已结束的旧 merge-test 没有完成事项；停止键入的事项挡住截止提醒；`submit` 的超时；旧摘要分不出自动验收；交付时打的 `untested` 的满足规则；只恢复记录的快照在 `verify.task_lines` 就失败 | 修（1.4、1.5、2.2、3、5.2、3 末段） |

第三轮（本评审点的最后一轮）：`reports/DOING/code_review/gpt-6.2-astra_83e77ce_recheck_261130-0314.md`，结论 request changes。确认公共准备任务两个中断窗口、M 上失败的优先、旧验收的围栏都已解决。剩下的五条都修了；按“每个评审点最多三轮”，不再复审，留到实现后的代码评审里验证。

| 发现 | 处理 |
|---|---|
| High：转交会截走切换选择的那条命令，迁移由旧的那份做；只读调用会创建选择；插件布局的校验会拒绝源码 checkout 的 `plugin/bin/rl` | 修。`rl start` 和 `rl upgrade --use-this` 不转交；只读调用从不写选择；校验按包装脚本自己的找包规则（4.2） |
| High：llm-opt 的 `smooth-research.yaml` 是提交了的，“找不到才映射主 checkout”会给每个工作树各建一份选择 | 修。直接用包装脚本现有的 `find_project`（先映射再找）（4.2） |
| High：修复分支合进主线后，分支上之前的测试会被当作主线已测 | 修。之后的提交必须确实当过主线最新提交（其他任务的 `merge_commit`，或测试时记下的主线最新 SHA）（1.3） |
| High：上线要求关掉会话，正在工作的会话关不了；正在跑的 v6 测试和交付会在迁移后写入 | 修。切换不要求关会话，选安静时刻，旧路径的会话在空闲时重开；残余风险写明（4.3） |
| Medium：dist 原地重建后再 exec，命令行不变，按命令行判断会误杀已跟上的观察者 | 修。按 `/proc/<pid>/environ` 里的 `SMOOTH_RESEARCH_BUILD` 判断（4.2） |


## 12. 代码评审处理

第一轮：`reports/DOING/code_review/gpt-6.2-astra_186314d_261130-0511.md`（gpt-6.2-astra high），结论 request changes。

| 发现 | 处理 |
|---|---|
| 高：merge-failed 建议的 `git revert -m 1` 保留任务改动、删掉主线的工作 | 修。验收的合并提交第一父是交付、第二父是旧主线，改为 `-m 2`；快进得到的单父提交给出按范围 revert 的写法（`inbox.revert_command`） |
| 高：被拒的 `upgrade --use-this` 仍改写了选定的 rl | 修。在写锁之内、schema 复查之后写选定记录，事件没写成就恢复原来的文件内容 |
| 高：清理提示只列前 8 个结果文件 | 修。全部列出，并写总数 |
| 高：验收时按同 tree 推断通过、没打 untested 的合并，之后 M 本身失败不会通知验收人 | 修。没有标记时，若 M 本身有失败记录，`merge_state` 照样计算，给出 merge-failed、挡住清理提示 |
| 高：重新派发按旧的 `sealed_design` 判断测试 | 修。`test_state` 接受要封存的（命令、设计键） |
| 高：观察者替换可能认错项目（在 A 目录带 `--project B` 启动） | 修。按 CLI 的顺序判断进程的项目：参数里的 `--project`（相对进程目录）、环境变量、目录 |
| 高：跨轮关闭能关后开的轮的 finding、能改写已关闭的 finding | 修。只关比当前轮先开的、已结束的设计轮里仍 open 的 finding；事件只记这次真正关闭的 |
| 中：同一任务上的多个问题共用 key，次数被重复计算、挡住新问题的通知 | 修。问题和回答的 key 带消息 id；一次提交里同一 key 只计一次。升级后仍开着的问题会被当作新事项再通知一次 |
| 中：中断恢复丢了 contained 的判断 | 修。记合并提交时同时记 `merge_contained`（schema 7 的可选字段）；旧记录按提交的父提交判断 |
| 其他：status 重复计算 inbox、死代码、`tests/flow.py` 末尾空行 | 修。status 复用已算的事项；删 `inbox._with_flags`、`tasks.test_runs`、`sessions.stopped_typing` |

第二轮：`reports/DOING/code_review/gpt-6.2-astra_3413a0d_recheck_261130-0528.md`，结论 request changes。

| 发现 | 处理 |
|---|---|
| 高：主线已含交付（contained）而 tip 是别的合并时，仍建议 `revert -m 2` | 修。只在合并提交是验收做的（`merge_contained` 为假、第一父是交付）时给 revert；否则只给 `git log` 范围，说明没有可撤的合并 |
| 高：导入时主 checkout 与任务工作树内容不同（`copies`）的文件不在清理清单里 | 修。清单读 `copies`，列出任务那份的路径和摘要 |
| 高：选定 rl 的回滚在锁外、首次写入不加锁 | 修。回滚在写事务之内完成；`ensure_pin` 持写锁 |
| 高：`--project B` 启动的观察者在环境变量指向 A 时每拍读回 A | 修。`_fresh` 按已解析的项目根显式重读 |
| 高：无标记合并第一次失败不唤醒验收人；check lines 修好后仍显示旧失败 | 修。`before` 为空按“无需补测”处理，第一次失败也唤醒；`mainline_text` 一律用 `merge_state` |
| 高：改过目标的旧请求能关闭在新代码上提出的 finding | 修。只在当前轮的提交包含提出 finding 那次评审的提交时才能关闭，启动包按同样条件列出 |
| 中：后一个设计修订的测试能“满足”前一次派发的标记 | 修。派发标记记下命令和设计键，按它判断；没记的派发标记不判为满足 |
| 中：旧记录恢复时把形状相同的主线合并当成验收的合并 | 修。先看记下合并提交的 `task.merging` 事件，没有事件再看父提交 |
| 中：观察者测试读 `/proc` 有竞态；低：status 每个会话读一遍通知事件 | 修。子进程先报就绪再断言；通知计数一次读完 |

第三轮（最后一轮）：`reports/DOING/code_review/gpt-6.2-astra_a37b286_recheck_261130-0641.md`，结论 request changes。按每个评审点最多三轮，这轮处理后不再送审。

| 发现 | 处理 |
|---|---|
| 高：选定 rl 的写入与回滚还有窗口（事件之后的元数据写入失败；`rl start` 不加锁） | 部分修。`rl start` 写选定记录时也持写锁。不修：事件写入之后、同一事务的元数据更新失败才会出现的窗口，这种失败没有观察到，为它把写锁和提交改成可重入不值得（原则 5）；出现时 `rl status` 照样显示项目用的是哪份 rl，用户再跑一次 `upgrade --use-this` 即可 |
| 高：替换观察者时在原窗格只发 `<rl> watch run`，窗格环境指向别的项目时会观察错项目；`--project` 重复时各处取值不一致 | 修。替换和启动都发 `--project <根目录>`；包装脚本、进程匹配都按 CLI 的规则取最后一个 `--project` |
| 高：同一提交上改了设计后，旧设计的评审能关闭新设计上提出的 finding | 修。同一提交时还要求设计键相同 |
| 高：修改提交（amend）之后，撤回或附条件关闭被祖先检查拒绝 | 修。只有 `fixed` 要求当前目标包含 finding 被提出时的提交；`withdrawn`、`constrained` 是评审者的判断，照记 |
| 中：schema 6 的派发标记（没有 `about`）仍可能被别的命令的测试判为满足 | 修。旧标记从正文读出命令，只认这个命令的通过；并改正了回归测试（重新派发第 3 版、确认它的测试通过之后再看旧标记） |
| 中：恢复 schema 6 的验收时按父提交猜测，可能虚构主线移动和补测 | 修。恢复按 `merge_contained`，再按 `task.merging` 事件判断；都没有时（旧记录）不打 untested，输出说明记录说不清这次验收是否移动过主线 |
| 中：失败的提示和待办里的撤回建议不一致 | 修。`acceptance_made_merge` 一处判断，命令、待办和 `rl task test` 的输出都按它；记录说不清时提示先看再撤 |
| 低：观察者测试留下子进程 | 修。改为一个自己报就绪的子进程，结束时 kill 并 wait |
