# 评审点 1 · 第三轮复查 · 0e56f54

**不通过。** 备份目录与切换记录的先后顺序已经修好，真实旧引擎也能完整回放备份。以下四种结果都能从真实入口复现。普通 status 意外升级有旧 pin 的项目。库已提交到 9 后，普通新入口仍可能选中打不开它的旧构建。恢复项目的首次宿主会话 ID 会丢失。两条首次 start 都报成功，但所记计划的来源和封存内容不同。

审查固定在 `0e56f54c8f68bef5ad2077e7ff762cf18086063e`，比较 `e2f678d..0e56f54` 内与第 1 批有关的实现及直接调用者。所有项目、安装目录、构建、故障注入和 uv 运行均在临时环境，依赖操作离线。Herdr 独立复核使用 `gpt-6.2-astra high`。C、A2–A7、B、G5 留给评审点 2。下文 `NEW` 是该提交的绝对 `plugin/bin/rl`，`PATH/rl` 是由该版本 `setup --link` 实际生成的入口。除特别注明外，所有退出码均来自真实命令。

## 上一轮条目

### 高1 · 部分关闭 · 切换目标仍可用时，启动器和 PATH 已能续做

临时宿主分别只装 0.5、0.7，项目使用有效旧 pin。用 `NEW upgrade --use-this` 启动迁移，在完整备份后、写 pin 后或提交后强杀，再从新 PATH 执行 `rl status`。原反例均得到 `rc=0, schema=9, journal=False`，零次 uv add。直接新入口、从另一份新 checkout 转入、同源的另一宿主包也能完成。跨宿主续做在提交前可以选中同源的另一构建，备份与原 pin 正确。

以下现场仍失败。位置在 `plugin/bin/rl:197–212,240–251,470–488`。选择 target 时，最低格式取自**库现有的格式标记**；提交后到写标记前，它仍然是 1。PATH 找不到 target 时，则先从宿主安装目录选构建。

| 强杀后的现场 | 第二条命令与实测 |
|---|---|
| target 路径没变，源码 checkout 已切回旧版 | 由临时 checkout T 启动升级，在第一次 `write_record` 返回后强杀，执行 `git -C "$T" switch --detach 1d6823e`。从另一份完好的 `0e56f54` 运行 `NEW status`，返回 0，schema 仍为 8，journal 在，调用 `uv add … latticedb==0.15.0`。把强杀点移到原生 commit 返回处，同一命令返回 **1**，schema 9、journal 在，仍调用旧 uv add。两例显式 `NEW upgrade --use-this` 都能恢复。 |
| target 已被移走，但生成链接的 NEW 仍在 | 宿主只装 0.5。在提交前，`PATH/rl status` 返回 0、schema 8、journal 在、一次旧 uv add；提交后返回 1，旧引擎报 `LatticeIOError: I/O error`。对照中 target 缺失但直接调用 NEW，提交前的现场可以恢复到 9，零次 uv add。 |
| target 完好，安装目录名为 `lab "A" 版本` | 同一新链接在提交前返回 0、schema 8，在提交后返回 1、schema 9，均留下 journal 并调用旧 uv add。journal 是程序自己写的合法 JSON；第 199 行的 sed 取到含 JSON 转义的文本，文件检查找不到真实路径。在普通目录名上重复提交后实验，返回 0、无 journal、无 uv 调用。 |

需要按 JSON 字符串还原 target，并依据**待完成切换所需的格式**选择可续做的构建。target 已不可用时，能完成切换的新入口应先于不兼容的宿主候选。这里验证的是新启动器和新链接的责任；反例无需手改 journal。

### 中1 · 关闭 · 首份落盘意图、备份归属及旧 WAL 均可恢复

`src/smooth_research/switch.py:159–181,249–265`。真实新入口分别用普通 status 和显式升级续做，uv 包装器只记参数后原样执行。测试前复制物理 8 样例，旧引擎始终在备份的**副本**上读写打开，以包含 WAL 回放。

