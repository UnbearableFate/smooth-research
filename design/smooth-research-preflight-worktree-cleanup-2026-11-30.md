# Smooth Research：llm-opt 问题记录 007、009 的修复设计

2026-11-30 · 草案，未评审，未实现

来源是 llm-opt 的 `docs/bug-report/007-no-predispatch-check-of-test-arms.md` 和 `009-worktree-not-removed-after-merge.md`。它们在 001–006 的修复设计（`design/smooth-research-llm-opt-bugfix-2026-11-30.md`，下称“修复设计”）写完之后才出现，用户 11-30 要求另写一份。009 和修复设计 1.3 的合并后补测有关（补测在原任务的工作树里跑），本文按修复设计已经实现来写。按 AGENTS.md 第 4 条，本文是事前的参考，实现时按实际情况调整，再回写本文。

## 0. 结论一览

| # | 根因（已核实） | 修法 | 新增 |
|---|---|---|---|
| 007 | 派发前只检查科学家选定的语义测试；manifest 的臂是项目自己的格式，插件认不出哪个臂是在跑测试。E-0009 的语义测试只含 `tests/e2`，而 `cpu_contracts` 臂跑的是 optim、moe、driver、e2 四组，环境里 TMPDIR 在 NFS 上 | 不加命令、不加 manifest 约定。语义测试本来就是派发前的设计期检查（记录在任务的 tests 里，派发时没通过就打 `untested`，不算证据）；缺的是“语义测试该覆盖什么、在什么环境里跑”的说明。改科学家卡、`--semantic-tests` 的帮助和评审者卡 | 无 |
| 009 | `gitops.remove_worktree` 定义了，没有调用方；含已初始化子模块的工作树 `git worktree remove` 一律拒绝 | 按用户在 llm-opt 定下的规则（`docs/constraints.md:12`），由结束任务工作的命令删除工作树：验收时（合并不需要补测时），或结束补测的那次 `rl task test`。只删干净的；子模块干净时用 `rm -rf` + `git worktree prune`；分支保留 | 一种事件 `task.worktree_removed`；`rl task accept` 对已验收的任务改为只做清理 |

## 1. 007 派发前的测试范围

### 1.1 核实

- 派发时的检查：`tasks.dispatch` 只看实验的 `semantic_tests` 在设计提交上有没有通过记录，没有就打 `untested`（`tasks.py:643`）。
- manifest 的臂是自由格式：插件只要求 `name`、`seeds`、`split`、`config`，`config` 的内容由项目决定（`manifest.py:1-30`）。E-0009 的 `cpu_contracts` 臂写的是 `config: {kind: pytest, tests: "tests/optim tests/moe tests/driver tests/e2"}`，`kind: pytest` 是 llm-opt 自己的约定，插件不认识。
- E-0009@1（T-0023）的语义测试是 `OMP_NUM_THREADS=2 uv run --frozen pytest -q tests/e2`，在 014bb3e 上 204 passed。正式运行时 C1（即 `cpu_contracts`）550 个测试里失败 2 个：`e2_m2.py` 直接 import emerging_optimizers，违反 T-0005 的契约；ddp-2 的测试在读 `cost.json` 前没有屏障，TMPDIR 在 NFS 上时必现。两者都是设计缺陷，语义测试的范围和环境都没覆盖到。
- 代价：一次约 2.5 小时的正式运行、一轮评审、一条 pass=false 的证据（EV-0009）和一次修订（E-0009@2）。
- 现在的绕过：科学家派发前在设计提交上手动跑完整的 `cpu_contracts` 范围（E-0009@2 / T-0024：2337e06 上 581 passed），把计数写进评审请求。

### 1.2 判断（原则 5）

007 建议两种做法：派发时要求 pytest 类臂在设计提交上通过过一次，或者加 `rl task preflight T-x --arm <name>`。两种都要插件先认出“哪个臂是在跑测试”，而 manifest 的臂是项目自己的格式；靠 `kind: pytest` 这类写法去猜，猜错了就会打出假的标记，或者漏掉。

现有机制其实已经是 007 要的“设计期检查”：语义测试由科学家在设计提交上跑（`rl task test`），结果记在任务的 `tests` 里、不算证据，派发时没通过就打 `untested`，评审者也看得到。缺的只是一句话：语义测试应该覆盖什么、在什么环境里跑。E-0009@2 的做法（语义测试覆盖整个 `cpu_contracts` 范围）在现有机制里就能记录和检查，只要把它写成 `semantic_tests`。

