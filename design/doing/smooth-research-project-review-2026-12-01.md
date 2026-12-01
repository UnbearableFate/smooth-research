# Smooth Research：全项目审查后的修改设计

2026-12-01 · 初稿，待 codex 审核（第 17 节记录评审的处理）

来源与范围：

- 用户 2026-12-01 要求按 `design/review_prompt.md` 审查整个项目，产出修改设计方案而不是审查报告，再交给 codex 审核，敲定最终方案。审查对象是 `redesign-v6-impl` 分支的 HEAD 86d05ad（插件 0.7.0，记录格式 8）：`src/smooth_research/`（16 910 行）、`plugin/bin/rl`、`hosts/`、`plugin/skills/`、`docs/`、`tests/`（492 个测试）。
- 用户 2026-12-01 已决定：LatticeDB 升级到 0.18.1（第 2 节）。
- 按 AGENTS.md 第 4 条，本文是事前参考，实现时按实际情况调整并回写。代码位置以 86d05ad 为准。

## 0. 结论一览

| 包 | 主要问题（已核实） | 修法 | 严重度 | 规模 |
|---|---|---|---|---|
| A 存储与性能 | LatticeDB 0.15 的每次标签扫描都与库里的全部节点数成正比；一次待办计算在仿 llm-opt 的数据上要 26 s，一条命令算 2–8 次，全程持锁。011 的 `LOCKED` 更可能是这个原因 | 升级 0.18.1（同一次计算 0.7 s）；记录格式升到 9，保证第一次写入前有备份；每条命令只算一次待办；锁内不跑 git；查询数守护测试 | 高 | 小 |
| B 会话 | agent 死掉后，已告知的工作没人补送；同一会话的第二个对话框不送达；协调者自己的回合被当成用户在说话；打开时停在对话框的会话没人跟进；`rl agent answer` 盲按键 | 以活的会话为准；事项键带对话框的实例；删掉"输出变化 = 用户发言"的推断；对话框通知协调者，回答后补第一条提示；按键前确认对话框还在 | 高 | 中 |
| C 待办规则 | 事项键不含原因的实例（用量、上游决定）；"作业还欠什么"有三种判断，登记未提交的 attempt 挂住任务；只记了候选的树没有任何事项；取消的任务的事项发错人 | 键带实例；一个 `settled`、一个 `waits`；补上协调者的事项；按任务状态分派 | 中 | 中 |
| D 任务与验收 | 交付后再提交就既不能验收也不能再交付（违反原则 2）；分支名按仓库、任务 id 按项目，新项目静默复用旧分支；ff 失败一律记成冲突 | 验收合并交付的提交；未验收的交付可以重交；新项目的分支带项目标识；如实报告 ff 失败的原因 | 高 | 中 |
| E 远程运行与暂存 | 实验结果被结束时的源码校验驳回；删掉的暂存永远列着；每个作业约 150 行 shell 与整树检查；为本机连接写的 inode/gone/forgotten 防御 | 只有测试作业做结束校验；清理是一个固定脚本；脚本按工作区装一次；只属于 rl 的缓存仓库；推送用远程名 | 中 | 大（净删） |
| F 研究记录与评审 | `needs_recheck` 写了没人读（引导承诺了"标记为需要重查"）；"passed" 两种意思；不能关上一轮的发现；讨论条目关不掉；`rl paper link --note-file` 必崩 | 读时计算并显示依赖已失效的东西；一条通过规则；放开两处拒绝；修崩溃 | 高 | 中 |
| G 引导与文档 | 科学家与研究者的 worktree 里没有 `docs/constraints.md`，pack 却给相对路径；过时的文字与重复段落 | 打印主 checkout 的绝对路径；改文字、去重、加命令存在性测试 | 高 | 小 |
| H 启动器与 CLI | `_commit_all` 提交用户暂存的别的文件；构建锁被 HUP/KILL 留下后每条命令静默等 600 s；`uv add` 失败挡住所有命令；`rl start` 悄悄改 pin | 限定路径；锁带 pid；回退到现有环境；只有 `rl upgrade --use-this` 改 pin | 中 | 小 |
| 删除 | 合并候选机制、`OLDER_LAYOUT`、旧文本的运行时解析、暂存防御、用量残留与死代码 | 第 10 节 | — | 源码约 −1100 行，测试约 −150 行 |

记录格式升到 9（第 11 节）：LatticeDB 的存储格式单向变化；`Session.needs_decision_at` 新字段；`Task.accepted_at` 开始写；旧文本的解析移进迁移。

## 1. 现状评估

- **记录层是可靠的。**
  - 写入原子，id 不复用。schema 从 5 到 8 只增不减（逐版比较过，没有字段被删除、改类型或改成必填，也没有枚举值被删）。迁移写得细致。
  - 导出 → 恢复 → 导出的结果逐条一致。
  - 写者优先的闸门锁没有死锁，也没有嵌套：给 `_lock` 加检测后跑全套测试，只有测试代码嵌套。
- **测试。**
  - 492 个全部通过（串行 9 分 24 秒，`-n 8` 约 61 秒）。
  - 测试按评审轮次组织（`test_impl_review_fixes`、`test_review_fixes`、`test_reviews_v6` 等），很难看出哪个子系统缺什么；假 herdr 在 5 个文件里各写了一份。
- **规模增长快，增长主要来自评审修复。**
  - 源码从 11-27 的 10.9K 行增长到 12-01 的 16.9K 行，测试从 2.6K 行增长到 8.9K 行。
  - 010–012 之后的三个代码评审系列（010–012 设计 10.4–10.13）让 `compute.py` 增加 933 行、删除 349 行，主要是远程暂存、推送位置和合并候选的防御代码。
  - 合并候选在 e16e84d 之后已经不再产生，最近一次提交 86d05ad 修的两个 High 仍是它（第 5 节 D7）。
  - 评审修复没有先过原则 5 的两个问题：它防的是哪种观察到的损失；有没有更简单的做法。
- **问题按影响排序：**
  1. 性能，它也是 011 的主因（第 2 节）；
  2. 违反原则 2、3 的死结与漏送（D1、F3、F4、B1、B2、B3）；
  3. 写了没人读的记录、引导说了却做不到的事（F1、G1）；
  4. 复杂度（第 6、10 节）。

## 2. A 存储与性能

### 2.1 核实

LatticeDB 0.15.0 的标签扫描（`MATCH (n:L)`、`get_nodes_by_label`）耗时与库里的全部节点数成正比，每个节点约 85 µs，而不只是与该标签的节点数成正比。按索引属性做等值查询（`id` 等）不受影响。

| 操作 | 0.15.0 | 0.18.1 |
|---|---|---|
| 读 10 个 Task（库里另有 3 000 个 Event） | 251 ms | 0.1 ms |
| 同上，另有 20 000 个 Event | 1 593 ms | 0.2 ms |
| 读唯一的 Meta 节点（另有 20 000 个 Event） | 1 563 ms | 0.0 ms |
| 一次待办计算，仿 llm-opt 规模（30 个保留的 worktree，300 个 attempt 与结果，约 2 000 条事件；338 次查询） | 26.2 s | 0.7 s |
| 20 000 条事件中按 `entity_id` 过滤（无索引） | — | 11 ms |

