# 评审点 1 · 第 1 批第一轮复查 · e2f678d

**不通过。** 上一轮十条中，四条关闭，六条部分关闭。固定使用新插件的绝对入口时，迁移已能保住备份后的旧写入，也能从事务提交时的中断恢复。其中三个可复现的结果直接影响研究记录。经新生成的 PATH 入口不能保证续做，有有效旧 pin 的项目仍会被普通命令意外切换，两个首次 `start` 可以同时成功却把一份计划的来源记到另一份内容上。

审查对象为 `5a1519d..e2f678d` 中的第 1 批及其直接调用路径。下文行号均属 `e2f678d`。使用临时 checkout、独立项目、临时安装的 Codex/Claude 包、真实 uv 和 LatticeDB 0.15.0、0.18.1，所有依赖操作均离线。没有在工作区研究项目上运行 rl，没有访问 Miyabi。`c6df8a4`、`7fe1640`、`77767d5` 的 A3–A6 不在本轮。Herdr 的独立复核使用 `gpt-6.2-astra high`，另跑真实宿主清单、PATH 和 G4 检查。

## 上一轮十条

### 高1 · 部分关闭 · 备份补上了旧写入，PATH 入口仍可能选回旧构建

`src/smooth_research/switch.py:249–271` 的修复有效。在真实 `NEW upgrade --use-this` 的 `write_record` 返回时发 SIGKILL，再用 `NEW --as coordinator hypothesis add --title between --statement s --purpose p`，命令先完成切换，随后才写入假设。另从物理 8 的 clean 样例在完整备份后强杀，直接用仍在的 0.7 执行相同的写命令（标题 `late`），在原生 commit 返回处强杀旧进程，使新记录只在 WAL 里。新入口续做后，活动库和升级事件所指的副本都有 `H-0002 late`。用 0.15 在**副本上读写打开**回放 WAL，得到 `data_version=24`。首份备份仍为 23，事件记明两份备份及真正的原 pin。续做本身再被杀也成立，见中1。

反例在 `plugin/bin/rl:163–165,419–439`。用 `NEW setup --link` 生成 PATH 入口，临时宿主只安装真 0.7，项目 pin 指向它，新源码 checkout 也仍可执行。在备份完成、换 pin 前杀掉新升级进程。执行 `rl status` 得到 **rc=0、schema=8、switch.json 仍在**，实际调用 `uv add --project … latticedb==0.15.0`。若宿主只装 0.5，在新 pin 写完后强杀也得到相同结果；在事务提交后、写标记前或删 journal 前强杀则是 **rc=1、schema=9、journal 仍在**，仍调用旧版 uv add。对相同现场直接执行 `NEW status` 均立即恢复到 9。作为反证，安装 0.7 且已写新 pin 时，其自身转发确实能完成切换。

这次失败发生在**新生成的链接**。`pinned_rl` 看到 journal 放弃 pin，链接随即按宿主安装列表选版本，忽略了仍有效的 `switch.json.target`。普通命令应优先交给能够续做该切换的入口，并保留安装版本较老的端到端测试。

### 高2 · 关闭 · 已提交的迁移在 Ctrl-C 后保留新 pin

`src/smooth_research/upgrade.py:263–299`。在真实 `Transaction.commit` 返回、Python 尚未执行 `committed = True` 的位置发送 SIGINT。结果为 `returncode=-2`、schema 9、新 pin、journal 在、格式标记尚无。下一条 `NEW status` 返回 0，零次 uv add，完成收尾，一条 `project.upgrade`。同点发 SIGKILL 结果一致。提交前抛异常且重读仍为 8 的测试恢复了原 pin，0.15 能回放原 WAL；补偿与保留 journal 两条路径都跑到。此结论针对格式迁移，同格式选 pin 的另一个事务见中2。

### 高3 · 部分关闭 · 普通全局选项已修，仍有选错库和改错环境的路径

`plugin/bin/rl:97–107,202–215,499–524`，`src/smooth_research/project.py:691–705`，`cli.py:484–488,785–802`。从旧项目 A 对已切换的 B 执行 `NEW init --project A --dir B`，B 保持 0.18.1，未调用 uv add。在空 C 执行 `NEW --json init --dir C` 得到配置、pyproject 和可执行的 venv。新解析器在命令前后均以 2 拒绝 `--proj`。两个入口、卡片和技能的核对见后表。

