# Smooth Research：llm-opt 问题记录 010–012、远程代码暂存（snapshot → detached worktree）与观察者职责的修改设计

2026-11-30 · 草案（第 6 节为同日新增的规则），待评审，未实现

来源有两部分：

- `/home/yu/workspace/llm-opt/docs/bug-report/` 的 010–012（001–009 已由 `design/old/smooth-research-llm-opt-bugfix-2026-11-30.md` 与 `smooth-research-preflight-worktree-cleanup-2026-11-30.md` 处理）。
- 用户 2026-11-30 在 llm-opt 协调者会话里提出的问题：本地 + Miyabi 的方式“总会产生大量 snapshot”；任务已经用 worktree 隔离，为什么还要 snapshot。讨论后用户选定方案：远程用 `git worktree add --detach` 代替 `git archive` 快照，只读、跑完即删、子模块单独处理（第 4 节）。
- 用户同日要求梳理“观察者该做而没做的事”，选定三项：用量上限停摆的识别与恢复、主机健康提醒、该清理未清理的提醒（第 5 节）。
- 用户同日要求把 llm-opt 的“插件问题记录”规则变成插件对每个角色的规则：运行时发现由插件引起的错误，记到项目的 `docs/bug-reports/` 下（第 6 节）。

按 AGENTS.md 第 4 条，本文是事前参考，实现时按实际情况调整并回写。代码位置以 c109a6d 为准。

## 0. 结论一览

| # | 根因（已核实） | 修法 | 主要位置 |
|---|---|---|---|
| 010 | 旧验收流程在 `temp_checkout` 里建 `sr-accept-*` 临时 checkout，进程被杀时 `finally` 不执行 | **已由 001 的修法消除**：验收不再建临时 checkout（现在的合并候选是 `sr-accept/` 分支，`gitops.CANDIDATES`）。不改代码（用户决定，第 9 节）；llm-opt 的遗留目录已手动清理 | — |
| 011 | 存储锁是“轮询 + 非阻塞 flock”，读者随时能拿共享锁；多个会话频繁 `rl status/pack/inbox` 时写者一直拿不到排他锁（写者饥饿），60 秒后 `LOCKED`。通知步骤因此失败，而它本可安全重试 | ① 锁改为写者优先（加一个闸门锁）；② 通知（`wake`）遇 `LOCKED` 退避重试，因为记 told 是幂等的；③ 恢复观察者“打开会话”的能力，但只限一种情形：有待办、没有会话、通知没送到（第 2.3 节） | `store._lock`、`sessions.wake`、`watch.look`/`watch.beat`、AGENTS.md 原则 3 |
| 012 | ① `expected_end` = 登记时刻 + `--minutes`（`runs.py:166`），不是开始运行的时刻；② `job-overdue` 规则（`inbox.py:563`）把 `queued`/`prepared` 也算进去，且**不看 `handled_at`**（只有 `job-ended` 那一支看），所以 `rl run handled` 对它无效；③ 13 个 attempt 先后过期，每个都是新事项，Stop 钩子各拦一次，观察者过了 deadline 还会再提醒 | ① 预计结束从进入 `running` 的那次观察起算；`queued` 不判超时；② `handled` 对 `job-overdue` 生效：在状态或观察变化之前不再出现；③ `rl run handled` 的帮助写明逗号分隔；④ `rl run record` 的 `LOCKED` 由 011 的写者优先解决 | `runs.record`、`inbox.jobs`、`cli` |
| 暂存 | 远程 run 用 `git archive` 把每个提交解到 `<ws>/snapshots/<sha>/`，只读、从不删除；`tests: job`（login 模式强制）让每个被测提交都暂存一份；`git archive` 不含子模块内容 | 远程暂存改为 `git worktree add --detach`（从 `<ws>/repo.git` 或共享 checkout 的仓库）到 `<ws>/src/<sha>`，初始化子模块，`chmod -R a-w`；作业首尾校验 HEAD 与干净；最后一个用它的 attempt 导入或处理完后打印删除步骤；共享文件系统上的测试作业直接在任务工作树里跑，不暂存。无 git 仓库的上传路径（pi-env-mcp upload）保留 archive 并补上子模块 | `compute._sync_steps`、`compute.locations`、`runs`、`tasks.test`、workflow.md |