- **代码对标签扫描的依赖：**
  - `Tx.all` 就是标签扫描（`store.py:127-130`）。
  - `Tx.meta()` 每次做两次扫描（`:150-155`）。
  - 每个新 id 都经 `_meta_node()` 扫描一次（`:163-164`）。`next_id` 用它，所以每条事件都扫一次；每次提交的 `set_meta` 也扫一次。
  - `EXTRA_INDEXES`（`:29-32`）里没有 Event 的索引。
  - 一次待办计算（`inbox.Rules`）约 338 次查询，其中几十次是标签扫描；pack、页面各有六七十次。
- **一条命令把待办算 2–8 次：**
  - status、inbox、pack、问题唤醒、Stop hook 各两次；
  - 观察者每拍连同页面重画四次；
  - `gitops.warm` 需要问 git 时再加两次（最多预热三遍）。
- **仿 llm-opt 规模上的后果（0.15）：**
  - status、inbox、pack 约 52 s。Stop/UserPromptSubmit hook 也约 52 s，而宿主在 30 s 时杀掉 hook（`hosts/claude/hooks/hooks.json`）。观察者每拍约 100 s。这些全程持读锁。
  - 写入（库里多 3 000 条事件时）：一条事件 0.9–1.4 s，全在排他锁内。
  - llm-opt 库的副本（12-01 复制，5 593 个节点，2 826 条事件）上，每次标签扫描 0.46–0.75 s。
- **结论：**
  - 011 的 `LOCKED`（写者 60 s 内拿不到锁）此前归因于读者优先和锁内的 git 探测。标签扫描的成本更可能是主因，预热的多遍计算又放大了它。
  - 010–012 的闸门锁与"锁内不做 git 探测"仍然有用，但单靠它们解决不了 011。
- **兼容性：**
  - 全套测试在 0.18.1 下 491 个通过、1 个失败（`test_setup::test_a_project_made_before_its_own_environment_runs_on_the_plugins_until_rl_init`）。失败原因是按 `uv.lock` 建的 0.15 环境去读 0.18.1 写过的库，正是下面的单向格式问题，不是 API 不兼容。
  - 存储格式是单向的：0.18.1 能读写 0.15 写的库，但 0.18.1 一旦写入，0.15 就打不开（`LatticeIOError`）。只读打开不改文件；读写打开但不写会改文件头的一个字节，0.15 仍能读。

### 2.2 修改

**A1 升级 LatticeDB 0.18.1（用户 12-01 决定）。**

- `pyproject.toml` 的 `latticedb==0.15.0` 改为 `==0.18.1`，并更新 `uv.lock`。项目环境照旧由启动器按依赖戳（`.venv/.smooth-research-deps`）用 `uv add` 更新（`plugin/bin/rl:204-241`）。
- **记录格式升到 9（第 11 节）。** 备份只在迁移时做：`upgrade.migrate` 在排他锁下先把库文件复制到 `research/state/backups/schema-<n>-<时间>/`，再以写方式打开。读都是只读打开（`store._open(write=False)` 用 `read_only=True`），所以副本是 0.15 可读的原文件。不升版本的话，格式 8 的项目第一次被 0.18.1 写入时就没有备份。
- **打不开时说清楚。** `store._open` 把 `LatticeIOError` 转成 `RLError("UNSUPPORTED", …)`：说明库可能被更新的记录库写过，并给出项目选定的 rl（`research/state/rl` 的内容）。这条只对以后的升级有用，已发布的旧 CLI 改不了。
- **升级时仍在运行的旧进程：**
  - 自 4a0706a（随 0.6.0 发布）起，每个 `bin/rl` 都先转发到项目选定的 rl，再做别的（`plugin/bin/rl:150-158`）。hook 和命令每次都是新进程，所以都跑新的 rl。
  - 仍在运行的旧观察者（常驻进程，已加载 0.15）下一拍打开库时得到 `LatticeIOError`。它只捕获 `RLError`（`watch.py:444`），于是退出。观察者停了只是少了提醒（原则 3）；`rl resume` 或下一次交接会按 pin 重开它。
  - 0.6.0 之前的插件不转发。这样的会话在升级后的项目上会按自己的依赖戳 `uv add latticedb==0.15.0`，把项目环境降回去，然后和新 rl 来回改。升级说明要求：先关掉运行 0.6.0 之前插件的会话。
- **回退：** 停掉会话与观察者，把备份目录里的文件复制回 `research/state/`，再用旧插件的 rl 执行 `rl upgrade --use-this`。写进升级说明。
- **测试：**
  - 冻结一个由当前代码（0.15）写出的格式 8 库文件：`tests/fixtures/projects/schema-8/research.lattice.gz`。文件不大，最小的库 gzip 后不到 1 KB。
  - 新代码打开它，检查三点：迁移到 9；备份里的文件与原文件逐字节相同；记录与快照样例一致。
  - 这个样例也守住"加了索引却没有迁移"：老库里没有新索引，按属性查询会报 `LatticeUnsupportedError`。

**A2 观察者不因意外异常退出。** `watch.run` 每拍捕获所有 `Exception`，打印类型与消息后继续；`_follow` 在异常之后照样执行。今后再遇到库格式或磁盘问题（`OSError`），观察者也会先跟上 pin，而不是退出。

**A3 每条命令只算一次待办。** `gitops.warm` 的最后一遍直接返回它算出的事项，status、inbox、pack 和 hook 都用它，不再重算。观察者每拍算一次，把事项交给 `page.write`。约 40 行。

**A4 锁内不跑 git。**

- `merge_check_steps`/`revert_command` 为每个待处理的合并检查起约 14 个 git 进程（`tasks.py`），全在读锁内。改为只在要打印时生成步骤文字，并且在出锁之后。
- `gitops.top()` 每条命令只取一次。
- 011 的设计已经要求锁内不做合并检查的 git 探测，这里补上当时漏掉的步骤文字。

**A5 去掉随任务数平方增长的查询。**

- `cleanup-worktree` 规则对每个已验收、worktree 还在的任务调用 `_results_in`（`inbox.py:325-344`），每次都扫 Run、Attempt、Result 三个标签。改为每次计算先建一次"任务 → 结果"的映射。
- 同一规则的 `since` 读从未写过的 `accepted_at`（`inbox.py:343`），于是退到 `_last_event` 去扫事件。改为验收时写 `accepted_at`，迁移 9 从验收事件回填。

**A6 查询数守护测试。** 在 N 和 2N 两种规模（任务、attempt、事件）下，各算一次待办、pack 和页面，断言两种规模下的标签扫描次数（`Tx.all` 的调用次数）相同。测试只数扫描次数、不计时，所以不受机器差异影响。

**A7（低）锁的轮次。**

- `ensure_pin` 在每条写命令之后再拿一次排他锁（`cli.py:1280-1288`）。改为先不加锁读 pin，已经有可用的 pin 就不再加锁。
- `_ready` 与随后的 `read`/`write` 各自等满一个超时（`store.py:429,453,468`），hook 的预算可能被花两三遍。改为共用一个截止时间。