- **普通 status 越过有效旧 pin。** 从项目外以同一个旧项目为目标，对照 `NEW --project /绝对路径/A status` 返回 0、旧 pin、无标记、零份备份；把路径按字面量传为 `NEW --project '~/A' status`（A 在 home 下，或传等价的 `~/../…/A`），同样返回 0，却得到新 pin、标记 2、一份备份。新 PATH 链接结果相同。shell 的 `cd -- "$p"` 与 Python 的 `expanduser()` 作出不同选择。另设 `SMOOTH_RESEARCH_PROJECT=A`，从 B 运行 `rl --project= status`，也意外升级了 A。
- **对旧目标 init 改动了另一个正在运行的项目。** 令 A 已经是 9，项目环境为 0.18.1，B 有 0.7 的有效 pin。在 A 运行 `NEW --project A init --dir B`，或设 `SMOOTH_RESEARCH_PROJECT=A` 后运行 `NEW --json init --dir B`。两次都返回 0、配置输出指向 B，实际执行的却是 `uv add --project A … latticedb==0.15.0`，A 环境实测从 **0.18.1 变为 0.15.0**。同样现场用 `NEW init --dir B`，A 保持 0.18.1。新启动器找到了 B，随后把原始 argv 交给只按首参数识别 init 的旧启动器。
- **hook 的执行目标也可能不同。** 让环境项目及 stdin 的 cwd 都指向有效旧 pin 的 A，另有已切换的 B。执行 `rl hook --project B session-start --host codex`，输入带非空 `session_id`，返回 0。新启动器为 B 选环境，Python 的 handler 用环境变量找到 A，结果 A 从旧 pin、零份备份变为新 pin、标记 2、一份备份，且 `host_session_id=wrong-project` 被写进了 A。直接入口和 PATH 均复现。

应让选 pin、准备环境、传给旧入口的参数及最终 handler 使用同一项目。合法的路径形式要在转发前解析，传给旧 init 的调用应让旧端也只操作 `--dir` 的绝对目标。

### 高4 · 部分关闭 · 同宿主首个 hook 已能记录，跨宿主冷环境仍会漏掉绑定

`plugin/bin/rl:202–217,546–560`。在旧项目留下 open 的 `scientist-H1`、空 `host_session_id` 和问题 `Which arm first?`。由新构建升级后，保持项目 venv 仍为 0.15，立即用 0.6、0.7 的 Codex 和 Claude 真实清单送 SessionStart（stdin 含 cwd 及非空 session_id）。两个宿主各测一套 0.6 和两套 0.7，六组均绑上 ID，首次 Stop 交付问题，第二次 `{}`，库中各一条 notice。交换新旧方向，旧 pin 环境就绪时也成功；旧入口自己尚需构建时仍有旧版提前返回的限制。

剩余反例不依赖旧 hook 代码。把 `e2f678d` 同时打成 Codex 和 Claude 包，经 Codex 升级，Codex 插件环境已就绪，Claude 插件环境尚未建，项目 venv 尚为 0.15。由 Claude 清单送 `SessionStart(session_id="conv-cross")`，返回 0 和后台更新提示。环境就绪后首次 Stop 能交付，第二次 `{}`，notice 为 1，重读 Session 的 ID **仍为 null**。同样准备、从已就绪的宿主调用则保存 `conv-same`；单独预热另一个宿主也能绑定。独立复核交换两个宿主，两个方向都复现。另让 Stop 或 UserPromptSubmit 成为升级后的第一个事件，兼容的同宿主新 pin 两端都交付了题文，重复事件返回 `{}`。两个包同源码、环境目录因构建后缀不同而分开。应让这次带 stdin 的 hook 使用项目已选且已就绪的兼容插件环境，保持环境更新在后台。

### 中1 · 部分关闭 · 有 journal 的新绝对入口能续做，首份占位及 PATH 仍有窗口

`src/smooth_research/switch.py:159–172,249–271`。每个点使用独立项目，第一条命令都是 `NEW upgrade --use-this`。分别用普通 `NEW status` 和显式升级作第二条命令，记录 uv 的真实 argv，并用旧引擎复核事件所指副本。

