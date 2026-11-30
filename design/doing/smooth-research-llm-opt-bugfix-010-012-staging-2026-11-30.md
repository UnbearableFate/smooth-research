# Smooth Research：llm-opt 问题记录 010–012、远程代码暂存（snapshot → detached worktree）、观察者职责与插件问题记录的修改设计

2026-11-30 · 第二稿（按第一轮评审 `reports/DOING/code_review/gpt-6.2-astra_f2fb265_261130-1253.md` 修订，第 10 节逐条列出处理），未实现

来源：

- `/home/yu/workspace/llm-opt/docs/bug-report/` 的 010–012（001–009 已由 `design/old/smooth-research-llm-opt-bugfix-2026-11-30.md` 与 `smooth-research-preflight-worktree-cleanup-2026-11-30.md` 处理）。
- 用户 2026-11-30 在 llm-opt 协调者会话里提出的问题：本地 + Miyabi 的方式“总会产生大量 snapshot”；任务已经用 worktree 隔离，为什么还要 snapshot。用户选定：远程用 `git worktree add --detach` 代替 `git archive` 快照，只读、用完即删、子模块单独处理（第 4 节）。
- 用户同日要求梳理“观察者该做而没做的事”，选定三项：用量上限停摆的识别与恢复、主机健康提醒、该清理未清理的提醒（第 5 节）。
- 用户同日要求把 llm-opt 的“插件问题记录”规则变成插件对每个角色的规则：运行时发现由插件引起的错误，记到项目的 `docs/bug-reports/` 下（第 6 节）。

按 AGENTS.md 第 4 条，本文是事前参考，实现时按实际情况调整并回写。代码位置以 c109a6d 为准。

## 0. 结论一览

| # | 根因（已核实） | 修法 | 主要位置 |
|---|---|---|---|
| 010 | 旧验收流程的 `sr-accept-*` 临时 checkout，中断后残留 | 新流程（`merge-tree` + `commit-tree`）不再建临时 checkout，不改代码；升级说明给出检查过的手动清理 | — |
| 011 | ① 存储锁是“轮询 + 非阻塞 flock”，读者随时能拿共享锁，写者饥饿 60 秒后 `LOCKED`；② `wake` 在外部动作（开 pane、键入）之后的记账写入失败时，整条通知报失败，记录与实际不一致 | ① 闸门锁让写者优先，一个总截止时间；读锁内不跑 git；② 外部动作之后的记账写入在一个通知预算内重试，外部动作本身绝不重做；③ 观察者为“有工作事项、无会话、未送达”的收件人打开会话（2.4） | `store._lock`、`sessions.open_session/type_items/mark_told`、`inbox`、`watch.beat`、`cli.resume` |
| 012 | ① `expected_end` 在登记时写死；② `job-overdue` 包括 `queued`/`prepared`；③ `rl run handled` 只设 `handled_at`，对超时无效，却会在之后藏掉“作业结束、请导入”的事项；④ 作业包装忽略了 `rl run record --state ended` 的失败 | ① 第一次被采纳的 running 观察把截止时间平移到“开始 + 原定时长”；② 只有 running/unknown 判超时；③ `handled` 对未结束的 attempt 是“查过了，顺延截止时间”，对已结束的才是处置；④ 运行步骤里记结束的命令带固定 record-id，失败重试、最后写文件 | `runs.record/handled`、`inbox.jobs`、`compute._run_steps`、`cli` |
| 暂存 | 远程 run 用 `git archive` 把每个提交解到 `<ws>/snapshots/<sha>/`，从不删除；archive 不含子模块 | `code: git` 和 `connect: local` 改为 detached worktree `<ws>/src/<sha>`（含子模块），就绪标记 + 完整校验；作业在暂存里登记占用、结束时撤销，删除脚本在锁下只删无人占用的；attempt 的操作按登记时记下的位置；作业首尾的源码校验写进输出目录，导入结果和记测试时读它 | `compute`、`runs.import_result`、`tasks.test`、workflow.md |
| 观察者 | agent 因用量上限停住、磁盘将满、合并后的 worktree 与暂存，都没人报告 | ① 用量上限：报告，并在恢复后对仍未处理的工作事项提醒一次；② 本机磁盘报告（负载只显示）；③ 可清理的 worktree 与暂存只报告。状态放在观察者自己的状态文件，不进数据库 | `watch.py`、`launch.py`、`usage.py`、`cli.status_lines`、`page.py` |
| 问题记录 | “插件问题记录”只在 llm-opt 的约束文件里 | 共用角色卡加一条；pack 头部给出绝对路径和插件构建；未处理异常与钩子内部错误给出提示 | `cards.COMMON`、`pack.build`、`cli.main`、`hooks` |

**记录格式：不升 schema。** 第一稿设想的 `Session.limited`、attempt 新字段都不需要：截止时间的平移用已有的 `created_at` 与 `expected_end` 算出原定时长；“查过了”通过顺延已有的 `expected_end` 表达；暂存位置已在 `Attempt.resource` 里（`runs.register` 写入 `res.record()` 与 `compute.locations`），新的布局在这个 JSON 值里加 `layout: "worktree"` 键，旧值没有这个键即旧布局；用量上限与主机健康是观察者的瞬时观察，写在 `research/state/observer.json`（与心跳同一文件），不是研究记录。闸门锁是新的锁文件，不改数据库。若实现中发现必须加字段，按原则 4 升 schema 8、写迁移、冻结 schema 7 样例（已有）。顺带修正 `docs/configuration.md` 第 374 行“现在的格式是 6”的过时说法（现在是 7）。

## 1. 010 验收临时 checkout 残留

### 1.1 核实

- 现在的验收用 `git merge-tree` 与 `commit-tree`（`gitops.py:181–201`），不建临时 checkout；`sr-accept/` 前缀只剩合并候选分支，供旧的 merge-test 作业使用。
- llm-opt 的 3 个遗留目录已于 2026-11-30 由协调者检查后手动删除并 `git worktree prune`。“进程被杀导致残留”是问题记录作者的推断。

### 1.2 修法

不改代码，不做 doctor 检查（用户 2026-11-30 决定）。升级说明写一段：旧项目若 `git worktree list` 中仍有 `*/sr-accept-*/co`，先确认没有正在进行的验收（`rl status` 没有 merging 中的任务）、目录里没有要保留的东西，再 `git worktree remove --force <p>`，必要时删目录并 `git worktree prune`。