| 观察者 | 观察者只看已开会话的“没送到/等太久”；agent 因用量上限停住、磁盘将满、负载过高、合并后未清理的 worktree 与暂存，都没人报告 | ① 识别用量上限停住的会话，报告并在恢复后重新交付；② 本机磁盘与负载低于/高于阈值时报告；③ 列出该清理而未清理的 worktree 与远程暂存。②③ 只报告不处理 | `watch.py`、`launch.py`、`inbox.py`、`cli.status_lines`、`page.py`、`project.py` |
| 问题记录 | “插件问题记录”只是 llm-opt 约束文件里的规则，其他项目的插件问题随会话丢失 | 所有角色共用的卡加一条：插件引起的错误记到项目根的 `docs/bug-reports/NNN-slug.md`；pack 头部给出绝对路径与版本；`rl --version`；未处理异常时提示记录，钩子不因内部错误拦截 | `cards.COMMON`、`pack.build`、`cli.main` |

记录格式：012 的“从 running 起算”只改 `expected_end` 的写入时机，暂存位置写在已有的 `resource`/locations 字段里，`handled_at` 已存在。预计**不需要升 schema**；实现时若要给 attempt 加字段（如 `staged`），按原则 4 升 schema 8 并写迁移。

## 1. 010 验收临时 checkout 残留

### 1.1 核实

- 现在的 `src/` 里已没有 `temp_checkout`；`sr-accept` 只剩 `gitops.CANDIDATES = "sr-accept/"`（分支名前缀）和 `compute.py:283/545` 推送合并候选分支。新流程不再产生 `sr-accept-*` 目录。
- llm-opt 的 3 个遗留目录已于 2026-11-30 由协调者手动删除并 `git worktree prune`。

### 1.2 修法

不改代码（用户 2026-11-30 决定）。理由（原则 5）：新流程不再产生这类目录，这是一次性的遗留；llm-opt 已清理，没有其他用旧版跑过的项目。只在升级说明里写一句：旧项目若 `git worktree list` 中仍有 `*/sr-accept-*/co`，执行 `git worktree remove --force <p>; rm -rf <dir>; git worktree prune`。

## 2. 011 通知因存储锁失败且不重试

### 2.1 核实

- `store._lock`（`store.py:345` 起）：读写都用 `flock(..., LOCK_NB)` 每 50 ms 轮询，`LOCK_TIMEOUT_S = 60`。读者拿 `LOCK_SH` 不受等待中的写者影响。多个会话、观察者、hook 交替读时，共享锁几乎一直有人持有，写者在 60 秒内可能一次也拿不到 `LOCK_EX`。错误文本里的 `no writer holds it, so readers do` 正是这种情况。
- `rl review request` 先写评审记录（成功），再调用 `sessions.wake`。`wake` 要写会话记录（told、打开会话），遇 `LOCKED` 走 `except RLError`（`sessions.py:494`），只返回 `could not notify ...`，不重试。
- 观察者不开会话（原则 3），所以没有会话的评审者不会被补送。`rl status` 的 `work but no open session` 能看到，但作者和协调者都不一定去看。llm-opt 的 RV-0034 就停在这里，直到作者手动 `rl session open`。
- 同一根因还造成 012 里 `rl run record --state ended` 失败（ATT-0321-1），以及高负载下连续 `rl run record` 超过 120 秒。

### 2.2 修法

1. **写者优先。** 加一个闸门锁文件 `research/state/write.gate`：
   - 写者：先阻塞（带 60 秒超时）拿闸门的 `LOCK_EX`，再轮询数据锁的 `LOCK_EX`；拿到后保持闸门直到写完。
   - 读者：先拿闸门的 `LOCK_SH`（瞬时；写者持有闸门时等待），拿到数据锁的 `LOCK_SH` 后立即释放闸门。
   - 效果：写者一旦开始等，新读者排在它后面，已有读者读完即可写。读者的等待不超过一次写的时间。
   - `--read-only` 模式不建闸门文件，只在存在时使用。
2. **通知重试。** `wake` 遇 `LOCKED` 时退避重试（例如 1、3、9 秒，共约 15 秒）。理由：通知只是指针，记 told 是幂等的，不存在 `store.py:358` 里“重复执行会写两次”的问题。仍失败时照旧返回 `could not notify`，事实已在记录里。
3. **观察者打开没送到的会话**（用户 2026-11-30 决定恢复，见 2.3）。
4. 实现时核对：`rl status`、`rl pack` 是否在持有读锁期间调用 git 或 herdr（耗时操作应移到锁外）。

### 2.3 恢复观察者的“打开会话”能力（限定情形）

**为什么当初去掉。** 11-27 的重新设计（`design/old/smooth-research-redesign-2026-11-27.md` 第 1 节表格、3.4）把旧 watcher 的职责全部拿掉：旧 watcher 每 30 秒包办开会话、替会话认领任务、关会话、超时上报、换模型等，每个 agent 的下一步都依赖它。改为“交出工作的命令负责通知接手的会话（没开就打开）”，观察者只补送和提醒。

