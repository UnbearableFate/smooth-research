# Smooth Research：llm-opt 问题记录 001–006 的修复设计

2026-11-30 · 草案，第 9 节的事项待用户决定

来源是 `/home/yu/workspace/llm-opt/docs/bug-report/` 下的六份问题记录（coordinator 与 scientist-H1 在 11-29 至 11-30 写的）。本文先逐条核对代码和 llm-opt 的记录，找出根因，再给修法。按 AGENTS.md 第 4 条，本文是事前的参考，实现时按实际情况调整，再回写本文。

## 0. 结论一览

| # | 根因（已核实） | 修法 | 主要位置 | 改 schema |
|---|---|---|---|---|
| 001 | `git worktree add` 不带子模块；临时 checkout 和任务工作树都没有初始化子模块 | 两处都在 checkout 后初始化子模块，失败不拒绝，原因写进结果；同时修三个相关问题（1.3） | `gitops.temp_checkout`、`gitops.make_worktree`、`tasks.run_check` | 否 |
| 002 | `herdr agent prompt` 不带 `--wait`，键入成功就记为 `typed`，不确认 agent 是否开始处理 | 键入时等 herdr 确认进入 working（最多 5 秒）；没确认就不记 told，留给下一次命令或观察者重发，三次后在 `rl status` 报告 | `herdr.prompt`、`sessions.type_items`、`watch.look` | 否 |
| 003 | 状态行写的是 `{state} by {holder}` | 验收人取最后一个 `task.accepted` 事件的 actor，持有人另列 | `verify.task_lines` | 否 |
| 004 | 观察者是常驻进程，只在启动时导入代码；心跳里没有代码版本 | 心跳记下 build 和代码路径；观察者发现自己那份插件的 build-id 变了就原地重新执行；加 `rl watch restart`；`rl status` 显示观察者的 build | `watch.py`、`cli.cmd_watch`、`cli.status_lines` | 否 |
| 005 | 标记是写下的事实，不会消失；显示时也不判断它后来是否已被满足 | 显示时按记录现算“已满足”，已满足的不再出现在 `rl status` 的未完成列表、待办附注和启动包里，`rl show` 仍全部列出并注明 | `flags.py`、`cli.status_lines`、`inbox._with_flags`、`pack.py`、`verify._flag_lines` | 否 |
| 006 | 同 005；另外，已结束的评审轮里的 finding 没有任何办法关闭，后面每次派发、每个证据运行都会再打一次 `open-findings` | 005 的现算规则覆盖 `untested` 和 `open-findings`；新一轮的评审者能看到并关闭同一任务前几轮留下的 finding | `reviews.answer`、`pack._reviewer`、`reviews.review_flags` | 否（见 8.2） |

两点核对中发现、问题记录里没写的：

- **005 的两条标记本身就是 001 造成的。** T-0002 和 T-0006 的 done check 在研究者的工作树里通过（研究者手动初始化了子模块），在 CLI 的临时 checkout 里失败。两个研究者随后都把 `git submodule update --init` 写进了 done check 命令，之后才通过。T-0023 的语义测试命令没有这一步，于是在验收时失败。
- **006 的 `open-findings` 不只是显示噪声。** RV-0026 的 F14/F15 在记录里一直是 open，所以 T-0023 派发时打了一次，RUN-0101 登记证据运行时又打了一次（22:58:18）。以后这个任务的每一步还会继续打。

## 1. 001 子模块，以及验收检查的三个相关问题

### 1.1 核实

- `gitops.temp_checkout`（`src/smooth_research/gitops.py:243`）只做 `git worktree add --detach`。交付时的 done check（`tasks.py:769`）和验收时的合并测试（`tasks.py:971`）都在这个 checkout 里跑。
- `gitops.make_worktree`（`gitops.py:76`）也一样。llm-opt 的 24 个任务工作树里，只有 T-0002、T-0006、T-0007、T-0008、T-0023、T-0024 初始化过子模块，都是 agent 手动做的。
- llm-opt 的共享 git 配置里，`submodule.vendor/muon-moe-routing.url` 已被某个会话改成 `.git/worktrees/T-0023/modules/vendor/muon-moe-routing`。T-0023 的工作树一旦删掉，所有工作树都初始化不了这个子模块。

### 1.2 修法

新增 `gitops.init_submodules(path) -> str | None`：

- 该提交没有 gitlink（`git ls-tree -r <commit>` 里没有 `160000` 项）时什么都不做。
- 否则在 checkout 里执行 `git submodule update --init --recursive`，超时 600 秒。成功返回 None，失败返回 git 的最后几行输出。
- URL 用 `.gitmodules` 和共享配置里已有的值，不改共享配置。