## 2. 011 通知因存储锁失败

### 2.1 核实

- `store._lock`（`store.py:342` 起）：读写都用 `flock(..., LOCK_NB)` 每 50 ms 轮询，`LOCK_TIMEOUT_S = 60`。读者拿 `LOCK_SH` 不受等待中的写者影响；多个会话、观察者、hook 交替读时，写者可能 60 秒内一次也拿不到 `LOCK_EX`。错误文本 `no writer holds it, so readers do` 正是这种情况。
- 读锁持有期间有耗时操作：`rl status`、`rl pack`、观察者每拍都在 `store.read()` 里算待办，`inbox.merge_check` 经 `tasks.merge_state` 调 git（主线 tip、status、HEAD）。
- `wake` 的步骤（`sessions.py:439–495`、`508–553`）：`open_session` 先写会话记录（提交），再 `launch.start_agent` 开 pane（外部动作），再写 pane 绑定；`type_items` 先 `herdr.submit` 键入（外部动作），再写 `last_prompt_at` 与 `mark_told`。外部动作之后的任一写入遇到 `LOCKED`，`wake` 走 `except RLError` 报 `could not notify`，此时 pane 已开、提示已送达，只是没记下来。
- llm-opt 的事件（评审者核对）：RV-0034 于 03:28:35 请求，会话 03:28:43 打开，03:31:09 记下第一个结论。所以 RV-0034 的会话实际已打开并工作，失败的是打开之后的记账写入；问题记录里的“没收到工作”与“手动打开返回 is working”都与此一致。第一稿“观察者因没有会话而不补送”的诊断不成立，第 2.4 节的观察者打开会话改由用户决定（第 9 节第 5 条）支撑，覆盖的是命令在外部动作之前就失败的情形。
- 同一时期 `rl run record --state ended` 失败（ATT-0321-1，问题记录 012 第 4–5 条）：锁超时之外，作业包装忽略了这条命令的非零退出，记录停在 running。

### 2.2 修法一：写者优先的锁

闸门锁文件 `research/state/write.gate`，与数据锁 `write.lock` 配合：

- **写者**：轮询拿闸门 `LOCK_EX`，再轮询拿数据锁 `LOCK_EX`；写完先放数据锁再放闸门。
- **读者**：轮询拿闸门 `LOCK_SH`，再轮询拿数据锁 `LOCK_SH`，随即放闸门。
- **一个总截止时间**：闸门与数据锁共用 `LOCK_TIMEOUT_S`（60 秒）的一个截止时间；超时的报错照旧说明谁持有、什么也没写。异常或中断时 `finally` 关闭两个文件描述符即释放。
- **效果与界限**：写者拿到闸门后，新读者排在它后面；它只等已经持有数据锁的读者读完。写者之间仍按 flock 的竞争，不保证顺序；不承诺“一次读的时间”这类上界。
- **兼容**：`--read-only` 不建闸门文件，只在存在时以只读方式打开并拿 `LOCK_SH`。仍在运行旧版 CLI 的进程不用闸门，与新进程之间回到旧行为（不死锁：旧进程只拿数据锁，新写者在数据锁上照常轮询）。`rl upgrade --use-this` 之后所有进程都是新版。
- **读锁内不跑 git**：`inbox` 的 git 探测（`merge_state` 所需的主线 tip、工作区状态）移到锁外。做法：调用方先在一次读里取出需要探测的任务与提交，释放锁后调用 git，再在第二次读里算待办，把 git 事实作为参数传入；两次读之间记录若变了，以第二次为准，缺的 git 事实按 unknown 处理（这一次不出 merge-check/merge-failed 事项，下一次补上）。`rl status`、`rl pack`、`rl inbox`、观察者每拍都走这条路。实现时先测一次 llm-opt 规模下的持锁时间，确认 git 是主要耗时；若不是，以测得的耗时项为准调整。

### 2.3 修法二：外部动作之后的记账写入不丢

- 不重试整条 `wake`。外部动作（`start_agent`、`herdr.submit`）每次调用最多做一次。
- 外部动作**之前**的写入（建会话记录）失败：什么也没发生，照旧返回 `could not notify X ...; remedy: rl session open X`，由第 2.4 节的观察者或 `rl resume` 补上。
- 外部动作**之后**的写入（pane 绑定、`last_prompt_at`、`mark_told`）失败：在一个通知预算内重试同一笔写入（预算共 90 秒，含第一次；重试时锁的等待时间缩短到预算剩余），写入内容在第一次就定好（时间戳不重取），所以重试是幂等的。`mark_told` 的事件只在写入成功的那一次追加。
- 预算用完仍失败：返回 `X was told (typed at HH:MM) but the record of it could not be written: ...`，说明已送达；后果只是该事项可能被再键入一次（通知只是指针）。pane 绑定没写上时，`sessions.live` 已有的 `rebind` 会按名字找回 agent。
- 命令自己的结果与通知无关：记录已提交，命令照常输出结果和 `notice:` 行，退出码 0。

### 2.4 观察者打开没送到的会话（用户 2026-11-30 决定，AGENTS.md 原则 3 已改）

观察者每拍对满足全部条件的收件人调用与命令相同的 `sessions.open_session`：

1. 它有**工作事项**（第 2.5 节的划分），其中至少一项未送达（不在 told 里）；
2. 在做决定时重读：它没有打开的会话记录（含“正在启动”），`sessions.live` 也找不到它的 agent；
3. 最早那项未送达的工作事项已等了至少两拍（给命令自己的打开步骤留时间）；
4. 它不是被手动关闭的：它最近一个会话的结束事件是 `rl session close`（`closed by hand`，`cli.py:335`）时，观察者不打开，直到某条命令、`rl resume` 或 `rl session open` 再次打开它（之后的会话不再算手动关闭）。直接在 herdr 里关掉的 pane 记为 `its agent is gone`，与崩溃无法区分，按未关闭处理；要让观察者别再打开，用 `rl session close`（写进 SKILL.md 与 team.md）；
5. 收件人不是 user、协调者和建树者（与用户对话的会话由 `rl resume` 和 hook 处理）。

打开时传入的事项在 `open_session` 的写事务里重读，不用两拍前的列表；事件沿用 `session.opened`，摘要加 `by the observer (undelivered <item>)`。