**现在的缺口。** 命令负责打开会话，但命令的打开步骤本身会失败（011：锁忙；herdr 一时不响应）。失败后，观察者对“没有会话”的收件人什么也不做（`watch.look` 只处理已开的会话），用户只能在 `rl status` 的“有事却没开会话的”里看到。llm-opt 的 RV-0034 就停在这里。观察者补送通知本来就是它的职责，“对方没有会话”是通知没送到的一种，打开会话是把通知送到的唯一办法。

**恢复的范围（只此一种）。** 观察者每一拍，对满足全部条件的收件人调用与命令相同的 `sessions.open_session`：

1. 它有待办事项，且其中至少一项从未送达（不在 told 里）；
2. 它没有活着的会话（`sessions.live` 查不到 pane，且不在“正在启动”状态）；
3. 最早那项未送达的事项已等了至少两拍（给命令自己的打开步骤留时间，避免和命令同时开）；
4. 它最近一次会话不是被手动关闭的（事件 `session.closed ... closed by hand` 晚于该事项出现）：用户或协调者有意关掉的，不替他们打开，只在 `rl status` 照旧列出；
5. 收件人不是协调者和建树者（与用户对话的会话，由 `rl resume` 和 hook 处理）。

每拍最多打开一个会话（机器负载与 herdr 压力），打开后记事件 `session.opened <name> by observer (undelivered <item>)`。打开失败只记一行，下一拍再试。

**仍然不做的**：认领或分配任务、关会话、换模型、清上下文、超时逐级上报、收尾合并。研究推进仍不依赖观察者：它不在时，命令照旧负责打开会话，`rl resume` 照旧打开所有有事却没开着的会话。

**要同步修改的文字。**

- AGENTS.md 原则 3 第 3 小条，改为：“后台进程（如观察者 `rl watch`）只观察、提醒和补送：重画研究页，补送没送到的通知（对方没有会话时打开它，见 011 设计 2.3 的条件），提醒等太久的事，报告停在对话框里的会话。它不认领、不关会话、不改研究记录；它停了，只是少了这些。”
- `watch.py` 模块说明第 10 行的 “It opens no session” 改为限定说法；`docs/configuration.md` 与 workflow.md 中对观察者的描述同步。

原则 5 的答案：防的损失是 RV-0034 那样评审一直挂起、任务无法派发；不能只靠说明解决，因为作者往往没注意到那行 notice，而“谁没被送到”只有记录与 herdr 的状态一起才知道。

## 3. 012 排队中的 attempt 被判超时，`handled` 清不掉，Stop 钩子反复拦截

### 3.1 核实

- `runs.register`（`runs.py:166`）：`expected_end = now + minutes`，在登记时写死。之后记 `queued`/`running` 都不改它。
- `inbox.jobs`（`inbox.py:563`）：`expected_end <= now` 且状态是 `queued/running/unknown/prepared` 就出 `job-overdue`，没有任何 `handled_at` 判断。`handled_at` 只在 `job-ended` 一支被看。所以 `rl run handled` 对超时提醒完全无效，与记录中的现象一致。
- Stop 钩子（`hooks.stop`）每个事项只交一次（按 `Item.key`，`type:subject:to`）。T-0024 的 13 个 attempt 先后过期，每个都是新事项，所以钩子拦了约 14 次；观察者在过了 `agents.deadlines`（llm-opt 设为 20 分钟）后对每个再提醒一次。钩子本身没有 bug，问题在事项本不该出现。
- `cli.py:1131`：`handled` 的 `attempts` 是一个位置参数，由 `L()` 按逗号拆分，帮助里没写。

### 3.2 修法

1. **预计结束从开始运行起算。** 登记时只记下 `minutes`（已在 run 上，`runs.py:160`），`expected_end` 留空；第一次记录 `running`（`rl run record --state running` 或执行器回调）时，写 `expected_end = observed_at + minutes`。
   - 旧记录：已有 `expected_end` 的 attempt 保持原样。
   - `prepared` 且从未有观察的：仍需提醒“是否忘了提交”，但按 `registered_at + minutes` 判断（保持现行为）。
2. **`queued` 不判超时。** 排队多久由执行器决定，不是作业丢失的信号。可选：排队超过很长时间（例如 24 小时）才提醒一次。
3. **`handled` 对超时提醒生效。** 在 `job-overdue` 分支跳过 `handled_at` 晚于最近一次观察（`last_observed_at`）且状态没变的 attempt；之后有新观察或状态变化，提醒才可能再出现。
4. **帮助文字。** `attempts` 的帮助写成 `comma-separated attempt ids (ATT-x,ATT-y)`；空格分隔时的报错里也提示用逗号。
5. 不加“预计开始时间”或 `--after ATT-x` 一类参数（原则 5：从 running 起算已经覆盖串行循环的情况）。