调用点：

- `temp_checkout`：`worktree add` 之后调用。初始化失败照样跑检查，把 `submodules not initialized: <原因>` 放在检查结果的 detail 前面。agent 看到的失败原因因此是“子模块没拉下来”，而不是一个难懂的 import 错误。
- `make_worktree`：新建工作树之后调用。失败只作为 warning 出现在 claim/dispatch/accept 的输出里，不拒绝命令（原则 2）。

不加配置开关。目前没有项目遇到子模块太大、需要关掉的情况（原则 5）。

### 1.3 一起修的三个问题

**(a) 失败原因被 uv 的安装输出盖住。** `run_check`（`tasks.py:347`）取 `stdout + stderr` 的最后 6 行。uv 的安装日志在 stderr，拼在 pytest 的输出后面，所以 T-0002 记下的失败原因是 `+ typing-extensions==4.16.0`，T-0023 是 `Installed 76 packages`。真正的错误（T-0023 是 `ModuleNotFoundError`）不在记录里。改成 `stderr=subprocess.STDOUT`，两个流按实际输出顺序合在一起，再取末尾。pytest 的汇总行是最后输出的，就会留在末尾。

**(b) 被打断的检查留下临时 checkout。** `/home/yu/workspace/` 下现在有三个 `sr-accept-*`（11-29 14:17、15:12、19:36），每个约 5.1 GB（检查时建的 `.venv`），仍登记在 `git worktree list` 里。最可能的原因是 rl 进程在检查中途被杀（agent 工具调用超时；SIGKILL 和默认的 SIGTERM 都不会执行 `finally`）。修法：

- `temp_checkout` 在 base 目录里写 `owner.pid`（pid 和进程启动时间，复用 `sessions._proc_start`）。
- 每次进入 `temp_checkout` 时先清理同级的 `sr-accept-*`：属主进程已不在的，`git worktree remove --force`，再 `rmtree`，最后 `git worktree prune`。清理失败不影响本次检查。
- `rl doctor` 列出清理不掉的残留。

（`worktree remove --force` 遇到已初始化子模块的工作树会拒绝，所以 1.2 之后清理必须跟一次 `rmtree` 和 `prune`。现有代码已经是这个顺序，保留即可。）

**(c) 子模块 URL 被改到任务工作树里。** 这是 llm-opt 里 agent 自己的绕过，不是插件写的。插件不去改它。第 9 节请用户决定是否恢复成 `.gitmodules` 里的 GitHub 地址。

### 1.4 记下但这次不修

`rl compute steps` 用 `git archive` 打包源码，也不含子模块内容。llm-opt 迁到 Miyabi（P2/P3）时会遇到同样的问题。这次只加一条提示：该提交有 gitlink 时，`rl compute steps` 打印“git archive 不含子模块 <path>，在计算端另行准备”。真正的打包方案等实际迁移时再定（原则 5：还没有观察到损失）。

### 1.5 原则 5

防的损失：正常交付被判为合并失败，只能找用户批准 `--force`（T-0023）；两条无效的 done-check 标记（T-0002、T-0006）；15 GB 残留。确定性的工具就能解决，不需要新增规则、记录或命令。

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

`hypothesis_lines` 里的 `H by holder` 指的是假设任务的科学家，意思没错，不改。

## 4. 004 观察者跑旧代码

### 4.1 核实

`bin/rl` 把 `SMOOTH_RESEARCH_RL` 设成自己的路径，`SMOOTH_RESEARCH_BUILD` 设成自己插件目录的 `.build-id`。所以观察者跑哪份代码，取决于是哪份 rl 执行了 `rl watch start` 或 `rl resume`。`watch.run` 每拍会重读配置，代码却只在启动时导入一次。`watch.start` 在心跳新鲜时直接返回 `the observer runs`。心跳 `observer.json` 里没有 build 和代码路径，所以 `rl status` 也看不出观察者跑的是哪份代码。

### 4.2 修法