不设每拍打开数的上限（原则 1 不设并发上限）。打开失败的收件人（例如没有可用的模型条目）记一行，在观察者内存里记下失败时间，10 分钟内不再试它；其他收件人照常处理，不会被它饿住。

仍然不做：认领或分配任务、关会话、换模型、清上下文、超时逐级上报、收尾合并。观察者不在时，命令照旧负责打开会话，`rl resume` 照旧打开有工作事项却没开着的会话。

要同步的文字：`watch.py` 模块说明第 10 行；`plugin/skills/smooth-research/SKILL.md:79–82`（“opens no session”）；`references/team.md:83–88`；`docs/configuration.md` 中观察者的描述；测试 `tests/test_handoff.py:395` 与 `tests/test_watch.py:118` 的“观察者不打开”断言改为新条件。

### 2.5 工作事项与报告事项

本设计新增的事项（`cleanup-worktree`，第 5.3 节）只报告不要求立刻处理。把事项类型分两类，写在 `inbox.REPORT_TYPES`：

- 报告事项：不触发第 2.4 节的打开，不让 `rl resume` 打开会话（`cli.py:141–145` 现在对任何非 user 收件人都打开），不由 Stop 钩子以“handle these”拦截（钩子只在交出工作事项时 block；只有报告事项时附在下一次的 pack/inbox 里）。
- 其余现有类型都是工作事项，行为不变。

## 3. 012 排队中的 attempt 被判超时，`handled` 清不掉，Stop 钩子反复拦截

### 3.1 核实

- `runs.register`（`runs.py:166`）：`expected_end = now + minutes`，登记时写死，用的是这次登记的 `--minutes`（Run 上只存第一次的 `minutes`）。
- `inbox.jobs`（`inbox.py:563`）：`expected_end <= now` 且状态是 `queued/running/unknown/prepared` 就出 `job-overdue`，不看 `handled_at`；`handled_at` 只在 `job-ended` 一支被看，而且只要有就藏掉，不论它是在结束之前还是之后设的。ATT-0321-1 在 04:14:46 被 handled、05:07:25 才有最后一次观察：若它没结果就结束，“请导入或重试”的事项会被这个更早的 handled 藏掉。
- Stop 钩子每个事项只交一次（按 `Item.key`）。13 个 attempt 先后过期（循环开始时都是 prepared），每个都是新事项，钩子拦了约 14 次。
- `cli.py:1131`：`handled` 的 `attempts` 是一个位置参数，按逗号拆分，帮助里没写；项目里其他列表参数也用逗号（`--depends-on` 等），保持这个约定。

### 3.2 修法

1. **截止时间从开始运行起算，不加字段。** 第一次**被采纳**（`_project` 返回 `applied`，且之前没有这个 attempt 的 running 观察）的 running 观察到来时，若 attempt 有 `expected_end`：`expected_end ← observed_at + (expected_end − created_at)`。原定时长由已有字段算出，每个 attempt 用它自己登记时的 `--minutes`。陈旧、重复、更正的观察不触发平移。旧项目里正在排队的 attempt 升级后第一次进入 running 时同样平移，不需要迁移；已经 running 过的不再平移。平移记一条事件 `run.expected <ATT>: <旧> -> <新>`。
2. **只有 running 和 unknown 判超时。** `queued` 不判（排队多久由执行器决定）；`prepared`（没有任何观察）不再判超时：串行循环里预先登记的臂正是这种状态，记录里没有“忘了提交”的损失。它们照旧出现在提交者的 pack 与 `rl run show --active` 里，标明“registered HH:MM, not submitted yet”。不加 24 小时排队提醒。
3. **`handled` 按 attempt 的状态区分。**
   - 已结束的 attempt：照旧设 `handled_at`，意思是“已处置（导入了或不导入）”。`job-ended` 只在 `handled_at >= closed_at` 时被藏掉（两者都是 rl 收到时的本机时钟）。所以结束之前的 handled 不会藏掉结束后的事项；旧记录同样按这条规则读。
   - 未结束的 attempt：不设 `handled_at`，而是“查过了，还在跑”：`expected_end ← now + 原定时长`（可用 `--minutes N` 指定），事件 `run.handled ... still running, expected end moved to HH:MM`。
4. **超时事项的身份带上截止时间。** `job-overdue` 的 `Item.extra["rev"] = expected_end`，所以 key 是 `job-overdue:ATT:to@<expected_end>`：顺延或从 running 起算后再次过期是新事项（钩子交一次），同一截止时间内无论查询多少次都是同一个事项。
5. **作业结束一定记下。** `compute._run_steps` 打印的运行步骤里，记结束的命令带固定的 `--record-id end-<ATT>` 与作业实际结束时间 `--observed-at`，失败时重试 3 次（间隔 10、30、90 秒）；仍失败就把这条观察写到 `<run_dir>/end.observation.json`，并在作业输出里说明，事后 `rl run record --observation @<file>` 补记。重复补记由已有的 record-id 去重处理。不重跑作业。
6. **帮助文字。** `attempts` 的帮助写成 `comma-separated attempt ids (ATT-x,ATT-y)`。

## 4. 远程代码暂存：snapshot 改为 detached worktree

### 4.1 问题与核实

- `compute._sync_steps`（`compute.py:255` 起）：三种连接方式都用 `git archive` 把提交解到 `<ws>/snapshots/<sha>/`，`chmod -R a-w`。插件没有任何删除暂存的步骤。
- `git archive` 不含子模块内容（`compute.py:200` 只提示“在计算侧准备”）。llm-opt 的 `vendor/muon-moe-routing` 正是这种情况。
- `compute.tests: job`（login 模式强制）让每次测试都作为作业运行，每个被测提交都要暂存一份，这是“大量 snapshot”的主要来源。
- 暂存仍然需要：任务 worktree 隔离的是任务之间，但它本身可变；作业排队期间研究者还在同一工作树里提交，Python 的延迟导入和运行中途读配置会读到新文件。detached worktree 仍然检出每个提交的全部文件，空间的节省来自用完即删和同一提交的共用，不是来自形式本身。
- `connect: local` 现在只接受 `code: archive`（`project.py:536`），不需要 `repo.git`。
- `compute.steps --attempt` 用 attempt 上的资源**名**和提交，按今天的配置重算位置（`compute.py:142–160`），而 attempt 登记时已在 `resource` 里存了当时的 host、workspace、connect、code 与 `snapshot` 路径（`runs.py:165`）。