| 中断边界 | 实测 |
|---|---|
| 首次 `reserve_backup` 返回，尚未第一次 `write_record` | **无 journal**。普通 status 走旧 pin，返回 0、schema 8、调用一次旧 uv add，留下一个空目录、零份完整备份。此时尚无已完成备份或 pin 变更。若要求覆盖“占位已经发生”，零次 uv add 的判据仍失败。 |
| 首次 `write_record` 第 1、2、3 次返回；复制库文件途中；完整备份返回；写新 pin 返回 | 各点的普通 status 均恢复到 9，零次 uv add，一个目录、一份完整备份，事件引用 journal 已命名的那一份。首次无 manifest 路径实际写 journal **三次**（257、266、270 行）。 |
| 事务内提交前、原生 commit 返回、落标记前、标记返回但 journal 尚未删 | 普通 status 与显式升级都完成收尾，零次 uv add。八个常规强杀点的显式重试各只有一条升级事件、一个正确原 pin；0.15 回放的完整图与输入相同。 |
| 首份备份后旧进程只写 WAL，续做时再次强杀 | 分别在重新占位、第一遍写 journal、复制第二个库文件前、完整备份返回、第二遍写 journal、写 pin 返回处再杀。第三条普通命令全部成功。每次都有两份完整备份，事件区分早期副本与 `late` 所在的回退副本，原 pin 正确。重新占位后立刻杀会留下第三个空目录。 |
| 换为新生成的 PATH 入口 | 高1的两种已发布宿主配置仍会调用旧 uv add，且可持续无法收尾。 |

中断没有导致两份完整备份互相覆盖。要兑现从首个持久化步骤即可续做的承诺，应先发布带唯一备份名的切换意图，再创建该目录；已有 journal 的 PATH 行为与高1一起修。

### 中2 · 部分关闭 · 未获锁的失败者已安全，获锁后的补偿仍能撤销成功选择

`src/smooth_research/launch.py:205–242`，`store.py` 的 `Store.write`。缩短锁等待到 0.4 秒，复现旧例。A 报 `LOCKED`，B 返回 0，pin 和最新 `project.rl` 均为 B。给日常写命令修 pin 的步骤注入 `ENOSPC`，文本和 `--json` 两次均成功写入假设，同时给出下次写命令会重试的告警。单次同格式选择在提交前失败会正确还原。

两个新反证均从 schema 9、pin=X 开始。① 两个真实进程执行同一 `Y upgrade --use-this`。第一个写入 Y 后让 `tx.event` 遇到 ENOSPC，在 `put_back` 第 215 行（已读到 Y）暂停；第二个正常执行，返回 0，事件记 Y。释放第一个，它返回 1 并把 pin 改回 **X**。② 只启动一个进程，在 `Store.write` 的原生 `commit` 返回时送 SIGINT。结果 `returncode=-2`、最新事件 **Y**、磁盘 pin **X**。比较相同文件内容无法辨认后来的成功选择，也无法判断事务是否已提交。应在同一把锁保护下按真实提交结果决定补偿，并用这两种时序验证。

### 中3 · 关闭 · 冷构建失败不再标就绪，可用的插件环境能够接替

`plugin/bin/rl` 的 `build_plugin`、`need_uv` 与 `project_env`。用已安装的 Python、空缓存、空插件 home 执行 `NEW setup`，真实 uv 返回 `Failed to download numpy==2.5.4`，setup 退出 1，零个 `.ready`。恢复原有缓存后执行 status，真实 `uv sync` 一次，返回 0。另在项目环境需更新、插件环境已就绪时移去 PATH 里的 uv，普通 status 打印回退原因并返回 0，`--read-only status` 也返回 0。保留 uv 但使 `uv add` 确实离线解析失败，普通 status 同样成功。构建锁测试也实际杀掉持有 flock 的构建进程，后续构建成功；没有 flock 的对照保留死进程留下的锁并给出移除说明。

### 中4 · 关闭（原 CLI 故障）· 读写均在打开库前校验实际引擎

`src/smooth_research/store.py:459–465`、`switch.py:64`。进程先真实加载 0.15，再由另一进程更新同一 venv。前者打印 `metadata 0.18.1 native 0.15.0`，命令以 `error[ENGINE]` 退出 1，并给出当前构建的 setup 命令。再分别设置 `LATTICE_LIB_PATH` 指向旧版 .so 和无法装载的 .so，分别得到 `undefined symbol: lattice_node_get_vector`、`file too short`，均附检查或撤销该路径和运行 setup 的指引。三例中主库和 WAL 字节未变，无备份。宿主吞掉这一错误见下文新中1。

开销实测：同一 Python 进程新建 40 个只读 Store，各读一次 Meta，经过 80 次 `engine_check`，实际 `latticedb.version()` 只调用 1 次。热路径用 `timeit.repeat(number=1_000_000, repeat=7)` 测得中位数 23.54 ms/百万次，空 Python 函数为 15.85 ms/百万次，增量约 7.7 ns/次。这个数字只衡量进程内已验证后的检查；冷启动会实际装载和校验库一次。