## 4. 远程代码暂存：snapshot 改为 detached worktree

### 4.1 问题与核实

- `compute._sync_steps`（`compute.py:257` 起）：三种连接方式都用 `git archive` 把提交解到 `<ws>/snapshots/<sha>/`，`chmod -R a-w`，同一提交只暂存一次。插件没有任何删除暂存的步骤。
- `compute.steps` 已注明 `git archive` 不含子模块内容（`compute.py:200`），只提示“在计算侧准备”，没有给出做法。llm-opt 的 `vendor/muon-moe-routing` 正是这种情况。
- `compute.tests: job`（login 模式强制）让每次测试都作为作业运行，每个被测提交都要暂存一份。这是用户在旧项目里看到“大量 snapshot”的主要来源。
- 用户的质疑：已经用 worktree 隔离了任务，为什么还要 snapshot。核对后的回答是：任务 worktree 隔离的是任务之间，但它自身是可变的。作业排队几小时期间研究者还在同一工作树里提交，Python 的延迟导入和运行中途读配置也会读到新文件，所以正式运行需要一份不变的代码。在远程（非共享）模式下，代码本来也要传过去。结论：**不变的暂存仍然需要，但形式、粒度和生命周期都可以改。**

### 4.2 暂存的形式：detached worktree

| | `git archive` 快照（现在） | `git worktree add --detach`（改后） |
|---|---|---|
| 体积/速度 | 每次完整拷贝 | 共用 `repo.git` 的对象，只检出文件 |
| 可校验 | 脱离 git，只能信记下的 commit | 随时 `git rev-parse HEAD`、`git status --porcelain` |
| 不变性 | `chmod -R a-w` | 同样 `chmod -R a-w`；本质可写，靠权限和校验保证 |
| 独立性 | 不依赖仓库 | 依赖 `repo.git`；仓库被删或 `git worktree prune` 误伤时作业出问题 |
| 子模块 | 不含 | 每个暂存 `git submodule update --init --recursive`；删除时 git 拒绝（见 4.4） |
| 并发 | 互不影响 | NFS 上并发 `worktree add` 可能撞 `.git` 锁，需串行 |

**规则：**

1. `code: git`（远程有 `<ws>/repo.git`）和 `connect: local`（共享文件系统，可直接用项目仓库）：用 detached worktree，路径 `<ws>/src/<sha>/`。
2. ~~无仓库的上传路径保留 `git archive`~~（用户 2026-11-30 决定，见第 9 节）：远程资源默认只用 GitHub。代码一律推到 GitHub 私有仓库（`compute.repository: github-private`），主机从它 clone/fetch 到 `<ws>/repo.git`，再按本节建 detached worktree。`pi-env-mcp` upload tar 的路径不再作为默认；配置里显式写了 `code: archive` 的旧项目照旧可用（不删读旧配置的能力），但打印一行提示建议改为 `code: git`。
3. 暂存脚本（打印给 agent 执行，rl 仍不连接资源）：
   ```sh
   set -eu
   ws=...; sha=...; src="$ws/src/$sha"
   exec 9>"$ws/src/.stage.lock"; flock 9                      # 串行，避免 repo.git 的锁冲突
   if [ -d "$src" ] && [ "$(git -C "$src" rev-parse HEAD)" = "$sha" ]; then echo "already staged: $src"; exit 0; fi
   [ -e "$src" ] && { chmod -R u+w "$src"; rm -rf "$src"; git -C "$ws/repo.git" worktree prune; }
   git -C "$ws/repo.git" worktree add --detach "$src" "$sha"
   git -C "$src" submodule update --init --recursive
   chmod -R a-w "$src"; echo "staged: $src"
   ```
   子模块的 URL 要在主机上可读（`.gitmodules` 里的地址；私有仓库需要主机上的 deploy key 或 token）。暂存前检查一次，读不到时报告，不回退到不含子模块的暂存。
4. `compute.locations` 的 `snapshot` 键保留（旧 attempt 记录里有），新值指向 `<ws>/src/<sha>`；旧项目已有的 `<ws>/snapshots/<sha>` 不动。

### 4.3 运行时校验

作业包装（`rl compute steps` 打印的启动步骤）在作业开始和结束时各执行一次：

```sh
test "$(git -C "$src" rev-parse HEAD)" = "$sha" && test -z "$(git -C "$src" status --porcelain --ignore-submodules=none)"
```