| SIGKILL 位置 | 读回结果 |
|---|---|
| `plan_backup` 返回，尚未发布 journal | 无 journal、无备份目录。普通命令遵从有效旧 pin，schema 保持 8。这里尚未产生切换的持久化状态。 |
| 第一次 `write_record` 返回，目录尚未建 | journal 中已有名字，该路径不存在。`NEW status` 返回 0，schema 9，零次 uv add，恰好一份完整备份，事件引用的就是这个名字。 |
| 复制文件中、完整备份返回、第二次 `write_record` 返回、写 pin 返回；事务提交前后、写标记前及删 journal 前 | 新绝对入口普通或显式续做成功。八个常规强杀点均为零次 uv add，只有一条升级事件，原 pin 正确。用 0.15 回放事件指定的备份，八次完整节点、边及属性均与输入相同。 |
| 首份完整备份后有旧写入，续做再次被杀 | 用真实 0.7 写 `hypothesis add --title late …`，在旧原生 commit 返回后强杀，使变更仅在 WAL。再分别在重选名字、第一次写 journal、第二个文件复制前、完整备份返回、第二次写 journal、写 pin 后强杀。六次均能续完：恰有两份完整备份、没有第三个空目录，事件列出首份和原 pin；0.15 在最终副本回放出 `H-0002 late`、`data_version=24`，首份仍为 23。 |

首次切换最多写 journal 两次；替换过期备份时也是先发布新名字。高1剩余的入口选择问题不影响这个备份顺序的关闭。

### 高3 · 部分关闭 · 新入口能识别目标，旧入口仍可能操作另一项目

`plugin/bin/rl:97–118,147–179,240–252,470–473,560–570`，`src/smooth_research/cli.py:493–496`。两个入口都实测了含空格、单双引号的参数、`--project=值`、重复的 `--dir`、`--as`、`--project`。完整绝对路径和字面量 `~/A` 的普通选择均命中旧 pin。只把带波浪号的路径放入 `SMOOTH_RESEARCH_PROJECT` 时，两入口也都是 0、schema 8、原 pin、零份备份、零次 uv add。`NEW --project A init --dir B` 与设环境变量后 `NEW --json init --dir B` 的原反例已修：B 指向 0.7 时只在 B 安装 0.15，已切换的 A 仍为 0.18.1。新建空目标得到 config、pyproject 和 venv。指定新目标的 hook 也正确绑定。

- **空的 `--project=` 仍能触发未请求的切换。** 分别用 0.7、新包真实 init/start 得到旧项目 A 和新项目 B。在 B 执行 `SMOOTH_RESEARCH_PROJECT="$A" rl --project= status --json`。直接用 NEW，返回 0，却实际执行 `uv add --project B … latticedb==0.15.0`，B 环境从 0.18.1 降到 0.15.0。独立现场用 PATH，也返回 0，输出却含 `upgraded.from=8, to=9`，A 换为新 pin 并新增一份备份。两入口改传 `--project "$A"`，uv 调用均为零，两项目保持原状。新端已把空值理解为用环境变量，却把空值原样交给旧端；链接直接 exec pin，还允许旧端按自己选出的项目再次转发。
- **转给旧 pin 的 hook 把会话 ID 写错库。** A、C 都是有 open 会话的 0.7 项目。在 C 设 `SMOOTH_RESEARCH_PROJECT=C`，stdin 的 cwd 为 C、session_id 为新值；执行 `rl --project C --as coordinator --json hook --project=A session-start --host codex`。两入口均返回 0；A 的 `host_session_id` 仍为 null，C 却写入该值。把最后的目标改为新项目 B，同一输入只写 B。修复放在新 Python handler 内，旧 handler 收到正确 argv 仍按环境选库。
- **合法 init 路径在转发和执行时有两种解释。** 当 `$HOME/A` 有有效旧 pin，传入字面量 `'--dir=~/A'`，两入口均选择该旧包，最终却在 `$PWD/~/A` 新建配置和 0.15 环境并返回 0。选 pin 时使用了展开的 home，传给执行端的 `--dir` 仍是原字符串。