- **心跳记下代码来源。** `write_heartbeat` 加 `build`（`upgrade.build()`）、`rl`（`launch.rl_command()`）和 `pane`。心跳是状态文件，不是研究记录，不涉及 schema。
- **观察者自己重载。** 每拍结束时，读自己那份插件的 `.build-id`（`SMOOTH_RESEARCH_RL` 所在目录的上一级）。连续两拍读到同一个、且不同于启动时的 build-id，就打印一行，再 `os.execvp(rl, [rl, "watch", "run"])` 原地重新执行。连读两拍，是为了避开构建写到一半的情况。重新执行仍在同一个 herdr 窗格里，进程号不变，心跳的 tab 也不变。源码 checkout 的 build 是 `dev`，没有 build-id，不重载。
- **`rl watch restart`。** 先停掉心跳里那个进程：用现有的 `_an_rl_watcher` 和 `_of_project` 确认它是本项目的 `rl watch run`，再发 SIGTERM。然后按 `start` 的方式，用执行这条命令的 rl 启动新的观察者，心跳里有窗格就在原窗格里运行。观察者只做观察和提醒，替换它不影响研究。
- **`rl status` 显示来源。** observer 一行写 `running (build <id>, <rl>)`。与当前 rl 的 build 不同时加一句 `— not this rl's build <id>: rl watch restart`。`rl resume` 的输出也带这句提示，但不自动替换（第 9 节第 2 项）。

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
| `untested` | 标记里的提交（新标记写在 `about.commit` 里，旧标记从正文 `at <12 位 hex>` 解析）上，按 `tasks.passed_at` 判定通过，且最近一次通过晚于这条标记 | T-0023：23:05 在 014bb3e5 通过 → 满足 |
| `open-findings` | 标记点名的 finding（新标记写在 `about.findings` 里，旧标记从正文用 `RV-\d+#F\d+` 解析）现在全部处于 `FINDING_CLOSED` | T-0023、RUN-0101：F14/F15 仍是 open → 不满足，等第 6 节的关闭途径 |

其他 code 一律不判为满足。`unreviewed` 也可以按“之后有覆盖该提交的评审通过”来判，但这次没有观察到这种噪声，不加（原则 5）。

新标记的 `about` 是写在 flags JSON 列表里那条标记上的可选键。旧 CLI 读标记只用 code/text/at/by，会忽略它；新 CLI 读不到时从正文解析。是否需要因此升级 schema，见 8.2。

### 5.3 显示

- `rl status` 的 “not done by the process” 只列未满足的标记，末尾加一行 `N settled later: rl show <id>`。
- `rl show` 和 check lines（`verify._flag_lines`）照旧列出全部标记，已满足的在后面注明 `(settled: passed at 23:05 by scientist-H1)`。
- 待办附注（`inbox._with_flags`）和启动包（`pack.py:180`、`:248`）只带未满足的标记。
- 现在依据 `done-check` 标记做判断的两处代码（`inbox.py:328`、`tasks.py:1197`）改用同一个 `settled`，避免已满足的旧标记继续影响判断。改之前要先读懂这两处的用途，确认按“已满足”跳过是对的。

## 6. 006 之二：关闭前几轮留下的 finding

### 6.1 核实

- 一轮评审到了 `limits.reviews_per_round` 就结束，没关的 finding 留在记录上（`reviews.answer`，`reviews.py:564` 起）。`--close` 只接受本轮的编号 `n`（`reviews.py:525`）。
- 新一轮（RV-0027，不带 `--recheck-of`）的评审者在启动包里只看到本轮的 findings（`pack._reviewer`，`pack.py:401`），看不到 RV-0026 的 F14/F15，也关不了它们。
- `reviews.review_flags` 统计任务所有设计轮的 open finding，所以只要 F14/F15 不关，这个任务以后每次派发、每个证据运行都会打 `open-findings`。
- 问题记录说 F14/F15 “由 RV-0027 核实”，记录里查不到。RV-0027 的五条 finding 都是它自己的，它的评审者也没看到过 F14/F15。scientist-H1 在 22:58 给 reviewer-RV-0026 发了三条讨论（MSG-0015..17），那一轮当时已经结束。

### 6.2 修法

- **评审者看得到。** `pack._reviewer` 加一节 “Open findings of earlier rounds on this task”，列出同一任务已结束设计轮里未关的 finding（`RV-x#Fn category/severity/status: text`），附一句：在本次的提交上核对，修好了就用 `--close RV-x#Fn` 关闭，否则不动。
- **评审者关得了。** `reviews.answer` 的 `--close` 项除了 `{n, status, conditions}`，也接受 `{ref: "RV-x#Fn", status, conditions}`。只接受同一任务、已结束的设计轮里未关的 finding，否则以 INVALID 拒绝（引用的记录不对，属于原则 2 的“记不下来”）。被关的 finding 照常写 status、`closed_at`、`closed_by`，另加 `closed_in: <本轮 id>`。原轮和本轮都写一条 `review.answered` 之外的事件 `finding.closed`，事件摘要写明是哪一轮关的。
- 关闭之后，第 5 节的 `open-findings` 规则会把旧标记判为已满足，`review_flags` 也不再打新的。

