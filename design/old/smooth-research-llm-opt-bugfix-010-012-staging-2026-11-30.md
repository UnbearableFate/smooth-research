# Smooth Research：llm-opt 问题记录 010–012、远程代码暂存（snapshot → detached worktree）、观察者职责与插件问题记录的修改设计

2026-11-30 · 第四稿（按三轮评审修订：`reports/DOING/code_review/gpt-6.2-astra_f2fb265_261130-1253.md`、`gpt-6.2-astra_bd7f764_recheck_261130-1308.md`、`gpt-6.2-astra_1d4a1b1_recheck_261130-1321.md`；第 10 节逐条列出处理），已实现（第 11 节列出实现中的调整，10.4–10.9 节是代码评审的处理，10.9 列出未处理的问题）

来源：

- `/home/yu/workspace/llm-opt/docs/bug-report/` 的 010–012（001–009 已由 `design/old/smooth-research-llm-opt-bugfix-2026-11-30.md` 与 `smooth-research-preflight-worktree-cleanup-2026-11-30.md` 处理）。
- 用户 2026-11-30 在 llm-opt 协调者会话里提出的问题：本地 + Miyabi 的方式“总会产生大量 snapshot”；任务已经用 worktree 隔离，为什么还要 snapshot。用户选定：远程用 `git worktree add --detach` 代替 `git archive` 快照，只读、用完即删、子模块单独处理（第 4 节）。
- 用户同日要求梳理“观察者该做而没做的事”，选定三项：用量上限停摆的识别与恢复、主机健康提醒、该清理未清理的提醒（第 5 节）。
- 用户同日要求把 llm-opt 的“插件问题记录”规则变成插件对每个角色的规则：运行时发现由插件引起的错误，记到项目的 `docs/bug-reports/` 下（第 6 节）。

按 AGENTS.md 第 4 条，本文是事前参考，实现时按实际情况调整并回写。代码位置以 c109a6d 为准。

## 0. 结论一览

| # | 根因（已核实） | 修法 | 主要位置 |
|---|---|---|---|
| 010 | 旧验收流程的 `sr-accept-*` 临时 checkout，中断后残留 | 新流程不再建临时 checkout，不改代码；升级说明给出检查过的手动清理 | — |
| 011 | ① 存储锁读者优先，写者饥饿 60 秒后 `LOCKED`；② `wake` 在外部动作之后的记账写入失败时整条报失败，与实际不符 | ① 闸门锁让写者优先，一个总截止；读锁内不做合并检查的 git 探测；② 外部动作至多一次，之后的记账写入在预算内重试，按实际到达的阶段报告；③ 观察者为“有工作事项、无会话、未送达”的收件人打开会话；报告事项不触发打开或键入 | `store`、`sessions`、`launch.start_agent`、`inbox`、`watch`、`cli.resume` |
| 012 | ① 截止时间在登记时写死；② `job-overdue` 包括 queued/prepared；③ `handled` 只设 `handled_at`，对超时无效，却会藏掉之后的“作业结束”；④ 作业包装忽略了记结束失败；`--source` 的缺省值覆盖文件里的来源 | attempt 加稳定的 `minutes`、`started_at`、`disposed_at`（schema 8）；第一次被采纳的 running 起算；只有 running/unknown 判超时；`handled` 对未结束的是顺延，对已结束的是处置；结束观察先在执行处存成文件再送达 | `runs`、`inbox.jobs`、`tasks.cleanup_waits`、`compute`、`cli`、`upgrade` |
| 暂存 | `git archive` 解到 `<ws>/snapshots/<sha>/`，从不删除，不含子模块 | detached worktree `<ws>/src/<sha>`（含子模块）；暂存中标记、就绪标记、身份与权限校验；作业自己登记并释放占用，删除在锁下只删无人占用的就绪暂存；共享文件系统不推送；共享文件系统上的测试作业在任务工作树里跑并做首尾校验，校验不过不计入提交 | `compute`、`runs.register`、`tasks.test`、`project`、workflow.md |
| 观察者 | 用量上限停住、磁盘将满、合并后的 worktree 与暂存，没人报告 | ① pane 显示上限才算停住，恢复后对仍未处理的工作事项提醒一次；② 本机磁盘报告（负载只显示）；③ 可清理的 worktree 与暂存只报告。观察结果放在独立的状态文件 | `watch`、`launch`、`usage`、`cli.status_lines`、`page` |
| 问题记录 | 规则只在 llm-opt 的约束文件里 | 共用角色卡一条；pack 头部给出目录（已有单数目录就用它）与构建；CLI、钩子的未处理异常给提示 | `cards`、`pack`、`cli.main`、`hooks` |

**记录格式：升 schema 8。** attempt 的 `resource` 加 `layout`、测试记录加 `source_check`，这些都改变旧 CLI 对记录的理解，即使字段名不变。旧 CLI 读到 schema 8 会只读不写（已有的写者门槛），所以必须升版本。新增与改变：

- `Attempt.minutes`（预计时长，分钟，可空）、`Attempt.started_at`（第一次被采纳的 running 观察的时间，可空）、`Attempt.disposed_at` 与 `Attempt.disposed_of`（已结束 attempt 的处置时间，以及被处置的那条结束观察的 record id）。
- `Attempt.resource` 的 JSON 值加 `layout`（`snapshot` | `worktree` | `task-worktree` | `checkout`）与 `source`（代码所在路径）。
- `Task.tests[]` 的条目加 `source_check`（`ok` | `mismatch: ...` | `unverified`，旧条目没有即“未校验”）。
- 迁移 7 → 8（`upgrade.MIGRATIONS`，在已有的写锁下先备份再迁移）：`minutes` 由 `expected_end − created_at` 回填（没有 `expected_end` 的为空）；`started_at` 取该 attempt 的观察记录里第一条被采纳（effect 为 applied 或 correction）的 running 观察的 `observed_at`，找不到为空（是否平移不看 `started_at`，见 3.2 第 2 条，所以找不到不会造成错误平移）；已结束且 `handled_at` 严格晚于 `closed_at`（不同秒）的，或同一秒而 `run.handled` 事件在记结束的事件之后的，填 `disposed_at = handled_at`、`disposed_of = last_record_id`，无法判断的留空（事项会再出现一次，无害）；`resource` 缺 `layout` 的填 `snapshot`（有 `snapshot` 键）或 `checkout`（本机资源）；测试条目不回填 `source_check`。
- 冻结：已有的 schema 5/6/7 样例保留，并随本次发布冻结 schema 8 样例（`tests/test_upgrade.py` 要求最新格式有样例）。新增迁移测试：升级前有一个 queued 的重试 attempt、一个结束前被 handled 的 attempt、一个旧的结果与 `snapshots/<sha>` 路径；升级后旧 CLI 只能读不能写。
- 不进数据库的：观察者的用量上限与主机健康观察写在独立的 `research/state/observer-limits.json` 与 `research/state/health.json`，各带自己的时间戳；闸门锁是新的锁文件。
- `docs/configuration.md` 第 374 行“现在的格式是 6”改为 8，并写上 7 → 8 的迁移。

## 1. 010 验收临时 checkout 残留

- 现在的验收用 `git merge-tree` 与 `commit-tree`（`gitops.py:181–201`），不建临时 checkout；`sr-accept/` 前缀只剩合并候选分支。llm-opt 的 3 个遗留目录已由协调者检查后手动删除。“进程被杀导致残留”是问题记录作者的推断。
- 不改代码，不做 doctor 检查（用户决定）。升级说明写一段：旧项目若 `git worktree list` 中仍有 `*/sr-accept-*/co`，先确认没有正在进行的验收（`rl status` 没有 merging 中的任务）、目录里没有要保留的东西，再 `git worktree remove --force <p>`，必要时删目录并 `git worktree prune`。

## 2. 011 通知因存储锁失败

### 2.1 核实

- `store._lock`（`store.py:342` 起）：读写都用 `flock(..., LOCK_NB)` 每 50 ms 轮询，`LOCK_TIMEOUT_S = 60`。读者拿 `LOCK_SH` 不受等待中的写者影响；多个会话、观察者、hook 交替读时，写者可能 60 秒内一次也拿不到 `LOCK_EX`。
- 读锁内的耗时操作：`inbox.merge_check` 经 `tasks.merge_state` 调 git（`gitops.contains` 等）；`rl status` 里的 `flags.settled` 走同样的测试判定；pack 在锁内解析 worktree 路径。
- `wake` 的步骤：`open_session` 先写会话记录并记 `session.opened` 事件（在开 pane **之前**），再 `launch.start_agent` 开 pane（其中回答文件夹信任时还写一条 `session.trusted` 事件），再写 pane 绑定，再键入第一条提示；`type_items` 先 `herdr.submit`，再写 `last_prompt_at` 与 told。外部动作之后的任一写入遇到 `LOCKED`，`wake` 走 `except RLError` 报 `could not notify`。
- llm-opt 的事件：RV-0034 于 03:28:35 请求，`session.opened` 03:28:43，第一个结论 03:31:09。会话确实开了并工作了；但 `session.opened` 写在开 pane 之前，所以事件和问题记录都无法确定是哪一笔写入失败。第 2.3 节按阶段处理所有可能。
- 同期 `rl run record --state ended` 失败（ATT-0321-1，问题记录 012 第 4–5 条）：锁超时之外，作业包装忽略了这条命令的非零退出。T-0024 用的是 agent 自己写的本机包装（L4），不经过 `rl compute steps`。

### 2.2 写者优先的锁

闸门锁文件 `research/state/write.gate`，与数据锁 `write.lock` 配合：

- 写者：轮询拿闸门 `LOCK_EX`，再轮询拿数据锁 `LOCK_EX`；写完先放数据锁再放闸门。
- 读者：轮询拿闸门 `LOCK_SH`，再轮询拿数据锁 `LOCK_SH`，随即放闸门。
- 一个总截止时间：闸门与数据锁合用 `LOCK_TIMEOUT_S`；超时报错照旧说明谁持有、什么也没写。异常或中断时 `finally` 关闭描述符即释放。
- 效果与界限：写者拿到闸门后，新读者排在它后面，它只等已经持有数据锁的读者读完。写者之间仍按 flock 竞争，不保证顺序，不承诺上界。
- 兼容：`--read-only` 不建闸门文件，只在存在时以只读方式打开并拿 `LOCK_SH`。仍在运行旧代码的进程（`rl upgrade --use-this` 只改变之后的调用，已在运行的观察者等进程要到下一次启动才换代码）不用闸门，与新进程之间回到旧行为，不会死锁。
- 读锁内不做合并检查的 git 探测。`merge_state`/`test_state` 用到的 git 事实只有两类是可变的或耗时的：主线 tip（可变）与 `contains(a, b)`、`tree_of(c)`（对给定的提交 id 不变）。做法是一个“git 事实表”：主线 tip 在进锁之前取一次；锁内 `gitops.contains`/`tree_of` 先查表（键是它们的提交 id 操作数），查不到就记下所需的操作数并返回 None（unknown）；出锁后把记下的操作数全部算出、写进表，再读一次。不变的事实缓存在进程内，最多三遍。入口：`rl status`（含 `flags.settled` 的合并分支，它调用的也是 `merge_state`）、`rl pack`、`rl inbox`、观察者每拍、钩子、研究页、交接。pack 的 worktree 路径解析等其他 git 调用先测持锁时间再定。测试断言“合并检查与合并标记的 git 探测不在锁内”，并覆盖历史主线 tip 上的测试与同一 tree 的测试。