应把一次选定的绝对目标同时用于转发、环境准备和实际处理；发给旧 hook 时还须把它能识别的项目环境变量设为同一目标。作者不采纳的无效 `init --di` 未计入缺陷。

### 高4 · 部分关闭 · 有项目环境的跨宿主首个 hook 已修，快照恢复项目仍漏绑

`plugin/bin/rl:356–363,375–387,591–610,629–638`。项目声明自己的 venv、仍装 0.15，pin 的新插件环境就绪，另一宿主的插件环境未建。在 Codex→Claude、Claude→Codex 两个方向，真实清单的首次 SessionStart 均记下 ID，首次 Stop 交付 `Which arm first?`，重复 Stop 返回 `{}`，库中各一条 notice。dev→发布包、发布包→dev、两个共用同一锁文件环境的 dev checkout，也正确绑定。实际 0.6 与两个 0.7 构建用不同源码前缀；打包器把 `pyproject.toml` 和 `uv.lock` 计入前缀，并校验宿主版本。没有观察到因不同发布版本而借用错误引擎。

**反例是正常的 export → restore → upgrade 项目。** 该项目无 `pyproject.toml`，格式标记为 2，pin 的插件环境就绪。用另一宿主的真实 SessionStart 清单发送非空 ID，两个方向均为 `rc=0, background=True, host_session_id=None`。等环境建好，首次 Stop 交付、第二次 `{}`、notice=1，ID 仍为 null。同一项目从已就绪的宿主调用则绑定成功。`sibling_env` 只在 `project_env_allowed` 分支内检查，恢复项目直接走到第 629 行，提前返回。应在所有需要插件环境的 hook 路径上复用已就绪的同源环境，拿到本次 stdin 时即处理绑定。

### 中2 · 部分关闭 · inode 校验前后的并发以及提交结果仍有破口

`src/smooth_research/launch.py:205–251`、`store.py:489–492,547–570`、`util.py:73–91`。对照中，未获得锁的失败者不影响获胜进程；文件在身份检查**之前**已被同内容替换时不会被撤销。真实 commit 返回处发 SIGINT，pin 与最新 `project.rl` 都是新选择 Y。真正的单进程提交前失败能恢复 X，普通命令修 pin 失败的告警同时出现在文本和 JSON。

| 从同格式 pin=X 开始的复现 | 实测 |
|---|---|
| 两个真实进程选择 Y。第一条写 pin 后让 `tx.event` 遇到 ENOSPC，在 `put_back` 第 221 行暂停，此时 inode、mtime 已经匹配。第二条 `Y upgrade --use-this` 正常完成，再放行第一条。 | 第二条返回 0，第一条返回 1；最新事件是 **Y**，最终 pin 却为 **X**。检查与还原不在同一临界区。 |
| 单进程选择 Y，真实事务已提交，在随后的库关闭处注入原生 `LATTICE_ERROR_IO`。 | 返回 1，实际 `LatticeIOError: I/O error`；重开库能读到选择 **Y** 的事件，pin 却被恢复成 **X**。普通 Exception 也能发生在提交之后。 |
| 反方向对照：写 pin 的真实 rename 已完成，给随后的父目录 fsync 注入 EIO，此时尚未执行 `tx.event`。 | 返回 1，事件数 **34→34**，最新选择仍为 **X**，磁盘 pin 却为 **Y**。`write_pin` 尚未返回，`wrote` 为空，补偿没有运行。 |

应在同一把锁内处理一次选择及其补偿，并区分 pin 已替换、库已提交、结果未确定三个时点。设计已接受“在写 pin 后被杀可能少一条事件”；上表包含可重读的已提交记录与 pin 相反，以及已经返回明确 I/O 错误的调用。

### 中5 · 部分关闭 · 磁盘错误保住了旧入口，不支持交换时的强杀仍会中断它

`scripts/build_plugins.py:159–205`。用旧构建脚本生成真实旧布局。交换调用遇到 ENOSPC，打包退出 1，旧入口仍在；交换不受支持且最终 rename 以普通 OSError 失败时，能移回旧目录。正常 Linux 交换及复制完毕、发布前的强杀对照也保留入口。