### 中5 · 部分关闭 · 正常交换保住旧入口，交换报错后仍会先删旧目录

`scripts/build_plugins.py:159–187`。先用旧脚本生成真实旧布局，再运行新 `build_plugins.py --target codex --output "$OUT"`。在 `_adopt` 完成、发布链接前强杀，旧入口和 `.builds` 副本都在，重跑成功。Linux 上成功的 `RENAME_EXCHANGE` 路径通过。

故障路径在 `_exchange` 把**任意 errno** 都作为不支持交换返回。令 libc 交换和紧接着的最终 rename 均报 `ENOSPC`，实际执行中间的 `shutil.rmtree`，得到 `rc=1, entry=False, kept=True`。另让交换报 `ENOSYS`，只在真实 rmtree 返回后发 SIGKILL，得到 `rc=-9, entry=False, kept=True`。两种情形都要重新运行打包才找回旧 pin 所指的入口。应区分系统不支持与磁盘错误；无法安全替换时保留旧目录并报错，避免一次打包故障中断已选入口。

### 中6 · 关闭（原并发建库故障）· 同一份计划的两个 start 共享一个项目

从没有库的同一临时项目、两个源码 checkout 执行 `start --plan plan.md --no-exec`，第一条在创建前暂停，第二条参与创建。两条退出码均为 0，前后仅一个 Meta、同一 `project_id=4fe1b957ecc9`。事件为一条 `doc.sealed`、一条 `project.init`、一条 `project.rl` 和一条 `project.reinit`。原有的重复建库和索引错误未复现。两条 start 输入不同时，新加的 CONFLICT 续行路径会错记计划，见新高1。

## 本轮改动引入的问题

### 新高1 · high · 两条首次 start 使用不同计划时，来源与封存内容可以相反

`src/smooth_research/research.py:103–128`。在同一个只有配置、没有库的项目中，`A.md` 的内容是 `plan A`，`B.md` 是 `plan B`。从两个 checkout 同时执行 `start --plan A.md --no-exec` 与 `start --plan B.md --no-exec`。用进程屏障使两者都先走到 `Store.create`（104 行）。A 建库后，在第一次复制前（122 行）停住；B 走新增的 CONFLICT 续行路径，复制 B 后、prepare 前（123 行）停住。让 A 完成，再释放 B。只控制调度，没有注入异常或改写文件内容。

两条都返回 **0**。实际读取结果如下：

```text
Meta.plan_source = …/B.md              B.md 的内容 = plan B
Meta.plan_ref    = DOC-0001@1          该封存对象的内容 = plan A
docs/plan.md     = plan A              doc.sealed 事件数 = 1
```

串行执行同样的 A、B 时，分别返回 0、3，第二条正确报 `error[CONFLICT]: the project already holds a different plan (DOC-0001@1)`。并发失败来自冲突后沿用锁外的检查、复制及 prepare，进事务时又把自己的 source 与共享文件读出的 ref 配对。应让第一次选择、封存和登记来源互相一致；同时到来的相同内容可继续，不同内容应在改写任何已选计划前得到冲突。验收要读回封存对象，同时核对来源、快照和事件。

### 新中1 · medium · hook 把引擎故障吞成正常欢迎或空消息

`src/smooth_research/store.py:459–465` 将打开库前的错误统一转为 `ENGINE`，`hooks.py:110,176,206` 的 `except RLError` 把它当作无消息。在有待送问题且带有效 session_id 的项目，用真实 Codex、Claude 清单分别送 SessionStart、Stop、UserPromptSubmit。让实际原生版本为 0.15.0 但包元数据为 0.18.1，或设置 `LATTICE_LIB_PATH` 指向一个截短的 .so。三种 hook 均退出 **0**、stderr **0 字节**。SessionStart 给正常角色指引，另两个返回 `{}`；没有 `ENGINE` 或 setup 提示。读回 `host_session_id=null`、无已送达项、notice=0，主库/WAL 未变。同环境的 `status` 退出 1 并给出诊断；换回正确引擎后可以绑定、交付。加载异常如今转为 RLError，原来的通用异常提示也不再出现。同一故障持续存在时，用户在宿主中看不出会话为何一直不记也不送。应维持退出 0，通过宿主可见的非阻止消息给出实际原因和修复命令。