### 2.3 外部动作至多一次，记账写入不丢，按阶段报告

- 外部动作（`start_agent` 开 pane、`herdr.submit` 键入）每次调用最多做一次，不重试整条 `wake`。
- 外部动作**之前**的写入失败：什么也没发生，返回 `could not notify X ...; remedy: rl session open X`。
- 外部动作**之后**的写入（`session.trusted` 事件、pane 绑定、`last_prompt_at`、told 与 notice 事件）：在一个通知预算内重试同一笔写入（共 90 秒，含第一次；重试时锁的等待缩短到预算剩余）；写入内容在第一次就定好，重试幂等；事件只在成功的那一次追加。`start_agent` 里 `session.trusted` 的写入失败不再让整次打开当作“could not open”。
- pane 绑定写不上时，键入第一条提示之前先确认这个 pane 上仍是本项目这个会话名的 agent（与 `launch.bound` 相同的身份判断，herdr 会重用 pane id），并照旧检查对话框；身份对不上就不键入，报告实际情况。之后 `sessions.live` 的 `rebind` 按名字找回。
- 预算用完时，按实际到达的阶段如实报告，命令本身照常成功（记录已提交，退出码 0）：
  - `X: its pane was started (<pane>) but the record of it could not be written; its first prompt was typed|not typed`；
  - `X: typed, not confirmed (<why>), and the record of it could not be written`；
  - `X: told (typed at HH:MM, confirmed) but the record of it could not be written; it may be told once more`。
- 通知未记下时，下一次命令或观察者可能再键入一次（通知只是指针）；`rebind` 在再次打开之前先找回同名的活 agent，不会开第二个 pane。

### 2.4 观察者打开没送到的会话（用户决定，AGENTS.md 原则 3 已改）

观察者每拍对满足全部条件的收件人调用与命令相同的 `sessions.open_session`：

1. 它有**工作事项**（第 2.5 节），其中至少一项未送达（不在它最近一个会话的 told 里）；
2. 先调用 `sessions.live`（它会结束 pane 已不在的打开记录），之后它没有打开的会话记录（含“正在启动”）、也没有同名的活 agent；
3. 最早那项未送达的工作事项已等了至少两拍；
4. 它不是被手动关闭的：最近一个会话的结束事件是 `rl session close`（`closed by hand`）时不打开，直到某条命令、`rl resume` 或 `rl session open` 再打开它。直接在 herdr 里关掉的 pane 记为 `its agent is gone`，与崩溃无法区分，按未关闭处理（第 8 节第 1 项）；要让观察者别再打开，用 `rl session close`（写进 SKILL.md 与 team.md）。从未有过会话的收件人（命令在开 pane 之前就失败）不受此条影响；
5. 收件人不是 user、协调者和建树者。

条件 2 的 `live`（会读锁、问 herdr、可能写）在事务之外做。`open_session` 的写事务里（与它已有的“已有打开记录则不开”的检查同一个事务）只用该事务比较：没有打开记录、最近一个会话记录仍是事务外看到的那一个、最近的结束不是手动关闭、仍有未送达的工作事项（按 key 重算）；任一不符就不开，下一拍重新从事务外开始。事件沿用 `session.opened`，摘要加 `by the observer (undelivered <item>)`。

不设每拍打开数的上限（原则 1）。打开失败的收件人记一行，观察者在内存里记下失败时间，10 分钟内不再试它，其他收件人照常处理。

仍然不做：认领或分配任务、关会话、换模型、清上下文、超时逐级上报、收尾合并。观察者是可选的：合并失败等事项照旧由命令交出、由 `rl status`、pack、inbox 与钩子呈现，观察者不是唯一途径。

要同步的文字：`watch.py` 模块说明第 10 行；`plugin/skills/smooth-research/SKILL.md:79–82`；`references/team.md:83–88`；`docs/configuration.md` 中观察者的描述；`tests/test_handoff.py:395` 与 `tests/test_watch.py:118` 的“观察者不打开”断言改为新条件。

### 2.5 工作事项与报告事项

`inbox.REPORT_TYPES = {"cleanup-worktree"}`（第 5.3 节）。报告事项出现在 `rl inbox`、pack 与 `rl status` 里，但：

- 不触发第 2.4 节的打开，`rl resume` 不为它打开会话（`cli.py:141–145`）；
- `wake` 不为它打开会话，也不键入它；观察者的键入与超时提醒（`watch.look`）只看工作事项；
- Stop 钩子不因它 block（只有报告事项时不拦）；UserPromptSubmit 照旧可以附上。

其余现有类型都是工作事项，行为不变。

## 3. 012 排队中的 attempt 被判超时，`handled` 清不掉，Stop 钩子反复拦截

### 3.1 核实

- `runs.register`（`runs.py:166`）：`expected_end = now + minutes`，登记时写死；Run 上只存第一次的 `minutes`，重试用自己的 `--minutes`。
- `inbox.jobs`（`inbox.py:563`）：`expected_end <= now` 且状态是 `queued/running/unknown/prepared` 就出 `job-overdue`，不看 `handled_at`；`handled_at` 只在 `job-ended` 一支被看，只要有就藏掉，不论设在结束之前还是之后（ATT-0321-1 在 04:14:46 被 handled、05:07:25 才有最后一次观察）。`tasks.cleanup_waits` 用同样的判断。
- Stop 钩子每个事项只交一次（按 `Item.key`）。13 个 attempt（循环开始时都是 prepared）先后过期，每个都是新事项。
- `cli.py:1131`：`handled` 的 `attempts` 按逗号拆分，帮助没写；其他列表参数也用逗号。
- `rl run record --observation @file` 时，`--source` 的缺省值 `local-shell` 覆盖文件里的 `source`（`cli.py:681–685`），按 record-id 重放一条非本机来源的观察会与先前的记录冲突。

### 3.2 修法

1. **稳定的时长。** 登记时 `Attempt.minutes = --minutes`（每个 attempt 自己的），`expected_end = created_at + minutes`（与现在相同）。之后所有截止时间都由 `minutes` 与一个起点算出，不由当前 `expected_end` 反推。
2. **从开始运行起算。** 一条 running 观察被**采纳**（`_project` 返回 `applied`，或一条更正把状态定为 running），且该 attempt 的观察记录里此前没有被采纳的 running 观察时：`started_at = 该观察的 observed_at`，`expected_end = started_at + minutes`；事件 `run.expected <ATT>: <旧> -> <新>`。是否平移看观察历史，不看 `started_at`，所以迁移时找不到起点的旧 attempt 不会被错误平移。陈旧、重复、冲突、unknown 的观察与更正为 ended 都不设起点；之前某条 running 观察被判为陈旧，不妨碍之后第一条被采纳的 running 起算。`minutes` 为空时没有截止时间，不判超时。
3. **只有 running 和 unknown 判超时。** `queued` 不判；`prepared` 不判，pack 与 `rl run show --active` 里标为“registered HH:MM, submission not recorded”。不加 24 小时排队提醒。
4. **`handled` 按状态区分。**
   - 已结束的 attempt：设 `disposed_at = now`、`disposed_of = last_record_id`（并照旧设 `handled_at`）。`job-ended` 与 `cleanup_waits`、第 4.5 节的清理都用同一个判断 `disposed(att) = (disposed_of == last_record_id) 或 结果已导入 或 被 task test --record 记过`。确认性的观察不改 `last_record_id`；一条更正撤回了那次结束（改回 running、再结束）时 `last_record_id` 变了，处置随之失效，新的结束重新成为事项。结束之前的 handled 不再藏掉结束后的事项。
   - 未结束的 attempt：“查过了，还在跑”：`expected_end = now + (--minutes 或 minutes)`，不改 `minutes`，不设 `handled_at`/`disposed_at`；事件 `run.handled ... still running, expected end moved to HH:MM`。
5. **超时事项的身份带截止时间。** `job-overdue` 的 `Item.extra["rev"] = expected_end`：顺延或起算后再次过期是新事项（钩子交一次），同一截止时间内无论查多少次都是同一个事项。
6. **结束一定记下。**
   - `compute._run_steps` 与 `_local_steps` 打印的运行步骤、以及 workflow.md 给 agent 自写包装的说明，统一为：作业结束时先在执行处写完整的观察 `<run_dir>/end.observation.json`（`attempt_id`、`record_id = end-<ATT>`、`source`、`observed_at` = 实际结束时间、`execution_state: ended`、`outcome`），再尝试送达：能运行 rl 的地方执行 `rl run record --observation @<file>`，失败重试 3 次（10、30、90 秒）；执行处没有 rl（远程）时，文件随取回步骤带回，由 agent 在本机送达。同一个文件、同一内容，重放只在暂时性失败时进行。
   - `rl run record`：`--source` 不再有缺省值；命令行与文件都没给时才用 `local-shell`；命令行显式给出的照旧覆盖文件。
7. **帮助文字。** `attempts` 的帮助写成 `comma-separated attempt ids (ATT-x,ATT-y)`。

## 4. 远程代码暂存：snapshot 改为 detached worktree

### 4.1 问题与核实

- `compute._sync_steps`（`compute.py:255` 起）：三种连接方式都用 `git archive` 把提交解到 `<ws>/snapshots/<sha>/`，`chmod -R a-w`，从不删除；不含子模块内容。
- `compute.tests: job`（login 模式强制）让每次测试都作为作业运行、每个被测提交暂存一份，这是“大量 snapshot”的主要来源。
- 暂存仍然需要：任务 worktree 本身可变，作业排队期间还会有新提交。detached worktree 仍检出每个提交的全部文件，空间的节省来自用完即删和同一提交共用。
- `connect: local` 是 `kind: remote` 的资源，只接受 `code: archive`，不推送；`compute.sync` 只对 `remote and code == "git"` 的资源推送（`compute.py:508`）。
- `compute.steps --attempt` 用 attempt 上的资源**名**按今天的配置重算位置，而 attempt 登记时已在 `resource` 里存了当时的 host、workspace、connect、code 与 `snapshot` 路径（`runs.py:165`）。