结果写进 manifest（`source_check: {start: ok|mismatch, end: ok|mismatch}`）。`rl run import-result` 读到 `mismatch` 时照常导入，并在结果上留标记 `source-changed`（原则 2：记下事实、留标记，由审核者判断；运行的代码与登记不符时，该结果不能作为证据，结论评审据此判断）。

### 4.4 生命周期：用完即删

- 一个暂存被同一资源上、同一提交的所有 attempt 共用（一个实验的各臂共用一份）。
- `rl run import-result` 和 `rl run handled` 之后：如果该资源上已没有用这个提交、且未结束或未导入的 attempt，输出里打印删除步骤：
  ```sh
  chmod -R u+w "$src" && rm -rf "$src" && git -C "$ws/repo.git" worktree prune
  ```
  直接 `rm -rf` 加 `prune`，因为带已初始化子模块的 worktree 会被 `git worktree remove` 拒绝（llm-opt 11-30 实测，`submodule deinit -f` 之后仍拒绝）。
- 新增只读命令的一个子模式：`rl compute steps --cleanup [<资源>]`，按记录列出可删除的暂存（没有未结束/未导入的 attempt 引用）并打印脚本，用于补删和旧项目的 `<ws>/snapshots/` 清理。rl 不连接主机、不自己删除，与现有 compute 设计一致。
- 原则 5 的答案：防的损失是用户实际遇到的暂存目录无限增长；不能只靠说明，因为“哪些还在用”只有记录知道。

### 4.5 测试不暂存

- `compute.tests: job` 且资源是 `connect: local`（共享文件系统）时：测试作业直接在任务工作树里运行（路径对计算节点可见），不暂存。作业首尾做 4.3 的同样校验，并结合 008 的修法：测试期间工作树变了就不记录该结果。
- 非共享的远程资源（ssh、pi-env-mcp）上的测试作业仍要暂存，按 4.4 在导入后删除。
- 角色卡与 workflow.md 写明推荐做法：开发和测试尽量在本机（`compute.coordinator: local`、`tests: local`），只有封存后的实验才送到集群。

### 4.6 风险

- `repo.git` 是所有暂存的依赖：文档写明不要手动删或移动它；`git worktree prune` 只清已不存在的目录，安全。
- `git gc` 不会回收被 worktree HEAD 引用的提交，安全。
- 只读权限会妨碍工具在源码目录里写缓存（`__pycache__`、uv 构建）：启动步骤设 `PYTHONDONTWRITEBYTECODE=1`；Python 环境本来就在暂存之外（workflow.md 的 Python environments）。
- 多个项目共用一个 `repo.git` 不支持（一个项目一个 workspace，沿用现规定）。

## 5. 观察者新增的三项职责

三项都遵守原则 3：观察者停了，研究照样推进，只是少了这些报告；②③ 只报告，不删除、不处理；① 的“重新交付”属于补送通知。

### 5.1 用量上限停住的会话：识别、报告、恢复后重新交付

**观察到的损失（llm-opt，11-29 至 11-30）。**

- RQ-0002 于 06:52:06 键入协调者 pane（事件 `notice RQ-0002 decision-request to coordinator: typed`），协调者直到 11:31 用户说话时才处理，约 4.7 小时；其间 Claude 的用量上限生效（用户回到会话时看到 “Your claude.ai usage limit has reset”）。
- 11-29 晚至 11-30 凌晨，T-0015、T-0016、T-0021 三个假设结论在协调者处等了约 8 小时。
- 这段时间里，等协调者的事全部停住，`rl status` 和研究页都没有任何说明。命令和 hook 都依赖 agent 自己在动；agent 停住时，只有观察者还在看。

**识别。** 观察者每拍对每个开着的会话已调用 `launch.bound` 得到 herdr 状态。新增：状态为 `idle`/`done`/`unknown`，或最近一次 `type_items` 结果是 `unconfirmed` 时，读一次 pane 底部（`herdr.read`，只读可见区），按宿主匹配用量上限的文字：

- `launch.py` 增加 `LIMITED = {"claude": (...), "codex": (...)}`，与现有 `UNSEEN`（未被 herdr 识别的对话框）同一写法；只看屏幕底部若干行，避免匹配到对话中引用的文字（与 `unseen` 相同的规则）。具体文字实现时从两个宿主的真实输出取样（Claude Code 的 “usage limit”/“limit reached … resets …”，Codex 的 “You've hit your usage limit …”）。
- 能从文字里解析出恢复时间（如 “resets 3am”、“try again at …”）就记下；解析不了记 `None`。