### 4.2 传输与布局

| 资源 | 新项目与新 attempt | 已有 attempt（`resource` 里没有 `layout`） |
|---|---|---|
| `connect: local`（共享文件系统） | detached worktree，从项目自己的仓库（`git -C <仓库顶>`）建到 `<ws>/src/<sha>`；`code` 缺省改为 `git`，显式 `code: archive` 照旧可用 | 用记下的 `snapshot` 路径（`<ws>/snapshots/<sha>`） |
| `ssh` / `pi-env-mcp`，`code: git` | 主机上 `<ws>/repo.git` 从远程仓库 fetch，再建 detached worktree 到 `<ws>/src/<sha>` | 同上，用记下的路径 |
| `ssh` / `pi-env-mcp`，显式 `code: archive` | 照旧 `git archive` 上传到 `<ws>/snapshots/<sha>`，不含子模块（保持现有提示），打印一行建议改用 `code: git`；源码校验记为 `unverified (archive)` | 同左 |

- 新项目的默认：`rl init` 生成的配置里远程资源写 `code: git`、`compute.repository: github-private`（用户决定）。`github-private` 只决定**缺少远程时创建**什么样的仓库；已有的远程照旧使用，不检查它的可见性或提供方。
- 拉取失败时脚本失败退出（`set -eu`），不改用别的来源。
- attempt 的一切操作（`steps --attempt`、清理、校验）以 `Attempt.resource` 里记下的位置为准；记下的值缺少某项（例如登记时没有 `--resource`）时，才按当前配置补，并照旧打印 `note: ... registered without --resource; this assumes <res>`。新 attempt 的 `resource` 里写 `layout: "worktree"` 与 `source: <ws>/src/<sha>`，`snapshot` 键保留为同一路径，供读旧键的代码使用。

### 4.3 暂存脚本

`rl compute steps` 打印、由 agent 在主机上执行（rl 仍不连接资源）。要点：

```sh
set -eu
ws=...; sha=...; att=...; repo=...      # repo: $ws/repo.git，或共享文件系统上项目仓库的顶层
src="$ws/src/$sha"; ready="$ws/src/$sha.ready"
mkdir -p "$ws/src" "$ws/runs"
exec 9>"$ws/src/.stage.lock"; flock 9
check() {                                  # 每一步的 git 失败都让 check 失败，不靠空输出判断
  h=$(git -C "$src" rev-parse HEAD) || return 1
  [ "$h" = "$sha" ] || return 1
  st=$(git -C "$src" status --porcelain --ignore-submodules=none) || return 1
  [ -z "$st" ] || return 1
  ss=$(git -C "$src" submodule status --recursive) || return 1
  ! printf '%s\n' "$ss" | grep -q '^[-+U]'  # 每个子模块都已初始化、在登记的版本
}
if [ -e "$ready" ]; then
  check || { echo "staged source $src fails its check: inspect it; it is not replaced (a job may use it)" >&2; exit 1; }
else
  if [ -e "$src" ]; then                   # 没有就绪标记：上一次暂存中断，没有作业用过它（作业只用就绪的暂存）
    chmod -R u+w "$src"; rm -rf "$src"; git -C "$repo" worktree prune
  fi
  git -C "$repo" worktree add --detach "$src" "$sha"
  git -C "$src" submodule update --init --recursive
  chmod -R a-w "$src"
  check
  : > "$ready"
fi
mkdir -p "$ws/src/$sha.users"; : > "$ws/src/$sha.users/$att"   # 这个 attempt 占用它（第 4.5 节）
echo "staged: $src"
```

- 就绪标记放在 worktree 外面，不影响 `status --porcelain`。
- 子模块的 URL 要在主机上可读；读不到时脚本失败，不回退到不含子模块的暂存。
- 共享文件系统上，项目仓库的 `git worktree list` 会列出这些暂存；第 5.3 节的本机 worktree 提醒只看任务 worktree，不把它们当任务的。

### 4.4 作业首尾的源码校验

- `_run_steps` 打印的作业脚本包装：开始时执行上面的 `check`，结果写 `<run_dir>/source_check.start`（`ok` 或 `mismatch: <原因>`）；用 `trap ... EXIT` 在结束时（含出错提前退出）写 `<run_dir>/source_check.end`。
- `rl run import-result` 在导入时找这两个文件（与 manifest 同目录，按 `_fetch_steps` 取回的位置）：
  - 两个都是 `ok`：照常。
  - 任一 `mismatch`：结果照常导入（事实如实记下），`usable` 为 false，原因 `source-changed`；它不能作为证据（`research.py` 已按 `usable` 取证据）。原则 2：运行的代码与登记不符，记成可用就是假的。
  - 文件缺失：新布局的 attempt 留标记 `source-unverified`，`usable` 不变，由审核者判断；旧布局与 archive 的 attempt 不留标记（它们本来没有校验）。
- `rl task test --record pass|fail --attempt ATT`：同样读取该 attempt 的两个文件（本机测试作业的输出目录）。`mismatch` 时测试记录照常写下，但不把这次通过或失败计到登记的提交上（`test_state` 跳过它），并留标记；缺失时计入并留 `source-unverified` 标记。
- 失败的作业也保留运行目录与诊断信息，校验文件随之保留。

### 4.5 生命周期：占用与删除

- 一个暂存被同一主机、同一 workspace、同一提交的所有 attempt 共用。每个用它的 attempt 在暂存时写一个占用文件 `<ws>/src/<sha>.users/<ATT>`（第 4.3 节最后一步；没有 attempt 的 `steps --commit` 写 `manual-<时间>`）。作业包装的 `trap` 在结束时删掉自己的占用文件。
- 删除脚本（只在锁下检查，在执行时而不是打印时判断）：
  ```sh
  exec 9>"$ws/src/.stage.lock"; flock 9
  for a in <rl 从记录确认已终结的 attempt>; do rm -f "$ws/src/$sha.users/$a"; done
  if [ -z "$(ls -A "$ws/src/$sha.users" 2>/dev/null)" ]; then
    chmod -R u+w "$src"; rm -rf "$src" "$ws/src/$sha.ready" "$ws/src/$sha.users"; git -C "$repo" worktree prune
  else echo "kept $src: used by $(ls "$ws/src/$sha.users")"; fi
  ```
  直接 `rm -rf` 加 `prune`，因为带已初始化子模块的 worktree 会被 `git worktree remove` 拒绝（llm-opt 11-30 实测）。打印出来的旧脚本过后再执行也安全：新 attempt 在暂存时已写了占用文件。