不做（第 14 节）：完整的"每次计算一个快照"重构、Meta 按 id 查找、Event 索引、索引迁移步骤。

## 3. B 会话：送达与存活

**B1（高）agent 死掉后，已告知的工作没人补送。**

- **位置：**
  - `watch.look`（`watch.py:238-245`）发现 agent 已经不在时返回 None，不结束会话记录。
  - `reopen`、`_reopen_one` 和 `undelivered` 用最新一行的 told；status 按记录计数。
- **后果：**
  - 会话被告知了全部事项之后 agent 退出：崩溃、被宿主杀掉，或用户在 herdr 里关掉了 pane。按 12-01 的用户决定，只有 `rl session close` 算手动关闭，pane 被关算 agent 不在。
  - 此后事项都记为已告知，观察者不再为它打开会话，status 还把它算作开着。只有 `rl resume` 或下一次 wake 能恢复。
  - 这违反原则 3 的"对方有待办却没有会话、通知没送到时打开它"。
- **修改：**
  - `look`、`close`、`_limit_one` 改用 `sessions.live()`，它会把 agent 不在的记录结束为 "its agent is gone"。
  - `undelivered` 不计结束原因为 agent 不在的那一行的 told。
  - status 只数活的会话。
- **测试：** 告知全部事项后杀掉 agent，下一拍应打开新会话并键入事项；`rl session close` 关掉的会话不重开。

**B2（高）同一会话的第二个对话框不送达。**

- **位置：** `inbox.py:792-798` 的 `session-needs-decision` 键只有"类型:会话名:收件人"，没有 rev。第一个对话框告知过以后，之后的对话框键都相同，记为已告知，不会再键入给协调者。
- **修改：**
  - Session 加 `needs_decision_at`：对话框出现的时间。`_status` 在 `needs_decision` 由空变为非空、或文字改变时写入。
  - 这个事项的 rev 与 since 都用它（今天 since 用的是 `last_active_at`）。
- **测试：** 同一会话先后出现两个对话框，协调者被告知两次。

**B3（中）协调者自己干活被当成用户在说话。**

- **位置：**
  - `sessions._status`（`sessions.py` 约 415-419 行）在 rl 上次键入两拍之后，只要 pane 输出的序号变了就写 `last_user_at`。协调者自己的回合也会让输出变化，于是被当成用户在说话，安静保护期内的交接被搁置。
  - 观察者键入的提醒以 `[rl observer]` 开头（`observe.py:263`），而 `hooks.user_prompt` 只认 NOTICE 前缀（`hooks.py:196`），提醒也被记成了用户发言。
  - `user_prompt` 先做一次完整的待办计算（`_untold`），然后才看前缀、写 `last_user_at`。
- **修改：**
  - 删掉这条推断。两个宿主都有 UserPromptSubmit hook（`hosts/claude/hooks/hooks.json`、`hosts/codex/hooks/hooks.json`），用户发言由 hook 记录。
  - 观察者的提醒用同一个 NOTICE 前缀（一个常量）。
  - `user_prompt` 先判断前缀并写 `last_user_at`，再计算待办。
- **测试：** 协调者回合中的输出变化不写 `last_user_at`；观察者的提醒不算用户发言。

**B4（中）打开时停在对话框的会话没人跟进。**

- **位置：** `sessions._open_session` 在 `started["waiting"]` 时提前返回：不键入第一条提示，也不通知协调者。`rl agent answer` 回答以后也不唤醒任何人。
- **修改：**
  - 停在对话框时照常通知协调者（B2 的事项）。
  - `rl agent answer` 回答之后，如果这个会话还没收到过第一条提示，就键入它，相当于一次 wake。
- **测试：** 模拟启动时停在信任对话框，协调者应收到事项；answer 之后，会话应收到第一条提示。

**B5（中）`rl agent answer` 盲按键。**

- **位置：** `cli.cmd_agent` 给 `launch.select` 传的是 `present=lambda now: True`，对话框已经不在时也照样按键。方向键会在 agent 的输入框里翻出历史。
- **修改：** 按键前确认 herdr 报告 blocked，或屏幕上仍有这个对话框。对话框已经不在时，清掉 `needs_decision` 并说明。
- **测试：** 没有对话框时不按键。

**B6（低）**

- 交接的截止时间包括了启动 agent 的时间。改为从键入开始算。
- `choose_entry` 优先较早的条目，即使那个宿主已到用量上限。改为先排除已到上限的。
- `bind` 用 None 覆盖 hook 写入的 `host_session_id`。改为只写非空值。
- 观察者打开会话时只把"未送达"的事项记为已告知，新会话的第一次 Stop hook 又把全部工作列一遍，白费一个回合。改为新行把当前全部工作记为已告知，只键入未送达的。

**B7 删除。**

- `usage.py` 的残留：`rows`、`_when`、`_age`、`install_statusline`、`_settings`，以及 `mine` 字段；`herdr.integration`；`launch.answer_new`。共约 140 行。
- Codex 的 `/status` 抓取（约 30 行）：SessionStart hook 已经给出同样的信息。

## 4. C 待办规则

**C1（中）事项键要带原因的实例。**

- **规则：** 同一主题下的不同原因实例，键必须不同；否则后一次会被当成已经告知（B2 是同一类问题）。这条规则写进 `inbox.Item` 的文档字符串，并逐类测试。
- **用量行：** rev 只取最上面一行。调高 envelope 之后，新的超支与旧的键相同。改为 rev 加上 envelope 值；协调者"超过最后一行"的事项同样处理。
- **`upstream-changed`：** 没有 rev，第二个最终决定不会通知。改为 rev 取做出决定的 Decision id。

**C2（中）"作业还欠什么"有三种判断。**

- **现状：**
  - `inbox.jobs` 和 `cleanup_waits`：已结束、且有更新的重试，就算了结。
  - `compute._done`：已结束、且已处置，才算了结。
  - `task_jobs` 和 `running_jobs`（`inbox.py:127-130,145-152`）把 expected_end 之前的 prepared（已登记、未提交）也算作等待。一个登记了却没提交的 attempt，会让任务和它的科学家挂上 `--minutes` 那么久。
  - `handled` 对 prepared 当作"仍在运行"，顺延时钟，无法处置它（`runs.py:318-346`）。
  - 结果：暂存的删除提示永远不出现，`--cleanup` 说"在用"，`cleanup-worktree` 被挡住。
- **修改：**
  - 一个 `runs.settled(att)`：已结束，并且已处置或被同一 run 的更新 attempt 取代。`inbox.jobs`、`cleanup_waits`、`compute._done` 共用它。
  - 一个 `waits(task)`：只有 queued、running、unknown 算等待。规则、`unwatched`、status 和页面共用它；今天这四处给出四种答案。
  - `rl run handled` 遇到 prepared 的 attempt 时，记一条结束观察（ended，outcome cancelled，raw_state "not submitted"，来源 `rl run handled`）并处置它。这是提交者说出的事实。
- **测试：** 登记后不提交，不挂住任务；handled 之后暂存可删、worktree 可清理；四处的答案一致。

**C3（中）记下的树没有活跃假设时，谁也没有事项。**