### 新中2 · medium · 前置 --read-only 的 hook 会在后台改写项目环境

`plugin/bin/rl:546–569`。用已切换的 schema 9、仍声明 0.15 的项目和已就绪的插件环境，输入 `printf '{}' | "$NEW" --read-only hook stop --host codex`。输出 `rc=0`，systemMessage 明说 `--read-only writes nothing`。等待后台任务后，uv 日志出现 `add --project … latticedb==0.18.1`，项目的 `pyproject.toml` 已变，生成了 `.venv/bin/python`；主库/WAL 未变。新命令词分派先进入 hook 分支，551 行已经派发后台写，566 行才检查只读。只读检查应在启动后台任务前生效。

## 全局选项、PATH 及 G4

| 入口与输入 | 实际结果 |
|---|---|
| 新绝对入口及新 PATH 链接，暖环境，`setup/init/start/hook/usage` 各带前、中、后位置的全局选项 | 30/30 返回 0。另核对完整 setup 建新插件环境，保留 A/B 的 0.15.0 / 0.18.1。新项目 start 使用新入口，已开始的旧 A 转发旧 pin；重复 `--project` 以最终选项为准。`--read-only` 属顶层参数，放在子命令后会被拒绝。 |
| 两入口，插件环境及离线缓存都为空 | `--json usage statusline`、`usage statusline --json` 立即返回 0。合法的 `usage --json statusline` 同步建环境，最终因缺 numpy 返回 **1**。`hook --json session-start` 只给 `{}`，选项放首尾都有后台准备提示。`plugin/bin/rl:134–145,555,563,582,589` 的 `after_command` 把紧随命令的 `--json` 当成事件。这是仍未覆盖的分派情形，本轮没有把旧版已有的中置选项问题算作新增。应跳过选项及其值再取事件。 |
| 0.7 pin，新入口执行 `--project "$A" hook stop`，stdin 为 `{}` | 新解析器允许省略 `--host`，旧端要求它。直接入口将旧端的 2 转成 **0、{}**；经新 PATH 返回 **2、stdout 为空**，stderr 为 `the following arguments are required: --host`。`plugin/bin/rl:178–183,419–423`，链接在保护层外直接 exec 旧 pin。发布清单本身带 `--host`，这个反例适用于命令兼容与 H5 的退出码保证。应保留新入口的 hook 保护。 |
| 参数已被新解析器拒绝，但 shell 先做了准备 | 在空 C 运行 `NEW init --di "$A"`（PATH 同结果），退出 2，C 已生成 `pyproject.toml` 和 `.venv`，没有生成 `smooth-research.yaml`。这是高3中“先解析目标再准备环境”的同一问题；校验失败应先于 init 的写入。 |
| G4 对卡片、技能及 hosts 的单行命令检查 | 源码按位置抽出 **191 处**（卡片 80、技能 100、hosts 11，含两个宿主清单中的 6 条命令），展开可选参数及候选值得 **197 组 argv**。逐处核对，161 处完整解析；27 处为省略必填参数或值的片段，所列命令及选项均存在；3 处 shell 的 setup 由真实入口执行成功。构建后 Codex 186 处、Claude 185 处也作了相同核对。与 `5a1519d` 的逐条分类相同，未知选项 0，未发现 `allow_abbrev=False` 破坏这些指引。 |

## 设计第 13 节的七条通过证据