在同一真实旧布局用 `strace -e inject=renameat2:error=ENOSYS` 模拟系统没有交换调用。系统轨迹为 `renameat2(..., RENAME_EXCHANGE) = -1 ENOSYS`，随后 `rename("…/codex", "…/.codex.earlier-…") = 0`。只在最终 `os.replace` 前发 SIGKILL。打包 `rc=-9`，原来能运行的 `codex/plugins/smooth-research/bin/rl --help` 变为 **ENOENT**；旧副本在 .builds，重跑打包后原路径才恢复并返回 0。若后端不能原子换目录，应保留旧入口并停止本次发布，或采用中断后原 pin 仍可执行的切换方式。

### 上轮新高1 · 部分关闭 · 首个 start 仍能封存另一个进程的计划

`src/smooth_research/research.py:111–135`。同一空项目有 `A.md = plan A`、`B.md = plan B`，两个 checkout 分别运行 `start --plan A.md --no-exec` 和 `start --plan B.md --no-exec`。上一轮的原时序已变为 **0/3**，B 报 `CONFLICT`，来源、快照和封存对象都是 A。只改变两个真实进程的放行顺序，又得到两种不同的错误；实验没有注入异常，也没有在命令之外写计划文件。

| 已让两者都通过首次读取和内容检查，随后这样放行 | 两条命令、来源、封存对象与可见文件 |
|---|---|
| A 复制完暂停（123 行），B 也复制完暂停。先让 A prepare 并提交，再让 B 完成。 | **0/0**，`Meta.plan_source=A.md`（内容 A），`Meta.plan_ref=DOC-0001@1` 的对象为 **B**，`docs/plan.md=B`。只有一条 `doc.sealed`。 |
| A 先复制并完成；B 从其已经通过的检查后继续，复制 B 再进入事务。 | **0/3**，B 报 CONFLICT。来源及封存对象都是 A，但 **`docs/plan.md=B`**，失败命令改掉了正在使用的计划快照。 |

事务内仅在已有 `plan_ref` 时核对调用者的 source；首个提交者的 `prep` 已从锁外共享的 `docs/plan.md` 读入。应由获胜调用的文件内容决定封存对象，只有赢得这次选择的调用能发布可见快照。回归测试应同时检查成功与被拒的命令对来源、对象和可见文件的影响。

### 上轮新中1 · 关闭 · 引擎故障已通过宿主消息报告

`src/smooth_research/hooks.py:103–125,186,222`。新旧 Codex/Claude 真实清单均进入新 pin，给 `LATTICE_LIB_PATH` 指向 0.15 的原生库。SessionStart 给出绑定失败原因及 setup 指引，Stop、UserPromptSubmit 返回可见诊断；三者均退出 0，无阻止式 decision。主库与 WAL 的字节保持不变，没有绑定或伪送达；撤除覆盖后，同一项目恢复绑定并实际交付。原错误已从只在 status 中可见，变为宿主也可见。

### 上轮新中2 · 部分关闭 · 新 pin 不再后台改项目，转旧 pin 的只读 hook 仍会写入

`plugin/bin/rl:156–179,248–251,470–472,595–604,629–632`。在原反例的新 pin、旧项目环境上，`NEW --read-only hook stop --host codex` 返回 0，零次 uv，pyproject、venv、库均无变化。

改用真实 0.7 pin、项目声明 0.15 但尚无 venv。以同一命令和 `{}` stdin 经 NEW 或 PATH 执行，两者均 **返回 0、一次 uv add、pyproject 改变并新建 .venv**。数据库字节未改。直接用 0.7 运行相同 argv，返回 0、有只读说明、零次 uv、无 .venv。新入口把 `--read-only` 从命令前移到 `hook` 后，旧 shell 先走后台更新。另在新 pin 且仅同源另一宿主就绪时，项目本身未改，但旧的只读说法“不会起任何后台更新”也不准确：第 603 行仍启动了一次插件 `uv sync`。应在分派任何后台任务前确定只读语义。

### 分派表和不采纳项