### 4.2 布局与可做的操作

布局在登记时决定并写进 `Attempt.resource.layout` 与 `source`（第 0 节）：

| 资源与情形 | layout | 代码来源 | 推送 | 删除 |
|---|---|---|---|---|
| 本机资源（`kind: local`） | `checkout` | 调用者的 checkout | 否 | 不涉及 |
| `connect: local`（共享文件系统），实验与非 HEAD 的测试 | `worktree` | 从本机项目仓库 `git -C <仓库顶> worktree add --detach` 到 `<ws>/src/<sha>` | 否（`code` 仍是 `archive`，意思是“从本机提交、不推送”；`compute.sync`、show、pack、steps 都不对它推送） | 第 4.5 节 |
| `connect: local`，测试作业且被测提交是任务工作树的 HEAD | `task-worktree` | 任务工作树本身（用户决定） | 否 | 不删 |
| `ssh`/`pi-env-mcp`，`code: git` | `worktree` | 主机上 `<ws>/repo.git` fetch 后建 detached worktree | 是（照旧） | 第 4.5 节 |
| `ssh`/`pi-env-mcp`，显式 `code: archive` | `snapshot` | 照旧 `git archive` 上传到 `<ws>/snapshots/<sha>`，不含子模块（保留现有提示），并建议改用 `code: git` | 否 | 只打印路径，由人确认后删 |
| schema 8 之前的 attempt | `snapshot`（迁移填入） | 记下的 `snapshot` 路径 | 照旧 | 只打印路径，由人确认后删 |

- attempt 的操作（`steps --attempt`、清理）以 `Attempt.resource` 为准。登记时没有 `--resource` 的 attempt，在打印步骤时按当前配置补，并照旧打印 `note: ... assumes <res>`；这种推定的位置只用于打印，删除是否进行由第 4.5 节脚本在主机上检查实际目录决定，推定不构成删除的依据。资源后来改名或删掉时，按记下的值操作，配置里找不到时报告并只打印路径。
- 新项目的默认：`rl init` 生成的配置里 ssh/pi-env 资源写 `code: git`，`compute.repository: github-private`（用户决定）。`github-private` 只决定缺少远程时创建什么样的仓库；已有的远程照旧使用，不检查可见性。
- 拉取失败时脚本失败退出，不改用别的来源。

### 4.3 暂存脚本（layout `worktree`）

`rl compute steps` 打印、由 agent 在主机上执行（rl 不连接资源）：

```sh
set -eu
ws=...; sha=...; att=...; repo=...       # repo: $ws/repo.git，或共享文件系统上项目仓库的顶层
src="$ws/src/$sha"; ready="$src.ready"; mark="$src.staging"; users="$src.users"
mkdir -p "$ws/src" "$ws/runs"
exec 9>"$ws/src/.stage.lock"; flock 9
check() {                                # 任何一步失败都让 check 失败；不靠空输出判断
  [ -d "$src" ] || return 1
  c1=$(git -C "$src" rev-parse --path-format=absolute --git-common-dir) || return 1
  c2=$(git -C "$repo" rev-parse --path-format=absolute --git-common-dir) || return 1
  [ "$c1" = "$c2" ] || return 1          # 是这个仓库登记的 worktree
  if git -C "$src" symbolic-ref -q HEAD >/dev/null; then return 1; fi   # 必须是 detached
  h=$(git -C "$src" rev-parse HEAD) || return 1; [ "$h" = "$sha" ] || return 1
  st=$(git -C "$src" status --porcelain --ignore-submodules=none --untracked-files=all) || return 1
  [ -z "$st" ] || return 1
  ss=$(git -C "$src" submodule status --recursive) || return 1
  if printf '%s\n' "$ss" | grep -q '^[-+U]'; then return 1; fi          # 子模块都已初始化、在登记的版本
  w=$(find "$src" ! -type l -perm /222 -print -quit) || return 1; [ -z "$w" ]   # 文件与目录对谁都不可写（符号链接不算）
}
if [ -e "$mark" ]; then                  # 本脚本或删除脚本中断留下的：这是 rl 的暂存
  if [ -d "$users" ]; then
    u=$(ls -A "$users") || { echo "cannot list $users: kept" >&2; exit 1; }
    [ -z "$u" ] || { echo "$src is marked in transition but used by $u: kept for inspection" >&2; exit 1; }
  fi
  [ -e "$src" ] && { chmod -R u+w "$src"; rm -rf "$src"; }
  git -C "$repo" worktree prune; rm -f "$ready" "$mark"
fi
if [ -e "$ready" ]; then
  check || { echo "staged source $src fails its check: kept for inspection" >&2; exit 1; }
else
  [ -e "$src" ] && { echo "$src exists but was not staged by rl (no marker): kept for inspection" >&2; exit 1; }
  : > "$mark"
  git -C "$repo" worktree add --detach "$src" "$sha"
  git -C "$src" submodule update --init --recursive
  chmod -R a-w "$src"
  check || { echo "staging $src did not pass its check: left marked for the next run to redo" >&2; exit 1; }
  : > "$ready"; rm -f "$mark"
fi
mkdir -p "$users"; : > "$users/$att"     # 这个 attempt 占用它；作业结束时自己释放（4.5）
echo "staged: $src"
```

- 标记都在 worktree 外面，不影响 `status`。没有标记的已有目录一律保留待查，不删除。符号链接作为 git 条目检出，`chmod -R` 不跟随它们，权限检查也跳过它们。
- 子模块的 URL 要在主机上可读；读不到时脚本失败，不回退到不含子模块的暂存。
- 作业包装在启动程序前再执行一次 `check`，不通过就以非零退出、不运行程序（agent 自己的作业失败，rl 不拒绝任何东西）。只读 + 暂存时与启动时的校验，就是实验运行的代码保证；不再为实验结果做首尾校验与归属（没有观察到运行中被改的损失，原则 5）。
- 共享文件系统上，这些暂存会出现在项目仓库的 `git worktree list` 里；第 5.3 节只看任务 worktree。

### 4.4 共享文件系统上的测试作业（layout `task-worktree`）

- 用户决定：被测提交是任务工作树的 HEAD 时，测试作业直接在任务工作树里跑。
- 作业包装在开始与结束（`trap ... EXIT`，含提前退出）各执行一次：`git rev-parse HEAD` 等于被测提交、`git status --porcelain --ignore-submodules=none` 为空，每一步检查 git 的退出状态；结果写 `<run_dir>/source_check.start` 与 `.end`（`ok` 或 `mismatch: <原因>`）。`run_dir` 在共享文件系统上，本机可读。
- `rl task test --record pass|fail --attempt ATT`：从该 attempt 记下的 `run_dir` 读这两个文件，写进测试条目的 `source_check`：两个都 `ok` 为 `ok`；任一 `mismatch` 为 `mismatch: ...`；缺失或无法读为 `unverified`。`mismatch` 的条目照常记下（测试确实跑了），但 `tasks._matching`（`test_state` 与 `merge_state` 共用的唯一选择入口）跳过它，不计入任何提交；`unverified` 计入并留标记 `source-unverified`，输出提示校验文件出现后再执行一次同一命令。同一 attempt 再次 `--record` 时：结果不同照旧拒绝；结果相同而存下的是 `unverified`、现在读到了校验文件，就把这条的 `source_check` 补上（`unverified` 是“还不知道”，补上不是改写事实），记事件 `task.test-source <ATT>: <结果>`，之后的判定随之改变；其余照旧返回已有记录。评审者的 pack（`pack.py:388`）列测试时标出 `source mismatch`/`unverified`。
- 局限写进 workflow.md：首尾校验只抽查两个时刻，中途改了又改回测不到；需要隔离的测试，或被测提交不是 HEAD 的，按第 4.3 节暂存（`layout: worktree`，`rl task test` 打印的步骤按此选择）。

### 4.5 占用与删除

- 占用：每个用暂存的 attempt 在暂存时写 `<src>.users/<ATT>`；没有 attempt 的 `steps --commit` 写 `manual-<时间>-<pid>`，并打印它的释放命令。作业包装的 `trap` 在作业结束时删掉自己的占用文件；只有使用者自己释放占用。
- 删除脚本（在执行时、锁下判断；任何检查失败都保留）：
  ```sh
  set -eu
  exec 9>"$ws/src/.stage.lock"; flock 9  # set -e：拿不到锁就退出，什么也不删
  if [ -e "$ready" ]; then mv "$ready" "$mark"   # 进入过渡状态；中断时留下 mark，下次暂存或删除接着做
  elif [ ! -e "$mark" ]; then echo "$src is not a stage rl made: nothing removed"; exit 0; fi
  if [ -d "$users" ]; then
    u=$(ls -A "$users") || { mv "$mark" "$ready"; echo "cannot list $users: $src kept" >&2; exit 1; }
    [ -z "$u" ] || { mv "$mark" "$ready"; echo "$src kept: used by $u"; exit 0; }
  fi
  [ -e "$src" ] && { chmod -R u+w "$src"; rm -rf "$src"; }
  git -C "$repo" worktree prune
  rm -rf "$users"; rm -f "$mark"; echo "removed $src"
  ```
  直接 `rm -rf` 加 `prune`，因为带已初始化子模块的 worktree 会被 `git worktree remove` 拒绝（llm-opt 11-30 实测）。打印出来的旧脚本过后执行也安全：判断在执行时做，新使用者已写了占用。
- 何时打印：`rl run import-result`、对已结束 attempt 的 `rl run handled`、`rl task test --record --attempt` 之后，若记录里该位置已没有未处置（第 3.2 节第 4 条的 `disposed`，且 `execution_state` 为 ended）的 attempt。
- 遗留占用：作业被硬杀时 `trap` 不执行。`rl compute steps --cleanup [<资源>]` 列出记录里所有可能可删的暂存，并对“记录显示已结束且已处置、但占用可能还在”的 attempt 打印单独的释放命令，注明“确认该作业已不在之后再执行”。`--cleanup` 是只读命令，加入 `cli.py:29–47` 的只读分类。
- layout `snapshot`（旧 attempt 与显式 archive）：没有占用文件，`--cleanup` 只打印路径与 `rm` 命令，提示人工确认没有作业在用。
- 清理的任何环节都不阻止开始作业或记录结果。

### 4.6 风险