| 项 | 本轮结果 |
|---|---|
| 1. 冻结 5/6/7/8 → 完整 9 | **通过。** 四版分别恢复到 9，原业务记录 ID 无遗漏，封存文档校验均无异常。字段表均含 `Attempt.namespace`、`Session.needs_decision_id`、`Task.deliveries`；对应迁移、旧 attempt 名及新目录测试通过。 |
| 2. 旧引擎重放物理备份 | **通过。** 用 0.15 在输入**副本**和备份**副本**上读写打开，比较全部节点、边及属性，逐项一致。clean 为 63 节点、20 边、31 事件，末项 `EVT-000031 dialogue.question`；wal 为 64、20、32，末项 `EVT-000032 fixture.wal`。原主文件和 WAL 与各自备份字节一致。 |
| 3. 强杀、第二条命令和升级事件 | **部分通过。** journal 已写时，实际新绝对入口的八类边界均可续做、零次 uv add，原 pin 和备份正确；旧写入导致更新备份时也保留首份的来历。首次占位及新 PATH 转旧宿主的反例见中1、高1。 |
| 4. 实际原生引擎 | **写前保护通过。** 真实不同版本、旧 .so、加载失败都未写库；CLI 有可执行的恢复指引，hook 诊断见新中1。 |
| 5. 直接控制台脚本 | **通过。** 清除启动器变量，运行临时安装的 `.venv/bin/rl`、`.venv/bin/smooth-research`，分别在有旧 pin、无 pin 的物理 8 项目执行 status。四次均返回 1，包含 `<plugin>/bin/rl upgrade --use-this`，没有备份、journal 或标记，主库/WAL 未变。两个脚本在 9 上的 status、hypothesis add 均返回 0。 |
| 6. 旧 start、离线、双 checkout、init --dir | **部分通过。** 旧 `start --no-exec` 在 `start_project` 返回时暂停，新入口升级后再放行，旧 start 把 pin 改旧并返回 1；之后新入口连续两次写都成功，只有一条修 pin 的 `project.rl`。离线回退见中3；两个 checkout 共用同一 `SMOOTH_RESEARCH_HOME` 实际导入的 `cli.__file__` 分别来自各自 src。init 反向转发和并发首次 start 的反例见高3、新高1。 |
| 7. 项目标识及快照恢复 | **通过。** 同在 `2026-12-01T08:40:04+00:00` 创建的项目 ID 为 `a58361163ae3`、`3f461691e7a6`，各有 `sr/<自己 ID>/`。5–8 旧样例恢复时均无新前缀，与输入 Meta 的差异只有必要的 ID、schema/data 版本、事件序号和时间。9 的快照恢复后 Meta 逐键相同。 |

## 验证与复现

全套执行 `UV_OFFLINE=1 .venv/bin/python -m pytest -n 8 -q -rs`，得到 **574 passed in 81.84s**，无跳过。`sh -n plugin/bin/rl` 及 Ruff E9、F63、F7、F82 通过。另一次定向运行出现 `6 passed, 1 failed, 24 deselected`。失败在 `tests/test_launcher.py:425–433`：测试只等 fake uv 记下 add 就重建 .venv，前一个后台任务仍可在重建后写完就绪戳，导致第二个 hook 跑在 project 环境。我另将该用例独立执行 16 次，16 次通过。这个偶发失败影响测试判定；高4的真实清单和持久化结果独立于该用例。可把测试的两个场景放入各自临时项目，或等首个更新完成后再开始第二例。

本机本轮的复现实验位于临时目录。以下命令在新的临时项目上运行；`NEW` 为固定提交的绝对启动器。时序实验在私有 Python 环境用 `sys.settrace` 对上述行号和函数返回设屏障或发真实信号，uv 包装器仅记 argv 后 exec 真 uv。回放旧库前先复制文件，避免回放本身污染证据。

```sh
cd /tmp/sr-recheck-e2f678d-wh5olk
export UV_OFFLINE=1
for p in deepresume actual_shim shim05 durable wronginit crossright pinrace2 probeplan failx readonly; do
    new/.venv/bin/python "$p.py" || exit 1
done
bash /tmp/sr-g4-e2f678d-lsGK0P/replay.sh
```

原始控制台结果分别在上述目录的 `deepresume.log`、`actual_shim.log`、`shim05.log`、`durable.log`、`wronginit.log`、`crossright.log`、`pinrace2.log`、`probeplan.log`、`failx.log`、`readonly.log`。独立复核的逐条 argv 和输出在 `/tmp/sr-g4-e2f678d-lsGK0P/work/` 下的 `g4-new-src.json`、`dispatch.jsonl`、`positions.jsonl`、`more.jsonl` 和 `siblings.jsonl`。上文列出的输入、暂停点和读回值也可用于重建实验。

## 评审点 1 结论

**不通过。** 进入第 2 步前，优先修复 **高1/中1** 的持久化意图与 PATH 续做、**高3** 的端到端目标解析、**高4** 的跨宿主首个会话绑定，以及 **新高1** 的计划来源与封存内容不一致。这些问题分别使普通入口无法继续、绕开用户的切换选择或丢失真实研究记录。

同一评审点还需要修复 **中2** 的同格式 pin 补偿、**中5** 的旧发布入口保全、**新中1/新中2** 的 hook 诊断与只读副作用，以及分派表中的 **PATH hook 返回 2** 和 **冷环境中的状态行同步构建**（均为 medium）。回归判据应直接读取 pin、备份、封存对象和会话，且经实际 PATH 或清单执行。高2、中3、中4、中6的原问题可以关闭。