- **usage statusline · 部分关闭。** 新代码自己处理冷环境时，`--json usage statusline`、`usage --json statusline`、`usage statusline --json` 在两个入口都立即返回 0，零次 uv。换为有效 0.7 pin、未建项目 venv、空离线缓存，前两种在两个入口都同步调用一次 `uv add` 并返回 **1**，第三种仍是 **0、零次 uv**。`after_command` 找对事件，但给旧启动器的 argv 只移动了命令词，旧端按第二个词识别 statusline。宜在旧端也能理解的位置传事件及选项。位置为 `plugin/bin/rl:145–179,248–251,470–472,614,640`。
- **PATH 转旧 hook 时省略 `--host` · 按作者明确的发布清单边界关闭。** Codex、Claude 的实际清单均带该参数。本报告有关旧 hook 的反例均显式传了 `--host`。
- **启动器测试偶发失败 · 关闭。** `tests/test_launcher.py:425–435` 已等待第一次后台更新写出依赖戳。独立复核并发重复两条相关测试各 16 次，**32/32 通过**，整个 launcher 模块 **36 passed**。恢复项目丢绑定和只读转旧 pin 的结果均用真实宿主或启动器另行验证。
- **更早已关闭的高2、中3、中4、中6原例保持关闭。** 真实迁移 commit 返回处发 SIGINT，schema 9、新 pin、journal 保留，下一条 status 返回 0。空缓存冷 setup 返回 1，没有 `.ready`，恢复缓存后一次 sync 即成功；项目 uv add 离线失败或 PATH 无 uv 时，已就绪插件环境仍接替。实际引擎错误在库打开前报告。同计划并发首次 start 的回归通过；不同计划的结果见上轮新高1。

## 本轮改动引入的问题

**新增 · medium · 转发把合法顶层 `--read-only` 移到子命令后，暖环境的命令也会被拒绝。** 在已就绪的 0.7 项目运行 `OLD --read-only usage statusline` 返回 0、空输出；经 NEW 转同一 pin 返回 2，stderr 为 `rl: error: unrecognized arguments: --read-only`。同版新 pin 自己运行也返回 0，经**新生成的 PATH** 转同一个新 pin 却返回 2。对同一新 pin，PATH 在第 471 行仍无条件执行 `command_first_args`。这里无环境构建，因而独立于上面的冷 statusline 反例。保留顶层参数的语义，只为确有需要的旧入口调整调用；只读 hook 的实际写盘后果已列在上轮新中2。

另一个由本轮新分支引入的回归是**已有 journal 时，新绝对入口也会把普通命令交给被原地降版的 target**。详见高1的 `git switch` 对照。其余剩余问题分别列在原条目下，不重复计数。

## 设计第 13 节第 1 行的验收结果