- “已终结”的 attempt：已结束且已导入、已结束且 `handled`（含没有结果的）、被 `task test --record` 记过的测试作业、被更正为结束的。被重试的旧 attempt 按它自己的状态算。
- 何时打印：`rl run import-result`、对已结束 attempt 的 `rl run handled`、`rl task test --record --attempt` 之后，若记录里该位置已没有未终结的 attempt，输出里打印删除脚本。另有 `rl compute steps --cleanup [<资源>]` 列出记录里所有可能可删的暂存（标明“按记录”，主机上实际是否存在、有无手工占用由脚本判断），用于补删与旧项目 `<ws>/snapshots/` 的清理（旧布局没有占用文件，脚本对它们只打印路径和 `rm` 命令，提示人工确认没有作业在用）。`--cleanup` 是只读命令，加入 `cli.py:29–47` 的只读分类。
- 清理的任何环节都不阻止开始作业或记录结果。

### 4.6 测试的代码来源

- 资源是 `connect: local` 且要测的提交就是任务工作树的 HEAD：测试作业直接在任务工作树里跑，不暂存（用户决定）。首尾校验同第 4.4 节，并结合 008 的修法（测试期间工作树变了就不记录该结果）。局限写进 workflow.md：首尾校验只抽查两个时刻，测试中途改了又改回检测不到；需要隔离的测试按下一条暂存。
- 要测的提交不是工作树 HEAD，或资源不共享文件系统：按第 4.3 节暂存，用完按第 4.5 节删除。
- 角色卡与 workflow.md 写明推荐：开发和测试尽量在本机（`compute.coordinator: local`、`tests: local`），只有封存后的实验才送到集群。

### 4.7 风险

- `repo.git` 是所有暂存的依赖：文档写明不要手动删或移动它；`git worktree prune` 只清已不存在的目录。
- `git gc` 不回收被 worktree HEAD 引用的提交。
- 只读源码目录妨碍写缓存：启动步骤设 `PYTHONDONTWRITEBYTECODE=1`；Python 环境本来就在暂存之外（workflow.md 的 Python environments）。
- 一个 workspace 只属于一个项目（沿用现规定）。

## 5. 观察者新增的三项职责

三项都遵守原则 3：观察者停了，研究照样推进，只是少了这些报告；②③ 只报告。观察结果写在 `research/state/observer.json`（与心跳一起），带时间戳；观察者不在或心跳过期时，`rl status` 与研究页把这些显示为 unknown，不显示旧值。

### 5.1 用量上限停住的会话

**观察到的损失。** RQ-0002 于 06:52:06 键入协调者 pane（`typed`），11:32 才被转交处理；用户回到会话时看到 “Your claude.ai usage limit has reset”。这说明停顿真实存在、其间发生过用量上限，但不说明上限从何时开始，也不说明 11-29 夜里 8 小时等待全部由它造成。停住期间 `rl status` 和研究页都没有任何说明。

**识别。** 对每个打开的会话，观察者已调用 `launch.bound` 取得 herdr 状态。状态为 `idle`/`done`/`unknown` 时：

- 先看 `usage.hosts()` 已有的宿主用量读数（Claude 状态行、Codex 会话文件，带 `resets_at`）：该宿主的某个窗口剩余为 0 且读数新鲜，即判为受限，恢复时间取 `resets_at`。
- 没有新鲜读数时，读一次 pane 底部（`herdr.read`）。读取失败或为空记为 unknown，不判受限。文字匹配用 `launch.LIMITED = {"claude": (...), "codex": (...)}`，只看底部若干行；排除 “has reset”“resets in” 一类恢复后的文字；具体文字实现时从两个宿主的真实输出取样。
- 停在对话框（`blocked`）或在工作的会话不判。

**记录。** 写在 `observer.json` 的 `limited: {name: {since, resets_at, excerpt}}`，不进数据库。`since` 是观察者第一次看到的时刻（不是上限真正开始的时刻，显示时写作 “seen limited since”）。

**报告。** `rl status` 一节 “stopped by a usage limit”：会话名、seen since、预计恢复时间、它手上的工作事项数；研究页顶部横幅（与“观察者可能停了”同一位置）。不出待办（协调者对另一个会话的上限无事可做；停住的是协调者时，只有用户看得到，`rl status` 与页面就是给用户的）。

**恢复后提醒一次。** 一次受限期（episode）结束的判定：`resets_at` 已过且会话 `idle`/`done`；或 herdr 看到它重新 `working`（用户或别的东西已唤醒它，此时不再键入）。前一种情况下，对它**仍未处理的工作事项**（含已 told 的、已 reminded 的）键入一条提醒，与超时提醒同一写法（`type_items(..., tell=False)`，事件 `notice ... reminded after usage limit`），每个 episode 只此一次。这条提醒不计入 `TYPE_TRIES`，也不改它（计数来自不可变的 notice 事件，不清零）；episode 之外照旧按原规则。解析不出恢复时间时不自动键入，只报告。不周期性地键入去试探额度，不往 working 或 blocked 的 pane 键入，不发与待办无关的 “continue”。

**原则 5。** 防的是停摆期间无人知道；只能由观察者做，因为停住的 agent 不会动，hook 也不会触发。

### 5.2 主机健康：磁盘报告，负载只显示

**观察到的损失。** T-0023 的 E-2 第一次运行因根分区 `/` 写满（ENOSPC）失败（RES-0103），而项目与输出路径在 NFS 上。同一时期 load 约 23（32 核，每核 0.72），`rl` 命令慢和锁超时，但没有证据说明负载是原因。

**检查（只看本机）。** 每 `agents.health_minutes`（默认 5）分钟：

- 磁盘：`shutil.disk_usage` 检查 `/`、`$TMPDIR`（缺省 `/tmp`）、项目根、`worktrees_dir`、`research/state`、`research/artifacts` 所在的文件系统，按设备去重。路径不存在时向上取最近的已存在祖先；每个设备单独 try，一个失败不影响其他。阈值 `agents.health.disk_min_gb`（默认 20）与 `disk_min_percent`（默认 5），任一低于即报。档位按 20/10/5 GB（或配置值的 1、1/2、1/4）。
- 负载：记录 `os.getloadavg()` 与核数，只显示，不报警（没有把负载与损失联系起来的证据）。