### 6.3 已经结束的 T-0023 怎么办

T-0023 已验收，F14/F15 在记录里仍是 open，它们的 `open-findings` 标记会一直显示为未满足。这与记录相符：没有评审者关过这两条。要让它们关闭，只能再开一轮评审，或者给已结束的轮加一条不经过评审结论的关闭命令。后者是否要做，放在第 9 节第 3 项。

### 6.4 原则 5

防的损失：同一对 finding 反复给后续每一步打标记，验收人把它们当成未解决的问题（T-0023、RUN-0101、T-0024 的 inbox 摘要）。现有的 `--close` 扩展一种引用方式，启动包加一节，不新增命令。

## 7. 不做的事

- 子模块初始化的配置开关（1.2）。
- `unreviewed` 的已满足规则（5.2）。
- 把“已满足”写回记录，例如在标记上加 `settled` 字段（5.1：现算即可，也不改已写下的事实）。
- `rl compute steps` 的子模块打包方案（1.4，只加提示）。
- `rl resume` 自动替换 build 不同的观察者（第 9 节第 2 项，默认不做）。

## 8. 测试与升级

### 8.1 测试

- 001：建一个带本地子模块（`file://`，测试里用 `-c protocol.file.allow=always`）的临时仓库。done check 引用子模块里的文件：交付和验收都通过，任务工作树里也有子模块。子模块 URL 不可达时，检查失败，detail 以 `submodules not initialized` 开头。残留清理：伪造一个属主进程已退出的 `sr-accept-*`，下一次 `temp_checkout` 会清理掉它。`run_check` 的合流顺序：先往 stderr 写、再往 stdout 写，末尾是 stdout 的最后一行。
- 002：用假的 herdr（tests 里现有的替身）返回 `agent_prompt_stalled`：不写 told，写 `not taken up` 事件；观察者重发；第三次之后停止，`rl status` 报告。返回确认时行为与现在相同。
- 003：验收人与持有人不同时，两者都显示。
- 004：观察者每拍检测 build-id 变化，连续两拍后调用 exec（打桩，不真的 exec）；`rl watch restart` 只杀本项目的 `rl watch run`；`rl status` 显示 build。
- 005：用 llm-opt 三个任务的形状造记录，覆盖表 5.2 的每一行，包括只能从正文解析的旧标记。
- 006：RV-a 结束时留下 open finding，RV-b 用 `--close RV-a#Fn` 关闭后，`review_flags` 不再打 `open-findings`，旧标记判为满足；引用别的任务或未结束的轮被拒绝。

### 8.2 schema

这次的改动都不新增记录字段。只有两处在 JSON 字段里加可选键：标记的 `about`，finding 的 `closed_in`。旧 CLI 忽略它们，新 CLI 不依赖它们存在，所以本文认为不必升级 `SCHEMA_VERSION`。如果评审认为这也算第 4 条说的“记录格式变了”，就升到 7，写一个空迁移（只记事件），并冻结一份不含这两个键的 schema 6 样例。

### 8.3 发布

改完重新构建 dist，插件版本升一个补丁号。llm-opt 那边需要手动 `rl watch restart` 一次，之后的构建观察者会自己重载。

## 9. 待用户决定

1. **llm-opt 的子模块 URL。** 共享配置里的 `submodule.vendor/muon-moe-routing.url` 指向 `.git/worktrees/T-0023/modules/...`。要不要恢复成 `.gitmodules` 里的 GitHub 地址？如果本机访问 GitHub 不稳定，也可以改成一个不随任务删除的本地镜像。插件不动它。
2. **`rl resume` 遇到 build 不同的观察者。** 建议只提示 `rl watch restart`，不自动替换：同一项目可能有两份 rl（dist 和插件缓存）同时在用，自动替换会让两边来回抢。若你希望 resume 直接替换，实现时改一行。
3. **已结束轮的 finding 是否允许直接关闭。** 6.2 只让后续评审轮的评审者在结论里关闭。要不要再加 `rl review close RV-x#Fn --status fixed --reason ..`，不经过评审结论，任何会话都能执行，记下执行者？好处是 T-0023 这类已验收的任务能收尾。坏处是作者可以自己关掉自己的方法类 finding，记录上只剩 `closed_by` 能说明。建议先不加。
4. **llm-opt 的三个残留 checkout（约 15 GB）。** 1.3(b) 上线后，下一次验收会自动清理。要现在手动清理（`git worktree remove --force` + `rm -rf` + `git worktree prune`）吗？
