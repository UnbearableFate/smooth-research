# 评审点 1 · 第 1 批实现

**结论：不通过。** 在真实启动器上，从写出 `switch.json` 到写新 pin 之间强杀，下一条新入口的命令仍可用旧引擎成功写入。随后完成升级，事件指定的回退副本却没有这条已确认的记录。另一个独立窗口中，迁移事务已经提交，Ctrl-C 仍能恢复旧 pin，使新入口的普通命令也打不开库。这两项都发生在单人使用、磁盘文件完好的条件下。

审查固定于 `big-change/1201` 的 `1d6823e..5a1519d`，以设计 2.2、11、13 第 1 行及指定的 H、D、E 条目为准。所有项目、两个版本的源码、插件环境和构建输出均在 `/tmp`。使用真实 LatticeDB 0.15.0 和 0.18.1，uv 全程离线。通过 Herdr 的独立 Codex 评审使用了 `gpt-6.2-astra high`。仓库中这批涉及的 7 个测试模块共 **146 passed，0 skipped**；`sh -n plugin/bin/rl` 和 Ruff 的 E9、F63、F7、F82 检查通过。

## 七条通过证据

| 条目 | 实测结果 |
|---|---|
| 1 · 冻结样例升到 9 | **通过。** 从 schema 5、6、7、8 的冻结快照分别恢复，均得到 schema 9、物理格式标记 2、12 位项目 ID；原有业务记录 ID 均在，封存文档验证无异常。对每版运行读取和后续写命令成功。四者使用同一套含 `Session.needs_decision_id`、`Task.deliveries`、`Attempt.namespace` 的字段定义。旧 attempt 保留旧名字。实测新登记带资源时的目录为 `runs/<项目 ID>/<attempt>`，不指定资源登记的 `ATT-0001-1` 也写入了与项目 ID 相等的 namespace，resource 为空。本批不验后续步骤的写入者和远程执行器。 |
| 2 · 0.15 打开回退副本 | **通过，适用于备份取到的那个时点。** 主文件及 WAL 与输入逐字节相同。对输入副本、备份副本分别用 0.15 **读写打开**，比较全部节点、边及其属性。clean 两边均为 63 个节点、20 条边、31 条事件，最后是 `EVT-000031 dialogue.question`，data_version 23。wal 两边均为 64 个节点、20 条边、32 条事件，最后是 `EVT-000032 fixture.wal`，data_version 24。备份 manifest 也保留了旧源码 checkout 路径和 `1d6823e` 的完整 HEAD。 |
| 3 · 强杀后自动继续、零次 uv add、引用首份备份和原 pin | **未通过。** 下表区分普通命令和显式重试。写新 pin 后至写标记前的强杀均能恢复；备份、journal 和标记的三个边界有反例。八种显式重试最后各只有一条升级事件，均写对原 pin；分别用 0.15 打开事件所指备份，均重现了冻结 WAL 输入。中断期间发生旧写入时见 高1。 |
| 4 · 实际加载引擎不同或无法加载 | **写库前停下通过，诊断部分未通过。** 进程先加载 0.15，然后由另一进程真实更新其 venv。前者打印 `metadata 0.18.1 native 0.15.0`，升级报 `error[ENGINE]` 并给出 setup 命令。再分别指定旧 .so 和不可加载的 .so，均退出 1；三者的主库、WAL 字节未变，未创建备份。后两种漏掉恢复指引，见 中4。 |
| 5 · 两个直接控制台入口 | **通过。** 实际运行临时安装的 `.venv/bin/rl` 和 `.venv/bin/smooth-research`，清除启动器环境变量。有有效旧 pin、无 pin 两种物理 8 项目上的四次 `status` 都退出 1，给出 `<plugin>/bin/rl upgrade --use-this`；库和 WAL 未变，无备份、journal 或标记。在 schema 9 项目上，两个入口的 `status` 和 `hypothesis add` 都成功。 |
| 6 · 旧 start、离线、双 checkout、init --dir | **常规路径通过，仍有实际失败路径。** 用 0.7 的真实 start 在 `start_project` 返回处暂停，新版本完成切换，再释放旧 start。旧 start 改回旧 pin 后退出 1。经新入口连续两次写入都成功，pin 恢复，合计一条注明格式 1 不可用的 `project.rl`。项目 `uv add` 遇到真实空缓存时，普通 `status` 告警、用已就绪插件环境退出 0。相同锁文件的两个 checkout 共用同一个环境，实际导入的 `cli.__file__` 分属各自源码目录。从有 pin 的 A 执行 `init --dir ../B` 正确进入 B 的构建。不同参数形式、冷构建和首次 hook 的反例见 高3、高4、中3。 |
| 7 · 项目标识及恢复后的 Meta | **通过。** 同在 `2026-12-01T08:10:22+00:00` 建立的两个项目，ID 分别为 `89dae13b70b4` 和 `9745964d693b`，前缀各为 `sr/<自己的 ID>/`。schema 9 冻结快照恢复后 Meta 逐键相等。5–8 的旧快照恢复后无 `branch_prefix`；相对输入的 Meta 差异仅为项目 ID、schema/data 版本、事件序号及更新时间。 |