**记录。** 会话记录上新增 `limited: {since, resets_at, excerpt}`（与 `needs_decision` 同类，观察者本来就写会话的 told/reminded/needs_decision）。屏幕上不再出现上限文字、或 herdr 看到它重新 `working` 时清除。新字段按原则 4 处理（与第 2 节的闸门文件、第 3 节的字段一起评估是否升 schema 8）。

**报告。**

- `rl status` 新增一节 “stopped by a usage limit”：会话名、从何时起、预计恢复时间、它手上等着的待办数。
- 研究页顶部横幅（与“观察者可能停了”的横幅同一位置）。
- 停住的是协调者以外的会话时，协调者待办出现一条 `session-limited NAME`（只报告，键含 `since`，同一次停摆只出现一次）。停住的是协调者时，这条进 `user` 的待办（`rl status` 的 waiting on you），因为此时只有用户能看到。

**恢复后重新交付。**

- `resets_at` 已过，或上限文字消失时：清除该会话上因 `unconfirmed` 累积的键入次数（`TYPE_TRIES` 计数，llm-opt 002 的修法），再把它所有未送达的待办按正常补送键入一次。这样停摆期间被跳过的事项不会因为“已试三次”而永远不再键入。
- 解析不出恢复时间时，每 30 分钟试键入一次（一条简短的 notice），`herdr.submit` 确认它开始工作就算恢复。
- 不发 “continue” 之类与待办无关的指令：只交付记录里的待办，事实仍在记录里。

**原则 5 的答案。** 防的是上面两次 4.7 小时和 8 小时的停摆无人知晓；只能由观察者做，因为停住的 agent 自己什么都不会做，hook 也不会触发。

### 5.2 主机健康提醒：磁盘与负载（只报告）

**观察到的损失。** T-0023 的 E-2 第一次运行因根分区写满（ENOSPC）失败（RES-0103）；同一时期主机 load average 约 23，`rl run record` 连续超过 120 秒、`rl run record --state ended` 因锁超时失败（012 第 5 条）。两件事事后才从 researcher 的局限说明里看到。

**检查（只看本机，rl 不连接远程资源）。** 每拍（或每 `agents.health_minutes` 分钟，默认 5）：

- 磁盘：`shutil.disk_usage` 检查这些路径所在的文件系统（去重）：项目根、`worktrees_dir`、`research/state`、`research/artifacts`、`$TMPDIR`（缺省 `/tmp`）。阈值 `agents.health.disk_min_gb`（默认 20）与 `disk_min_percent`（默认 5），任一低于即报。
- 负载：`os.getloadavg()[0] / os.cpu_count()` 高于 `agents.health.load_per_core`（默认 1.5）且持续两拍以上才报，避免短时尖峰。
- 不检查 GPU 显存、网络文件系统延迟等（原则 5：没有观察到的损失）。

**报告。**

- 协调者待办 `host-health`，正文如 `disk / 剩 8 GB（2%）：/home/yu/workspace/llm-opt-worktrees`、`load 23.4 on 32 cores`。键含等级（例如磁盘按 20/10/5 GB 分档），跨档才算新事项，不每拍重复。恢复到阈值以上时事项自然消失（待办按记录与当前状态现算）。
- `rl status` 一行 `host: disk ok / low …; load …`；研究页显示同一行。
- 不删除文件、不停作业、不限制并发（原则 1：不调度）。

**原则 5 的答案。** 防的是 ENOSPC 让运行失败、高负载让 rl 命令超时而无人提前知道；“更短的说明”无法代替，因为没有人会在每次运行前手动查磁盘。

### 5.3 该清理而未清理的东西（只报告）

**观察到的损失。** llm-opt 到 11-30 累计 30 个任务 worktree（各含 .venv，在 NFS 上），合并后一个都没删；用户随后定了“合并后由验收者清理”的规则（llm-opt `docs/constraints.md`），但规则靠人记得。第 4 节的远程暂存也会有同样的问题。

**报告两类。**

1. **本机 worktree**：任务 `accepted` 且 `merge_state: merged`（或 `cancelled` 且没有未合并提交），`gitops.worktree_path` 仍存在，且结束已超过 `agents.deadlines`。观察者能直接看本机路径，所以这类做成待办：`cleanup-worktree T-x` 给该任务的验收人（事件 `task.accepted` 的执行者）；验收人的会话已关时给协调者。目录删掉后事项自然消失。
   - 这类事项**不触发** 2.3 的“打开会话”（只有工作事项才触发），避免为清理目录重新拉起已关的科学家。
2. **远程暂存**（第 4.4 节）：按记录算出某资源上已无未结束/未导入 attempt 引用的 `<ws>/src/<sha>`。观察者看不到远程目录，删没删也没有记录，所以**不做待办**，只在 `rl status` 列一节 “staged sources no attempt uses”，附 `rl compute steps --cleanup <资源>`。