**报告。** `rl status` 与研究页一行 `host: disk ok | low: / 8 GB (2%) ...; load 23.4 / 32 cores (at HH:MM)`，两者读 `observer.json` 里同一份样本。磁盘进入更低一档时，观察者在协调者 idle 时键入一条提醒（每次进入新档一次；恢复到阈值以上后档位复位，再次跌破算新的一次）。不出待办，不删文件，不停作业，不限制并发（原则 1）。

**原则 5。** 磁盘防的是 ENOSPC 让运行失败而无人提前知道；没人会在每次运行前手动查磁盘。负载不报警。

### 5.3 该清理而未清理的东西（只报告）

**观察到的损失。** llm-opt 到 11-30 累计 30 个任务 worktree，合并后一个都没删；这发生在验收输出与 doctor 加上清理提示（`tasks.worktree_hint`、`cleanup_waits`，0.6.0）之前。远程暂存同理。

**本机 worktree。** 复用已有的判断，不另立规则：任务已接受、`tasks.cleanup_waits` 没有任何“还要保留”的理由（合并检查未完成、子任务、未结束的作业、未处理的结果、结果文件只在 worktree 里等），且 `worktree_hint` 给出了删除建议，目录仍存在。满足时给该任务的验收人出报告事项 `cleanup-worktree T-x`（第 2.5 节：不打开会话，不让钩子拦截），附 `worktree_hint` 的原文（检查未提交与未跟踪文件、保留结果文件的建议）。验收人的会话已关时给协调者。目录删掉或出现保留理由时事项自然消失。不扩展到取消的任务（没有证据，也没有明确的负责人）。不提供 `rm -rf` 的兜底；带子模块被拒时按 `worktree_hint` 已有的说明处理。时间长短不构成可以删除的理由。

**远程暂存。** 观察者看不到远程目录，只在 `rl status` 列一节 “staged sources no attempt uses (by the records)”，附 `rl compute steps --cleanup <资源>`。

**原则 5。** 防的是 worktree 与暂存无限增长（用户两次指出）；“哪些可清理、目录还在”只有记录加本机文件系统才知道。

### 5.4 要同步修改的文字

- `watch.py` 模块说明：打开没送到的会话（第 2.4 节）、用量上限、主机健康、清理报告；写入的只有会话的 told/reminded/needs_decision 与 `observer.json`。
- `docs/configuration.md` 的 `agents`：`health_minutes`、`health.disk_min_gb`、`health.disk_min_percent`；观察者的描述。
- 协调者卡：`rl status` 里的 usage limit、host、cleanup 几节是什么、怎么处理；验收人的清理沿用 `worktree_hint`。

## 6. 新规则：各角色记录插件问题（docs/bug-reports）

### 6.1 来源与要防的损失

- 用户 2026-11-30 在 llm-opt 的 `docs/constraints.md:11` 为该项目定了规则：运行中遇到与插件有关的问题，在 `docs/bug-report/` 下新建一个问题文件（`NNN-<简短英文slug>.md`，编号顺延），写明现象、复现/触发条件、相关记录 ID、影响、已采取的绕过办法；不改插件，记完照常工作。两天内协调者、scientist-H1、scientist-H1.8、researcher-T-0024 写了 12 份，本设计与上一份 bugfix 设计都以它们为输入。011 尤其有用：它保留了确切的报错与手动恢复，可以和事件逐条对照。
- 这条规则只在 llm-opt 的约束文件里，其他项目没有。
- 用户 2026-11-30 决定把它变成插件的规则，对每个角色生效，目录 `docs/bug-reports/`。

**原则 5。** 防的损失：插件问题的现象、触发条件和绕过办法随会话丢失，修插件时没有依据。形式已是最短：角色卡里的一条说明，不加记录类型、命令、待办或通知；“是不是插件引起的”交给角色判断。确定性的部分只有第 6.3 节的提示，因为那时 agent 手上只有一段 traceback，不知道该记到哪里。

### 6.2 规则（写进所有角色共用的卡 `cards.COMMON`，六个角色都带）

卡里的文字（英文，与现有卡一致），大意：

- 运行中遇到看来是插件引起的错误（`rl` 的报错或 traceback、明显不对的拒绝或输出、钩子、观察者、通知与会话、合并与验收流程），在 pack 头部给出的目录（项目根的 `docs/bug-reports/`）新建一个文件 `NNN-<short-english-slug>.md`，编号取已有最大编号 + 1。用不覆盖的方式创建（例如 `set -C; cat > file`）；文件已存在就换下一个编号。两个角色碰巧用了同一个编号也没关系，两份都保留。
- 内容：标题行 `# NNN <标题>`；发现者（会话名）与时间；现象（报错的类型和关键信息，去掉凭据、令牌、带密钥的 URL 和无关的私人内容）；触发条件；相关记录 ID（T-x、RV-x、ATT-x……，不知道可以写 unknown）；插件构建（pack 头部给出，不知道写 unknown）和出错的组件（CLI、钩子、观察者）；影响；已采取的绕过办法；建议（可选）。
- 不维护索引文件（并发编辑会丢行）；目录本身就是索引，每个文件的标题行可直接列出。
- 写在项目根（主 checkout），不写在任务 worktree 里，也不随任务分支提交。协调者提交其他文件时可以一并提交这个目录（按路径 `git commit -- docs/bug-reports`）；没人等这次提交。
- 写不了文件时（例如 Claude 评审者没有 Edit/Write 工具，或目录不可写），把同样的内容简要写进自己已有的输出（评审结论的 note、`rl reply`、阻塞说明），照常继续，不为此请求权限或等待。
- 不修改插件；记完照常工作，不等插件修好（原则 3）。研究代码自己的错误、插件按原则 2 正确拒绝的操作不算；拿不准就记，由用户判断。

### 6.3 让规则在需要时可用