- `repo.git` 是所有暂存的依赖：文档写明不要手动删或移动它；`git worktree prune` 只清已不存在的目录。
- `git gc` 不回收被 worktree HEAD 引用的提交。
- 只读源码目录妨碍写缓存：启动步骤设 `PYTHONDONTWRITEBYTECODE=1`；Python 环境在暂存之外。
- `flock` 在 NFS 上依赖客户端的锁支持（Linux 的 NFSv4 客户端支持）；不支持时脚本在 `flock` 处失败退出，不会无锁继续。
- 一个 workspace 只属于一个项目（沿用现规定）。

## 5. 观察者新增的三项职责

三项都遵守原则 3：观察者停了，研究照样推进，只是少了这些报告；②③ 只报告。观察结果写在独立文件里，各带自己的时间戳，不碰心跳：`watch once` 也可以写，但不因此显示为“观察者在运行”；`rl status` 与研究页按各自的时间戳判断新旧：用量上限的观察超过 3 拍、健康样本超过 `health_minutes` 加 2 拍即显示 unknown。

### 5.1 用量上限停住的会话

**观察到的损失。** RQ-0002 于 06:52:06 键入协调者 pane（`typed`），11:32 才被处理；用户回到会话时看到 “Your claude.ai usage limit has reset”。停顿真实存在、其间发生过用量上限，但上限从何时开始、11-29 夜里的 8 小时是否全由它造成，记录不能说明。停住期间 `rl status` 和研究页都没有说明。

**识别（pane 上看到才算）。** 对每个 `idle`/`done`/`unknown` 的打开会话，读一次 pane 底部（`herdr.read`）：

- 读取失败或为空：unknown，不改变已有判断。
- 底部若干行匹配 `launch.LIMITED[host]` 的上限文字（实现时从两个宿主的真实输出取样，含 “resets in …” 这类倒计时，它说明上限仍在）、且不匹配恢复文字（“has reset” 等）：判为停住。
- `blocked` 或 `working` 的会话不判。
- 宿主用量读数（`usage.hosts()`）只用来估计恢复时间：取该宿主所有剩余为 0 的窗口中最晚的 `resets_at`；pane 文字里能解析出时间的，取两者中较晚者。不用读数单独判定任何会话停住。

**记录。** `research/state/observer-limits.json`：`{name: {seen_since, resets_at, excerpt, reminded}}`。`seen_since` 是观察者第一次看到的时刻，显示为 “seen limited since”。

**报告。** `rl status` 一节 “stopped by a usage limit”：会话名、seen since、预计恢复、它手上的工作事项数；研究页顶部横幅。不出待办（停住的是协调者时只有用户看得到，`rl status` 与页面就是给用户的）。

**恢复后提醒一次。** 一次停住（episode）结束的判定：

- herdr 看到它重新 `working`：结束，不键入（已有人唤醒它）。
- pane 底部出现恢复文字，或再读时上限文字已不在：结束；若此时它 `idle`/`done`、有仍未处理的工作事项（含已 told、已 reminded 的），且没有对话框、不在用户对话的安静期内（`look` 已有的检查），键入一条提醒，每个 episode 一次。
- 预计恢复时间已过但 pane 仍显示上限文字且无恢复文字：只有一份比 `seen_since` 更新的实际读数（不是按 `resets_at` 推算的剩余）显示该宿主所有曾为 0 的窗口都已有余量时，视同结束并提醒一次，否则继续等。不周期性地键入去试探。

这条提醒走 `type_items` 的一个不计数的变体：未确认时写 `notice ... reminder after usage limit: not confirmed`，不写计数用的 `typed, not taken up` 事件，不影响 `TYPE_TRIES`（计数来自不可变的事件，不清零）。不往 working 或 blocked 的 pane 键入，不发与待办无关的 “continue”。

**原则 5。** 防的是停摆期间无人知道；只有观察者能做，停住的 agent 不会动，hook 也不会触发。

### 5.2 主机健康：磁盘报告，负载只显示

**观察到的损失。** T-0023 的 E-2 第一次运行因根分区 `/` 写满（ENOSPC）失败（RES-0103），而项目与输出路径在 NFS 上。同期 load 约 23（32 核，每核 0.72）；没有证据说明负载是命令变慢的原因。

**检查（只看本机）。** 每 `agents.health_minutes`（默认 5）分钟：

- 磁盘：`shutil.disk_usage` 检查 `/`、`$TMPDIR`（缺省 `/tmp`）、项目根、`worktrees_dir`、`research/state`、`research/artifacts` 所在的文件系统，按设备去重；路径不存在时取最近的已存在祖先；每个设备单独 try。
- 档位：按剩余空间与比例各算一个档（GB：低于 `disk_min_gb`（默认 20）、其 1/2、1/4 为 1/2/3 档；比例：低于 `disk_min_percent`（默认 5）、其 1/2、1/4 为 1/2/3 档），取两者中较高的档。所以只按比例跌破的大卷也会进入 1 档。
- 负载：记录 `os.getloadavg()` 与核数，只显示。

**报告。** `research/state/health.json` 存样本与各设备当前档位。`rl status` 与研究页一行 `host: disk ok | low: / 8 GB (2%) ...; load 23.4 / 32 cores (at HH:MM)`，两者读同一份样本。某设备进入更高的档时，观察者在协调者 idle 时键入一条提醒（每次进入新档一次，同 5.1 的不计数变体）；恢复到阈值以上后档位复位，再次跌破算新的一次。不出待办，不删文件，不停作业，不限制并发。

### 5.3 该清理而未清理的东西（只报告）

**观察到的损失。** llm-opt 到 11-30 累计 30 个任务 worktree，合并后一个都没删；这发生在验收输出与 doctor 加上清理提示（0.6.0）之前。远程暂存同理。

**本机 worktree。** 资格由结构化的事实判断：任务 `accepted`，worktree 目录存在，`tasks.cleanup_waits` 为空，且 `tasks._results_in` 返回的两个列表（从这个 worktree 读取的结果、可能从它读取的结果）都为空。满足时给验收人出报告事项 `cleanup-worktree T-x`（第 2.5 节），说明文字用 `worktree_hint` 的原文；验收人的会话已关时给协调者。有结果文件读自这个 worktree（含不确定的）时不出事项，由验收时已有的提示让验收人检查。目录删掉或出现保留理由时事项自然消失。不扩展到取消的任务；不提供 `rm -rf` 的兜底；时间长短不构成删除理由。

**远程暂存。** 观察者看不到远程目录，只在 `rl status` 列一节 “staged sources no attempt uses (by the records)”，附 `rl compute steps --cleanup <资源>`。

**原则 5。** 防的是 worktree 与暂存无限增长（用户两次指出）；“哪些可清理、目录还在”只有记录加本机文件系统知道。

### 5.4 要同步修改的文字

- `watch.py` 模块说明：打开没送到的会话、用量上限、主机健康、清理报告；写入的只有会话的 told/reminded/needs_decision、`session.opened` 与两个状态文件。
- `docs/configuration.md` 的 `agents`：`health_minutes`、`health.disk_min_gb`、`health.disk_min_percent`；观察者的描述。
- 协调者卡：`rl status` 里 usage limit、host、cleanup 几节是什么、怎么处理。

## 6. 新规则：各角色记录插件问题

### 6.1 来源与要防的损失

- 用户 2026-11-30 在 llm-opt 的 `docs/constraints.md:11` 为该项目定了规则：运行中遇到与插件有关的问题，在 `docs/bug-report/` 下新建一个问题文件（`NNN-<简短英文slug>.md`，编号顺延），写明现象、触发条件、相关记录 ID、影响、绕过办法；不改插件，记完照常工作。两天内协调者、scientist-H1、scientist-H1.8、researcher-T-0024 写了 12 份，本设计与上一份 bugfix 设计都以它们为输入；011 保留了确切的报错与手动恢复，可以和事件逐条对照。
- 规则只在 llm-opt 的约束文件里。用户决定把它变成插件对每个角色的规则，目录 `docs/bug-reports/`。

**原则 5。** 防的损失：插件问题的现象、触发条件和绕过办法随会话丢失。形式已是最短：角色卡里一条说明，不加记录类型、命令、待办或通知；“是不是插件引起的”交给角色判断。确定性的部分只有第 6.3 节的提示。

### 6.2 规则（`cards.COMMON`，六个角色都带）

- 运行中遇到看来是插件引起的错误（`rl` 的报错或 traceback、明显不对的拒绝或输出、钩子、观察者、通知与会话、合并与验收流程），在 pack 头部给出的目录（卡里不写死目录名）里新建一个文件 `NNN-<short-english-slug>.md`，NNN 取已有最大编号 + 1。先 `mkdir -p` 该目录，再用不覆盖的方式创建（`set -C; cat > file`）；文件已存在就换下一个编号。两个角色碰巧用了同一个编号也没关系，两份都保留；一份记录以完整文件名区分。
- 内容：标题行 `# NNN <标题>`；发现者与时间；现象（报错的类型和关键信息，去掉凭据、令牌、带密钥的 URL 和无关的私人内容）；触发条件；相关记录 ID（不知道写 unknown）；插件构建与出错的组件（CLI、钩子、观察者；pack 头部给出 CLI 的构建，观察者的构建见 `rl status`）；影响；绕过办法；建议（可选）。
- 不维护索引文件；目录本身就是索引。
- 写在主 checkout，不写在任务 worktree 里，不随任务分支提交。协调者提交其他文件时可以一并提交：`git add <该目录> && git commit -m ... -- <该目录>`；没人等这次提交。
- 写不了文件时（例如 Claude 评审者没有 Edit/Write 工具，或目录不可写），把同样的内容简要写进自己已有的输出（评审结论的 note、`rl reply`、阻塞说明），照常继续，不为此请求权限或等待。
- 不修改插件；记完照常工作，不等插件修好。研究代码自己的错误、插件按原则 2 正确拒绝的操作不算；拿不准就记。

### 6.3 让规则在需要时可用