**不做的**：自动删除；检查 `research/artifacts`、日志等其他目录（没有观察到的损失）。

**原则 5 的答案。** 防的是 worktree 与暂存无限增长（用户两次指出）；规则文字已经有了，但没人提醒就会被忘，而“哪些已合并、目录还在”只有记录加本机文件系统才知道。

### 5.4 要同步修改的文字

- `watch.py` 模块说明（第 1–13 行）加入：识别用量上限、主机健康检查、清理提醒；“It writes only …” 一句加上会话的 `limited`。
- `docs/configuration.md` 的 `agents` 一节：`health_minutes`、`health.disk_min_gb`、`health.disk_min_percent`、`health.load_per_core`。
- 角色卡：验收人的卡里一句“合并后清理任务的 worktree（`git worktree remove`，带子模块时 `rm -rf` 后 `git worktree prune`）”；协调者卡里说明 `session-limited`、`host-health`、`cleanup-worktree` 三种待办怎么处理。

## 6. 新规则：各角色记录插件问题（docs/bug-reports）

### 6.1 来源与要防的损失

- 用户 2026-11-30 在 llm-opt 的 `docs/constraints.md` 里为该项目定了一条规则：运行中遇到与插件有关的问题，在 `docs/bug-report/` 下新建一个问题文件，写明现象、触发条件、相关记录、影响、绕过办法；不改插件，记完照常工作。两天内各角色（协调者、scientist-H1、scientist-H1.8、researcher-T-0024）写了 12 份，本设计和 `design/old/smooth-research-llm-opt-bugfix-2026-11-30.md` 都以它们为输入。
- 这条规则只在 llm-opt 的约束文件里。其他项目（如 better_muon）没有它，插件问题只能在用户恰好看到时才被发现；agent 通常绕过去继续干活，绕过办法和触发条件随会话结束而丢失。011 的 RV-0034 若没有记录，就只是一次“评审挂了很久”。
- 用户 2026-11-30 决定把它变成插件的规则，对每个角色生效，目录为 `docs/bug-reports/`。

**原则 5 的答案。** 防的损失：插件问题的现象、触发条件和绕过办法随会话丢失，修插件时没有依据（llm-opt 之外的项目已经如此）。更短的形式：它就是角色卡里的一条说明，不加记录类型、不加命令、不进研究数据库；判断“是不是插件引起的”交给角色自己。唯一的确定性部分是 6.3 的未处理异常提示，因为那时 agent 手上只有一段 traceback，不知道该记到哪里。

### 6.2 规则（写进所有角色共用的卡 `cards.COMMON`）

卡里的文字（英文，与现有卡一致），大意：

- 运行中遇到看来是插件引起的错误（`rl` 的报错或 traceback、明显不对的拒绝或输出、钩子、观察者、通知与会话、合并与验收流程），在**项目根目录**的 `docs/bug-reports/` 下新建一个文件 `NNN-<short-english-slug>.md`（编号 = 已有最大编号 + 1，文件已存在就顺延），并在同目录 `README.md` 的表格里加一行（编号、标题、发现者会话名、日期）；目录或 README 不存在就建。
- 内容：现象（原样贴出报错）、触发条件（命令与时间）、相关记录 ID（T-x、RV-x、ATT-x……）、插件版本（pack 头部或 `rl --version`）、影响、已采取的绕过办法、建议（可选）。
- 写在项目根目录（主 checkout），不写在任务 worktree 里，也不随任务分支提交，避免多个 worktree 编号冲突和合并冲突；提交由协调者在主线上做（与其他非任务文件相同）。
- 不修改插件本身；记完照常继续工作，不等插件修好（原则 3）。研究代码自己的错误、插件按原则 2 正确拒绝的操作不算；拿不准就记，由用户判断。

### 6.3 让规则在需要时可用

1. **pack 头部给出路径和版本。** 角色在任务 worktree 里工作，`docs/` 的相对路径会指到 worktree。pack 头部加一行：`Plugin problems go to <root>/docs/bug-reports/ (rl <version>).`，`<root>` 是 `store.project.root`。
2. **`rl --version`。** 打印插件版本，供记录引用（现在只能从 `__init__.__version__` 看到）。
3. **未处理异常的提示。** `cli.main` 只接住 `RLError`；其他异常现在直接以 Python traceback 退出。改为接住后照常打印 traceback 到 stderr，再加一行 `this is an internal error of smooth-research <version>: record it in <root>/docs/bug-reports/ (see your role card) and go on`（找不到项目时省去路径），退出码保持 1。`rl hook` 遇到未处理异常时，与 `RLError` 一样输出 `systemMessage` 并返回 0，不让钩子因插件内部错误拦住 agent（原则 3）。