- **位置：** `inbox.py:841-849`、`tree.py:706-710`。树里只记了候选或未决的疑问时，没有任何事项，建树者却被告知"协调者现在排期"。
- **修改：** 树已记录、没有活跃假设、且有未决标记时，给协调者一个事项：决定激活哪个候选。建树者收到的那句话改成如实的。

**C4（中）取消的任务。**

- 任务取消后，正在忙的研究者仍然开着。`task-cancelled` 算作工作，不进"工作已结束"的列表，提醒还会叫醒它。
- `jobs()` 不看任务状态：取消的任务的作业结束时，事项发给已经关掉的研究者，观察者只好开一个新会话去告诉它"停"。
- **修改：** `task-cancelled` 这类关于会话的事项不算工作，不触发打开或提醒；取消的任务的作业事项发给决定者或科学家。

**C5（低-中）** `observe.limits` 只看开着的会话。受限期间被关掉的会话，它的用量事件会永远留在 status 里，同名的下一个会话还会被告知"限额已过"。改为把没有开着的行的会话的事件结束掉。

**C6（低-中）** 磁盘提醒没有回差，用量在阈值附近来回时每 10 分钟提醒一次。改为：回落到阈值减 2 个百分点以下、再次越过时才算新的一次，rev 取这次越过的时间。

**C7（低）**

- `scientist_waits` 漏掉了在等假设之外的前置任务的子任务。
- "(review n of 2)" 是写死的（`inbox.py:473`），改用 `limits.reviews_per_round`。
- `tree-draft` 事项等的是用户，since 却用 `opened_at`，草稿一出现就提醒建树者。改为不提醒建树者。
- doctor 对已关闭的咨询票据报告建议残留（`inbox.py:1046-1048`），是误报，去掉。
- 页面 `page.py:245` 的 timeout 分支不可达，删掉。页面的 "now" 把子任务的报告事项也算了进来，改为只算本人的。
- README 和 `test_watch` 的文档字符串还说观察者不打开会话（2.4 之后已经不是这样），改正。

## 5. D 任务与验收

**D1（高）交付与验收的死结。**

- **位置：**
  - `accept` 在分支头超过交付的提交时拒绝（`tasks.py:1247-1250`），这是 f32e0a9 时期在任务分支上合并留下的。
  - `deliver` 拒绝已交付的任务（`:1068-1069`）。
  - deliver 的下一步提示（`:1112-1117`）却说"把主线合进 sr/T-x，rl task test，再交付"；冲突的提示文字和事项说"修好后再 accept"；`workflow.md:222` 说"在分支上解决，再交付"。
  - 照提示做的研究者两头都被拒绝。拒绝的理由既不是记不下来，也不是记下来会是假的，违反原则 2。
- **修改：**
  - `accept` 合并交付的那个提交，因为审过、测过的就是它；分支后来的提交不影响验收，输出里提醒"分支上还有 N 个提交没有包括"。
  - `deliver` 可以覆盖一个尚未验收的交付：新交付取代旧的，记一条事件。只有 `merge_state == "merging"`（一次旧式验收还在等它的作业）时才拒绝，因为那时改交付会让验收记录指向一个被取代的交付。
  - 三处提示文字与 `workflow.md` 对齐。
- **测试：** 交付 → 冲突 → 把主线合进分支 → 再交付 → 验收成功；交付后又有提交 → 验收合并交付的提交，并给出提醒。

**D2（中）分支和 worktree 名按仓库，任务 id 按项目。**

- **位置：** `gitops.branch_name`、`make_worktree`（`gitops.py:78-79,97-107`），以及 `project.worktrees_dir`（`project.py:134-139`）。名字是 `sr/T-x` 和 `<仓库>-worktrees/T-x`。
- **后果：** 同一仓库里的第二个项目，任务 id 又从 T-0001 开始，于是静默复用旧项目的分支和目录：代码是旧的，验收还会把旧项目没验收的提交合进来。按 `UNSUPPORTED` 提示"在同一仓库 `rl init` 新项目"，就会走到这一步。
- **修改（第 15 节请用户确认）：**
  - 新项目在创建时在 Meta 记一个短标识，新任务的分支与目录名带上它：`sr/<标识>/T-x`、`<仓库>-worktrees/<标识>/T-x`。
  - 名字写进已有的 `Task.branch` 与 `Task.worktree`，所有读取方都从记录读，不再各自推算（今天两处都在推算）。
  - 已有项目没有标识，名字不变；迁移 9 给缺这两个字段的任务按旧规则填上。
- **测试：** 同一仓库先后两个项目，第二个的 T-0001 不碰第一个的分支和目录。

**D3（低）任何失败的 `--ff-only` 都记成合并冲突。** 失败的原因可能是主线被并发的验收或 `commit_user_docs` 移动、`index.lock`、主 checkout 里有改动，研究者却被要求解决一个不存在的冲突。改为：主线移动了，就重建一次合并再试；其他失败如实报告"主线未移动：<git 给出的原因>"，不设冲突标记。

**D4（低）** `merge_state` 的无标记分支忽略 `merge_contained`：包含式验收（提交已在主线上）之后，如果测试被驳回，会误报需要合并检查。改为用一个函数判断"这次验收是否移动了主线"。

**D5（低-中）未跟踪文件的规则三处不同。** task-worktree 把未跟踪文件算作脏，checkout 和 `gitops.dirty` 不算。改为一个 `gitops.dirty()`：已跟踪文件有改动就算脏，因为登记的提交会与实际运行的代码不符，属于原则 2 的"会是假的"；未跟踪文件不算脏，但在输出里列出来提醒。

**D6（低）** `run_check` 用 `shell=True`，超时只杀 shell，孙进程会泄漏并占着 GPU 内存。改为 `start_new_session=True`，超时用 `killpg`。

**D7 删除合并候选机制（第 10 节）。**

- e16e84d 之后验收不再产生候选，`runs.py:66-69` 也拒绝新的 merge-test 作业。
- 剩下的代码只为"更早的 merge-test 作业还在外面"服务：`tasks._wanted`、`sync_candidates`、`repair_candidates`（`tasks.py:1330-1358`），`gitops.set_candidates` 等（`gitops.py:225-260`），`compute.py:670-700,900-985`，`cli.py:123-132`。
- 删掉以后，已有的 `sr-accept/*` 分支原样留着，还在外面的作业照样能取到它。只是没人再去"修复"它们。
- 升级说明给出清理命令：先确认没有还没结束的 merge-test attempt，再删这些分支。

**D8 旧文本的运行时解析移进迁移。**

- 涉及的解析：`acceptance_made_merge` 解析事件文字（`tasks.py:1270-1281`）；`verify.acceptance_text`/`mainline_text`（`verify.py:27-70`）；flags 的 `HEX12`、`DISPATCH_TEXT`、`_full_commit`。
- 迁移 9 一次性填好 `merge_contained` 与 `flags.about`，然后删掉这些运行时解析（约 60 行）。
- 读旧格式的能力留在迁移里（原则 4）。

**D9 一处来源。**

- `Task.branch`/`worktree` 已经存了，代码却又重新推算（见 D2）。
- 四个"找谁"的函数（`answerer`、`decider`、`claimant`、`inbox.scientist_for`）合并成一个。
- `_after_accept` 的两段认领合成一个循环。
- `test()` 拆成本地运行与 `--record` 两个函数。
- 死代码见第 10 节。