### 强杀矩阵

每行使用两份独立的 `db8/wal` 项目，原 pin 为有效的 0.7，项目声明 0.15 且需同步环境。第一条都是真实新启动器的 `upgrade --use-this`，在指定函数边界收到 SIGKILL。第二条分别取新启动器的普通 `status` 和 `upgrade --use-this`。uv 包装器只记录 argv 后原样 exec 真 uv。

| 强杀点 | 普通 status 后的 schema / uv add 次数 | 显式重试的 uv add 次数 | 显式重试的事件引用 |
|---|---:|---:|---|
| 引擎检查后、备份前 | 8 / 1 | 0 | 重试新建的首份备份 |
| 完整备份返回、journal 前 | 8 / 1 | 0 | **第二份**备份 |
| journal 返回、写新 pin 前 | **8 / 1，journal 仍在** | 0 | 首份备份 |
| 写新 pin 后 | 9 / 0 | 0 | 首份备份 |
| 迁移事务内、提交前 | 9 / 0 | 0 | 首份备份 |
| 原生事务 commit 返回、关库前 | 9 / 0 | 0 | 首份备份 |
| 已关库、标记前 | 9 / 0 | 0 | 首份备份 |
| 标记写好、删除 journal 前 | **9 / 1** | **1** | 首份备份 |

前两行的普通命令到达时，磁盘尚无切换记录，仍然遵从有效旧 pin。第三行已有明确的未完成记录。最后一行已经完成库事务，修改项目环境没有损坏库，但违反了题设的零次 `uv add` 判据。

## 必须处理的问题

### 高1 · high · 有切换记录仍向旧 pin 转发，回退会漏掉已确认的写入

位置为 `plugin/bin/rl:185–196`、PATH 转发段 `:402–405` 和 `src/smooth_research/switch.py:227–239`。在 `write_record` 返回处强杀，旧 pin 仍有效。经**新**入口执行 `--as coordinator hypothesis add --title between --statement s --purpose p`，退出 0，实际执行了一次带 `latticedb==0.15.0` 的 `uv add`，`switch.json` 仍在。再显式升级，活动库含 `H-0001, H-0002`，用 0.15 读升级事件指定的备份仅得 `H-0001`。回退会丢掉 `H-0002 between`，即使迁移提交后从未写入新业务记录。

应让新启动器及 PATH 链接在普通 pin 转发之前处理已登记的切换。已发布的旧入口和已启动进程仍可能写旧库，因此恢复方还须在排他锁内核对**备份后有没有新的已提交记录**；如果有，保留原备份、原 pin 和这段增量，明确记录实际可回退的时点。仅验证备份目录完整不能发现该情况。

### 高2 · high · 已提交的迁移被当作失败回滚，普通入口无法继续

位置为 `src/smooth_research/upgrade.py:256–283`，补偿在 `switch.py:243–254`。在真实 `Transaction.commit` 返回、调用者为 `migrate` 的位置发送 SIGINT。结果是 `KeyboardInterrupt`，schema **9**，pin **旧版**，`switch.json` 和 `rl-format` **都不存在**。再运行新 `bin/rl status`，它转发给旧版，退出 1，原因为 `LatticeIOError: I/O error`。显式指定新构建再执行 `upgrade --use-this` 才恢复。

同点改发 SIGKILL，journal 得以保留，下一条普通命令成功。提交前让迁移函数抛出异常也做了对照，原 pin 恢复，0.15 仍能读到 WAL 的第 32 条事件。故障由包住提交和退出上下文的 `except BaseException` 引起。提交结果不确定时应保留 journal，在锁内按已持久化的 schema／升级事件决定收尾或恢复旧 pin；只对确认未提交的迁移执行补偿。