### 6.4 不做的

- 不把问题记录写进研究数据库，不在 `rl status`、待办或研究页里列出，不通知协调者（原则 5：用户直接读目录，llm-opt 一天 12 份都是这样读的）。
- 不自动生成问题文件（插件判断不了一次报错是不是插件的问题）；6.3 只给提示。
- llm-opt 已有的 `docs/bug-report/`（单数）不迁移：它的约束文件仍有效，新规则写 `docs/bug-reports/`。若用户希望合并，手动改名即可。

## 7. 测试计划

- 011：两个进程持续读（循环 `store.read()`），第三个进程写，断言写在一次读的时间内完成；`wake` 在 `LOCKED` 后重试成功；观察者：有未送达事项且无会话的评审者在两拍后被打开、每拍最多一个；手动关闭过的会话不被打开；协调者与建树者不被打开。
- 012：登记 3 个 attempt，只把第一个记 `running`，推进时间：只有第一个可能超时；对超时的 attempt `handled` 后不再出现，新观察后可以再出现；`handled ATT-a ATT-b` 的报错提示逗号。
- 观察者 5.1：用 herdr 的假 pane 内容造出两个宿主的上限文字，断言会话记上 `limited`、协调者/用户待办各出现一次；`resets_at` 过后未送达事项被重新键入一次、`TYPE_TRIES` 计数清零；引用在对话中间的上限文字不触发。
- 观察者 5.2：把阈值设得高于当前剩余空间，断言 `host-health` 出现一次、跨档才出新事项、恢复后消失；负载只在连续两拍超过时报。
- 观察者 5.3：造一个已合并且 worktree 仍在的任务，断言验收人收到 `cleanup-worktree`、目录删除后消失、它不触发 2.3 的打开会话；远程暂存只出现在 `rl status`。
- 问题记录（第 6 节）：每个角色的 pack 都含 `docs/bug-reports` 规则与项目根的绝对路径；`rl --version` 打印版本；让一个命令抛出非 `RLError` 异常，断言 stderr 有 traceback 和记录提示、退出码 1；`rl hook` 遇同样异常输出 `systemMessage` 并返回 0。
- 暂存：在临时目录建 bare 仓库（含一个子模块），执行打印的暂存脚本两次（第二次 `already staged`）；校验脚本对改动过的暂存报 `mismatch`；清理脚本删除带子模块的暂存后 `git worktree list` 不再列出；`--cleanup` 只列出无引用的暂存。

## 8. 待用户决定

1. ~~011 的第 3 点~~：已决定，恢复观察者打开会话的能力（2.3）。AGENTS.md 原则 3 的文字由用户确认后修改。
2. ~~4.5 测试作业直接用任务工作树~~：已决定，接受（第 9 节）。
3. ~~上传路径保留 archive 还是只用 git~~：已决定，默认只用 GitHub（第 9 节）。
4. ~~010 的 doctor 检查~~：已决定，不做。

## 9. 决定记录

用户 2026-11-30（llm-opt 协调者会话）：

1. 远程暂存采用 `git worktree add --detach`，只读、作业结束并导入后删除、子模块单独处理；只有目标没有 git 仓库时才退回 `git archive`。
2. 与 bug-report 010–012 一起写成修改设计，放在 `design/doing`。
3. 接受 4.5：共享文件系统上的测试作业直接在任务工作树里运行，靠首尾校验和 008 的“工作树变了不记录”保证结果对应提交。
4. 远程代码传输默认只用 GitHub（私有仓库，`code: git` + `compute.repository: github-private`）；archive 上传不再是默认路径。
5. 011：恢复观察者的“恢复会话”能力——有评审记录（或其他待办）却没有会话时，观察者应打开会话（2.3，限定条件由协调者提出）。
6. 010：不做 doctor 检查。
7. 改写 AGENTS.md 原则 3（已改：观察者“只观察、提醒和补送”，对方有待办却没有会话、通知没送到时打开它）；本设计先不评审。
8. 观察者新增三项职责：用量上限停摆的识别与恢复后重新交付（5.1）、主机磁盘与负载提醒（5.2）、该清理未清理的提醒（5.3）。②③ 只报告不处理。
9. 新规则（第 6 节）：对每个角色，运行时发现由插件引起的错误，记录到项目的 `docs/bug-reports/` 下，格式参考 llm-opt 的 `docs/bug-report/`。加入后按 AGENTS.md 通用规则 5 交 codex 评审（取代第 7 条的“先不评审”），评审结束后按本设计开始实现。