1. **目录。** `cards.bug_reports_dir(root)`：项目里已有 `docs/bug-report/`（单数）而没有 `docs/bug-reports/` 时用前者（llm-opt 正是如此，它的约束文件与 pack 因此指向同一个目录），否则用 `docs/bug-reports/`。查找是尽力而为：文件系统出错时用 `docs/bug-reports/`，不让 pack 或错误提示因此失败。不加配置项。
2. **pack 头部。** `Plugin problems: <root>/<dir>/ (plugin build <build>; the rule is in your card).`，`<root>` 是主 checkout（`store.project.root`，在任务 worktree 里也是），`<build>` 是执行这条命令的 CLI 的构建（`upgrade.build()`）。不加 `rl --version`。
3. **CLI 的未处理异常。** `cli.main` 的外层接住 `RLError` 以外的 `Exception`（覆盖命令、通知与输出）：traceback 打到 stderr，再加一行 `unexpected error in smooth-research (build <build>); if the command wrote records before it, check them (rl show / rl status) before running it again; if this looks like a plugin problem, record it in <root>/<dir>/ (your role card says how)`。只用已经知道的项目根（`args.store` 已建好时），不为此重新打开存储或查找项目；不知道时写 “in the directory your pack head names, or in your next note”。构造提示本身出错时退回这句固定文字，原 traceback 照旧在前。退出码保持 1；参数错误（`SystemExit`，退出码 2）与 `RLError` 不变。提示是“看起来像”，不断言。
4. **钩子。** `rl hook` 的任何未处理异常（SessionStart、读 stdin、分派之前）在 `cli.main` 的同一外层被接住：输出一个合法的 `{"systemMessage": ...}`、退出码 0，不 block；找项目根失败也不影响这个输出。Stop 与 UserPromptSubmit 在 `hooks.py` 里自己接住的异常：`RLError`（存储忙、不在项目里等）照旧静默返回空对象；其他异常返回带提示的 `systemMessage`（项目根取自事件的 `cwd`，查找失败就省去），不 block。SessionStart 里记宿主会话 id 的步骤（`_note_host_session`）：`RLError` 照旧静默；其他异常不再吞掉，在照常的问候之后附一句提示。

### 6.4 不做的

- 不写进研究数据库，不在 `rl status`、待办或研究页里列出，不通知协调者。
- 不自动生成问题文件。

## 7. 测试计划

- 锁（2.2）：一个读者持有数据锁、一个写者拿到闸门后等待、一个晚到的读者：晚到的读者在写者之后才拿到锁；总截止对闸门与数据锁合计生效；持锁进程被中断后释放；`--read-only` 在没有闸门文件时照常读。合并检查的 git 探测在锁外（打桩断言调用时不持锁），第二次读里键对不上的按 unknown。
- 通知（2.3）：分别在外部动作之前、`session.trusted` 写入、pane 绑定、确认键入之后、未确认键入之后注入耗尽预算的 `LOCKED`：之前失败返回 `could not notify` 且没有 pane；其余各阶段不重复开 pane、不重复键入，输出说出实际到达的阶段，命令退出码 0；之后再 `wake` 时 `rebind` 找回同名 agent。
- 观察者打开（2.4、2.5）：未送达工作事项、无会话的评审者两拍后被打开；只有报告事项的收件人不被打开，`rl resume` 与命令的 `wake` 也不为它打开或键入，Stop 钩子不因它 block；pane 已不在但记录仍打开的收件人先被 `live` 结束再打开；`rl session close` 之后不打开，命令再打开、再被 herdr 直接关掉后可以打开；在打开的写事务里发现刚被手动关闭时不打开；协调者、建树者、user 不被打开；一个总失败的收件人不妨碍同拍另一个，10 分钟内不再试。
- 012（3.2）：登记 3 个 attempt（时长不同），只把第一个记 running：截止 = 开始 + 它自己的时长；之后 handled 顺延两次，截止 = now + 原时长（不累加）；prepared 与 queued 不出超时；先有一条陈旧的 running 观察、后有一条被采纳的，以后者起算；更正为 running 时起算；超时 → handled（未结束）→ 新截止再过期是钩子交付的新事项；running 时 handled → 结束且无结果 → `job-ended` 出现，`cleanup_waits` 也列出它；结束后 handled → 两处都消失；`--observation @file` 的来源不被缺省值覆盖，同一文件重放只记一次。
- 迁移（第 0 节）：schema 7 样例加一个 queued 的重试、一个 running 后又结束的（`started_at` 取 running 那次，不是结束）、一个 queued 后有 unknown 观察的（不设起点，之后真正的 running 起算）、一个结束前被 handled 的、一个结束后同一秒被 handled 的、一个旧结果与 `snapshots/<sha>` 路径；升级后各字段如设计回填；旧 CLI（schema 7）对升级后的项目只读不写；5/6/7/8 样例都通过。正常记录中：结束 → handled → 更正为 running → 结束，新的结束重新成为事项。
- 暂存（4.3、4.5）：bare 仓库（含嵌套子模块）与全新 workspace：执行两次（第二次只校验）；`worktree add` 之后中断（有 mark）再执行能恢复；无标记的已有目录（含无关文件、或同一提交的非 detached 克隆）保留并报错；就绪暂存里有可写文件（含只有组写位的）或改动时报错且不删；含符号链接的提交能暂存并通过校验；git 出错（损坏的索引）时 `check` 失败；有占用时删除脚本保留；占用目录不可列出时保留；拿不到锁时什么也不删；无占用时删除并 `prune`；在改名之后中断的删除，下一次删除或暂存都能接着完成；打印出来的旧删除脚本在新占用之后执行不删除；作业包装在 `check` 不过时不运行程序；`--cleanup` 只读、在 `--read-only` 下可用；旧 attempt 用记下的 `snapshots/<sha>`，配置改了 workspace 也不变；`connect: local` 的资源在 `compute sync`、show、pack、steps 中都不推送（打桩断言不调用 GitHub 创建与 push）。
- 测试作业（4.4）：`source_check.*` 为 mismatch 时测试条目记下但不计入 `test_state` 与 `merge_state`；缺失时计入并留 `source-unverified`，文件出现后再记一次补上 mismatch，判定（含合并检查）随之改变；评审者 pack 标出；被测提交不是 HEAD 时 `rl task test` 打印的是暂存步骤。
- 观察者 5.1：假的 pane 内容：两个宿主的上限文字被识别；对话中间引用的上限文字、“has reset”、读取失败不判；倒计时文字判为仍停住；两个窗口都为 0 时一个恢复不算恢复；恢复后对已 told 的未处理工作事项提醒一次，同一 episode 不再提醒；提醒未确认时不写计数事件；会话重新 working 时不键入；没有工作事项的 idle 会话不提醒。
- 观察者 5.2：阈值高于当前剩余时报告一次，进入更高档再报，恢复后复位，再跌破再报；只按比例跌破的大卷进入 1 档；不存在的路径取祖先；一个设备出错不影响其他；样本过期显示 unknown；`watch once` 写样本不让状态显示“观察者在运行”。
- 观察者 5.3：已合并、`cleanup_waits` 与 `_results_in` 都为空的任务给验收人 `cleanup-worktree`，不打开会话、不让 Stop 钩子拦；有结果读自该 worktree（含不确定的）时不出；目录删除后消失。
- 问题记录（6）：六个角色的卡都含规则且不写死目录；pack（含在任务 worktree 里生成的）给出主 checkout 的绝对路径与构建；已有 `docs/bug-report/` 时整份 pack 都指向它；目录不可访问时 pack 照常生成、错误提示照常输出；SessionStart 记宿主会话 id 时的意外异常附提示；命令在写入记录之后抛出非 `RLError` 异常：stderr 有 traceback 与提示、退出码 1、记录已在；参数错误仍是 2；`rl hook session-start` 与 `rl hook stop` 在分派前与处理中抛出异常时都输出合法 JSON、带提示、不 block、退出码 0；钩子里的 `RLError` 静默；项目外调用时提示不带路径。

## 8. 待用户决定

没有待决定的事。已决定、不再列出：手动关闭只算 `rl session close`（第 9 节第 11 项）；011 恢复观察者打开会话；4.4 测试作业直接用任务工作树；远程默认只用 GitHub；010 不做 doctor 检查。llm-opt 的单复数目录不再需要决定：已有单数目录的项目继续用它（6.3 第 1 条）。

## 9. 决定记录

用户 2026-11-30（llm-opt 协调者会话）：

1. 远程暂存采用 `git worktree add --detach`，只读、用完即删、子模块单独处理。
2. 与 bug-report 010–012 一起写成修改设计，放在 `design/doing`。
3. 共享文件系统上的测试作业直接在任务工作树里运行，靠首尾校验和 008 的“工作树变了不记录”保证结果对应提交（局限见 4.4）。
4. 远程代码传输默认只用 GitHub（私有仓库，`code: git` + `compute.repository: github-private`）；archive 上传不再是默认，显式配置的照旧可用。
5. 011：恢复观察者打开会话的能力——有待办却没有会话、通知没送到时，观察者打开会话（2.4）。
6. 010：不做 doctor 检查。
7. 改写 AGENTS.md 原则 3（已改）。
8. 观察者新增三项职责：用量上限（5.1）、主机健康（5.2）、清理提醒（5.3）。②③ 只报告不处理。
9. 新规则（第 6 节）：对每个角色，运行时发现由插件引起的错误，记录到项目的 `docs/bug-reports/` 下，格式参考 llm-opt 的 `docs/bug-report/`。加入后按 AGENTS.md 通用规则 5 交 codex 评审，评审结束后按本设计开始实现。
10. AGENTS.md 通用规则 5（用户同日修改）：评审持续到所有中等以上的问题解决，或编写方认为没有必要再评审为止。

用户 2026-12-01：

11. 在 herdr 里直接关掉 pane 不算手动关闭会话：只有 `rl session close` 算（实现已是如此，`sessions.hand_closed`）。
12. 每轮审核次数 `limits.reviews_per_round`（默认两次）保留，只是不写在 AGENTS.md 的原则里。
13. 第三轮代码评审的修改之后，再请求代码评审，至多三轮（10.7 起）。

## 10. 评审的处理

### 10.1 第一轮（`gpt-6.2-astra_f2fb265_261130-1253.md`）

1 通知重放、2 锁、3 观察者打开、4 handled、5 时长、6 暂存完整性、7 删除竞争、8 归属、9 布局、10 worktree 清理、11 用量上限、12 主机健康、13 记录格式、14 并发写报告、15 目录与权限、16 凭据、17 构建标识、18 异常边界：全部接受，第二稿已改；第二轮复查认为 14、16、17 已解决，12 的核心已解决，其余部分解决，见 10.2。

### 10.2 第二轮（`gpt-6.2-astra_bd7f764_recheck_261130-1308.md`）