1. **pack 头部给出路径和构建。** 角色在任务 worktree 里工作，相对路径会指到 worktree。pack 头部加一行：`Plugin problems: <root>/docs/bug-reports/ (plugin build <build>, see the rule in your card)`，`<root>` 是 `store.project.root`，`<build>` 用已有的 `upgrade.build()` / `launch.rl_build(pin)`（同一版本号的不同构建可以不同，见问题记录 004），不加 `rl --version`。
2. **CLI 的未处理异常。** `cli.main` 的 try 扩展到命令之后的通知与输出；接住 `RLError` 以外的 `Exception` 时：照旧把 traceback 打到 stderr，再加一行 `unexpected error in smooth-research (build <build>); if the command wrote records before it, check them (rl show / rl status) before running it again; if this looks like a plugin problem, record it in <root>/docs/bug-reports/ (your card says how)`。`<root>` 只用已经知道的项目根（`args.store` 已建好时），不为渲染这行去重新打开存储；不知道时省去路径。退出码保持 1；`SystemExit`（参数错误，退出码 2）与 `RLError` 的退出码不变。这行提示是“看起来像”，不断言：例如格式不对的 `--param` 抛出的 `ValueError` 也会走到这里。
3. **钩子的内部错误。** Stop 与 UserPromptSubmit 在 `hooks.py` 里自己接住异常并返回空对象（`hooks.py:142–181`），这些错误到不了 `cli.main`。改为在这些接住的地方返回一个合法的宿主 JSON：`systemMessage` 写同样的提示（项目根取自事件的 `cwd` 查找，找不到就省去），不带 `decision: block`，退出码 0。`rl hook` 走到 `cli.main` 的 `RLError` 分支照旧。

### 6.4 不做的

- 不写进研究数据库，不在 `rl status`、待办或研究页里列出，不通知协调者：用户直接读目录，llm-opt 的 12 份都是这样读的。
- 不自动生成问题文件：插件判断不了一次报错是不是插件的问题。
- llm-opt 已有的 `docs/bug-report/`（单数）与它约束文件里的规则如何对齐，见第 8 节第 1 项。

## 7. 测试计划

- 锁（2.2）：协调好的三个进程：一个读者持有数据锁不放，一个写者拿到闸门后等待，一个晚到的读者；断言晚到的读者在写者之后才拿到锁，读者放锁后写者完成；总截止时间对闸门与数据锁合计生效；持锁进程被中断后锁释放；`--read-only` 在没有闸门文件时照常读。`rl status` 与 `rl pack` 的读锁期间不调用 git（打桩计数）。
- 通知（2.3）：分别在外部动作之前、开 pane 之后、确认键入之后注入 `LOCKED`：之前失败返回 `could not notify` 且没有 pane；开 pane 之后失败时记账写入重试成功，不重复开 pane；键入之后失败时不重复键入，返回“已送达但未记下”；全部重试失败时命令退出码 0，记录完整。
- 观察者打开（2.4、2.5）：有未送达工作事项、无会话的评审者在两拍后被打开；只有报告事项的收件人不被打开、`rl resume` 也不打开；`rl session close` 关掉的不被打开，之后命令再打开它、再被 herdr 直接关掉时可以被打开；协调者、建树者、user 不被打开；一个总打开失败的收件人不妨碍同一拍里另一个收件人被打开，失败的在 10 分钟内不再试；打开时传入的事项是写事务里重读的。
- 012（3.2）：登记 3 个 attempt，只把第一个记 running，推进时间：只有第一个可能超时，截止时间 = 开始 + 它自己的时长；prepared 与 queued 不出超时事项；陈旧或重复的 running 观察不再平移；超时 → `handled`（未结束）→ 截止顺延、旧事项消失、再次过期时是钩子会交付的新事项；running 时 `handled` → 记录结束且无结果 → `job-ended` 出现；结束后 `handled` → 消失；旧记录：结束前设的 `handled_at` 不再藏掉 `job-ended`；带 `--record-id` 的结束观察重复补记只记一次。
- 暂存（4.3–4.5）：临时目录里建 bare 仓库（含嵌套子模块）与全新的 workspace：脚本执行两次（第二次只校验）；在 `worktree add` 之后中断（无就绪标记）再执行能恢复；就绪的暂存被改动、或有可写残留时报失败且不删除；git 出错（损坏的索引）时 `check` 失败；删除脚本在有新 attempt 占用时保留暂存，在无人占用时删除并 `prune`；打印出来的旧删除脚本在新 attempt 暂存之后执行不删除；`--cleanup` 只读、在 `--read-only` 下可用；旧 attempt（`resource` 无 `layout`）的 `steps --attempt` 用记下的 `snapshots/<sha>`，配置改了 workspace 也不变；三种传输各执行一次打印的脚本（ssh 与 pi-env 用本机模拟）。
- 源码校验（4.4）：`source_check.*` 为 mismatch 时导入的结果 `usable` 为 false、不进证据；测试作业 mismatch 时不计入提交的通过；文件缺失时留 `source-unverified`；没有结果的失败作业保留校验文件。
- 观察者 5.1：用假的 pane 内容与假的用量读数造出两个宿主的上限；对话中间引用的上限文字、“has reset”文字、读取失败都不判受限；恢复后对已 told 的未处理工作事项提醒一次，同一 episode 不再提醒，`TYPE_TRIES` 的计数不变；会话重新 working 时不键入；解析不出恢复时间时不键入。
- 观察者 5.2：阈值高于当前剩余空间时报告一次、进入更低一档再报一次、恢复后复位、再跌破再报；不存在的路径取祖先；一个设备出错不影响其他；观察者不在时显示 unknown。
- 观察者 5.3：已合并且 `cleanup_waits` 为空的任务，验收人收到 `cleanup-worktree`，它不打开会话、不让 Stop 钩子拦截；有合并检查未完成或结果只在 worktree 里时不出事项；目录删除后消失。
- 问题记录（6）：六个角色的 pack 都含规则、项目根的绝对路径与构建；在任务 worktree 里生成的 pack 给出的是主 checkout 的路径；让一个命令在写入记录之后抛出非 `RLError` 异常：stderr 有 traceback 与提示、退出码 1、记录已在；参数错误仍是退出码 2；在真实的 Stop 钩子查找路径里注入异常：输出合法 JSON、带提示、不 block、退出码 0；项目外调用时提示不带路径。

## 8. 待用户决定