### 高3 · high · 启动器与 CLI 认定不同目标，普通 status 能越过有效旧 pin 强制升级

位置为 `plugin/bin/rl:87–113,185–196,475–501` 及 `src/smooth_research/cli.py:96–97`。从项目外对同一个有有效旧 pin 的 A，先执行 `NEW --project A status`，得到 schema 8、旧 pin、0 份备份。再执行 argparse 接受的 `NEW --proj A status`，退出同为 0，却得到 schema 9、新 pin、1 份备份。用户没有选择切换时机。

完整选项也能把环境改错。令 A 选旧构建，B 已切换且选新构建，执行 `NEW init --project A --dir B`。命令退出 0，却运行了 `uv add --project B … latticedb==0.15.0`，B 的引擎由 0.18.1 变为 0.15.0；独立评审在 B 里只设 `SMOOTH_RESEARCH_PROJECT=A` 再执行 `NEW init`，结果相同。另外，`NEW --json init --dir C` 对空 C 返回成功，只生成配置，没有 `pyproject.toml` 和 `.venv`。

转发、准备环境与执行应对同一组已解析的参数使用同一绝对目标。`init` 以 `--dir` 或当前目录为准；只要 Python 接受某种选项拼写，启动器就不能把那个项目当作未选 pin。检查命令类型时也应识别全局选项前置的形式。

### 高4 · high · 切换后第一个真实 SessionStart 丢失会话绑定

位置为 `plugin/bin/rl:522–534`。在 0.7 项目里留下一个状态为 open、尚无 `host_session_id` 的 `scientist-H1`，为它登记问题 `Which arm first?`。用新构建显式升级后，不先跑普通命令。分别让 Claude、Codex 的旧清单执行其原始 SessionStart 命令，stdin 提供真实项目 cwd 和一个非空 session_id。旧构建分别为 Codex 的 `f3123400969473a5-5f1ee448` 与 Claude 的 `f3123400969473a5-253543d3`。输入的 ID 分别为 `host-v7-new-codex-cold` 和 `host-v7-new-claude-cold`。两者退出 0，都只给出后台更新提示。等环境就绪再执行 Stop，能交付题文，第二次 Stop 返回 `{}`，但 Session 的 `host_session_id` **仍为空**。之后重开该角色时，记录中没有续接这次对话的 ID。

对照中先让环境就绪，在 0.6、0.7 与新构建间双向调用两个宿主的真实清单，绑定成功，首次 Stop 交付、第二次为空，库内各一条 notice。在只装有 0.5 的临时宿主目录里，经新 `setup --link` 写出的 PATH 链接执行 `rl status`，实际导入的是 schema 9 项目 pin 指定的代码。问题在项目环境尚需同步时的提前返回。切换已经有可用的新插件环境，应让它处理本次 hook 的 stdin 和记录，项目环境仍可在后台更新。

### 中1 · medium · 首份备份与 journal 脱节，最后的清理窗口也会触发 uv add

位置为 `src/smooth_research/switch.py:229–239,257–260` 和 `plugin/bin/rl:314–325`。强杀矩阵第二行中，已写完 `backup.json` 的首份目录以 `…2613641` 结尾，重试事件引用另一份 `…2613756`。两份内容都能恢复，原 pin 也正确，失败的是首份备份的可追溯性。矩阵末行中，journal 尚在，显式重试已经调用一次 `uv add`。现有 `test_switch.py` 的强杀测试直接进入 Python，并对 `after-backup` 放宽了备份数断言，无法验证这两件事。

应让一次切换有可恢复的备份目录标识，同时保留完整性标记；不能凭“最近一份备份”猜测其所属切换。清理未完成时先用插件环境收尾。以真实启动器重跑矩阵，分别断言首份目录、原 pin、事件条数及 uv 调用。

### 中2 · medium · 同格式选 pin 的失败者能撤销另一条成功命令，JSON 还会漏掉修 pin 失败的告警