所以只改说明，不加命令、不加 manifest 约定、不加记录。

### 1.3 修法

- **科学家卡**（`cards.py:118` 那一段）加一句：语义测试至少覆盖 manifest 里那些本身就是在跑测试的臂的全部范围；环境按 brief 给正式运行定的环境来跑，需要的环境变量（如 `TMPDIR`）直接写进命令里，这样 `rl task test`、测试 job 和正式运行用的是同一个环境。
- **`rl experiment set --semantic-tests` 的帮助**（`cli.py:850`）写同样的意思：“the command that runs the semantic tests: at least everything the manifest's own test arms run, in the environment the brief sets for the run”。
- **评审者卡**（`cards.py` 的 REVIEWER，`:180` 一带）加一句：设计评审时核对语义测试是否覆盖了 manifest 里的测试臂、是否用了 brief 的环境；没有覆盖是 method finding。
- 语义测试因此会变长（E-0009@2 的 581 个测试要几分钟）。长的照现有方式跑：在后台跑 `rl task test`，或者 `compute.tests: job` 时作为 `design-test` job 跑。`rl task test` 本身的超时是 30 分钟（`tasks.py:351`）。

### 1.4 不做

- `rl task preflight` 命令，manifest 里的 `preflight: true` 一类约定，派发时按臂的内容猜测试臂并打标记。理由见 1.2。

### 1.5 原则 5

防的损失：一次 2.5 小时的正式运行、一轮评审、一条无效证据和一次修订，都是因为语义测试的范围和环境比正式运行窄。三处说明就够，不需要新的规则或记录；覆盖得够不够交给科学家和评审者判断。

## 2. 009 验收后删除任务工作树

### 2.1 核实

- `gitops.remove_worktree`（`gitops.py:284`）只调用 `git worktree remove`，整个代码里没有调用方。`rl task accept` 之后工作树一直留着；llm-opt 到 11-30 累计 30 个，每个带一个 `.venv`，都在 NFS 上。
- 已初始化子模块的工作树，`git worktree remove` 会以 “working trees containing submodules cannot be moved or removed” 拒绝，`git submodule deinit -f` 之后仍然拒绝（llm-opt 009）。
- 用户 11-30 给 llm-opt 定了规则（`docs/constraints.md:12`）：任务验收合并后，验收者用 `git worktree remove`（不加 `--force`）删除工作树；被拒就先确认那些文件不需要保留；分支 `sr/T-x` 保留；进行中、被退回、被取消的任务不删；hypothesis 任务的工作树在它的子任务都结束、它本身被接受之后删。按这条规则，llm-opt 已经手动删掉了大部分，现在剩 8 个（T-0001 进行中，T-0012 已取消，其余进行中）。
- 工作树在验收之后还有人用的地方：`gitops.follow` 把它快进到合并提交；修复设计 1.3 的合并后补测在里面跑 `rl task test`；`rl doctor` 核对结果文件时先找任务工作树里的文件，找不到再找主 checkout（`snapshot.py:122-130`，注释已经写着“until it is merged and removed”）；启动包的 `_worktree` 打印路径（`pack.py:194`）。

### 2.2 修法：由结束任务工作的命令删除

**什么时候删。** 插件把用户在 llm-opt 的规则变成命令自己的一步：

- `rl task accept` 记下 accepted 之后，合并不需要补测时（主线已经包含交付，或者 `test_state(M)` 是通过；hypothesis、tree、phase 任务本来就不需要），删这个任务的工作树。
- 合并需要补测时（修复设计 1.3 的 `merge-check`），验收时不删；由结束 `merge-check` 的那次 `rl task test`（主线上包含 M 的提交通过）删。
- hypothesis 任务：只在所有 `part_of` 它的任务都已结束时删。验收时还有子任务没结束（会带 `open-children` 标记），就不删，`rl doctor` 列出来。
- 被取消、被退回、进行中的任务不删。

**删之前的检查。** 任何一条不满足就不删，命令输出写明原因，`rl doctor` 也列出来：