| # | 级别 | 处理 | 位置 |
|---|---|---|---|
| A | High | 接受。`session.opened` 在开 pane 之前写，无法确定失败的那一笔；按阶段如实报告，信任事件的写入也纳入；`rebind` 先于再次打开 | 2.1、2.3 |
| B | Medium | 接受。git 探测按（提交, 主线 tip）为键，覆盖所有算待办的入口；测试断言收窄为“合并检查的探测不在锁内”，其余在测得耗时后再定；打开前先 `live` 结束过时的打开记录；报告事项不被 `wake` 或观察者打开或键入；改正“换 pin 即换代码”的说法 | 2.2、2.4、2.5 |
| C | High | 接受。schema 8 的 `minutes`、`started_at`、`disposed_at`；截止只由时长与起点算；以第一次被采纳的 running 起算；同一秒的旧 handled 按事件顺序，否则留作未处置；inbox 与清理共用 `disposed` | 0、3.2 |
| D | Medium | 接受。结束观察先在执行处存文件，本机与远程、自写包装同一做法；`--source` 不再覆盖文件 | 3.2 第 6 条 |
| E | High | 接受。暂存中标记证明是 rl 的暂存，无标记的目录保留待查；校验加仓库归属、detached 与只读；中断的删除由标记接续 | 4.3 |
| F | High | 接受。只有使用者释放自己的占用；列不出即保留；“已处置”要求已结束；遗留占用只给人工释放命令 | 4.5 |
| G | High | 部分接受，改为缩小范围：实验运行不再做结果归属（只读暂存 + 暂存时与启动时校验，原则 5）；共享文件系统上的测试作业从记下的 `run_dir` 读校验文件，mismatch 由 `_matching` 这一个入口排除 | 4.3、4.4 |
| H | High | 接受。`connect: local` 保留 `code: archive`（不推送）而改用 worktree 暂存；按情形写明布局与可做的操作；推定的位置不构成删除依据 | 4.2 |
| I | Medium | 接受。资格用 `cleanup_waits` 与 `_results_in` 的结构化结果，`worktree_hint` 只作说明 | 5.3 |
| J | Medium | 接受。只有 pane 显示上限才算停住，读数只估计恢复时间且所有窗口一起看；倒计时文字算仍停住；不计数的提醒变体；磁盘档位取 GB 与比例的较高者；样本与心跳分开 | 5.1、5.2 |
| K | High | 接受。升 schema 8，迁移与测试如第 0 节 | 0 |
| L | Medium | 接受。先 `mkdir -p`；提交前 `git add`；钩子在 `cli.main` 外层统一接住，含 SessionStart；已有单数目录时用它，第 8 节原第 1 项因此不再需要决定 | 6.2、6.3 |

### 10.3 第三轮（`gpt-6.2-astra_1d4a1b1_recheck_261130-1321.md`）

| # | 级别 | 处理 | 位置 |
|---|---|---|---|
| 1 | High | 接受。删除脚本 `set -eu`、拿不到锁即退出；改名后中断的状态由下一次删除或暂存接着完成；暂存脚本在过渡状态下也先看占用 | 4.3、4.5 |
| 2 | High | 接受。`live` 在事务外；事务内只比较记录 | 2.4 |
| 3 | High | 接受。权限检查跳过符号链接、看所有写位 | 4.3 |
| 4 | High | 接受。平移看观察历史；迁移的起点取第一条被采纳的 running；处置绑定到被处置的结束观察 | 0、3.2 |
| 5 | Medium | 接受。观察文件含 `attempt_id` | 3.2 |
| 6 | Medium | 接受。键入前确认 pane 上的身份 | 2.3 |
| 7 | Medium | 接受。git 事实表，按不变的操作数为键，覆盖 `flags.settled` 的合并分支 | 2.2 |
| 8 | High | 接受。同一 attempt 再记一次可补上校验结果；评审者 pack 标出 | 4.4 |
| 9 | Medium | 接受。健康样本按采样周期判断新旧；恢复要求真实的新读数 | 5 |
| 10 | Medium | 接受。随本次发布冻结 schema 8 样例 | 0 |
| 11–13、Low | Medium/Low | 接受，已在第 6 节的实现中改 | 6.2、6.3 |

三轮之后剩下的都是实现层面的细节，设计结构不再变。按 AGENTS.md 通用规则 5，设计评审到此为止（编写方判断），转入实现；实现完成后的代码评审会逐条核对这些修法。

### 10.4 代码评审第一轮（`gpt-6.2-astra_aa9f534_261130-1442.md`）

十五条都接受，各自用最小的改法；回归测试在 `tests/test_impl_review_fixes.py`、`test_staging.py`、`test_git_facts.py`、`test_upgrade.py`。

| # | 级别 | 处理 |
|---|---|---|
| 1 | High | `compute.placed_resource`：配置里同名资源仍指同一地点（kind、host、connect、workspace、code）才用配置，否则用记下的值并说明；暂存的分组和删除提示按地点（connect、host、source）而不是资源名 |
| 2 | High | `source_check` 两个文件各读各的（不可解码的字节按替换读）：任一已知不符就排除，两个都 ok 才算验证，其余为 unverified；补上校验结果后走正常的合并交接，不提前返回 |
| 3 | High | Stop 记不下“已交出”时不阻止结束 |
| 4 | High | 关闭失联会话的写事务里重查该行仍是 open、绑定未变 |
| 5 | High | `_v8` 按 `run.record` 事件的顺序找第一条被采纳的 running 和处置时生效的结束观察；对不上的留空 |
| 6 | High | 每种布局（snapshot、本机 checkout、shell 作业）都打印包装；TERM/INT/HUP 转成退出码，结束观察只写一次；送达只在 `error[LOCKED]` 时重试 |
| 7 | High | git 事实：本命令内的答案（含 False/None）记在内存，`--read-only` 不写文件；只持久化 tree 和肯定的祖先关系；锁内不再重问预热时问过的 |
| 8 | Medium | 观察者的补送和上限检查按收件人/会话各自 `try`，开不了（含抛错）都退避 |
| 9 | Medium | 结束事项的键带上生效的结束观察 id（`@rev`） |
| 10 | Medium | 一次交接一个截止时间（`sessions.handoff`），各次记账写入用剩余时间；键入成功与记账失败分开说 |
| 11 | Medium | 包装在程序前 `cd` 到记下的项目目录，进不去就以失败结束 |
| 12 | Medium | 删除脚本先确认占用目录是可列出的目录（不是目录、是符号链接或列不出都保留并以 1 退出），再把 ready 改成过渡标记；暂存脚本的过渡分支同样检查 |
| 13 | Medium | 恢复要求新读数里所有窗口都有余量；恢复后仍显示的同一段上限文字记在 `_recovered`，不再开新的停摆 |
| 14 | Medium | 其他种类（含假设任务）被接受后的 worktree 也走清理报告 |
| 15 | Medium | `rl task test --commit` 不带 `--record` 时拒绝并给出作业登记的步骤（只有记录已有作业的结果才用 `--commit`） |

### 10.5 代码评审第二轮（`gpt-6.2-astra_09ce523_recheck_261130-1455.md`）

第一轮的 8、14、15 已解决，其余部分解决；新报告 5 条 High、10 条 Medium、1 条 Low。除 M4 外都接受。

| # | 级别 | 处理 |
|---|---|---|
| H1 | High | 位置比较加上 MCP 服务器（`server`），暂存分组的键也加上；git 资源的 attempt 记下 `git_remote` 和去掉凭据的 `git_url`，配置换了地方时用记下的；旧记录没有时提示先确认再 push |
| H2 | High | 未带标记的验收：若有结果的源码校验被判不符、合并提交又没有别的结果覆盖，`merge_state` 给出 none，`rl task test` 说明并叫醒决定者（merge-check 事项） |
| H3 | High | 校验文件先写 `.part` 再改名；只认 `ok` 和 `mismatch: <原因>`，空文件、截断、不可解码都算还不知道（unverified） |
| H4 | High | 本机 checkout 的作业（shell 和调度器）都用同一个包装：进入 checkout 再跑，`run_dir` 写成绝对路径 |
| H5 | High | 暂存时先建占用目录再置 ready；ready 的暂存没有占用目录时，删除和复用都保留不动并以 1 退出 |
| M1 | Medium | Stop/UserPromptSubmit 钩子的查找、预热、读和记账共用一个截止时间；`Store.read/write` 的 timeout 也用于首次的格式检查 |
| M2 | Medium | 判失联时若该行已被别处重新绑定，返回新的绑定，交接照常送达 |
| M3 | Medium | `_v8` 按整条事件摘要（`<id> <状态>/<结果> -> <效果>`）和 attempt 对应观察，对不上或多于一条的留空 |
| M4 | Medium | 不改。调度器（PBS、Slurm）取消作业时把信号发给作业的全部进程，程序先结束，包装随即写结束观察；只发给包装本身的信号要等程序结束才处理，文档写明。改成后台运行加 `wait` 会改变所有作业的标准输入和进程关系，代价大于这种少见的情形 |
| M5 | Medium | 包装总是打印 rl 的回答；没记下时打印补记命令 |
| M6 | Medium | 读 git 事实文件时只留持久的事实（0.7.0 写下的否定答案不再采信） |
| M7 | Medium | 结束事项的键总带生效的结束观察 id |
| M8 | Medium | 观察者的送达与提醒记账在一个 `handoff` 里；已键入但记账失败的说成已送达 |
| M9 | Medium | 恢复后仍显示的上限文字（含时间）一直记到它从屏幕上消失或变了，工作期间不清；之后的新读数又有用完的窗口才算新的上限 |
| M10 | Medium | `cd` 失败的提示用 shell 引号 |
| Low | Low | `--cleanup <资源>` 匹配同一地点的所有资源名 |

### 10.6 代码评审第三轮（`gpt-6.2-astra_39fbcbc_recheck_261130-1519.md`）

评审认可 M4 不改的理由（信号发给作业的全部进程时只写一次结束观察；只发给包装的等程序结束，文档已写明）。第二轮的 M2、M6、M7、M10 和 Low 已解决。新报告 4 条 High、7 条 Medium、1 条 Low 和一条记录兼容性意见，处理如下。按记忆里“每个评审点至多三轮”的做法，代码评审到此为止。