## 6. E 远程运行与暂存

前提：0.7.0（detached worktree 暂存，记录格式 8）还没有发布。origin 上最新的是 0.6.0（2c65fdc）；llm-opt 的库还是格式 6（12-01 的副本）；better_muon 在 11-28 用的是 0.3.0。所以这一节可以在发布前改暂存的设计，不需要从 detached worktree 的布局过渡。从 `snapshots/<sha>` 过渡的处理照 010–012 第 4 节不变。

**E0 先确认 `flock`。** 现在的暂存脚本已经依赖 `flock`（`compute.py:500,536,756`：`$ws/src/.stage.lock`、`$ws/.repo.lock`），而 Miyabi 工作区所在的 Lustre 可能关掉了 flock，这一点没有核实过。实现第 6 节的第一步：经 pi-env-mcp 在 `miyabi-g` 的工作区里试一次。如果不支持，就改用 `mkdir` 锁并记下持有者的 pid，做法与 H2 相同。这是发布的前提，与 E4 做不做无关。

**E1（中）实验结果被结束时的源码校验驳回。**

- **位置：** checkout 布局的包装为每个作业都写开始和结束两次源码校验（`compute.py:620-633`）。作业运行期间，研究者在 worktree 里提交或合并，结束校验就不符，实验结果被标为不可用（`tasks.py:517-547`、`runs.py:729,749-754`）。
- 010–012 第 4.3 节明确说过实验不做结束校验。
- **修改：** 只有测试作业做结束校验；实验只做开始校验，即 HEAD 等于登记的提交。
- **测试：** 实验运行期间 worktree 有新提交，结果仍可用。

**E2（中）删掉的暂存永远列着。**

- **位置：** rl 从来不知道某个暂存已经被删（`compute.py:1137-1162`、`cli.py:312-316`、`cards.py:98`），`unused_stages` 和 `--cleanup` 永远列出每一个暂存，每个附带约 93 行脚本。
- **修改：**
  - status 只打一行："可能可删的暂存：N 个，`rl compute steps --cleanup`"。
  - `--cleanup` 打印一个与暂存数量无关的固定脚本，参数是已经了结（C2 的 `settled`）的提交列表。目录已经不在的，脚本自己跳过。
  - 不记录删除：rl 只需要知道哪些提交不再需要，执行处的目录还在不在，由脚本自己看。

**E3（中）每个作业约 150 行 shell，开始时还有整树检查。**

- **位置：**
  - 一次 `rl compute steps --attempt`（pi-env-mcp + git）输出 158 行、11.5 KB。
  - import、handled、`test --record` 还要再附一段约 90 行的删除脚本。
  - 作业开始时跑完整的 `git status`、`git submodule status` 和 `find`，在 Lustre 上是一场元数据风暴。
- **修改：**
  - 脚本按工作区与插件版本只装一次：`$ws/.sr/<版本>/stage.sh`、`remove.sh`、`wrap.sh`。`rl compute install --resource X` 打印安装步骤。
  - `steps` 只打印一行调用，开头先检查脚本在不在；不在就提示先运行 `rl compute install`。rl 不需要记录"已经装过"。
  - 作业开始时的校验只看两件事：`HEAD == sha`，以及 `.ready` 标记。

**E4（中，第 15 节请用户确认）一个只属于 rl 的缓存仓库。**

- **现状：** `connect: local` 的暂存直接在项目仓库上执行 `git worktree add`。项目仓库里还有用户自己的 worktree，所以不能 `git worktree prune`。于是有了 `.id`（inode）、`.gone`、"forgotten" 阶段和 gitdir 校验，约 70 行 shell。远程连接本来就用缓存克隆。
- **修改：**
  - 每种连接都用 `$ws/repo.git`，一个只属于 rl 的裸仓库；`connect: local` 时从项目仓库 fetch 进来。
  - 暂存挂在它上面，删除就是 `rm -rf` 加一次普通的 `git worktree prune`。去掉 `.id`、`.gone`、forgotten 和 gitdir。
  - 暂存与删除在锁（E0）下进行，并带"暂存中"标记。
- **代价：** `connect: local` 时本机多一份仓库对象。不用 `--shared`/`--reference` 借用对象，因为项目仓库 gc 之后，缓存会坏掉。

**E5（低-中）只记录位置，推送用远程名。**

- **位置：** `Attempt.resource` 冻结了配置的一份副本；`placed_resource` 比较 11 个键，再加上 `push_targets`。同一个仓库从 https 改成 ssh 会被当作"另一个地方"，于是推到已经废弃的 URL。这些代码约 110 行，来自评审轮次。
- **修改：**
  - 记录只留位置：resource 名、工作区、布局、源码路径、克隆 URL。
  - 传输方式每次从配置读，推送用远程名（`git push <remote>`）。
  - 仓库身份（规范化之后的远程 URL）不同时打印提醒，不拒绝。

**E6（低）** `runs.py:84-87`：`kind: local` 又给了 `--commit` 时，跳过了 worktree 的脏检查。本机作业跑的是工作树里的代码，有改动时登记的提交与实际运行的代码不符。改为本机 checkout 布局总做脏检查，用 D5 的同一个函数。

**E7（低）** 作业包装把信号映射成 failed，调度器却说 cancelled，于是每次 `qdel` 都产生冲突和 needs_check；`rl run ended` 还跳过已结束的 attempt。改为：包装把信号记为 outcome unknown（raw_state "signal N"），调度器的 cancelled 是更确定的观察，覆盖它，不算冲突。

**E8 规模。** `compute.py` 的 1 162 行中，约 230–300 行是为没有发生过的情形写的：位置与推送对账约 110 行，`.id/.gone/forgotten/gitdir` 约 70 行 shell，脱敏变体与多镜像 porcelain 约 30 行，开发构建兼容约 30 行。E2–E5 之后，预计 `compute.py` 回到 800 行左右。

## 7. F 研究记录、评审与消息

**F1（高）`needs_recheck` 写了没人读。**

- **位置：**
  - `research.recheck_dependents`（`research.py:432-443`）写 `needs_recheck` 与 `recheck_reason`。调用它的有 `set_evidence`、`runs._attempt_refuted`、`runs._late_source` 和 `reject_result`。
  - inbox、status、页面、verify、审核者的 pack、finalize 都不读这两个字段。
  - `workflow.md:69` 却承诺这类记录会"标记为需要重查"。两轮评审还扩大了写入的范围。
- **修改：**
  - 删掉写入（约 40 行）；字段留在 schema 里，旧数据照常能读。
  - 加一个读时计算的函数，列出"这条记录所依赖、但已经不成立的东西"：被驳回的结果、被撤回的证据、作为非证据的运行等。
  - 它的结果显示在三处：假设的检查行、结论评审的材料、finalize 的标记。F7 之前的"非证据标记对结论评审不可见"也并入这里。
- **不加待办事项：** 还没有观察到的损失，第 15 节由用户决定。

**F2（中）"passed" 有两种意思。**