| 通过证据 | 本轮结果 |
|---|---|
| 1. 冻结 5、6、7、8 均升到完整的 9 | **通过。** 四版分别恢复至 schema 9、标记 2；原业务记录 ID 均在，封存文档无校验问题。字段表含 `Session.needs_decision_id`、`Task.deliveries`、`Attempt.namespace`；新旧 attempt 命名与目录的本批测试通过。 |
| 2. 旧引擎重放迁移前记录，含 WAL | **通过。** 输入和备份副本各用 LatticeDB 0.15.0 读写打开，比较全图属性。clean 两边同为 63 节点、20 边、31 事件，最后 `EVT-000031 dialogue.question`；wal 为 64、20、32，最后 `EVT-000032 fixture.wal`。备份主文件和 WAL 也与输入逐字节相同。 |
| 3. 强杀后零次 uv add，事件引用备份与原 pin | **部分通过。** 目标有效时符合要求，第二次强杀以及真实旧写入均可恢复。切换目标消失、被原地降版或路径未被正确解码时仍有高1的反例。 |
| 4. 实际引擎不符或无法加载时在写前停止 | **通过。** 已载入 0.15 的进程在外部更新其环境后实测 `metadata 0.18.1 native 0.15.0`，命令退出 1、`error[ENGINE]`。分别指定真实旧 .so 和坏 .so 时也在写前停下，给出 setup，主库/WAL 未变，无备份。40 次构造 Store 并读取 Meta 经过 80 次检查，实际原生版本调用 1 次。 |
| 5. 直接控制台入口 | **通过。** 清除启动器变量，分别运行实际 `.venv/bin/rl` 与 `.venv/bin/smooth-research`。物理 8 有无 pin 共四次 status 都返回 1，给出 `<plugin>/bin/rl upgrade --use-this`，无备份、journal 或标记，库/WAL 未变；schema 9 上两入口的 status 与 hypothesis add 均返回 0。 |
| 6. 旧 start 交错、离线、双 checkout、init --dir | **部分通过。** 旧 start 被暂停，新入口升级后放行旧进程，再从新入口两次写入均成功，只有一条修 pin 事件。离线可回落；共用 home 的两 checkout 分别从自己的 src 导入 CLI。常规 init 已修，跨旧入口的目标差异及并发首次计划见高3、上轮新高1。 |
| 7. 同秒项目 ID 和快照 Meta | **通过。** 同在 `2026-12-01T09:17:40+00:00` 建立的两个 ID 为 `cca3ef3e276b` 和 `85c69a05e888`，各有 `sr/<自己的 ID>/`。5–8 恢复后均无 `branch_prefix`；9 的 Meta 与冻结快照逐键一致。 |

## 验证与复现位置

固定 checkout 的离线全套测试为 **651 passed in 69.10s**，本批七个测试模块另跑为 **172 passed in 15.41s**，均无跳过。`sh -n plugin/bin/rl` 和 Ruff E9/F63/F7/F82 通过。按 G4 抽取固定版本源码中 194 处命令，展开为 200 组 argv；164 处完整解析、27 处为省略必填项的指引片段、3 处 setup 由 shell 实际执行，未发现未知选项。Codex、Claude 打包产物也做了相同检查。这些检查与真实旧进程对转发后 argv 的解释分别验证。

时序实验只在私有插件环境设函数返回或行号屏障，发送真实 SIGKILL/SIGINT；故障注入的 errno 已在相应条目标出。下列命令可在本机临时目录复现主要反例，每个脚本创建自己的临时项目。

```sh
cd /tmp/sr-round3-Sti2xi
export UV_OFFLINE=1
new/.venv/bin/python checkout3.py
new/.venv/bin/python deepresume.py
new/.venv/bin/python plan3.py wrong-seal
new/.venv/bin/python plan3.py loser-copy
new/.venv/bin/python pinrace2.py
new/.venv/bin/python pinclose.py
new/.venv/bin/python pinfsync.py
new/.venv/bin/python fallback3.py
new/.venv/bin/python roforward.py
```

同目录的 `target3.log`、`crashes.log`、`recover.log` 分别记录 target 分派、显式重试、普通入口及全图回放。独立宿主复核在 `/tmp/sr-b1-0e56f54-PO4pqX`，其中 `exact.py` 与 `exact.log` 是空项目参数的新旧入口对照，`target.py` 与 `target.log` 是 hook 三库读回，`positions2.py` 与 `positions2.log` 有带单双引号的真实 init 参数，`restored.py` 与 `restored.log` 是 export/restore 后的真实宿主实验。`*.trace` 保留 execve，`*.jsonl` 保留调用结果。

## 评审点 1 结论

**不能通过。进入第 2 步前应先修高1的切换目标失效或降版、高3的跨版本目标不一致、高4的恢复项目首个会话漏绑，以及上轮新高1的并发计划错配。** 其中计划错配在两个命令都成功的情况下成立，无法通过重试报错命令察觉。

同一评审点还需修复中2的错误补偿、中5在不支持交换时中断旧入口，以及上轮新中2和 statusline 共用的转发问题。应以项目实际读回的 pin、会话 ID、计划来源、封存对象和可见快照，以及真实入口的退出码与 uv 调用数作为通过依据。中1的备份顺序、上轮新中1的宿主诊断和已接受的发布清单边界可以关闭。