位置为 `src/smooth_research/launch.py:219–233` 和 `cli.py:1283–1301`。使用两个不同路径、同为格式 2 的真实 checkout。命令 A 在 `_earlier` 读出 A 后暂停；命令 B 在锁内写 B 后暂停。放行 A 直到锁超时，再放行 B。A 报 `error[LOCKED]`，B 返回 0，最新 `project.rl` 记的是 B，**磁盘 pin 却是 A**。实验只将锁等待缩短为 0.4 秒；A 从未拿到写锁，也从未写过本次 pin，却在异常处理里执行了 `put_back`。单进程在真正的 commit 处注入失败时，原 pin 能正确恢复。

另对修 pin 的 `write_pin` 注入同一 `OSError(ENOSPC)`，两条 `hypothesis add` 都成功。文本输出含 `the next command that writes tries again`；`--json` 只返回 id、summary、label。应在同一排他锁内读取旧值、变更、提交或补偿；未执行过变更的调用不能回写。修复失败的告警也要随 JSON 结果返回，保留原业务命令的成功状态。

### 中3 · medium · 冷缓存建环境失败仍标为就绪，正常命令随后无法自愈

位置为 `plugin/bin/rl:224–226,251–256,268–297`。以空的 `SMOOTH_RESEARCH_HOME`、空 uv 缓存及已安装的 Python 离线运行 `NEW setup`。真实 `uv sync` 报 `Failed to download`，随后的导入报 `ModuleNotFoundError: No module named 'latticedb'`；setup 却退出 **0**，打印 `CLI ready` 并写出 `.ready`。切回完整缓存运行 `NEW status`，uv 调用 **0 次**，命令退出 1，缺少 yaml。锁函数在 `$3 || rc=$?` 中调用构建函数，内部步骤失败后仍可执行最后的成功标记。

另一个对照使用已就绪的插件环境，把 uv 移出 PATH，项目环境需要同步。`status` 从 `need_uv` 直接退出 2，`--read-only status` 却能在同一插件环境退出 0（`plugin/bin/rl:76–80,371–375,537–545`）。构建锁本身的对照通过：杀掉持有 flock 的构建进程组后，下一条命令取得锁；无 flock 时两个调用者均识别同机死进程，给出删除说明并保留锁目录。应显式传回安装、自检及复制锁文件的失败，仅在全部成功后写就绪标记；项目环境准备失败时应让调用方使用已有插件环境。

### 中4 · medium · 实际原生库无法加载时，最先执行的只读探测绕开引擎诊断

位置为 `src/smooth_research/store.py:418–425,451–455` 和 `switch.py:64–85`。在物理 8 项目上执行 `LATTICE_LIB_PATH=<0.15 wheel 的 liblattice.so> NEW upgrade --use-this`，实际错误是 `AttributeError: … undefined symbol: lattice_node_get_vector`。改为截断的 .so，得到 `OSError: … file too short`。两者最终都提示 `unexpected error … if the command wrote records before it, check them`，没有设计要求的引擎诊断和 setup 命令。数据库和 WAL 都未改变。

真实加载失败发生于 `_ready` 的第一次只读 open，早于 `begin.engine_check`；只替换 `latticedb.version()` 的现有测试仍能正常只读打开，所以看不到问题。应在这次打开前识别原生库错误，给出已测明的失败原因和可执行的恢复指引；若库由环境变量指定，也应提示检查该路径。

### 中5 · medium · 从旧 dist 布局首次接管时，强杀会让仍在使用的入口消失

位置为 `scripts/build_plugins.py:169–181,207–213`。用 `1d6823e` 的构建脚本向临时输出目录生成真实 Codex 旧目录，再用新脚本构建，在 `_adopt` 返回处 SIGKILL。结果为 `old entry False`，旧内容仍在 `.builds/codex-f3123400969473a5-5f1ee448`；直接执行旧 pin 所指的 `<输出>/codex/plugins/smooth-research/bin/rl` 得到 `No such file or directory`。重跑构建才恢复。独立评审在发布链接时注入 ENOSPC 也复现。已经使用符号链接后的正常重复构建和前期组装失败对照均通过。

应使首次接管也能在中断后保持旧入口可执行，或采用保留旧路径直至新入口可发布的一次性过渡方案；测试需在移动旧目录后中断，再实际执行原 pin。

### 中6 · medium · 两条首次 start 交错时，一条会在建索引时异常退出