- 结论轮的 passed 要求状态为 passed，有任何未关的发现就是 answered。设计轮则用 `_covering`（这个提交上有 pass 结论）和 `_matter`（方法问题，或中等以上）。
- 后果：结论 pass 上留一条低级的工程备注，最终结论就被标成"未审"。
- **修改：** 设计轮与结论轮共用一条规则：结论是 pass，且没有要紧的（方法问题或中等以上）未关发现，就算通过。

**F3（中）不能关上一轮的发现。**

- **位置：** `reviews.py:619-620` 的 `_earlier_finding` 拒绝关闭更早一轮里的发现，只要那一轮还没结束（answered）。与此同时，pack 只列已结束轮次的旧发现，inbox 把被取代的轮次放到一边，verify 只看最新一轮。
- **后果：** 一个关不掉的孤立发现，会标在每一次派发和每一次证据运行上。拒绝的理由不在原则 2 允许的范围内。
- **修改：** 同一任务里任何更早的设计轮的发现都可以关；pack 与 `task_lines` 跨轮次统计未关的发现。

**F4（中）讨论条目关不掉。**

- **位置：** `messages.py:89-90` 只允许关问题。
- **观察到的损失：** 11-27 的设计记录过，agent 为了停止来回回复，直接改库写了 `closed_at`。
- **修改：** 讨论条目也可以关。

**F5（低）** 回复自己的问题或条目时，收件人是自己（`messages.py:72,76,80`）。改为发给对方。

**F6（低-中）** 只改 `--estimate` 或 `--title` 也会给封存的实验出一个新修订并解封，之后的证据运行就成了"偏离/未封存"，记录是假的。改为标题和估计就地修改；只有 `KEY_FIELDS` 或 brief 改变时才出新修订。

**F7（中）`rl paper link --note-file` 必崩。**

- **位置：** `literature.py:176,181` 调用 `documents.register(tx, prep)` 时少了必需的 `owner`（`documents.py:79`）；文档类型 `paper_note` 也不在枚举里，枚举里是 `literature`。这从 schema 5 重写（9c661bd）起就存在，没有测试。
- **修改：** owner 用 Paper，类型用 `literature`，并加测试。

**F8（低）** `rl refs` 以及问题、回答、讨论的 `--refs` 会拒绝存在的记录：`refs.py:24` 的正则不认 `ATT-0001-1`、`DOC-0001@1`、`H1`、`EH1/1`。改为凡是 `label_of` 或 `labels.resolve` 能解析的都接受，再加上 `@rev`。

**F9（低）**

- `rl upgrade` 对每个项目都报告 DOC-0002/0003 "missing"，并给出错误的建议（`upgrade.py:361-363`）。原因是 `tree.py:559,571` 把摘要编进了 `Document.path`。修改：删掉这项检查，连同 `OLDER_LAYOUT` 一起（第 10 节）；`documents.register` 加一个显式的"新文档"选项，树就不必再改路径。
- 导出时写的是导出 CLI 自己的 `SCHEMA_VERSION`，恢复时又用它覆盖记录里的值。改为导出与恢复都用记录里的 `meta.schema_version`。
- `atomic_write` 写出的文件都是 0600（`util.py:70`）。改为保留原文件的权限，新文件用 0666 & ~umask。
- 轮次是否结束的标记取决于请求的写法（`--recheck-of` 与普通请求不同），统一成一种判断。
- `rl show RV-x` 把讨论打印两次（`research.py:719-720` 与 `cli.py:383-384`），删掉一处。

## 8. G pack、树、引导文字与文档

**G1（高）worktree 里没有 `docs/constraints.md`。**

- **位置：**
  - 科学家和研究者的 cwd 是任务 worktree。
  - pack 打印的是相对路径 `docs/constraints.md`（`pack.py:265-268,195-202`、`cards.py:114-115`）。
  - `tree record` 把这个文件写进主 checkout，并不提交（`tree.py:529-537`），所以 worktree 里没有它。
- **修改：** pack 和卡片里出现的项目文件，一律打印主 checkout 的绝对路径（`bug_reports_line` 已经这样做）。
- **测试：** pack 里的每个路径，从会话的 cwd 都能打开。

**G2（低）**

- 协调者的 pack 把 constraints.md 截到 25 行，却不说明。改为截断时写明"前 25 行，全文见 <路径>"。
- 非 UTF-8 的约束或术语文件会让 pack 和页面崩溃。读取时加 `errors="replace"`。
- `tree record` 删掉整个 `research/tree-draft/`（其他笔记也一起丢了），还说"全部记下"。改为只删它记下的文件。

**G3 过时的文字。**

- `page.py:125-127` 说协调者记录树，实际是建树者。
- `workflow.md:107-115` 说协调者开始时运行 `rl compute sync`，但没有任何卡片这样说。
- `team.md:99` 写 `models.tree` 是 xhigh，而缺省是 opus@high。
- README 说当前设计是 `design/smooth-research-redesign-2026-11-27.md`，它已经移到 `design/old/`。
- `docs/smooth-research-design.html`（11-06）早已过时，删掉；设计的历史留在 `design/old/`。
- `docs/configuration.md`：
  - 第 371 行还写着 `REVIEWS_PER_ROUND` 常量；第 374 行的格式版本过时；依赖与 `--search` 的说明也过时；只读命令表漏了 `session list`；退出码 2/3 没写。
  - `project.py:731` 指向这个不随插件发布的文件。
  - `READ_ONLY` 的提示文字不对，改为从命令表生成。

**G4 去重：引导越短越好。**

- 科学家 pack 里有一段（约 880 字符）与角色卡重复，删掉。
- 路线决定在每一层祖先都打印一次，改为打印一次。
- TREE 卡片与 `tree.TALK` 重复（约 600 字符），只留一处。
- `page.collect` 算了用不到的 reviews 和 findings_open，删掉。
- 已核实卡片和技能里提到的每个 `rl` 命令与选项都存在（`rl setup` 在 `bin/rl` 里）。加一个测试把它固定下来：从卡片、技能和 docs 里抽出 `rl <命令> [--选项]`，逐个确认解析器认得。

## 9. H 启动器、CLI 与打包

**H1（中）`_commit_all` 会提交用户暂存的别的文件。** `cli.py:99-119` 先执行 `git add -A -- .`，之后的 `git diff --cached --quiet` 和 `git commit` 却作用于整个索引。项目目录嵌在更大的仓库里时，用户暂存的其他路径会被一起提交。改为 diff 与 commit 都带 `-- .`；项目目录被 git 忽略时，明确说出来。

**H2（中）构建锁留下后，每条命令静默等 600 秒。** `bin/rl` 的构建锁（mkdir）只在 EXIT、INT、TERM 时清理（`plugin/bin/rl:162-178`）。进程被 HUP 或 KILL 后锁留下，之后每条命令都静默等 600 秒，再以 3 退出，与 CONFLICT 同一个退出码。修改：

- 锁目录里写 pid，`kill -0` 失败就接管；
- 也 trap HUP；
- 等待时打印一次；
- 超时换一个退出码。