1. **llm-opt 的问题记录目录。** 插件规则用 `docs/bug-reports/`（复数），llm-opt 约束文件第 11 行仍要求 `docs/bug-report/`（单数），协调者的 pack 会同时看到两条。建议：把 llm-opt 的 12 个文件移到 `docs/bug-reports/`，约束文件那一行改为“见插件角色卡的插件问题记录规则”。另一个选择是保持现状（新问题会分在两个目录里）。实现插件时不动 llm-opt，等用户决定。
2. **手动关闭的范围（2.4 第 4 条）。** 设计按 `rl session close` 算手动关闭；直接在 herdr 里关掉的 pane 与崩溃无法区分，观察者可能重新打开它（若它有未送达的工作事项）。如果用户希望 herdr 里关 pane 也算手动关闭，需要观察者在会话被发现“agent 不在”时先不打开、只在 `rl status` 列出，这会让命令失败后的补送失效一半。设计采用前者。

已决定、不再列出：011 恢复观察者打开会话；4.6 测试作业直接用任务工作树；远程默认只用 GitHub；010 不做 doctor 检查。

## 9. 决定记录

用户 2026-11-30（llm-opt 协调者会话）：

1. 远程暂存采用 `git worktree add --detach`，只读、用完即删、子模块单独处理。
2. 与 bug-report 010–012 一起写成修改设计，放在 `design/doing`。
3. 接受 4.6：共享文件系统上的测试作业直接在任务工作树里运行，靠首尾校验和 008 的“工作树变了不记录”保证结果对应提交（局限见 4.6）。
4. 远程代码传输默认只用 GitHub（私有仓库，`code: git` + `compute.repository: github-private`）；archive 上传不再是默认路径，显式配置的照旧可用。
5. 011：恢复观察者打开会话的能力——有待办却没有会话、通知没送到时，观察者打开会话（2.4）。
6. 010：不做 doctor 检查。
7. 改写 AGENTS.md 原则 3（已改：观察者“只观察、提醒和补送”，对方有待办却没有会话、通知没送到时打开它；手动关闭的会话、协调者和建树者除外）。
8. 观察者新增三项职责：用量上限（5.1）、主机健康（5.2）、清理提醒（5.3）。②③ 只报告不处理。
9. 新规则（第 6 节）：对每个角色，运行时发现由插件引起的错误，记录到项目的 `docs/bug-reports/` 下，格式参考 llm-opt 的 `docs/bug-report/`。加入后按 AGENTS.md 通用规则 5 交 codex 评审（取代第 7 条原来的“先不评审”），评审结束后按本设计开始实现。
10. AGENTS.md 通用规则 5（用户同日修改）：评审持续到所有中等以上的问题解决，或编写方认为没有必要再评审为止。

## 10. 第一轮评审的处理（`gpt-6.2-astra_f2fb265_261130-1253.md`）

| # | 级别 | 处理 | 位置 |
|---|---|---|---|
| 1 | High | 接受。RV-0034 的诊断改正；不重试整条 `wake`，只重试外部动作之后的记账写入，外部动作至多一次，预算 90 秒 | 2.1、2.3 |
| 2 | Medium | 接受。闸门协议写明顺序、一个总截止、只读与旧客户端；去掉“一次读的上界”；git 移出读锁；作业结束的记录带固定 record-id 并重试 | 2.2、3.2 第 5 条 |
| 3 | Medium | 接受。决定时重读；手动关闭只认 `rl session close`（第 8 节第 2 项）；不设每拍上限，失败的收件人退避，不饿住别人；工作/报告事项之分也用于 `rl resume`；同步文字与测试 | 2.4、2.5 |
| 4 | High | 接受。`handled` 对未结束的 attempt 改为顺延截止时间，不设 `handled_at`；`job-ended` 只被结束之后的 handled 藏掉；超时事项的 key 带截止时间 | 3.2 第 3、4 条 |
| 5 | Medium | 接受。每个 attempt 的时长由 `expected_end − created_at` 算出；只在被采纳的第一次 running 观察时平移；prepared 与 queued 不判超时；去掉 24 小时规则；沿用逗号约定 | 3.2 |
| 6 | High | 接受。脚本建父目录、就绪标记、每步检查 git 的退出、递归校验子模块、只替换没有就绪标记的中断暂存 | 4.3 |
| 7 | High | 接受。占用文件 + 执行时在锁下判断；终结的定义含 handled/无结果/测试记录；`--cleanup` 只读且标明“按记录” | 4.5 |
| 8 | High | 接受。作业包装写首尾校验文件（含提前退出），导入与记测试都读它；mismatch 不进证据、不计测试通过；写明共享工作树校验的局限，非 HEAD 的提交照旧暂存 | 4.4、4.6 |
| 9 | High | 接受。传输与布局表；attempt 按登记时记下的位置；`github-private` 只管创建缺少的远程；拉取失败不换来源；显式 archive 不补子模块（总览的说法删去） | 4.2 |
| 10 | High | 接受。复用 `cleanup_waits`/`worktree_hint`，不扩展到取消的任务，去掉 `rm -rf` 兜底，时间不构成删除理由；事项为报告事项 | 5.3 |
| 11 | High | 接受。先用已有的宿主用量读数；读取失败为 unknown；排除恢复文字；每个 episode 对仍未处理的工作事项（含已 told）提醒一次；不清零计数、不周期试探 | 5.1 |
| 12 | Medium | 接受。加 `/`，取祖先路径，按设备隔离错误，样本带时间戳、观察者不在时显示 unknown，跨档复位；负载只显示 | 5.2 |
| 13 | High | 接受其要求（先定格式）。结论是不升 schema：不加 `Session.limited`，attempt 不加字段，观察结果放 `observer.json`；修正文档里过时的格式号 | 第 0 节末 |
| 14 | Medium（报告标 High） | 接受。不覆盖地创建、编号撞了两份都保留、不维护索引 | 6.2 |
| 15 | Medium | 接受。pack 给主 checkout 的绝对路径；写不了时写进已有输出；llm-opt 的单复数交用户决定 | 6.2、8 |
| 16 | Medium | 接受。去掉凭据与私人内容，未知可写 unknown | 6.2 |
| 17 | Medium | 接受。用构建标识而不是版本号；不加 `rl --version` | 6.3 |
| 18 | Medium | 接受。异常处理覆盖到输出；只用已知的项目根；保持退出码；钩子在它自己接住异常的地方给提示；提示不断言、提醒先查记录 | 6.3 |
| 处置 | — | 010 的手动清理限于检查过的目录；采纳“报告事项与工作事项分开”的架构建议 | 1.2、2.5 |