1. 没有打开的会话的 `cwd` 在这个工作树里。命令自己的关会话步骤（`cli.py:1170` 起的 `close`）先跑；研究者正在工作、没被关掉时，工作树就留着。
2. `git worktree remove <path>`（不加 `--force`）成功，就删完了。它会拒绝有受跟踪改动或未跟踪文件的工作树；被忽略的文件（`.venv`、缓存）随工作树一起删，和 git 自己的规则、用户的规则一致。
3. 被拒的原因只是已初始化的子模块时：工作树本身 `git status --porcelain` 为空，每个子模块递归地 `git status --porcelain` 也为空，`git submodule status --recursive` 没有 `+`（子模块停在记录的提交上，没有本地提交）。满足才 `rm -rf <path>`，再 `git worktree prune`。
4. 其他拒绝原因（未跟踪文件、改动、子模块有本地提交）：不删，输出列出前几个文件，由验收人判断是否需要另存。

**怎么做。**

- 删除在记录写完之后、写锁之外做（删一个带 5 GB `.venv` 的目录在 NFS 上要一段时间），失败只是一行 warning，不影响命令的结果（原则 2、3）。
- `accept` 和 `test` 的结果里带 `remove_worktree: [T-x]`，由 `cli.main` 在关会话之后处理，和 `close`、`wake` 同一处（`cli.py:1170` 起）。
- 删掉之后写一条事件 `task.worktree_removed`（路径和方式：`git worktree remove` 或 `rm -rf + prune`），如实记录。任务记录上的 `worktree` 字段不改，它记的是当时的路径。
- 分支 `sr/T-x` 保留，记录和 check lines 都引用它。
- 启动包的 `_worktree` 对不存在的路径写 `<path> (removed)`。

**已经留下的工作树。** `rl doctor` 列出已验收、工作树还在的任务，写明还留着的原因（会话还开着、补测没结束、子任务没结束、有未跟踪文件等）。能删的，提示 `rl task accept T-x`：对已验收的任务，`accept` 不再报 “is accepted, not delivered”，只做上面这一步清理，再说一次结果。这样不需要新命令，一次性清理旧项目也用同一套检查。

### 2.3 和修复设计的关系

- 合并后补测要用原任务的工作树（修复设计 1.3 的 local 做法），所以补测结束之前不删。补测改用 job 模式时，工作树同样等到 `merge-check` 结束才删，规则只有一条。
- `gitops.follow` 在删除之前跑，不受影响。
- 修复设计 8.3 要把 AGENTS.md 和角色卡一起改；llm-opt 的 `docs/constraints.md:12` 是用户给那个项目定的规则，插件实现之后它和插件的行为重复，删不删由用户决定。

### 2.4 原则 5

防的损失：30 个工作树、每个一个 `.venv` 堆在 NFS 上，用户只好给项目加一条手动清理的规则，而带子模块的工作树连手动的 `git worktree remove` 都删不掉。一个清理函数、两处调用、一种事件就能把用户的规则变成命令自己的一步；对已验收任务的 `accept` 兼作补删，不加新命令。

## 3. 测试

- 007：科学家卡、`--semantic-tests` 的帮助和评审者卡里有新的说明（现有的卡片文本测试里加断言）。
- 009：
  - 验收时合并已测过（同 tree 或 contained）：工作树被删，分支还在，有 `task.worktree_removed` 事件。
  - 合并需要补测：验收后工作树还在；结束 `merge-check` 的 `rl task test` 之后被删；补测失败时不删。
  - 研究者正在工作、会话没被关：不删，输出写明。
  - 工作树里有未跟踪文件：不删，列出文件；被忽略的文件（`.venv`）不妨碍删除。
  - 带本地子模块（`file://`，测试里用 `-c protocol.file.allow=always`）的工作树：子模块干净时用 `rm -rf` + `prune` 删掉，`git worktree list` 里不再有它；子模块有改动或本地提交时不删。
  - hypothesis 任务：子任务都结束才删。
  - 被取消的任务不删。
  - 删除失败（例如目录没有权限）：命令照样成功，输出一行 warning。
  - `rl doctor` 列出留着的工作树和原因；对已验收任务再执行 `rl task accept` 只做清理。
  - 删掉之后：`rl doctor` 核对结果文件改找主 checkout，`rl show`、`rl task check`、启动包都正常输出。

## 4. schema

不新增记录字段，不改已有记录的含义。新的事件类型 `task.worktree_removed` 只是事件日志里的一种 type（`Event.type` 是自由字符串）。和修复设计一起发布时随它的 schema 7；单独发布也不需要升级 schema。