**H3（中）** 依赖戳变了时，`uv add` 必须成功才能运行任何命令（`plugin/bin/rl:230-233`）。离线或在沙箱里，每条命令都以 1 退出，尽管现有的 `.venv` 能用（`--read-only` 已经会回退）。改为 `uv add` 失败时警告一句，然后在现有的 `.venv` 上继续。如果库要求更新的记录库，A1 的提示会说明。

**H4（中）`rl start` 悄悄改 pin。** 在已经开始的项目上，`rl start` 总是改写 pin，而且不转发，于是悄悄撤销了 `rl upgrade --use-this`；不记 `project.rl` 事件，actor 还记成 coordinator。`test_pin.py:456` 断言的就是这个行为。修改：

- 只在创建时、或没有可用的 pin 时写 pin；
- 库存在以后，`rl start` 像其他命令一样转发给 pin；
- 只有 `rl upgrade --use-this` 改 pin，并记一条事件。

**H5（低，潜在）hook 的参数错误会阻止宿主。** `rl hook` 遇到参数错误（未知事件、`--host`）以 2 退出，而 Claude Code 把 Stop 和 UserPromptSubmit 的退出码 2 当作阻止。pin 指向较老的 CLI、hooks.json 又较新时就会发生。修改：

- 启动器对 `hook` 命令，把被转发的 rl 返回的退出码 2 换成 0，并输出 `{}`（hook 永不阻止，原则 3）；
- Python 一侧遇到参数错误同样输出 `{}` 并以 0 退出；
- `--host` 改为可选。

**H6（低）** `BrokenPipeError`（如 `rl … | head`）会打印 traceback 和"插件问题"的提示；`--param` 少了 `=` 时抛 ValueError 的 traceback。两处都正常处理。

**H7（低）** `rl resume` 和 `rl start` 在工作做完之后，若 `watch.start` 抛出 HERDR 错误，摘要就丢了。改为先打印摘要，再报告观察者没有开起来。

**H8（低）** `task set --envelope --estimate` 的事件只记了 envelope；带 `--requirement` 时还分成两个事务。改为一个事务、一条事件，列出全部改动。

**H9（低）** `rl start --title` 写进 `Meta.title`，却没人读；页面读的是 `config["title"]`，而 `config_warnings` 把它报成未知键。改为只留配置里的 title，删掉 `--title`。

**H10（低）依赖与环境。**

- `pypdf` 自 9c661bd 起就没再用，却仍被加进每个项目。从依赖里删掉；`uv add` 不会把它从已有项目里删除，但这无害。
- 插件环境 `env-*` 按完整构建 id 命名：本机已有 68 个，共 372 MB，从来不删。改为插件环境只装依赖、按依赖列表的摘要命名（blake2b，不用 SHA-256），rl 的代码像 `run_project` 那样从插件的 `src/` 加载，这样各个构建共用一个环境。
- Stop 和 UserPromptSubmit 在每个会话里（包括非研究会话）都导入整个 CLI，约 210 ms。改为 hook 先找项目，找不到就输出 `{}` 退出，不导入 CLI。
- `build_plugins` 先 rmtree 旧目录再 rename，不是原子的：pin 指向 `dist/` 的项目在构建中途会找不到 rl。改为先建好新目录，用 rename 交换，再删掉旧目录。

**H11 删除。**

- PATH 链接脚本里复制的那段 pin 代码（约 75 行）：改为链接只负责找到已安装插件的 `bin/rl`，转发由 `bin/rl` 自己做。
- `rl hook --host`（未使用）。
- 重复的 `__version__` 与 `DEFAULT_PYTHON`。
- 未使用的 `smooth-research` 控制台脚本。

## 10. 删除清单

删除记录字段的写入不影响读取：字段留在 schema 里，`_decode` 原样透传未知字段。

| 位置 | 删什么 | 约行数 | 为什么可以删 |
|---|---|---|---|
| `tasks.py:1330-1358`、`gitops.py:225-260`、`compute.py:670-700,900-985`、`cli.py:123-132`，及其测试 | 合并候选的保持、同步、修复与推送 | 源码 190，测试 130 | e16e84d 之后不再产生候选，新的 merge-test 被拒（D7） |
| `upgrade.py` | `OLDER_LAYOUT`、`older_layout()`、`move()`、`rl upgrade --move`、"missing" 检查及对应的 `ADJUST` 行 | 120 | `OLDER_LAYOUT` 自重新设计以来一直为空；"missing" 是误报（F9） |
| `tasks.py:1270-1281`、`verify.py:27-70`、flags 的旧文本解析 | 运行时解析旧文本 | 60 | 移进迁移 9（D8） |
| `compute.py` | `.id/.gone/forgotten/gitdir`、位置对账、多镜像 porcelain、脱敏变体、开发构建兼容 | 230–300 | E2–E5 |
| `research.py:432-443` 及调用处 | `needs_recheck` 的写入 | 40 | 没人读；改为读时计算（F1） |
| `usage.py`、`herdr.py`、`launch.py`、`observe.py` | 用量残留、`herdr.integration`、`launch.answer_new`、Codex `/status` 抓取 | 170 | B7 |
| `tasks.py`、`flags.py`、`runs.py` | `hypothesis_task_of`、`phase_of`、`shell_quote`、`runs_disposed` 包装、`flags.is_flaggable`、accept 里的 `if fl:` 写入、`merge_proc` 写入、"force" 标记代码 | 40 | 没有调用者 |
| `reviews.py`、`inbox.py`、`roles.py` | `latest_round`、`latest_tree_round`、`tree_passed`，只被测试用的 `covers` 和 `open_blockers`，`inbox.round_author`（重复），`roles.need` 中被忽略的参数，`escalated` 分支 | 45 | `_v6` 关闭了所有 escalated 轮次，此后不可达 |
| `labels.py`、`page.py`、`refs.py`、`observe.py` | `relabel`、`names`、`_ID_IN_TEXT`；页面死代码与 timeout 分支；`note`/`note_cap`/`NOTE_CHARS`；`_recovered` 的字符串格式（开发构建）；手拼的 `stopped()` 键；`pass_of` | 60 | 没有调用者，或所有调用者都传 None |
| `schema.py`、`snapshot.py`、`labels.py` | `Ticket.segment`、`segment` 枚举、`blocking(segment)` 被忽略的参数、`Session.context_tokens`；`labels._label` 的 CORRUPT 防护；doctor 的 attempt→缺 run 检查；恢复时的 `data_version` 复查 | 30 | 没人读写；标签自 schema 5 起必填；记录从不删除 |
| `plugin/bin/rl`、`cli.py`、`pyproject.toml` | 链接里的 pin 副本、`--host`、`--title`、`pypdf`、重复的常量、控制台脚本 | 100 | H9–H11 |
| `docs/smooth-research-design.html` | 过时的设计页 | — | G3 |

保留，不删（原则 4）：

- `pack` 与 `verify` 里对过去裁决的显示；
- `tree` 任务的处理；
- `merge-test` 这个 purpose（旧记录里有）；
- `parallel_limit` 与 `scientist_limit` 两个字段（`_v6` 通过会校验字段名的 `tx.update` 清空它们）。

## 11. 记录格式与迁移（schema 9）

**为什么升到 9：**