| # | 级别 | 处理 |
|---|---|---|
| 1 | High | `pi-env-mcp` 的默认服务器按名字记下（`server: pi-env-mcp`），比较和暂存分组都用同一个规范化的服务器；快照的删除提示写出服务器 |
| 2 | High | git 资源的比较加上 `git_remote`、`git_url`；记录里没有它们的（旧记录、资源已删）提示“下面的 push 和 clone 是今天的配置，先确认” |
| 3 | High | 记下的 `git_url` 去掉用户、令牌、查询串和片段（`util.repository_identity`） |
| 4 | High | 本机 checkout 的包装在运行前确认 checkout 的 HEAD 是登记的提交，不是就以失败结束（有结束记录）；未提交的已跟踪改动只警告；steps 检查记下的 checkout 而不是调用者的 |
| 5 | Medium | 因源码校验撤回而重新到期的 merge-check 带上被撤回的 attempt（`@rev`），已告知过的决定者也会再收到 |
| 6 | Medium | `tasks.refuted/conclusive`：只有带原因的 `mismatch: <原因>` 才算不符；早先写下的空原因值可由同一作业后来的结论补上 |
| 7 | Medium | 首次暂存在置 ready 前确认占用目录是真目录（符号链接则保持过渡标记并以 1 退出） |
| 8 | Medium | 首次打开时的格式升级等锁也用调用者的 timeout；钩子的预热到截止时间就停。git 子进程的超时不改：本机仓库的查询很快，没有观察到的损失 |
| 9 | Medium | 迁移时 attempt 有任一被采纳的观察对不上事件，就不推断开始时间和处置 |
| 10 | Medium | 结束观察先写 `.part` 再改名，写不成时打印要手动记录的命令（attempt、结果）；打印的 `@路径` 加 shell 引号 |
| 11 | Medium | 先看到 working 的恢复也记住当时的上限文字；旧格式（只有文字）的记号从读到时起算 |
| Low | Low | 上限和磁盘提醒的“已键入但记账失败”说成已送达 |
| 兼容性 | — | 不升版本：格式 8 只在本分支（`aa9f534` 未进 main，没有项目用过），`git_remote`/`git_url` 是可选字段，缺了就是不知道（提示确认，不从今天的配置推断），正是评审建议迁移要做的结果 |

### 10.7 新一组代码评审第 1 轮（`gpt-6.2-astra_8cffe0f_recheck_261201-0142.md`）

用户 12-01 授权再审至多三轮。评审同意记录格式保持 8，也同意第 9 节第 11–12 项的做法；接受 git 命令保持普通超时，但钩子要有自己的截止时间。新报告 5 条 High、4 条 Medium、3 条 Low，全部接受。

| # | 级别 | 处理 |
|---|---|---|
| 1 | High | 包装用 `env -u SMOOTH_RESEARCH_SESSION` 记结束（作业继承了提交者的环境，rl 会把“调用者自己”从通知里去掉）；一次记多条观察时合并各条的通知对象；角色卡和 workflow 写明：没有东西报告结束的作业要自己看，过期时观察者提醒 |
| 2 | High | 本机 checkout 的测试作业也写首尾源码校验（不看未跟踪文件）；已跟踪文件改过的照样运行，但校验说不符，不算任何提交；`source_check` 按项目根解析相对的 `run_dir` |
| 3 | High | `redact` 不分大小写去掉 http(s) 的用户信息，并去掉所有 URL 的查询串和片段；`repository_identity` 用解析结果重建地址（ssh 登录名保留），记录、`rl compute`、pack 和打印的 clone 命令都不再带凭据 |
| 4 | High | 登记时记下实际的 clone 地址（配置没给 `git_url` 时取 checkout 里该远端的 URL，在锁外取）；比较时同样取当前的；记录里缺远端或地址时提示先确认 |
| 5 | High | 删除脚本在锁内先确认 ready 的路径仍是 rl 暂存的那个 worktree（同一个检查），不是就保留不动并以 1 退出 |
| 6 | Medium | 复用 `repo.git` 时先把 origin 设成这次的地址再 fetch |
| 7 | Medium | 解析不了的 URL 给空身份而不抛错；删除提示出错只打印说明，不撤销它所跟随的记录 |
| 8 | Medium | 钩子在 `gitops.within(deadline)` 里：截止后不再问 git，进行中的 git 子进程超时取剩余时间；SessionStart 记宿主会话 id 的读写也在预算内 |
| 9 | Medium | 进行中的上限 episode 若当初没有读数，之后的读数出现用完的窗口时补上 `zero` 和 `resets_at` |
| Low | Low | merge-check 的新键只来自 `task.test-source` 事件里的撤回（一开始就不符的结果不改键）；pack 用同一个 `refuted` 判断；补记命令里的路径在生成时用 shell 引号 |

### 10.8 新一组代码评审第 2 轮（`gpt-6.2-astra_1eb8370_recheck_261201-0200.md`）

第 1 轮的九条在原复现上都改善了；新报告 4 条 High、5 条 Medium、1 条 Low。中等以上全部接受，Low 暂不改（见表末）。

| # | 级别 | 处理 |
|---|---|---|
| 1 | High | 没有 `--resource` 登记、在本机跑的 attempt 也读 `research/artifacts/<ATT>/` 下包装写的校验文件（没有就是无证据，照旧）；`run import-result` 读同一个校验，不符时在结果的 `mismatches` 里记一条 `source`（不改记录格式），结果因此不可用、证据运行标为偏离 |
| 2 | High | 登记时也记下远端的 push 地址（`git_push`，去凭据）；比较时取当前的；远端现在推到别处时，steps 直接打印推到记下地址的命令并说明 |
| 3 | High | 凡是显示仓库地址的地方（资源描述、检查、sync、事件）都用解析后的 `repository_identity`；`redact` 另去掉任何 scheme 的密码（`ssh://user:pw@` → `user@`） |
| 4 | High | 删除先在锁内确认，再把目录改名为 `$src.removing`，只删这个；中断后重跑先删完它，绝不碰之后出现在 `$src` 的东西。暂存遇到过渡标记时，只有确是 rl 开始建的 worktree（`ours`）才重做，否则保留 |
| 5 | Medium | 一次记多条、中途某条失败时，先把已记下的结束通知出去，再报错 |
| 6 | Medium | 缓存仓库的 set-url、clone、fetch 在 `$ws/.repo.lock` 下串行，锁持有到脚本结束 |
| 7 | Medium | 删除提示只用记下的位置（传输、主机、路径），写事务里不再跑 git |
| 8 | Medium | `contains` 先找仓库顶层，再按剩余时间起 `merge-base` |
| 9 | Medium | episode 缺 `resets_at` 时，之后同样用完的读数补上 |
| Low | Low | 不改：一个从未覆盖合并提交的临时通过被撤回时，merge-check 会多一次通知。判断“这次撤回是否改变了覆盖”要在 inbox 里重算历史覆盖，代价大于多一条提醒 |

### 10.9 新一组代码评审第 3 轮（`gpt-6.2-astra_bca485d_recheck_261201-0215.md`）

评审接受用 `Result.mismatches` 记源码不符、接受 merge-check 的 Low 不改；第 2 轮的 #6–8 已解决。三轮已满，下面 6 条 High、4 条 Medium 交用户决定（2026-12-01）。用户选择按评审建议的三处合并全部修掉、再开一组至多三轮的评审，见 10.10。

| # | 级别 | 问题 | 性质 |
|---|---|---|---|
| 1 | High | 先记了通过、后来才出现的不符校验，重放时不改评估（测试和导入结果都是） | 修法未覆盖的路径 |
| 2 | High | 一个 attempt 的源码不符把整个 Run 标为偏离，同一 Run 的干净重试也不可用 | 第 2 轮修法引入的回归 |
| 3 | High | 暂存恢复会删掉不是自己建的目录：预先存在的 `$src.removing`；过渡标记下同仓库的另一个 worktree | 修法未覆盖的路径 |
| 4 | High | 每次暂存都跑全仓库的 `git worktree prune`，可能清掉暂时不可达的其他 worktree 的管理目录 | 第 2 轮修法引入的回归 |
| 5 | High | 几条 push 路径仍按当前远端：`rl compute sync` 推候选分支、“Already on” 的判断、没记下 `git_push` 的 attempt | 修法未覆盖的路径 |
| 6 | High | git 失败输出和超时异常里的 URL 仍可能带凭据（引号后的令牌参数） | 修法未覆盖的路径 |
| 7 | Medium | 删除中断后紧接着暂存同一提交，两个脚本都卡住 | 修法未覆盖的路径 |
| 8 | Medium | 批量记录中第二条形状不对（非 `RLError` 异常）时，已记下的第一条不通知 | 修法未覆盖的路径 |
| 9 | Medium | episode 中途新用完的窗口不再并入，部分读数就判恢复 | 修法未覆盖的路径 |
| 10 | Medium | `rl compute sync` 的事件和输出记的是 fetch 地址而不是实际 push 地址 | 修法未覆盖的路径 |

### 10.10 第 3 轮的处理：三处合并

几轮下来，修法总是漏掉相邻路径，所以这次不再逐条补，而是把三类逻辑各收成一处（用户 2026-12-01 选定）。

**一、暂存与删除共用一套恢复，所有权有持久证据。** 暂存在建目录后立刻把它的 inode 号写进 `$src.id`；`own()` 只在 `$src` 是真目录、不是符号链接、inode 与 `.id` 一致时为真。两个脚本进门先收尾过渡：有过渡标记时，`$src` 不在或确是自己的就删掉（`remove_own`）并清标记，否则保留、退出待查；就绪状态下还要求检查通过且（有 `.id` 时）`own`。`.removing` 改名机制去掉，不再有按路径名信任的目录。仓库级 `git worktree prune` 去掉，`forget` 只删 gitdir 指向本 `$src` 的那一条管理目录。解决 #3、#4、#7。

**二、push 目的地只在一处决定。** `push_targets(project, res, rec)` 给出要推的地址和说明：没有记录或不是 git 时推远端名；记录里没有 `git_push` 时推远端名并要求先核对 `git remote get-url --push`；当前 push 地址与记下的一致时推远端名；不一致时推记下的地址。`steps` 的普通分支、“Already on” 的跳过、`sr-accept/` 交给 `rl compute sync` 的分支都先看这个结果，目的地变了就不跳过、不交给 sync，直接打印推到记下地址的命令。`sync` 的事件和返回的 `pushed[].url` 记实际 push 地址（去凭据），没有 push 地址才记 fetch 地址。git 调用失败与超时的诊断不再回显 argv，输出里像 URL 的参数先换成 `repository_identity` 再脱敏。解决 #5、#6、#10。

**三、源码评估按 attempt，晚到的结论可以改它。** 源码不符只记在那次 attempt 的结果上（`mismatches` 里的 `source` 条目，`usable=false`），不再把整个 Run 标为偏离，同一 Run 的干净重试照常可用。测试记录的补充条件改为“已存的不是结论、新读到的是结论”，所以先记了通过、后来读到不符时，重放会撤掉这次通过的计数（原记录与事件保留）。导入的两条重复路径（同一 request id、新 request id）都重读校验，读到不符就给这次 attempt 的结果补上 `source` 条目、改为不可用，并记事件 `run.result-source`。解决 #1、#2。

另两条：批量记录中任何异常（不只 `RLError`）都先把已记下的结束通知出去再报错，`execution_ref`、`usage` 不是 JSON 对象时直接报 INVALID（#8）；episode 每拍都把新用完的窗口并入、取最晚的 `resets_at`，恢复仍要求每个见过用完的窗口都有新读数显示有余量（#9）。