位置为 `src/smooth_research/store.py:320–329`，直接调用者为 `research.py:90–107`。同一空项目、同一份 plan，两份新构建均执行 `start --plan plan.md --no-exec`。进程 A 已判定库不存在、尚未创建文件时暂停，B 完成首次 start，再恢复 A。B 退出 0，A 在 `create_node_property_index` 报 `LatticeAlreadyExistsError: Already exists` 并退出 1。读回仍只有一条 Meta 和一条 `project.rl`，项目 ID 未变。现有的命名与选择机制保住了胜者的记录，但 设计 H4 指定的两条并发首次 start 仍有一条异常中止。

建库前的检查与建库沿用了旧路径，本批新增的事务只保护之后的 pin 选择。应让较晚取得初始化权的调用重新判断是否已启动，并按已有项目和计划的一致性检查继续。

## 复现设置

以下约定可从被审仓库重建临时环境；`NEW` 和 `OLD` 分别指向两个真实启动器。验收测试和故障探针均从临时目录启动。

```sh
T=$(mktemp -d)
git clone -q --no-local --no-checkout . "$T/new"
git -C "$T/new" checkout -q --detach 5a1519d
git -C "$T/new" worktree add --detach "$T/old" 1d6823e
cd "$T/new"
export UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never SMOOTH_RESEARCH_HOME="$T/envs"
export CODEX_HOME="$T/codex" CLAUDE_CONFIG_DIR="$T/claude" SMOOTH_RESEARCH_BIN="$T/bin"
unset SMOOTH_RESEARCH_PROJECT SMOOTH_RESEARCH_RL SMOOTH_RESEARCH_SESSION HERDR_ENV
uv sync --offline --frozen
.venv/bin/python -m pytest -q -rs -n 4 tests/{test_launcher,test_switch,test_pin,test_packaging,test_upgrade,test_setup,test_staging}.py
NEW="$T/new/plugin/bin/rl"
OLD="$T/old/plugin/bin/rl"
cd "$T"
"$NEW" --help >/dev/null
"$OLD" --help >/dev/null
```

为每次实验取新目录，将 `tests/fixtures/db8/{clean,wal}` 中的整组文件复制到 `research/state/`，取 `tests/fixtures/projects/schema-8/` 的配置与 objects，分别放在项目根和 `research/documents/objects/`。将旧启动器绝对路径写入 `research/state/rl`。需要观察环境同步的项目在根目录放一个有效的 uv 项目声明，含 `requires-python = ">=3.13"` 和 `dependencies = ["latticedb==0.15.0"]`。从项目目录执行各条命令。读旧备份时**另复制一份**，再用 `uv run --offline --no-project --with latticedb==0.15.0 python` 打开该副本。

强杀实验使用临时插件环境的 `site-packages` 下的一行 `.pth` 导入探针，使启动器的 `python -I` 也能加载；每次只在第一条命令设置故障点。下面是 高1、高2 和矩阵所用的注入方式，未替换数据库操作。并发实验用两个临时文件通知父进程“已到断点”和“可以继续”，释放顺序见各项。

```python
import os
import signal
import sys

def trace(frame, event, arg):
    name = frame.f_code.co_name
    point = os.environ.get("REVIEW_POINT")
    if event == "return" and point == name:
        os.kill(os.getpid(), signal.SIGKILL)
    if event == "return" and name == "commit" and frame.f_back.f_code.co_name == "migrate":
        if point == "interrupt-commit":
            signal.raise_signal(signal.SIGINT)
        if point == "kill-commit":
            os.kill(os.getpid(), signal.SIGKILL)
    return trace

if os.environ.get("REVIEW_POINT"):
    sys.settrace(trace)
```

例如 高1 的首条命令为 `REVIEW_POINT=write_record "$NEW" upgrade --use-this`，高2 则用 `REVIEW_POINT=interrupt-commit`。在 `make_backup`、`write_pin`、`write_format` **返回**处分别得到备份后、pin 后及标记后边界；`describe` 和 `finish` 的**调用**处分别对应事务内提交前和关库后。

## 进入第 2 步的条件

**本批不能通过评审点 1。** 必须先修 高1–高4 与 中1–中6，并以同样的真实入口复测。优先处理 高1、高2 的回退时点与提交判定，再统一 高3 的项目选择并保住 高4 的首次会话绑定。第 2、3、4 步预留的字段写入者、远程步骤及第 5 步发布工作不列为本次阻断项。复审应同时读回活动库、事件指定的旧库副本和 pin，并核对实际的 uv 调用；只看退出码或 schema 号不足以证明可以继续研究。