- LatticeDB 的存储格式单向变化，需要在第一次写入前备份（A1）；
- 新字段 `Session.needs_decision_at`（B2）；
- 开始写 `Task.accepted_at`，这个字段已存在（A5）；
- 新项目的 `Meta` 记项目标识（D2）；
- 旧文本的运行时解析移进迁移（D8）。

**迁移 8 → 9**（`upgrade.MIGRATIONS`，沿用"排他锁下先备份再迁移"）：

1. 已验收任务的 `accepted_at` 从验收事件回填；找不到就留空，事项退回用 `updated_at`。
2. 缺 `branch`/`worktree` 的任务按旧规则填上（D2）。
3. 从旧文字填 `merge_contained` 与 `flags.about`（D8 的解析搬到这里）。
4. 暂存：0.7.0 没有发布，格式 8 的 worktree 布局只可能出现在开发项目里。`Attempt.resource` 里第 6 节不再用的键保留（`_decode` 原样透传），布局名不改。
5. `needs_recheck` 不动：不再写，也不再读。

**冻结样例：**

- schema 8 的快照样例已经在 aa9f534 冻结。
- 再冻结 A1 的格式 8 库文件（0.15 写的），以及 schema 9 的样例。
- 迁移测试：升级前有一个在途的 attempt（ATT-0002-1 running）和一个未交付的任务（T-0002），升级后能继续记录结束、交付和验收。冻结的在途工作从没有在升级后继续过，这正是迁移最容易出错的地方。

**不变：** schema 5 以前的项目仍不支持（11-25 的一次性例外）。

**升级说明**（`docs/configuration.md` 的升级一节）：

1. LatticeDB 是单向升级；说明备份的位置和回退步骤。
2. 旧观察者会在下一拍退出，用 `rl resume` 重开。
3. 先关掉运行 0.6.0 之前插件的会话。
4. 剩下的 `sr-accept/*` 候选分支的清理命令。
5. 版本号改为 0.8.0。0.7.0 的构建 id 已经出现在开发项目的 pin 里，换一个版本号可以避免混淆。

## 12. 测试

- 每项修改带自己的测试，见上文各项。
- 新的守护测试，把审查中的复现固定进仓库：
  - 查询数（A6）；
  - 格式 8 库文件（A1）；
  - 卡片里的命令都存在（G4）；
  - pack 里的路径都能打开（G1）；
  - 事项键含原因实例（B2、C1）。
- 组织方式：
  - 新测试按子系统放：`test_store`、`test_sessions`、`test_inbox`、`test_tasks`、`test_compute`、`test_research`、`test_cli` 等。
  - 改到某个按评审轮次命名的文件时，就把相关测试搬过去，不做一次性的大搬迁。
  - 五份假 herdr 合成 `conftest.py` 里的一个。
- 全套用 `-n 8` 跑，约 1 分钟。性能守护只数扫描次数，不计时。

## 13. 实施顺序与评审点

| 步 | 内容 | 评审点 |
|---|---|---|
| 1 | A：LatticeDB 0.18.1、schema 9 的骨架与备份路径、A2–A7 | 1 |
| 2 | 第 10 节中独立的删除：候选、`OLDER_LAYOUT`、死代码、B7 | 与第 3 步一起评审 |
| 3 | B、C：会话与待办规则、事项键 | 2 |
| 4 | D、F：任务与验收、研究记录与评审 | 3 |
| 5 | E：E0 先在 Miyabi 上确认 flock，再做暂存的修改 | 4 |
| 6 | G、H：文字与启动器；迁移 9 定稿、冻结样例、版本 0.8.0、重建 `dist/` | 5（发布前整体评审） |

每个评审点按 AGENTS.md 第 5 条：codex（gpt-6.2-astra，high）按 `design/review_prompt.md` 审核，最多三轮。

## 14. 不改的与不采纳的

- **完整的"每次计算一个快照"重构：** 0.18.1 下一次计算只要 0.7 s。等真实项目超过 2 s 再议。
- **Meta 按 id 查找、Event 的索引、索引迁移步骤：** 在 0.18.1 下都不需要。以后要加索引时，必须同时加上"确保索引存在"的迁移步骤；A1 的库文件样例会让遗漏在测试里暴露出来。
- **按 herdr 名字寻址 agent：** 可以去掉重新绑定与 pane 复用这一类代码，但还没有观察到损失。
- **以下两项在 0.18.1 下各不到 1 s，不改：**
  - 页面几乎每拍都重画，因为会话的记账写入会抬高 `data_version`；
  - 打开会话时持排他锁做一次完整计算。
- **hook 路径上的依赖更新丢了"提交 pyproject.toml 和 uv.lock"的提示：** 交互路径已经会打印；D3 之后，ff 失败也会报告 git 的真实原因。不另加提醒。
- **把未跟踪文件写进记录：** D5 只做提醒。
- **为 `needs_recheck` 加待办事项：** 第 15 节由用户决定。
- **没有人提到的命令**（`evidence set`、`hypothesis defer`、`phase add`、`paper access`、`run reject-result`、`digest`）：保留。它们是改正记录的手段，删掉会让如实记录少一条路。
- **观察者键入时覆盖用户在协调者 pane 里还没发出的草稿：** 只是推断，没有观察到。
- **树的请求不能撤回：** 没有人遇到过。
- **`.claude/worktrees/agent-a8d134e137ac90a8a`（96 MB）及本地分支 `worktree-agent-a8d134e137ac90a8a`：** 一次 Claude 会话留下的 worktree，不属于项目代码，删不删由用户决定。

## 15. 待用户决定

已经决定：LatticeDB 升级到 0.18.1（用户 12-01）。

需要用户选择：

1. **E4：** 本机连接也用 rl 自己的缓存仓库？代价是本机多一份仓库对象；换来的是删掉约 70 行 shell 与 inode 判断，删除也变成普通的 `git worktree prune`。推荐采用。
2. **D2：** 新项目的分支与 worktree 名带项目标识（`sr/<标识>/T-x`）？这是用户看得见的变化；已有项目不变。推荐采用。
3. **F1：** 依赖已经失效的记录，要不要生成待办事项？推荐不加，只在结论材料和 finalize 里显示。

作者的决定，用户可以推翻：

- 升到 schema 9，不改写格式 8（理由见 A1、第 11 节）；
- agent 不在后，观察者重开它的会话（B1，依据原则 3 与 12-01 的决定）；
- `rl start` 不再改 pin（H4）；
- 发布版本为 0.8.0；
- 测试逐步按子系统重组。

## 16. 审查方法与证据

- **分工与核对：** 八个子系统并行审查：会话；远程运行与暂存；树、pack、卡片与页面；待办与观察者；任务与 git；研究记录、评审与消息；CLI、配置与打包；存储、schema 与升级。每个子系统都按 `review_prompt.md` 的方法写了复现，关键结论我逐条在代码里核对过。
- **性能测量：** 在 llm-opt 库的副本（没碰在用的库）和合成数据上测，用 `uv run --with latticedb==0.18.1` 对比 0.15.0 与 0.18.1。
- **没有挖掘运行数据**（按约定）。
- **复现脚本：** 留在审查会话的临时目录，没有入库。第 12 节的守护测试会把关键的复现固定进仓库。

## 17. 评审的处理

（codex 审核后补。）