每条都有回归测试（`tests/test_staging.py`、`tests/test_impl_review_fixes.py` 的 series 3 部分），全套 467 个测试通过。

### 10.11 第三组代码评审第 1 轮（`gpt-6.2-astra_b349e86_recheck_261201-0233.md`）

#4、#8、#9 关闭。新报告 4 条 High、5 条 Medium、2 条 Low。处理如下：

| # | 级别 | 处理 |
|---|---|---|
| 1 | High | 删除不再原地删 `$src`：先在过渡标记里写下一个新名字 `$src.gone.<pid>.<时间>`，把目录挪过去，清空，忘掉 git 的那一条记录，删 `.id`、`.ready` 和标记，最后才删那个空目录。被挪走的目录一直占着原 inode，所以中断后 `$src` 处的 inode 一致就一定是原目录；标记里的名字已存在说明已经挪走，`$src` 处的任何东西都是后来者，保留。两个脚本都走同一个 `recover` |
| 2 | High | 一次执行一个评估：`_attempt_source` 取校验文件的否定结论，没有就取该 attempt 任何结果上已记的 `source` 不符；每次导入（新的和两条重复路径）都先把它补到该 attempt 所有还没有的结果上，再评估新结果 |
| 3 | High | `evidence add --attempts` 查被引 attempt 的结果上是否记有源码不符，有就标 `not-evidence` |
| 4 | High | 候选分支只在 `rl compute sync` 会推到这次 attempt 记下的 push 地址时（当前资源的远端 push 地址等于记下的）才交给 sync；否则直接打印带租约的发布命令：`old=$(git ls-remote <目标> <ref> \| cut -f1); git push --force-with-lease=<ref>:$old <目标> <commit>:<ref>`（已在真 git 上验证新建与替换分叉的旧候选） |
| 5 | Medium | 输出里 URL 的 query 和 fragment 也按字面去掉（git 把 file URL 打成路径时仍带 query）；`sync` 的推送失败把远端的 push 地址一并交给脱敏 |
| 6 | Medium | “Already on” 只在远端的 fetch 地址就是主机 clone 的地址时才跳过推送；两种布局共用一个 `_push_step` |
| 7 | Medium | 晚到的否定结论把原来可用的结果改为不可用时，调用现有的 `recheck_dependents`；直接引用该 attempt 的证据也一并标记 |
| 8 | Medium | 走别名路径的工作区：`forget` 另按父目录的真实路径匹配 git 记下的 gitdir。旧标记状态（上一个开发提交留下的 `.removing`）不做迁移：那个提交未发布 |
| 9 | Medium | `sync` 用 `git push --porcelain`，按 “To” 块看哪个目的地真的更新了，事件和输出只记这些 |
| Low | Low | 本地路径的仓库标识保留全部字符（`runs#v2`）；只有带 scheme 或 `host:path` 的地址才去 query |
| Low | Low | 不改：上一个开发提交的导入器在 Run 上留下的 “differs: source” 偏离。那个提交未发布，不会有项目带着它 |

### 10.12 第三组代码评审第 2 轮（`gpt-6.2-astra_11fd37e_recheck_261201-0252.md`）

第 1 轮的 #2、#3 关闭；inode 复用、工作区别名、本地路径三处复现通过；两条不迁移的决定被接受。新报告 2 条 High、5 条 Medium、1 条 Low，全部处理：

| # | 级别 | 处理 |
|---|---|---|
| 1 | High | 交给 sync 的候选分支，步骤写成 `rl compute sync <资源名>`，只推到这个资源的远端（`_sync_reaches` 查的就是它） |
| 2 | High | 标记里记阶段：`forget` 成功后在标记末尾写 `forgotten`，恢复时不再重做，之后有人在这个路径上手动加的 worktree 留着自己的记录 |
| 3 | Medium | `recover \|\| exit 1` 让函数里的 errexit 失效，所以 `remove_own` 每一步显式 `\|\| return 1`；仓库读不到时 `forget` 失败、标记保留，下次再做；仓库目录已不存在时视为无记录可删 |
| 4 | Medium | 源码不符第一次进入记录（attempt 的第一个结果）时，也标记直接引用该 attempt 的证据之上的东西（`_attempt_refuted`） |
| 5 | Medium | “Already on” 要求 fetch、push、clone 三个地址一致；候选分支的租约命令在远端 fetch 和 push 地址不同时，对 push 地址 ls-remote 并推送 |
| 6 | Medium | 推送结果总是按 porcelain 解析：某个目的地拒绝时，已经更新的目的地照样记事件、出现在 `pushed`；`pushed[].url` 只列真正更新的目的地 |
| 7 | Medium | 去 query 时也去掉它的百分号解码形式（git 打印的是解码后的） |
| Low | Low | 清空被挪走的目录前，确认它的名字是 `$src.gone.*`、不是符号链接、inode 与 `.id` 一致，否则保留 |

### 10.13 第三组代码评审第 3 轮（`gpt-6.2-astra_7e476ca_recheck_261201-0301.md`）

第 2 轮的 #4、#5、#7 关闭。三轮已满，下面 2 条 High、1 条 Medium、2 条 Low 交用户决定（2026-12-01）。用户决定：两条 High 按建议修掉，不再请求评审；Medium 和两条 Low 不改。修法：候选分支一律打印只发布本 attempt 那个 ref 的租约命令，`_sync_reaches` 删去；`forget` 删一条 worktree 记录前看它指向的 `.git` 是否还在，在就保留（`forgotten` 阶段标记仍留着，二者都能挡住重做）。

| # | 级别 | 问题 | 建议修法 |
|---|---|---|---|
| 1 | High | `rl compute sync <资源>` 按目的地限定了，但发布的是全部待发布的候选（`_wanted`）：另一资源的候选提交也被推到这个资源的仓库 | 候选分支不再交给 sync，一律打印只发布本 attempt 那个 ref 的租约命令 |
| 2 | High | `forget` 删掉记录之后、写 `forgotten` 之前中断或写失败，若有人在空出的路径上手动 `git worktree add`，重跑会删掉它的管理目录 | 删一条 worktree 记录前看它的 gitdir 指向的 `.git` 是否还在：在就是活的 worktree，不删（被挪走的原目录此时已清空） |
| 3 | Medium | 仓库暂时不在、或管理目录不可读时，清理报成功并留下过时记录；仓库回来后第一次暂存失败、第二次成功 | `$common/worktrees` 存在但不可读时失败并保留标记；仓库目录不存在仍视为无记录 |
| Low | Low | `.id` 不在时，被挪走目录的身份检查被跳过 | 清空前要求 `.id` 可读且一致 |
| Low | Low | 完全无变化的 sync 在 JSON 的 `pushed` 里仍列出目的地 | 无变化时 `pushed` 为空，主机检查另行判断 |

## 11. 实现中的调整

实现按第 2–6 节完成（提交 3e1a43a 至本节所在的提交，插件版本 0.7.0，记录格式 8，`tests/fixtures/projects/schema-8` 已冻结）。与上文不同或上文没说的地方：

| 节 | 调整 | 原因 |
|---|---|---|
| 2.2 | git 事实表持久化在 `research/state/git-facts.json`，键是完整提交 id；预热 `gitops.warm` 在 `rl status`、`rl inbox`、`rl pack`、观察者每拍、研究页、钩子和 `wake_all` 之前跑，至多三遍（一遍找出的事实会引出下一遍要的，例如先要被测提交的 tree，再要别的结果的 tree），git 答不出的不再重问。短 id 和分支名照旧每次问 git、不缓存；`inbox` 里 `contains(依赖的合并提交, 任务分支)` 的操作数是分支名，所以仍在锁内问 | 分支会动，按名字缓存会是假的 |
| 3.2 | 结束观察的 `outcome` 按退出码写 success/failed，退出码写在 `raw_state`（`exit <rc>`） | 观察字段是固定集合，不加新字段 |
| 4.2 | `connect: local` 的 `layout: worktree` 记下 `repo`（本机项目仓库顶层），ssh/pi-env 记 `<ws>/repo.git`；`steps --attempt` 用记下的位置，资源从配置里没了时用记下的资源值并说明 | 第 4.2 节的“以 `Attempt.resource` 为准” |
| 4.3 | 作业包装先设 `trap` 再做检查：检查不通过也写结束观察、释放占用 | 不通过的作业也要有结束记录，否则 attempt 一直挂着 |
| 4.3 | 没有 attempt 的 `steps --commit` 用 `manual-<时间>-<pid>` 作占用名，脚本最后打印释放命令 | 同第 4.5 节 |
| 4.4 | 共享文件系统上的测试作业只在登记时被测提交等于任务 worktree 的 HEAD 时用 `task-worktree`；判断在 `rl run register` 里做 | 登记时才知道是哪个提交 |
| 4.5 | 删除提示由 `compute.cleanup_hint` 在同一个写事务里算，`rl status` 另列 “staged sources no attempt uses”；`rl compute` 的 `show` 与 `steps` 归入只读命令 | |
| 5.1 | 上限文字取自两个宿主的二进制：Claude Code “You've hit your (session/weekly/…) limit”、月度花费上限、较老的 “usage limit reached”；Codex “You've hit your usage limit”；恢复文字 “usage limit has reset”（Claude Code 自己在重置后键入这句并继续，于是 herdr 看到 working，episode 结束、不键入）。pane 文字里的时间不解析，预计恢复只取用量读数里用完的窗口最晚的 `resets_at` | 文字格式随版本变，解析时间容易错；读数已经给出 |
| 5.1 | 停住的会话观察者整拍都不往里键入（不只提醒），命令的通知照旧（通知只是指针） | 键入停住的 pane 会计入“打了没接” |
| 5.2 | 配置键是平的：`agents.health_minutes`、`agents.disk_min_gb`、`agents.disk_min_percent`；磁盘提醒走 `type_items(count=False)`，没有事项 | 与 `agents` 其他键一致，`agents_value` 现成 |
| 5.3 | `cleanup-worktree` 在 `rl inbox` 和测试的 `flow.items` 里排在工作事项后面；`rl doctor` 的 leftovers 不把它当作遗留；`rl status` 的 “work but no open session” 只算工作事项 | 报告不是工作 |
| — | `rl show` 能显示调用者自定 id 的观察（`end-ATT-x`） | 冻结的 schema 8 样例里有这种 id，`rl show` 原来报 unknown record id |
| 1 | 010 的升级说明写在 `docs/configuration.md` 第 6 节 | |
