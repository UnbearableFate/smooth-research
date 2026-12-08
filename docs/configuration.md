# Smooth Research 配置说明

配置分四处：项目配置文件 `smooth-research.yaml`、约束文档 `docs/constraints.md`、几个环境变量、命令行选项。程序读取的主要是 `smooth-research.yaml`。约束文档写给人和 agent 看，CLI 只读其中“资源上限”一节的档位行（第 2 节）。

插件只做引导和记录，不卡住 agent。这里的配置没有一项是名额、并发上限、超时或预算的强制执行：会话开几个、任务同时跑几个，由协调者放行多少任务决定；时间和用量只用来显示和提醒。

## 1. 项目配置 `smooth-research.yaml`

它放在研究项目的根目录，由 `rl init` 生成：开头几行注释，后面是全部默认值。默认值在 `src/smooth_research/project.py` 的 `DEFAULT_CONFIG`：

```yaml
version: 1
models:
  coordinator: [claude:claude-opus-5-5@medium, codex:gpt-6-astra@high]
  scientist: [claude:claude-opus-5-5@xhigh, codex:gpt-6.2-astra@high]
  researcher: [claude:claude-sonnet-5-5@xhigh, codex:gpt-6.2-sol@xhigh]
  reviewer: [codex:gpt-6.2-astra@high, claude:claude-opus-5-5@high]
  advisor: [codex:gpt-6-astra@max, claude:claude-fable-5-2@max]
  tree: [claude:claude-opus-5-5@high, codex:gpt-6.2-astra@xhigh]
agents:
  args: {claude: [--permission-mode, auto], codex: [], pi: []}
  beat_seconds: 60
  user_quiet_minutes: 3
  heartbeat_minutes: 5
  page_minutes: 15
  deadlines: {default: 20}
  health_minutes: 5
  disk_min_gb: 20
  disk_min_percent: 5
limits:
  envelope_lines: [0.8, 1.0, 1.5]
  reviews_per_round: 2
usage:
  switch_left_percent: 10
compute:
  coordinator: local
  default: local
  repository: none
  tests: local
  resources:
    local: {kind: local}
```

### 加载规则

配置里的任何问题都不会让命令失败。CLI 用能用的值继续运行，并给出警告，说明它实际用了什么。每条命令都重新读配置，观察者每一拍也重读，所以改了就在下一条命令生效。

- 文件里的值和默认值深度合并：字典逐键覆盖，列表整体替换。比如 `models.reviewer` 只写一个条目，默认的两个就都没了。两个映射整体替换，不和默认值合并：`compute.resources`（文件里没写 `local` 时就没有默认的本机资源）和 `agents.deadlines`。
- 警告出现在两个地方：普通输出末尾的 `warning:` 行（`--json` 时不打印），以及用户自己在项目里开的 Claude Code 或 Codex 会话开始时的 hook 提示。
- 下面这些情况会警告：
  - 文件解析不了（YAML 写错，或者顶层不是键值对）：沿用上一次成功读取的设置，直到文件改好。这份设置由 CLI 自动保存在 `research/state/config.last-read.json`（`--read-only` 时不更新）；从没读成功过时用默认值；
  - `version` 不是 `1`：按版本 1 读取；
  - 不认识的键：没有作用。旧版本的键现在都属于这一类，可以删掉：2026-11-27 改版去掉的 `limits.scientists`、`limits.trial_minutes`、`limits.fast_lane`、`agents.clear_idle_minutes`、`agents.clear_context_tokens`，以及更早的 `agents.watch_minutes`、`agents.stall_minutes`、`agents.wait_check_minutes`、`usage.coordinator_host_left_percent`、`advice`、`context`、`manuscript` 等；
  - 某一节（如 `models`、`agents`）不是键值对：这一节全用默认值；
  - `models.<角色>` 或 `models.tree` 不是列表（写成一个字符串时当作只有一个条目的列表，不警告）：用默认列表；某个条目格式不对：跳过这一条；
  - `agents.beat_seconds`、`user_quiet_minutes`、`heartbeat_minutes`、`page_minutes`、`health_minutes`、`disk_min_gb`、`disk_min_percent` 不是正数：用默认值；
  - `agents.deadlines.<类型>` 不是正的分钟数：这个类型改用 `default`，`default` 也不能用时用 20；
  - `agents.args.<宿主>` 不是参数列表：用默认参数（写成一个字符串时按 shell 的规则拆开，不警告）；
  - `limits.envelope_lines` 不是正数列表：用默认值；
  - `limits.reviews_per_round` 不是正整数：用 2；
  - `usage.switch_left_percent` 不是 0 到 100 的数：用 10；
  - `compute.repository` 不是 `github-private` 或 `none`：按 `none`；`compute.tests` 不是 `local` 或 `job`：按 `local`；`compute.coordinator` 不是 `local` 或 `login`：按 `login`；
  - 计算资源有问题（见下面的“计算资源”）：不认识的键没有作用；`kind`、`connect`、`jobs` 的值不认识时，这个资源不能用（不回退到 ssh 或 shell）；`code` 的值不认识时按 `git`；远程资源缺 `host` 或 `workspace`、`workspace` 不是绝对路径、名字含有不允许的字符、`connect: local` 却写了 `jobs: shell` 或不是 `code: archive` 时，这个资源也不能用；`compute.default` 不是能用的资源时，用第一个能用的。

### 目录（固定）

目录不能配置，所有项目都一样。路径都相对于项目根目录。

| 位置 | 内容 |
|---|---|
| `src/` | 实验代码。`rl init` 先把项目目录建成 uv 项目（见第 4 节），代码包在 `src/<包名>/`。init 在 `src/` 放一个忽略 `__pycache__/` 和 `*.py[cod]` 的 `.gitignore` |
| `docs/` | 只放给人读的文档：`plan.md`（`rl start --plan` 导入的计划，封存）、`constraints.md`（约束文档，见第 2 节）、`research.html`（研究页，`docs/.gitignore` 让它不进 git）、`explanations/`（用户要求的解释）、`glossary.md`（术语表，研究页里也显示）。`explanations/*.md` 和 `glossary.md` 由协调者用 `rl docs <路径> --message ..` 提交到主线 |
| `research/` | 记录和工作目录：`state/`（数据库 `research.lattice`、写锁 `write.lock` 和它前面的闸门 `write.gate`、观察者的心跳 `observer.json`（schema 6 以前的 watcher 写 `watch.json`）和锁 `watch.lock`、观察者看到的用量上限 `observer-limits.json` 和主机健康 `health.json`、合并检查用到的 git 事实缓存 `git-facts.json`、`config.last-read.json`、升级时的备份 `backups/`）、`documents/objects/`（封存的文档）、`snapshots/`（`rl export` 的默认输出位置）、`literature/`（文献检索的记录）、`artifacts/<attempt>/`（本机 run 的输出）、`work/T-x/`（任务的工作文档，在任务的 worktree 里写、随分支合并）、`tree-draft/`（建树者写的建树草稿 `tree.yaml` 和约束草稿 `constraints.md`，不是记录；`rl tree record` 记下后删掉）。`research/.gitignore` 让 `state/` 和 `artifacts/` 不进 git |
| 任务的分支和 worktree | 任务得到持有者时，CLI 从它的合并目标（所属路线的分支，没有就是主线）建分支 `sr/<项目 ID>/T-x` 和 worktree `<仓库目录>-worktrees/<项目 ID>/T-x`（0.8 之前建的项目仍是 `sr/T-x` 与 `<仓库目录>-worktrees/T-x`；项目 ID 是项目的 `Meta.project_id`，同一仓库里的两个项目因此不会共用分支与目录；放在仓库目录旁边；项目是仓库里的一个子目录时，会话在 worktree 里的同一个子目录工作）：协调者放行时，科学家新建执行或准备任务时，或者认领、派发一个还没有 worktree 的任务时。依赖的任务（`--depends-on`）还没验收时先不建，因为分支要从已经合入前置的主线开出：这时派发只记下研究者，不开会话；最后一个前置验收时，`rl task accept` 为它建分支并通知研究者（还没派发的，通知创建者认领或派发）。研究者交付前先把主线合进任务分支，在自己的 worktree 里 `rl task test`。主线只在 CLI 接受任务时移动：先在任务分支上做一个合并主线的 merge commit，主 checkout 快进到这个提交。交付和接受都不跑测试，也不因测试拒绝；主线移到的提交没有测试记录覆盖时，任务记一个 `untested` 标记，接受者收到 `merge-check` 待办，照待办里的步骤补测（`rl task test T-x`），失败时是 `merge-failed`。合并冲突时不合并。插件不删 worktree：接受的输出说明记录里还有没有要在那里做的事、怎么删，删不删由接受者判断；`rl doctor` 列出已接受、worktree 还在的任务 |

导入的计划不能换：再导入不同的计划会报 CONFLICT，判断依据是已经封存的计划。新的文档或新的方向，由协调者用 `rl tree open --from <文档>` 交给建树者起草，用户批准后 `rl tree record` 记下（见下面的“假设树”）。

项目必须是至少有一次提交的 git 仓库，任务分支才能建；项目本身不能放在别的仓库的 linked worktree 里。

### 模型

五个角色各有一个模型列表：`models.coordinator`、`models.scientist`、`models.researcher`、`models.reviewer`、`models.advisor`。每一项的格式是 `<入口>:<模型>[@effort]`：

- 入口 `claude`、`codex`、`pi` 是在 herdr 里启动的交互式 Claude Code、Codex 或 pi 会话；`pi` 的模型写成 `<provider>/<模型>`，比如 `pi:openai/gpt-6-astra@high`。
- 入口 `manual` 仍能解析，但打开会话时跳过它。
- `@effort` 传给 Claude 的 `--effort`、Codex 的 `model_reasoning_effort` 或 pi 的 `--thinking`。

每次打开或重开会话，按 `models.<角色>` 的顺序取第一个可用条目。跳过 `manual` 和命令不在 PATH 上的条目，订阅额度偏低的宿主排到最后（见“订阅额度”）。选定后，如果最近一次启动的宿主对话已有 ID，且宿主、模型、`effort` 和工作目录都匹配，就接续它。其余情况开新对话，由启动提示引导读取 `rl pack` 和 `rl inbox`。一个条目都用不了时，命令说明原因。实际所用条目记在会话记录上。运行中的会话继续使用当前模型，配置更新在下一次打开时生效。

子代理的模型也取自 `models.researcher`：用其中与会话同一宿主的第一个条目，pack 头部写明是哪一个（会话记录上还没有宿主时不写这一行）。`models.researcher` 里没有该宿主的条目时，头部请它用比自己小的模型。科学家可以把几分钟能做完的工作（短的准备任务、试跑）交给这样的子代理，在任务的工作树里做；证据运行、要等远端作业的工作和要在科学家会话停下后继续的工作仍派给研究员（`cards.py`、`pack.subagent_line`）。

`models.tree` 是建树者（会话 `tree-builder`，角色 `tree`）的模型列表，默认是每个宿主家族最好的模型、effort 为 xhigh，选法和其他角色一样；出了更好的模型就改这里。

### 假设树

假设只写研究判断；为检验一个假设做的准备、工程、校准和复核，都是它的假设任务下面的任务。树里有两种节点（设计 2026-12-07 第 2 节，改写了 2026-11-29 tree stages 的“每个阶段一个假设、按节点分档”）：

- **路线**（`kind: main` 或 `competing`，科学家以前加的旧节点没有 kind）是一个研究判断：一条路线一份假设任务、一位科学家（`scientist-<路线标签>`）、一份预算（任务的 envelope，默认取档位的上限）。协调者排的是路线。
- **阶段**（`kind: stage`）是路线里的一步，挂在路线或同一路线的另一个阶段下面，命题写这一步的过关标准。阶段属于路线的科学家：他随时添加、分支、撤下阶段，在路线自己的假设任务下检验它（实验用 `--hypotheses <阶段>`），结果是阶段上的裁决，裁决不要求评审（`unreviewed` 旗标不记），进入更贵的阶段之前由科学家请评审。阶段没有档位和疑问，只写预计花费 `cost`；协调者不排它（给阶段建假设任务只给一条警告）；上级没通过也不拦、不记 `parent-not-supported`，只在排程表里作说明。
- 计划给一个方向分了阶段、阶段之间有进阶门槛、各阶段回答不同的问题时，建一个路线条目（命题写这个方向最终要证明的判断和计划的判定规则），各阶段作为它下面的 `kind: stage` 条目，各挂在路线或前一阶段下面。计划没有分阶段时只建路线；科学家执行时从低成本到高成本推进，用 `rl hypothesis add --kind stage --parent H-x --title .. --statement ".." --purpose .. --cost ..` 添加阶段（直接生效，不通知任何人）。换的是判断本身（新的研究问题、另一种解释）时用不带 `--kind stage` 的 `rl hypothesis add`：候选，由协调者安排，另有预算和科学家。
- 多个假设共用的准备阶段（公共框架、数据管线、基线移植）作这些路线的根，写成 `kind: main`，命题写验收清单和受挑战时的处理。
- 每条路线一个档位 `tier`：`low`、`mid`、`high` 或 `undecided`。档位是上限，`cost` 只是估算（可以写“未实测”）。档位的值写在约束文档的资源上限一节（第 2 节）。协调者建假设任务时不给 `--envelope`，envelope 就取该路线档位的上限；超出只按 `limits.envelope_lines` 打标记。追加预算：科学家 `rl request`，协调者在项目总预算以内答复并 `rl task set T-x --envelope ..`；超出总预算或没有总预算时由用户决定。档位未定的路线，排程表里写明“tier undecided”：问用户，再 `rl hypothesis revise H-x --tier .. --reason "<用户原话>"`。没有档位的旧记录按未定处理。
- 旧记录里按 11-29 规则记成 main 节点的阶段，各算一条路线，协调者照旧逐个排；排程表写明上级是否通过，放行不再记旗标。
- 协调者排程看的是一张排程表（`tree.schedule_rows`，一行一条未检验、未撤下的路线：任务、暂缓或暂停、待用户决定的疑问、候选、修订未获批准、tier 未定、上级未通过，否则“现在可排”），它出现在协调者的 pack、`rl tree receive` 的输出、假设任务验收的下一步和 `rl status` 里，不是待办事项：不叫醒任何会话。
- 草稿里的 doubt 可以带用户的决定 `decision: {choice: go ahead | narrow | test another way | drop, words: "<原话>"}`：继续、收窄或换一种检验的，记录时直接是 active（竞争解释仍是候选），决定和原话记在假设的 `flag` 里；放弃的不记这一项（它的子节点要一起放弃或改挂别处，否则 `rl tree check` 报错）；没有决定的照旧停在候选，之后 `rl hypothesis keep|drop H-x --answer "<原话>"`。

建树不是任务，也不占角色：

1. 还没有假设时，协调者的待办有一项 `build-tree`：运行 `rl tree open [--from <文档>...] [--note "<用户的话>"]`，在新的 herdr 标签页里打开建树者（`tree-builder`，`models.tree` 的模型），并把它的标签页切到前面。用户在 `rl start --plan plan.md --prompt "<要求>"` 里写的要求，已经记在建树请求里（记录在 Meta 的 `tree_requests`），建树者原话照读。不在 herdr 里时照样记下，`rl session open tree-builder --print` 打印手动启动的命令。
2. 建树者运行 `rl tree prompt`（要读的文档依次取 `--from`、请求里的文档、`docs/plan.md`，带着用户的原话），写 `research/tree-draft/tree.yaml` 和 `constraints.md`，用 `rl tree check` 检查格式（只报告，不记录；每个节点一行：key、kind、标题、档位、cost、parent；档位在约束草稿里没有上限时给警告）。已经有草稿时，它的待办改为 `tree-draft`：和用户过草稿。
3. 建树者运行 `rl view`，研究页把草稿画出来（标明是草稿），用户在页面上看全文，在建树者的窗格里直接和它对话；要改就告诉它，草稿改多少次都行。用户在建树者窗格里刚说过话时，命令和观察者不往里打字（和协调者一样，见 `agents.user_quiet_minutes`）。
4. 用户批准后，建树者用 `rl tree record --approval "<用户原话>"` 登记假设、存疑标记、路线和批准。原位修订可用 `rl tree complete --request N --route D-x --approval RQ-x --constraints DOC-x@N` 结清已有记录。协调者收到 `tree-approval` 后执行 `rl tree receive D-x` 接手（输出列出这次批准覆盖的路线和各自的状态，以及 `rl compute repo` 是否还没做），建树者空闲时关闭对应会话。协调者按排程表安排任务。未获批准的草稿可以登记为 `unapproved`，待用户核对。旧草稿的 `prep` 随草稿封存。
5. 批准建树就是批准检验这些假设，放行它们的假设任务不再另要批准。以后科学家加的新假设（裁决引出的新问题，候选），协调者直接排期、放行；路线追加预算同理：只有累计用量加上已分配的档位会超出 `docs/constraints.md` 里的项目总预算时，才先问用户；没有总预算时，新路线的档位按未定处理，开始前由用户给定（`rl request --kind approval --task T-x ..`，答复用 `rl request answer RQ-x --by user --approve|--change --text "<原话>"`）。

### 会话

一个会话是一个角色做一件事，名字是 `<角色>-<对象>`：`coordinator`、`scientist-H1`（科学家按假设的标签起名，从放行到裁决都是它；旧记录里的 `scientist-T-0002` 照认）、`researcher-T-0003`、`reviewer-RV-0004`、`advisor-AD-0001`。会话有三种打开途径：

- 交出工作的命令：对方没有开着的会话时，命令先打开它（见下面的“交接和通知”）；
- `rl session open <名字>`：手动打开（已经开着时，把还没告诉它的事项告诉它）；`--print` 打印在终端里手动启动它的命令，不需要 herdr；
- `rl resume`：一次性操作，见第 4 节。

打开会话不认领任何任务：持有者在交接时就写进了任务。打开时：

1. CLI 在当前 herdr workspace（`HERDR_WORKSPACE_ID`）里建一个不抢焦点的 tab。scientist 和 researcher 在任务的 worktree 里工作，其他角色在项目根目录。tab 的环境里设 `SMOOTH_RESEARCH_PROJECT`、`SMOOTH_RESEARCH_RL`、`SMOOTH_RESEARCH_SESSION`，工作目录不是项目根目录时再设 `SMOOTH_RESEARCH_CHECKOUT`。herdr 的 agent 名字和 tab 标签是“项目目录名的前几个字母 + 项目路径的短摘要 + 小写的会话名”，最长 32 个字符，所以两个项目的同名会话不会混在一起。
2. 用 `herdr agent start` 启动 agent，最多等 90 秒（打开是同步的，交接命令会等它）。这个会话以前开过、记着宿主的会话 id 时，接着那段对话（Claude `--resume`，Codex `codex resume`，pi `--session`）。CLI 自己加的参数只有下面这些，然后追加 `agents.args.<宿主>`：

| 宿主 | CLI 加的参数 |
|---|---|
| Claude Code | `--model`、`--session-id`（rl 生成的 UUID）、`-n <会话名>`、`--effort`（条目有 effort 时）、`--settings` 里一个运行 `rl usage statusline` 的状态栏（见“订阅额度”）；reviewer 另加 `--disallowedTools Edit,Write,NotebookEdit` |
| Codex | `-m`、`-c model_reasoning_effort="<effort>"`（条目有 effort 时）、`-c notice.hide_rate_limit_model_nudge=true`（额度快用完时不弹换模型的对话框）；advisor 另加 `--search` |
| pi | `--model`、`--session-id`（rl 生成的 UUID）、`--name <会话名>`、`--thinking`（条目有 effort 时） |

   不加任何绕过沙箱、审批或权限的参数。沙箱、权限方式和 MCP 设置由用户写在 `agents.args` 或宿主自己的配置里。交接命令在 agent 自己的进程里调用 herdr，沙箱要允许它；不允许时命令照样记录，并报告没送到的通知。
3. 宿主问是否信任文件夹时，如果问的正是 CLI 开会话的目录（任务的 worktree，或者用户启动协调者时已经信任的项目根目录），CLI 替协调者选“信任”（Claude Code：“Yes, I trust this folder”；Codex：“Trust and continue”），并记一条 `session.trusted` 事件。问的是别的目录，或者是别的对话框时，CLI 不回答，把会话记为需要决定（见下面的“对话框”）。
4. Codex 还显示 “Waiting for startup”（还在启动 MCP 服务）时，CLI 等它消失再发第一条提示。herdr 认不出的 Codex 对话框（“Hooks need review”，以及 `/new` 之后问新对话在哪里运行的问题）也按对话框处理。
5. 会话 id：Claude 和 pi 用 rl 给的 UUID；Codex 的 id 取自 herdr，herdr 还没报时 CLI 输入 `/status`（不调用模型），从 `Session:` 一行读出。开会话时就是这样；之后如果记录里仍没有 id（启动时的对话框是人手处理的），观察者在会话第一次空闲、不在对话框时补问一次，用同样的办法。用户与之交谈的会话（协调者、建树者）的输入是用户的：观察者对它们不键入 `/status`，只问 herdr 报告的 id，直到知道为止；开会话时的那一次启动回退不在此列。引用屏幕时，CLI 去掉显示账号和 ChatGPT workspace 的两行。
6. 第一条提示是一行，以 `[smooth-research]` 开头：告诉会话它是谁、先运行 `rl pack` 并按它打印的内容工作、`rl inbox` 列出等它处理的事，后面附最多 3 条待办事项。

启动失败时，CLI 关掉刚建的 tab，会话记录结束，记一条 `session.failed` 事件；交接命令照样成功，并报告没能打开。

评审轮结束后，发起方的 inbox 给出 `rl session close <名字> --expect S-x`。发起方验收或取消自己派发的任务时，CLI 尝试关闭该任务的空闲研究者。自动验收或他人取消时，关闭指引交给原发起方。目标仍忙、还有待办或 Herdr 状态未知时，保留会话。观察者在双方都空闲时投递关闭指引，逾期补提醒一次。只有可行动的工作才触发补开会话。`--expect` 指定应关闭的会话实例。`rl status` 与 `rl session list` 列出仍开着的会话，也可用 `rl session close <名字>` 手动关闭。用此命令手动关闭后，观察者不会补开该会话。直接关闭 Herdr pane 时，如有未送达的工作，观察者仍可补开。

角色卡建议没事就结束回合；在等别人的结果时，对方的命令会告诉它。等自己的短作业时可以自己等。插件不禁止等待。

### 交接和通知

一件事交给另一个会话时，由做这件事的命令当场通知对方：

| 命令 | 通知谁 |
|---|---|
| `rl task release T-x` | 假设的科学家（`scientist-H1`） |
| `rl task dispatch`、`rl task answer` | `researcher-T-x`（前置还没验收时派发的任务：先不通知，前置验收时再通知） |
| `rl task block --reason` | 任务的创建者 |
| `rl task deliver` | 任务的创建者。旧记录里协调者建的公共准备任务完成检查通过时，交付时就验收、合并，再照 `accept` 一行通知 |
| `rl task return` | 持有者 |
| `rl task accept` | 依赖这个任务的任务的持有者（前置时派发的任务这时建分支）或创建者 |
| `rl task cancel` | 持有者（它正忙、会话关不掉时） |
| `rl task claim`（接手） | 原来的持有者 |
| `rl review request` / `rl review answer` | 审核者（复审和改目标叫醒同一个会话）/ 作者 |
| `rl discuss`、`rl reply`、`rl question` | 对方 |
| `rl request` / `rl request answer` | 协调者 / 发请求的科学家。协调者给用户的请求不通知会话，进用户的待办 |
| `rl advise ask` / `rl advise answer` | 顾问 / 科学家 |
| `rl run ended` | 提交者 |
| `rl run usage` | 用量越过一条包络线时，假设任务的持有者；越过最后一条时也通知协调者 |
| `rl decide --final` | 依赖这个假设的其他假设的任务的持有者 |

通知的内容是对方现在的待办里还没告诉过它的事项（`src/smooth_research/inbox.py` 的规则表，从记录现算）。什么会叫醒会话，只由同一个文件里的 `DELIVERY` 表规定：每种事项类型归入交接（Stop hook 拦一次、空闲时打进 pane、没有会话时打开一个、超期提醒一次）、停手（只告知一次，不算有活）或列出（只出现在 `rl inbox`、pack 和 `rl status`）；表里没有的类型按交接处理，新增的类型有测试逼着补进表。逐条路线的排程建议不是事项（见“假设树”的排程表）；用户说话时只附带交接。研究员自己排队的作业不改变任务卡的身份，不会让同一张卡再递一次。按对方会话的状态：

1. 开着、空闲：往它的 pane 里每条打一行（一次最多 4 条，多的写 “+N more: rl inbox”），记进会话记录的 `told`。
2. 开着、在忙：不打字。它结束回合时，Stop hook 把还没告诉它的事项交给它（`decision: block` 加一行原因），记进 `told`，同一件事不会再拦第二次。只对 rl 打开的会话生效。
3. 停在对话框：不打字，记下需要决定，交给协调者（协调者自己的对话框交给用户，列在 `rl status` 里）。
4. 没有开着的会话：打开它（见上面的“会话”）。
5. 协调者和建树者：它们的 pane 也是用户的。用户在最近 `agents.user_quiet_minutes` 分钟里说过话时不打字：UserPromptSubmit hook 在用户下次说话时附上新事项，Stop hook 在协调者结束回合时交给它，用户安静下来以后观察者补送。
6. 以上都没送到（herdr 不在、超时）：命令照样成功，输出 “could not notify X: <原因>; remedy: rl session open X or rl resume”。

通知只是个指针，事实都在记录里，漏一次不丢东西：观察者在跑时下一拍补送；不在跑时，对方下次看 `rl inbox` 就能看到；谁有事却没开会话，`rl status` 里列着。

### 对话框

会话停在对话框时（启动时的上述情况，命令通知它时，或者观察者看到 herdr 报 `blocked`），CLI 把屏幕末尾记在会话记录上（`needs_decision`），算出一条 `session-needs-decision` 待办事项：别的会话的对话框交给协调者，协调者自己的对话框交给用户。会话停在对话框期间，不往里输入任何东西；对话框消失后，记录自动清掉。

- `rl agent dialog <名字>` 显示会话屏幕的末尾（最多 1500 个字符）和对话框的实例（事件 id）以及回答它的命令，谁都可以看。屏幕上的对话框若还没有记录（观察者还没走到那一拍，或它换了另一个），就在这里按观察者的办法记成一个实例，所以显示出来的实例总是屏幕上这一个。
- `rl agent answer <名字> <选项> [--dialog <实例>] --reason ..` 选择一个选项并按回车。选项可以写编号，也可以写选项文字的开头；按屏幕上最下面匹配的那一行认（对话框在对话内容下面，内容里也可能有 `2. …` 这样的行）。CLI 每按一次方向键都重新读屏幕，等选中行移动后再决定下一步；对话框一消失就不再按键。选中后清掉记录，记一条 `session.answered` 事件，写明选项和理由。
- 一个对话框是一个实例：它的身份是整屏的签名（选项上面的全部文字，加上选项的标签；框线、括号里的计时、转圈和选中的是哪一项都不算；命令、路径、参数和名字的大小写都算，换了一个就是另一个对话框），记在会话记录上（`needs_decision_sig`）；开会话时遇到的对话框也按这个记，给人看的提示不记。待办事项里的命令带 `--dialog <实例>`：会话已经站在别的对话框前（哪怕文字相同、是换了一个新实例）时，命令拒绝、什么也不按；每按一次键之前和回车之前，CLI 都核对记录里的实例和屏幕。不带 `--dialog` 时回答的是它此刻站着的那个。
- 别的会话的对话框由协调者回答；协调者自己的对话框由用户在它的 pane 里回答（也可以用这个命令）。

### 观察者（可选）

观察者是一个只读的循环（`rl watch run`），在自己的 herdr tab（标签 `rl watch`）里运行。`rl resume` 在它没在运行时启动它（`rl watch start` 也可以单独启动），`rl watch once` 立刻走一拍。它不改研究记录（任务、审核、决定、运行），不认领，不关会话，不收尾合并，不换模型，不清上下文；它写的只有会话记录里的 `told`、`reminded`、`needs_decision`，它补开的会话，它自己的状态文件（包括 `observer-limits.json` 和 `health.json`）和研究页。只有一种情形它打开会话：工作没送到（见下面第 4 条）。它停了研究照常进行，只是少了下面这些。

| 键 | 默认值 | 含义 |
|---|---|---|
| `agents.args.claude` | `["--permission-mode", "auto"]` | 追加给 Claude Code 会话的参数（不只观察者，所有打开会话的命令都用）。三个宿主都可以写成列表，也可以写成一个字符串（按 shell 的规则拆开） |
| `agents.args.codex` | `[]` | 追加给 Codex 会话的参数，比如沙箱和审批方式 `["-s", "workspace-write"]` |
| `agents.args.pi` | `[]` | 追加给 pi 会话的参数 |
| `agents.beat_seconds` | `60` | 观察者两拍之间隔几秒 |
| `agents.user_quiet_minutes` | `3` | 用户在协调者或建树者的 pane 里说过话之后，这么久之内命令和观察者都不往那个 pane 里输入 |
| `agents.heartbeat_minutes` | `5` | 心跳超过这么久（且至少 2 × `beat_seconds` + 60 秒）算作观察者没在跑。只在 `rl status` 里显示，其他命令不警告 |
| `agents.page_minutes` | `15` | 研究页至少每隔这么久重画一次；记录变了时每一拍都重画 |
| `agents.health_minutes` | `5` | 观察者每隔这么久看一次本机的磁盘和负载 |
| `agents.disk_min_gb` | `20` | 一个文件系统剩余空间低于它算第 1 档，低于一半第 2 档，低于四分之一第 3 档 |
| `agents.disk_min_percent` | `5` | 同上，按剩余的百分比算；两种算法取较高的档，所以很大的盘只按比例跌破也算第 1 档 |
| `agents.deadlines` | `{default: 20}` | 一条待办事项等了多少分钟后，观察者再提醒一次（每件事只提醒一次）。键是事项的类型，即 `rl inbox` 每条第一行的名字，比如 `hypothesis-task`、`task-card`、`review-request`、`job-ended`、`decision-request`；没写的类型用 `default` |

每一拍做这些事：

1. 记录变了（`data_version` 变了）或者距上次超过 `page_minutes` 时，重画 `docs/research.html`。没有观察者时用 `rl view` 生成；页面写明生成于何时。
2. 对每个开着、空闲的会话，把还没告诉过它的事项打给它：命令没送到的，给协调者暂缓的，以及到点才出现的（例如作业过了预计结束时间还没有结果，`job-overdue`）；等得超过 `agents.deadlines` 的再提醒一次。往协调者 pane 里打字的规则同上面的“交接和通知”。只报告的事项（`cleanup-worktree`）不打字、不开会话。
3. 记下停在对话框的会话（`needs_decision`）。
   看 idle 会话 pane 的底部：宿主自己说用量上限到了（Claude Code 的 “You've hit your … limit”，Codex 的 “You've hit your usage limit”）、下面没有恢复的文字时，记进 `observer-limits.json`（第一次看到的时刻、按用量读数估计的恢复时间），这期间不往它里面打字。恢复的判定：herdr 看到它又在工作（不打字）；pane 上的上限文字没了或出现恢复文字；或者估计的恢复时间过了、而且一份更新的用量读数显示原来用完的窗口都有余量。恢复时它若空闲、还有工作事项（包括已经告诉过的），提醒它一次，不计入“打了没接”的次数。`rl status` 一节 “stopped by a usage limit” 和研究页顶部列出它们；观察超过三拍没更新时显示 unknown。
4. 补开工作没送到的会话：它有没告诉过它的工作事项、最早一条已等了两拍、没有开着的会话也没有活着的同名 agent、最近一次不是用 `rl session close` 关掉的、不是协调者或建树者时，观察者像命令一样打开它（事件 `session.opened ... by the observer`）。在 herdr 里直接关掉的 pane 看起来和崩溃一样，会被补开；不想让它再开，用 `rl session close`。打开失败的，十分钟内不再试，不影响别的。
5. 每 `health_minutes` 分钟看一次本机的磁盘（`/`、临时目录、项目、任务 worktree、`research/state`、`research/artifacts` 所在的文件系统，按设备去重）和负载，写进 `health.json`。`rl status` 和研究页显示一行 `host: disk ok | low: ...; load ...`，样本旧了显示 unknown。某个盘进入更低的档时，协调者空闲就提醒它一次；回到阈值以上再跌下来算新的一次。负载只显示。不删文件，不停作业。
6. 写心跳 `research/state/observer.json`：进程号和启动时间、跑的代码（build、rl）、启动参数和窗格。只有常驻的 `rl watch run` 写它；启动观察者的命令写 `observer-launch.json`，重画页面的写 `page.json`。
7. 项目选定的 rl（`research/state/rl`，见第 6 节）变了，连续两拍都不同，就用选定的 rl 按原来的参数重新执行自己。跟不上的旧观察者由 `rl resume` 停掉、在原窗格里用选定的 rl 重新启动。

同一时刻只走一拍：每一拍持有 `research/state/watch.lock`，抢不到锁就跳过这一拍，不退出。每一拍都重读配置。

### 包络线

| 键 | 默认值 | 含义 |
|---|---|---|
| `limits.envelope_lines` | `[0.8, 1.0, 1.5]` | hypothesis 任务的计算包络（`--envelope "about 4 MIG·h"`）的几条线。已记录的用量越过任何一条线时，`rl run usage` 通知持有它的 scientist（一条 `usage-line` 事项：调整计划或发决定请求）；越过最后一条线时也通知协调者。之后有新的决定或包络改了，事项消失。用量按单位分开计算，不同单位不相加。只提醒，不停任何工作 |

### 审查轮次

| 键 | 默认值 | 含义 |
|---|---|---|
| `limits.reviews_per_round` | `2` | 一轮审查最多几次（第一次审查加上之后的复查）。某次审查通过且没有未关闭的 medium 或 high 发现时（low 只是备注，可以留着），这一轮提前结束；第 N 次审查不论结果都结束这一轮，没关的 medium 或 high 发现留在记录上并打 `open-findings` 标记，作者照常往下走，再审就开新一轮。改了之后，进行中的轮次在下一条命令按新值算：已经审满新次数、正在等作者的轮次就此结束 |

设计评审请求自带测试记录（设计 2026-12-07 第 5 节）。评审的 `rl pack` 列出被评提交上的测试记录（`rl task test` 记下的）：结果、命令、记录人和时间、输出末尾；测试作业（`--record pass|fail --attempt ATT --log <文件>`）的 `--log` 是本机读得到的文件时，`--log` 按文件系统的规则从调用者的当前目录解析成绝对路径（严格的 `os.path.realpath`：目录软链接先跟过去再处理其后的 `..`，所以 `current/../job.log` 是软链接所指目录的上一级里的文件）。路径只解析一次，记录里的 `detail` 和读取日志末尾用的是这同一个字符串；文件系统解析不了的路径（`..` 之前的目录不存在、文件不存在）按调用者写的样子保留、不做规整（从当前目录补成绝对路径，`002/missing/../job.log` 不会变成 `002/job.log`），不打开它（路径解析失败时它可能已经指向别的作业的文件），记成 `unreadable`、没有 `log_tail`，作业结果照常登记；只有空白的 `--log` 等于没有给日志（`detail` 里的 `log <绝对路径>`），记下结果的同时读一次，把当时的情形记在测试记录里：`log_state` 是 `read`（并带 `log_tail`，日志末尾）、`empty`（当时是空的）或 `unreadable`（当时读不到），pack 照此显示，之后文件怎么变都不影响；只有没有 `log_state` 的旧记录才在显示时按文件现在的末尾读，并注明“not kept when the result was recorded; read now”。这一块是评审 pack 的必留内容。记录按该轮评审保存的设计标识和测试命令分三类（请求输出和评审 pack 共用一次分类，`tasks.classify_tests`）：同一设计且同一命令、另一个设计或另一个命令、没有设计标识（旧格式的记录，不算当前设计）。评审 pass 在请求时记下它所数的测试命令（`command`）：按任务种类取，执行任务取自被评设计的同一份快照（`design_snapshot` 的语义测试，与设计标识同源，任务最近一次派发的可能是旧修订），准备任务取 `tasks.test_target` 的结果（done check，设计标识为空，即使它指定了实验：此时快照只供评审阅读，pass 不带 `design`，`research.design_id` 对准备任务也是空）；准备任务的设计标识恒为空，同一提交上改了 done check，旧命令的通过就不算这一轮的，列成 `[another command: not the one this review counts]` 的背景；等待期间改了命令，`rl review request --recheck-of` 把评审移到新命令）；没有 `command` 的旧 pass 不分命令。只有带 `attempt` 的记录才按“测试作业”解析（旧的作业记录也有），其他记录的输出原样显示，即使输出里有一行长得像作业的 `detail`。命令不合并空白：含换行的命令按 JSON 字符串显示（加引号，换行写成 `\n`），照抄即可执行；过长的在显示上限处截断并写“(+N characters; rl show T-x)”。同一设计的最新两条完整显示；它们之外的先是同一设计更早的，再是另一个设计的和没有设计标识的，每条一行并以标记开头（`[another design, E-0001@1#…]`、`[no design recorded: an older record]`），标记在任何截断之外。记录按实际被评的提交取：评审在等待期间换了提交（`--recheck-of` 把评审移到新提交），pack 显示新提交上的记录，没有就写“none”；同一提交换了设计，旧设计的记录作为带标记的背景照列。`rl review request T-x` 在这个提交没有这份设计的测试记录时只给一条警告（不拒绝），如实说明：只有别的设计的记录时写“for this design … of another design”，完全没有时写“none”；`rl task test T-x` 之后评审就能看到；有记录时，输出里列出评审将看到的那些。评审卡和科学家卡因此不再要求手抄测试的运行数、跳过数：评审核对 pack 里的记录确实跑了 manifest 的测试臂，没有记录、范围更窄或数目对不上就记一条 method 发现，严重度中级以上。

### 订阅额度

Claude Code 和 Codex 一般用订阅，有 5 小时和每周两个窗口。

| 键 | 默认值 | 含义 |
|---|---|---|
| `usage.switch_left_percent` | `10` | 某个窗口只剩这么多（百分比）或更少时，这个宿主算作额度低 |

- 读数从哪里来。Codex 自己把窗口写进会话日志（`$CODEX_HOME/sessions/*/*/*/rollout-*.jsonl` 里的 `token_count` 事件）。CLI 比较最后写入的 5 个日志各自的最后一条读数，取事件时间最新的那条。Claude Code 只把额度交给状态栏命令：CLI 启动的 Claude 会话的状态栏运行 `rl usage statusline`，它把读数存进 `$SMOOTH_RESEARCH_HOME/usage/claude.json`（读数没变时一分钟最多写一次），并显示模型和各窗口还剩多少。pi 不报告窗口。
- 超过 15 分钟的读数算过期，不让宿主算作额度低；没有读数也一样。重置时间已经过了的窗口按没用过计算。
- 只在打开会话时用：额度低的宿主上的条目排到角色列表的最后，所有角色都一样。全都在额度低的宿主上时，照样用第一个能用的。已经开着的会话不关、不换模型。

### 计算资源

`compute` 一节写实验在哪里跑：本机，以及远程主机或集群。每个资源写清楚怎样连上去、用什么启动作业、远程的工作目录，以及代码怎样过去。rl 不连接任何资源，不复制文件，也不启动作业：它只读配置，检查本地能看到的东西，打印步骤，由 agent 用 Bash、ssh、pi-env-mcp 和提交作业的 MCP 或 skill 执行。唯一的例外是 git 这一侧：对 `code: git` 的资源，`rl compute sync` 在本地推送当前分支，必要时先建 remote（见下面的“同步”）；主机上的 clone 仍然是打印出来、由 agent 执行的步骤。预算和队列限制不写在这里，写在约束文档里（第 2 节）。

协调者在超级计算机登录节点上时，设 `compute.coordinator: login`。默认的 `local` 是普通的本机工作流；`login` 不让本机 checkout 或 `jobs: shell` 的资源用于执行，登记 run 时应写 `--resource`，不写照样记下，留 `no-executor` 标记。这是明确的设置，CLI 不按机器名猜测，也不替代站点工具的 allocation 检查。

协调者已经在登录节点、代码和结果目录由计算节点共享时：

```yaml
compute:
  coordinator: login
  default: cluster
  repository: none
  tests: job
  resources:
    cluster:
      kind: remote
      connect: local
      jobs: mcp:cluster-jobs
      workspace: /shared/user/my-project
      code: archive
```

`kind: remote` 表示实验在另一个执行环境里运行；`connect: local` 表示协调者直接访问共享文件系统，不需要 SSH、上传或下载。共享目录必须在登录节点和计算节点上有相同的绝对路径；项目仓库也要在计算节点上以相同的绝对路径可见，因为作业开跑前的检查要用 git 读它。远程暂存用 `flock` 做互斥：在 Miyabi 的 `/work`（Lustre，挂载选项 `flock`）上，登录节点与计算节点之间互斥，持锁进程退出或被杀后锁立即可再取得（2026-12-01 实测）；在别的共享文件系统上用之前，先确认挂载没有 `noflock` 或 `localflock`。`tests: job` 让任务的测试也作为作业运行（见下表）。

作业 MCP 经 `connect` 访问，不另开一条连接：

- `connect: pi-env-mcp:<服务名>`：pi-env-mcp 在主机上运行作业服务器（`pi-env-mcp mcp add <服务名> --host <主机> -- <命令>`），用的是 pi-env-mcp 已有的那条连接。宿主只注册 pi-env-mcp。作业工具是那个 pi-env-mcp 服务的 `<前缀>__<工具>`，前缀是作业服务器名里字母、数字、`_` 以外的字符换成 `_`（`miyabi-pbs` → `miyabi_pbs`；在 Claude Code 里是 `mcp__miyabi-g__miyabi_pbs__job_submit`）。不要再用 `ssh … serve` 单独注册它。
- `connect: ssh`：在宿主里注册，经 ssh 在主机上启动。
- `connect: local`：在登录节点的宿主里直接注册。

启动程序、队列和账户放在宿主、pi-env-mcp 或研究项目的配置里，插件只引用服务名。一份 pi-env-mcp 配置可以服务多个研究项目：作业服务器需要项目目录时，把资源的 `workspace` 作为它的项目参数传入。

协调者在工作站、需要远程传输时，用 `coordinator: local`，资源写 `host: cluster-login`、`connect: ssh`（或 `pi-env-mcp:<服务名>`）；作业 MCP 经同一个连接访问，工作目录单独配置。

| 键 | 默认值 | 含义 |
|---|---|---|
| `compute.coordinator` | `local` | `local`：普通本机工作流。`login`：协调者在登录节点，所有工作负载（包括测试、smoke、构建和分析）通过配置的作业 MCP 或 skill；不让 checkout 和 `jobs: shell` 的资源用于执行，登记应带 `--resource`（不带照样记下，留 `no-executor` 标记）。不认识的值警告并按 `login` 处理 |
| `compute.default` | `local` | `rl compute steps` 不写资源时用的资源，也是 pack 里显示的默认资源。`rl run register` 不自动采用它：`local` 模式下可以不写 `--resource`（不记录资源），`login` 模式照样记下并留 `no-executor` 标记 |
| `compute.repository` | `none`（`rl init` 写成 `github-private`） | 项目缺 git remote 时怎么办：`github-private`：用户同意建树之后，协调者运行 `rl compute repo`，用 `gh repo create --private` 建一个仓库（以项目目录名命名）、加成 git remote 并推送当前分支；`code: git` 的资源缺 git remote 时 `rl compute sync` 也这样建。gh 不在、没登录、重名等做不成的事作为警告交给用户，研究不等它。`none` 不建，提示问用户代码放到哪里。已有的 remote 照用，不检查可见性 |
| `compute.tests` | `local` | `local`：`rl task test` 在任务的 worktree 里直接运行实验的语义测试或 prep 任务的完成检查，（交付和接受不跑测试）。`job`：这些测试作为短作业运行（`rl run register --task T-x --request-id <新 id> --purpose design-test --minutes N`，走执行器的项目再加 `--resource <资源>`；run 记下当时的测试命令、提交和实验版本），结果用 `rl task test T-x --record pass|fail --attempt <ATT>` 记下，每个作业记一次（记的是那个作业跑的命令，之后改了命令或实验版本要重跑）；接受后的补测（`merge-check`）也这样跑，登记时加 `--commit <主线提交>`。不再接受新的 `--purpose merge-test` 登记，旧项目里还没结束的照常结束。`compute.coordinator: login` 时总按 `job`，不管这里写的是什么：登录节点上不跑测试。 |
| `compute.resources` | `{local: {kind: local}}` | 资源名到设置的映射，整体替换默认值。名字以字母或数字开头，只能用字母、数字、`.`、`_`、`-`。`login` 模式下没有能用的资源时，不提供执行步骤，也不回退到本机 |
| `<资源>.kind` | 有 `host` 或 `connect: local` 时为 `remote`，否则 `local` | `local` 使用调用者的 checkout，输出到 `research/artifacts/<attempt>/`；`remote` 在别的执行环境运行一个提交的只读暂存，包括共享目录上的集群作业 |
| `<资源>.host` | 无 | ssh 或 pi-env-mcp 的连接目标；`connect: local` 不需要 |
| `<资源>.connect` | `ssh` | `ssh`、`pi-env-mcp`、`pi-env-mcp:<服务名>` 或 `local`。`local` 要求作业 MCP 或 skill 和 `code: archive`（意思是从本机的提交、不推送），不会启动本机工作负载 |
| `<资源>.jobs` | `shell` | `shell`、`mcp:<服务名>` 或 `skill:<名字>`。`coordinator: login` 和 `connect: local` 都不允许 `shell` |
| `<资源>.workspace` | 无，`remote` 必填 | 远端的绝对路径，里面有 `src/<commit>`（暂存的 worktree，旁边是标记 `.ready`/`.staging` 和占用目录 `.users/`）、`runs/<项目 id>/<attempt>/`（0.8.0 之前登记的 attempt 是 `runs/<attempt>/`），code 为 git 时还有 `repo.git`（所有暂存都靠它，不要手动删或移动）；ssh/pi-env-mcp 上显式 `code: archive` 的才有 `snapshots/<commit>/`。几个研究项目可以共用一个 workspace：attempt 的运行目录、占用名和执行器请求键都带项目 id，同一个提交的源码暂存按内容共用 |
| `<资源>.code` | `connect: local` 时 `archive`，否则 `git` | `git`：推送后由主机 fetch 到 `repo.git`，再建 detached worktree；`archive`：ssh/pi-env-mcp 上用 `git archive` 打包上传成只读快照（不含子模块，不自动删除，建议改用 `git`）。本机先把归档做完（`git archive -o`，失败就什么也不发），ssh 把归档的长度作为第一行再发归档，主机核对收到的字节数；MCP 上传的文件要有 tar 的结束标记；两种都要解开的文件数与归档所列一致、项目目录在里面，才改名发布，且先设只读再改名；已有的目录每次都拿这次的归档比一遍（名字、类型、内容、链接的值，不跟随链接）：相同且没有可写的东西才复用，不同就移到 `<快照>.incomplete.<时间>` 旁边保留并换成完整的，比较不出结果时原样保留、什么也不暂存（不信任何以前留下的标记）；取消（TERM、INT、HUP）和出错时每个发布者的临时目录和上传都删掉；本地的副本每个提交一份（`research/artifacts/snapshots/<提交>.archive.tar`，先写临时文件再改名）；`connect: local` 只支持 `archive`，从本机项目仓库直接建 detached worktree，不推送 |
| `<资源>.git_remote` | `origin` | code 为 git 时本地推送用的 remote |
| `<资源>.git_url` | 本地 `git_remote` 的 URL | code 为 git 时主机 clone 用的 URL，主机要有读权限 |
| `<资源>.notes` | 无 | 给 agent 看的说明；不能代替 `compute.coordinator` |

- 登录节点只做控制工作。编辑、研究记录、有限的检查和小的源码快照可以在登录侧进行；实验程序、测试、构建、分析都通过执行器到计算 allocation。作业 MCP 不可用时报告缺少工具，不在本地回退。插件不是 shell 沙箱，也不自己验证或创建 allocation。
- 共享目录不走网络。`rl compute steps` 打印从本机项目仓库建 detached worktree 的脚本，源码取自 attempt 登记的那个提交。结果直接从共享目录导入，manifest 里 artifact 的 `path` 用共享目录的绝对路径（相对路径按研究项目根目录解释）。
- 实验产物的删除代码（设计 2026-12-08 第 4 节）：写产物的代码在同一个提交里带着删除它们的代码，实验 manifest 的 `cleanup` 调它（字符串形式就是 `command`；映射形式有 `command`、可选的 `keep`（统计和关键日志之外还留什么、留给谁）和 `release`（有 `keep` 时：没有谁再用那些文件时放掉它们））。`rl run cleanup ATT-x [ATT-y…] [--release]` 只读，打印每个尝试的命令，在子 shell 里设好 `SR_RUN_DIR`（尝试登记时 rl 安排的运行目录；没有就提示自己设）、`SR_ATTEMPT_ID`、`SR_ARM`、`SR_SEED`，再 `cd` 到项目代码目录执行，按资源的连接方式包好（本地就是本地子 shell）；`--record --exit N [--ran ".."] [--log 文件]` 记在尝试的 `cleanups` 上（谁、何时、`command`/`release`/`other`、退出码、输出末尾）并写 `run.cleanup` 事件，退出码不是 0 的记下但不算已清理。`rl run import-result` 和 `rl run handled` 先打印清理命令再给下一步；`rl task check`、`rl show RES-x` 显示已清理的记录；交付对没记清理的尝试给警告，验收列出它们和命令，都不拒绝；设计里有 `keep` 的，路线交付和 `rl doctor` 列出还没记 `release` 的尝试；有 `cleanup` 的尝试没记清理时，它的 staged source 不列为可删。rl 自己不运行也不删除任何文件。没有 `cleanup` 的设计照旧派发，派发输出提醒一句。
- 原始实验产物的处置在派发时写清（设计 2026-12-07 第 6 节；设计里有 `cleanup` 时派发说明只写例外）：科学家在 `rl task dispatch T-x --note ..` 里写保留什么、留着做什么、实验数据记录后哪些可以删。实验执行者把所有原始产物（包括失败尝试留下的）列进结果 manifest 的 `artifacts`，每项写明本地或共享文件的绝对 `path`，或远程资源的 `uri`，按派发说明处置；说明没覆盖的文件保留原样，在交付里写明位置，没有人对这些具体文件做过决定就不删。`rl task check` 显示登记的地址和派发说明：每次派发的说明整段记在 `task.dispatched` 事件里（事件摘要不再按 500 字符截断；旧版本记下的事件可能已被截成恰好 500 字符，检查页对这样的说明写“the note may be cut here”，要求核对产物并保留原件）。产物按登记事件归属到批次：一份产物属于它登记之后、下一次派发之前的那次派发；只有一次派发且它覆盖了全部产物时，说明跟在清单后面（简明形式）；否则按事件依次列出每次的说明和时间，每条说明下面是它那一批的产物，首次派发之前登记的（科学家的试跑）和分不出批次的单列“not placed under any dispatch”，写明没有说明覆盖它们，要求核对并保留原件（后一条说明不替前一批产物说话）。从未派发而任务上留着说明的旧记录，说明照旧跟在清单后面；还没有产物时不列说明（任务卡上有最新的说明，`rl history T-x` 列出每次派发的说明）。交付待办（`task-conclusion`）只提醒检查说明没覆盖的产物，科学家只就这些文件回复（`rl question --to <scientist> --on RES-x --text ..` 提问，可用 `--ref` 一起引用其他结果；`rl reply` 回答）。科学家自己试跑的产物按 `docs/constraints.md` 自行处理，不问协调者。一次决定只覆盖它点名的文件、范围和用途；远端的额外副本、超出存储配额的部分、别人还可能要重放的文件，以及 `docs/constraints.md` 留给用户决定的事，仍交给有权决定的人（科学家，或由协调者去问用户）；授权不清时保留原件，分析照常进行。取消任务留下的文件也按此处理。
- 远程只跑暂存的提交。远程的 run 执行一个完整提交的只读暂存 `<workspace>/src/<commit>`：从 `repo.git`（共享目录上是项目仓库）建的 detached worktree，包含初始化到登记版本的子模块，文件对谁都不可写。暂存脚本在主机上执行，在 `src/.stage.lock` 下判断：已经暂存且检查通过就复用，没有标记的已有目录一律保留待查，中断留下的 `.staging` 标记由下一次暂存或删除接着做；拉取或子模块失败时脚本失败，不改用别的来源。同一个提交的 attempt 共用一份，每个在 `<src>.users/<项目 id>-<ATT>` 记下自己在用（没有 attempt 的手工暂存用 `manual-<时间>-<pid>`，脚本打印它自己的释放命令）；两个项目（各自的仓库）从同一个提交开始时用同一份，暂存按内容判断（提交、干净、只读），不看是哪个仓库登记的；前提是两边的 git 配置会把这个提交检出成同样的文件：配置了不同的 smudge/clean filter 的两个仓库不要共用一个 workspace；最后一个用完删除时，忘掉它自己的仓库里和创建这个暂存的仓库里（记在 `<src>.repo` 里）指向这个路径的那条登记，锁定的登记不动；暂存时不忘掉任何登记（路径暂时看不到时，别的作业还在用它）；作业包装在启动程序前再检查一次，不通过就以非零退出、不运行；作业结束时 `trap` 删掉自己的占用。启动步骤设 `PYTHONDONTWRITEBYTECODE=1`，Python 环境放在暂存之外。
- 删除暂存。记录里一个暂存的 attempt 都已结束并处置（结果导入、测试记下或 `rl run handled`）之后，`rl run import-result`、对已结束 attempt 的 `rl run handled` 和 `rl task test --record` 打印删除脚本：在执行时、锁下判断，还有占用就保留，否则按 inode 认定是 rl 建的目录，移到旁边、`chmod -R u+w`、清空，只忘掉 git 里指向这个路径的那一条登记（不用普通的 `git worktree prune`：它会删掉暂时不在原位的别的登记；带子模块的 worktree `git worktree remove` 也会拒绝）。取不到 `flock` 时脚本在动手前停下、什么也不删；一个地点的几个暂存放在一个脚本里，各自在自己的子 shell 里按原有的失败行为运行，其中一个失败就说明并接着做下一个，整组以非零退出。打印过的旧脚本过后再执行也安全。`rl compute steps --cleanup [<资源>]`（只读）列出记录里所有暂存，对可删的给出脚本和被硬杀的作业留下的占用的释放命令（确认作业已不在再执行）。显式 archive 的快照和旧 attempt 的快照没有占用记录，只打印路径和 `rm` 命令。`rl status` 列出 “staged sources no attempt uses”。
- 共享目录上的测试作业（`compute.tests: job`）：被测提交就是任务 worktree 的 HEAD 时，作业直接在任务 worktree 里跑（layout `task-worktree`）。包装在开始和结束各检查一次 HEAD 和未提交的修改，写 `<run_dir>/source_check.start` 和 `.end`；`rl task test --record` 读这两个文件记进测试条目：都 `ok` 为 `ok`，有 `mismatch` 时照常记下但不计入任何提交，读不到为 `unverified`（计入，留标记 `source-unverified`，文件出现后再执行同一命令补上）。只抽查两个时刻；需要隔离、或被测提交不是 HEAD 时，按暂存 worktree 跑。
- 作业的结束。各种运行步骤都让作业结束时（不论怎么结束）先在执行处写完整的观察 `<run_dir>/end.observation.json`（`attempt_id`、`record_id = end-<ATT>`、来源、实际结束时间、`ended`、结果；调度器的 TERM、INT、HUP 也算，只有硬杀写不了；信号要发给作业的全部进程，调度器取消作业时就是这样，只发给包装本身的要等程序结束才处理），程序在记下的项目目录里启动（本机 checkout 先确认它的 HEAD 是登记的提交，不是就不跑、记为失败；已跟踪文件改过的照样跑，但源码校验说不符，测试结果不算任何提交，导入的结果记一条 `source` 不符、不可用作证据。实验只在开始时校验（只数已跟踪的文件，子模块里已跟踪的也算，运行写在子模块里的日志不算），测试作业开始与结束各校验一次，并把没有提交的文件也算上，包括没有检出的子模块的空文件夹里放的文件），能运行 rl 的地方接着 `rl run record --observation @<文件>`（不带会话身份记，提交者因此收到通知），只在库忙（`error[LOCKED]`）时重试三次，打印 rl 的回答，没记下时打印补记命令；文件写不成（磁盘满）时打印按结果手动记录的命令；远程没有 rl 时文件随结果取回，由 agent 在本机送达。同一个文件重放只记一次。
- `rl compute [show] [--commit <sha>]` 列出各资源和本地检查：`ssh` 在不在 PATH 上、git remote 在不在，加 `--commit` 时还看这个提交是否已经推送（按最后一次 push 或 fetch，不访问网络）。pi-env-mcp、MCP 服务和 skill 是 agent 的工具，由 agent 自己检查。
- `rl compute steps [<资源>] [--attempt ATT] [--commit <sha>]` 给出一次运行的全部步骤。带 `--attempt` 时用 attempt 记录的资源和它 RunSpec 里的提交；不带时用 `--commit`，再不带就用 checkout 的 HEAD。步骤依次是：推送分支（code 为 git），在主机上 fetch 并取出那个提交（code 为 archive 时是打包、传输、解开），启动方式和要设的环境变量（`SR_ATTEMPT_ID`、`SR_SPEC_DIGEST`），以及取回 `manifest.json` 和 `rl run import-result`。
- `rl run register ... --resource <名字>` 把资源的设置和计划中的位置（`layout`：`checkout`、`worktree`、`task-worktree` 或 `snapshot`，代码所在 `source`，`runs/<attempt>/`）记到 attempt 上。名字不在配置里时报 NOT_FOUND。之后 `rl compute steps --attempt` 按记下的位置给步骤；资源改名或删掉了也照记下的值打印，并说明。
- 作业结束。执行器的完成通知配置成命令投递，在项目里运行 `rl run ended`（通知的 JSON 从标准输入读）：CLI 按绑定在 attempt 上的作业号找到 attempt，按每个作业自己的状态行记下结束；还在运行或状态未知的作业不记。提交者随后得到一条 `job-ended` 事项，`rl run ended` 当场通知它的会话（见“交接和通知”）。作业超过预计结束时间还没有结束记录时，提交者得到一条 `job-overdue` 事项（观察者在跑时补送给它），去执行器那里核对。
- 项目的 GitHub 仓库。`rl compute repo` 由协调者在用户同意建树之后运行一次（`rl tree receive` 的输出和协调者的 pack 里写着，`compute.repository` 是 `github-private` 时；它的结果记一条 `compute.repository` 事件，有这条事件就不再提醒）：本地 remote 已经有（`git_remote`，没有 `code: git` 的资源时是 `origin`）就不动；没有，而项目自己是一个有提交的 git 仓库（不是更大仓库里的一个目录）、没有写 `git_url`，就用 `gh repo create <项目目录名> --private --source <项目> --remote <remote>` 建仓库，再用 `git push -u` 推送当前分支。做不成的（`gh` 不在 PATH 上、没有登录、重名、还没有提交、项目在更大的仓库里、写了 `git_url`）作为警告输出，退出码照样是 0：协调者把它告诉用户，由用户自己处理（装 gh 并 `gh auth login` 后再运行 `rl compute repo`，或自己建一个仓库、`git remote add origin <URL>`），研究不等它。`compute.repository: none` 不建。
- 同步（code 为 git）。`rl compute sync [<资源>]` 由协调者在仓库建好之后运行（`rl resume` 不运行它），researcher 在远程运行前用它推送自己的任务分支。对每个 `code: git` 的资源用到的 git remote：
  1. remote 不存在、`compute.repository` 是 `github-private`、项目自己就是一个 git 仓库（不是更大仓库里的一个目录）、也没有写 `git_url` 时，用 `gh repo create <项目目录名> --private --source <项目> --remote <git_remote>` 建仓库，记一条 `compute.repository` 事件。gh 不在、没有登录或重名时说明原因和手工的做法。
  2. 用 `git push`（没有 upstream 时加 `-u`）推送当前分支，记一条 `compute.push` 事件。不强推；失败时说明原因。还没有提交、HEAD 是 detached 时只说明，不推送。没有提交的修改不会过去，它也会提醒。
  3. 给每个资源打印一个脚本：在 `<workspace>/repo.git` bare clone 仓库（已经有就 fetch），并检查主机上有刚推送的提交。agent 要立刻用这个资源的连接执行它，这样主机读不了仓库（要在主机上 `gh auth login`，或者配 deploy key）在第一次运行之前就能发现。
  没有 `code: git` 的远程资源时，什么都不做。
- Python 环境。所有资源共用一份提交的 `pyproject.toml` 和 `uv.lock`（CPU、CUDA 等版本写成互斥的 extras，各个 extra 用同一个版本），只在本地改和 lock；主机上从快照建环境，放在快照外、按 lock 区分，用 `rl run register ... --param environment="..."` 记下来。详见 skill 的 `references/workflow.md`（Python environments）。

## 2. 约束文档 `docs/constraints.md`

建树时由建树者按计划起草（`research/tree-draft/constraints.md`），和假设树一起给用户看、一起批准；`rl tree record` 把它写进 `docs/constraints.md`，并和树一起封存在那条路线决定上。之后要改，用户直接编辑这个文件。它有四项：

- 研究目标和结论范围；
- 允许的数据，以及哪些计算资源可以用于什么（资源本身写在 `smooth-research.yaml` 的 `compute`）；
- 资源上限：单位（GPU·h、MIG·h、node·h），项目总预算（或“暂不设总预算”），哪些资源计入档位、哪些只记账（例如本机 GPU），以及每档一行的档位上限，例如：

  ```markdown
  ## Resource ceiling
  No total budget yet. Miyabi node·h count; the local L4 is only recorded.
  - low: up to 10 node·h
  - mid: up to 100 node·h
  - high: to be decided by the user
  ```

  `rl` 只读这一节里以 `low`、`mid`、`high`（或 低、中、高）开头的行（列表或表格行都行），用来检查草稿的档位，并作为假设任务默认的 envelope。数值由项目自己定，插件里不写死；写不出数值的档（如上面的 high）就不会被当成上限，用到时要给 `--envelope`；
- 需要用户先决定的动作。

它写的是只有用户能改的东西。计划里没写的，草稿里写“待用户定”，并列进要问用户的事；所有角色都遵守它；它不允许的事作为决定请求交给用户。CLI 除档位行以外不解析它，也不执行它：资源预算、可用的队列和各资源的使用范围只写在这里。协调者的 pack 附上它的前 25 行。科学家新加的假设，它的档位加上已用量（`rl status` 的 compute used 一节，按阶段列出；研究页上也有各假设任务的花费）和其他已分配的档位会超出这里的项目总预算时，协调者先问用户再放行；超没超出由协调者判断。

## 3. 环境变量

| 变量 | 含义 |
|---|---|
| `SMOOTH_RESEARCH_PROJECT` | 项目目录。查找顺序：先看 `--project`，再看这个变量，最后从当前目录往上找 `smooth-research.yaml`（在任务的 worktree 里时，找主 checkout 里的项目）。rl 打开会话时给它的 tab 设它 |
| `SMOOTH_RESEARCH_SESSION` | 调用者是哪个会话（如 `scientist-H1`）。rl 打开会话时给它的 tab 设它；命令以这个会话的身份记录。任何会话都可以执行任何命令，谁执行的记在事件里，不留标记；没有会话身份时，会写记录的命令拒绝（记不下是谁做的）。pane 外用 `--as <名字>` 指定 |
| `SMOOTH_RESEARCH_CHECKOUT` | 会话的工作目录不是项目根目录时（任务的 worktree），rl 打开会话时设成它。代码路径、测试和提交都按这个 checkout 读；研究记录仍写进主项目的 `research/`。当前目录在本项目的某个 worktree 里时，以当前目录为准，这个变量只作后备（`--brief` 等相对路径也这样解析） |
| `SMOOTH_RESEARCH_HOME` | 插件自己的 CLI 环境的位置（项目外的命令和还没有自己环境的项目用它，见第 6 节）。设了 `XDG_DATA_HOME` 时默认为 `$XDG_DATA_HOME/smooth-research`，否则为 `~/.local/share/smooth-research`。这里有 `env-<build-id>`，Claude 的额度读数存在 `usage/claude.json` |
| `SMOOTH_RESEARCH_RL` | `bin/rl` 启动器把它设成自己的绝对路径，让 hook 提示、观察者和会话调用同一个 CLI。一般不用手动设 |
| `SMOOTH_RESEARCH_BUILD` | `bin/rl` 启动器设成插件的 build id（源码里运行时没有，按 `dev` 计算），形式是 `<源码摘要>-<构建摘要>`。`rl upgrade` 把它记为项目最后用的 build 并显示。一般不用手动设 |
| `HERDR_ENV`、`HERDR_WORKSPACE_ID` | herdr 设置，CLI 只读。打开会话、往 pane 里送通知和观察者要求 `HERDR_ENV=1`；没有时命令照样记录，报告没送到的通知，`rl session open <名字> --print` 打印手动启动的命令。新的 tab 建在 `HERDR_WORKSPACE_ID` 指的 workspace 里 |
| `CODEX_HOME` | 默认 `~/.codex`。CLI 从其中的 `sessions/` 读 Codex 的订阅额度 |

## 4. 命令行选项

`rl --help` 列出全部命令，`rl <命令> --help` 列出全部参数。这里只写和配置、会话、环境有关的部分。

- 全局选项：`--project`、`--json`（输出完整 JSON）、`--as <会话名>`（以这个会话的身份运行，默认取 `SMOOTH_RESEARCH_SESSION`）、`--read-only`。`--project`、`--json` 和 `--as` 也可以写在子命令后面。出错时在标准错误上打印 `error[代码]: ...`，退出码 1；冲突和过期的修订（CONFLICT、STALE_REVISION）退出码 3；命令行参数解析不过（argparse，例如 `--param` 不是 `名字=值`）退出码 2，什么都不会开始。
- 只读：`rl --read-only <命令>` 什么都不改：不升级旧格式的记录，不更新项目的 Python 环境（启动器不跑 uv add，用现有的 `.venv`，没有时用插件自己的环境），不写记录、文件和缓存。会写东西的命令直接拒绝（READ_ONLY）。能用的有 `status`、`session list`、`show`、`history`、`tree`（`tree prompt`、`tree check`）、`doctor`、`inbox`、`pack`、`refs`、`usage`、`compute`（`show`、`steps`，包括 `--cleanup`）、`hypothesis list`、`task list` 和 `run show`；拒绝的提示里的清单就是 `cli.READ_ONLY` 这张表。
- `rl init [--dir <目录>] [--python 3.13]`：只准备环境和配置，不建记录。顺序是：
  1. 在项目目录运行 `uv init . --no-workspace --python=<版本> --name <目录名>`：写 `pyproject.toml`、`.python-version` 和 `src/<包名>/__init__.py`；项目不在任何 git 仓库里时 uv 还会 `git init`。已经有 `pyproject.toml` 时跳过。`--no-workspace` 让放在别的 uv 项目里面的研究项目保持独立。
  2. `uv add` rl 的依赖（取自插件的 `pyproject.toml`）：写进项目的 `pyproject.toml` 和 `uv.lock`，并建好 `.venv`。`.gitignore` 不存在时 rl 写 uv 的那一份，已有时在后面加 `.venv`。
  3. 用项目的 `.venv/bin/python` 写默认的 `smooth-research.yaml`（已有就不动），并列出各角色的模型、`models.tree` 和 compute，请用户看过再 `rl start`。

  前两步在 `bin/rl` 启动器里用 shell 完成。`--python` 低于 rl 要求的版本（3.13）时拒绝。uv 失败时 init 停下。
- `rl start --plan <计划.md> [--prompt "<给建树者的要求>"] [--title ..] [--no-exec]`：用户确认配置后在终端里运行（设计 2026-11-28，`--prompt` 见设计 2026-11-29）。生成目录和数据库，把计划（一个 Markdown 文件）复制成 `docs/plan.md` 并封存；`--prompt` 把用户的要求原话记进建树请求，协调者打开建树者时交给它（空字符串拒绝；已经开始过的项目也可以再加）；不是 git 仓库时先 `git init`，然后 `git add -A` 提交项目目录里的全部内容（`.gitignore` 照常生效）：任务分支从主线建。提交失败只报告，后面照做。然后和 `rl resume` 一样打开协调者和观察者：在 herdr 里，协调者开在自己的 tab 并切到前面；不在 herdr 里、又是在终端里运行时，协调者就在这个终端里运行（exec，会话记录里记下主机和进程号，靠它判断协调者还在不在；新事项由它的 hook 送达），观察者不启动；不是终端（例如在 agent 的命令工具里）或带 `--no-exec` 时，只打印启动协调者的命令。已经开始过的项目再运行，等于 `rl resume`；给的计划和已封存的不同时拒绝。新项目没带 `--plan` 时拒绝。
- `rl setup [--link]`：重建插件自己的 CLI 环境；`--link` 只写 `~/.local/bin/rl`（`SMOOTH_RESEARCH_BIN` 可改目录）：一个小脚本，每次调用时找已安装的插件（先 Claude Code 的，再最新的 Codex 的）运行它的 `bin/rl`，插件升级后不用重写。那里已有别的 `rl` 时不覆盖。
- `rl resume`：一次性操作，随时可以再跑：先替换跟不上项目 rl 的观察者、把旧合并测试作业的候选分支对回记录（中断了的验收是接受者的待办，`rl task accept T-x` 完成它），再打开协调者的 pane（没打开时），然后打开所有有待办却没开着会话的会话，启动观察者（没在运行时），最后打印状态。没有 herdr 时只做第一步，并提示 `rl session open <名字> --print`。
- `rl status`：只打印状态，不启动任何东西：观察者在不在跑（只作信息）、正在进行的工作、可排的路线、等用户的事、“没按流程做的事”（标记）、有事却没开会话的、工作已结束但还开着的会话、停在对话框的会话。标记按原因合并（设计 2026-12-07 第 7 节）：代码和正文都相同的标记合成一行，写明条数、涉及的记录（编号压成区间，例如 `RUN-0119..0130, 0132..0300`）和一个 `rl show` 例子；正文不同就另起一行（只有一条的照旧显示是谁、什么时候记的）；已经解决的标记只计数，列在“settled later”下；最多列最近的 20 组。标记很稀疏时终端行只列前面的成员并写“(+N more)”和“rl --json status lists every record of the group”；`rl --json status` 的 `flag_groups` 完整返回每组的成员（`records`，另有压成区间的 `ranges`），`flags_settled_later` 是已结清的记录。记录上的标记、`rl show`、历史和快照都不变。
- `rl session open|close|list [<名字>] [--print] [--expect S-x | --force]` 见第 1 节“会话”。
- 持有人用 `rl task block T-x --waits-on RQ-y|T-y --note "等什么"` 暂停派发工作。目标结束后，待办恢复显示评审要求或下一步。用 `rl task block T-x --clear-wait` 提前撤销，已记录的任务依赖仍保留。
- `rl tree [prompt|check|record]`：不带子命令时打印假设树；其余见第 1 节“假设树”。
- `rl watch [run|once|start]`：见第 1 节“观察者”。
- `rl task accept T-x`：只合并，不跑测试，没有 `--force`；中断在合并之后的接受（`acceptance-unfinished` 待办）重跑这条命令完成。
- `rl agent dialog <名字>`、`rl agent answer <名字> <选项> --reason ..`：见第 1 节“对话框”。
- `rl usage statusline`：Claude Code 的状态栏命令，从标准输入读状态栏的 JSON，任何输入都不会让它失败。
- `rl compute [show|steps|sync|repo] [<资源>] [--commit <sha>] [--attempt ATT]`、`rl run register ... --resource <资源>`、`rl run ended`：见第 1 节“计算资源”。
- `rl upgrade [--note ..] [--move <旧> <新>] [--use-this]`：见第 6 节。
- `<plugin>/bin/rl setup`：由启动器自己处理，不经过 Python 的 CLI。重建插件自己的环境，在项目里还更新项目的环境（见第 6 节）。

## 5. 写死的常量（不能配置）

| 常量 | 值 | 含义 |
|---|---|---|
| `LOCK_TIMEOUT_S` | 60 秒 | 读写等锁的上限，超时报 LOCKED（`store.py`） |
| `BUDGETS`、`CAPS`、`cards.LIMITS` | 正文预算：协调者 6000、scientist 12000、researcher 7000、reviewer 6000、advisor 6000、建树者 12000 个字符；整包上限 = 角色卡长度上限（协调者 3050、scientist 4500、researcher 3150、reviewer 3300、建树者 2450、advisor 2000，公共段 ≤ 900，都含公共段）加正文预算 | `rl pack` 按整包计量（头部和角色卡也算，卡缩短省下的字数不挪给正文）。每个块分三级：必留（不裁）、有用、可省，先裁可省的，再裁有用的，同一级内从最大块的最旧行裁起；裁掉的写成“(cut N lines: H-0003..H-0009 H-0014 …; rl tree)”：一个格式化函数（`pack.Named`）同时用于说明本身和 `_fit` 算的说明长度，说明里点名每一个被裁行的完整编号，同一前缀的连续编号合成区间（`RES-0001..RES-0018`），编号还多时点名前 10 项并写“+N more”；medium 和 high 的发现排在前面并带严重度（`RV-0001#F4(high)`），编号保留 `@修订号`（`DOC-0004@1`）。折叠时没有短形式的行（短形式为 None）算被裁的行，计入数目，说明写取回命令；短形式为空串的行（它的内容已在相邻行的短形式里）无声合并，不算被裁。必留的可折块把最重要的条目放在前面，折叠从末尾裁起（`from_end`，最后才轮到最重要的）：本设计的测试记录（最新的在前，一条记录缩成一行，结果和输出末尾在一起，最新的一条最后才被折掉）、本轮、早轮和研究员包的必留发现（high 在前）、结论评审的设计（被引的在前）、任务卡的目标行。设计评审的阶段门槛是一个必留可折块：每个阶段一行（编号、截短的门槛），有前序判定的再带一行，“没有前序判定”的多个阶段合成一行写出阶段名。每一段单独构建（阶段、评审的 brief、测试记录、门槛、早轮发现各是自己的块），出错的只剩一行（错误和取回命令），其余照常输出。必留的块超出预算时（`_fit` 一遍完成，不逐行重排版）：先把必留行缩短（记录编号在前，长标题缩到几十个字符，收件箱的条目缩成一行），再把多出来的必留行折成“(cut N lines: 编号…; 取回命令)”；卡片、`--at`、设计提交这类小块不动。假设任务卡的头（任务、约束、命令）不折叠，各目标（陈述、范围、层级、来源、旗标）是自己的必留可折块，各行先缩成短形式、实在放不下再折，取回命令是 `rl show H-a|H-b|H-c…`；结论评审材料里的实验行是自己的必留可折块，排序是：草案引用的每条证据一行（沿证据的 `from_result`/`from_attempt` 找到运行，行里写证据编号、运行编号、运行保存的 `spec.design` 里的实验、修订和设计提交，以及该设计封存时的问题；任务之后重新派发成了别的修订，证据仍配它跑时的那一版）；然后是没有证据引用的设计：任务其他已封存的，最后是尚未派发的（写成“design (not dispatched)”，不叫 sealed design）；取回命令是这些设计所在任务的 `rl show T-x`。问题文字取自新运行在 `spec.design.question` 里保存的封存时的问题（可选字段）；更早的运行没有它，只从实验、修订和设计提交都匹配的副本取（任务的封存设计、带设计提交的评审快照、设计提交一致的现行实验）：同一修订内封存前改过问题，封存前的评审快照没有设计提交，不会匹配，找不到时写“cannot be confirmed: read the design at the commit above”；测试输出行的短形式留最后约 80 个字符（测试程序的汇总在末尾），不再删掉。字段里的列表（保护路径、实验臂、seed、失效依据的原因）在条目边界处截断并写“+N more”和指向实际所指版本的命令：研究员指向任务的封存设计（`rl show T-x`），设计评审指向该轮的 pass 快照（`rl show RV-x`），结论评审指向该 D；失效的证据先保留每条的编号，再分配原因正文的篇幅。早轮留下的发现、本轮的未结发现（`THIS_KEPT`）和研究员包里的未结发现（`FINDINGS_KEPT`）都按同一个严重度顺序（`_by_severity`：high、medium、其余）占必留名额，名额之外的有用部分从低严重度的一端裁起（`from_end`）；没占到名额的 medium 或 high 在裁剪说明里排在前面，带着严重度和完整编号（`RV-0001#F4(high)`）。设计 brief 块的取回命令是该轮 pass 快照里的 `brief_ref`（`rl show DOC-0004@1`），不是同一路径的最新版本。裁剪说明里的编号是完整的记录编号（`ATT-0005-1`），尝试的取回命令是带真实任务号的 `rl run show T-x`。inbox 段前 6 条完整显示（tree-approval 排在最前，编号仍是 `rl inbox --item N` 的），其余每条一行并指向 `rl inbox`（`pack.py`、`cards.py`） |
| `NOTE_CHARS` | 300 字符 | 任务说明、引用附注等短文字的建议长度。更长的照样记下，留一个 `long-note` 标记，通知和待办里只显示前 300 个字符；长的推理写进文档（`tasks.py`） |
| `STALE_AFTER_H` | 6 小时 | 未结束的 attempt 超过这么久没有新观测，显示时加 “stale?” 提示（`runs.py`） |
| `STALE_MINUTES` | 15 分钟 | 比这更旧的额度读数算过期，不让宿主算作额度低（`usage.py`） |
| 启动等待 | 90 秒 | 打开会话时等 agent 启动、回答信任问题的上限（`launch.py`） |
| `SHOWN` | 4 条 | 一次往 pane 里打、或由 hook 交给会话的事项条数，多的写 “+N more: rl inbox”（`sessions.py`、`hooks.py`） |

## 6. 插件升级

插件升级不会让进行中的研究停下来，只有一个例外：2026-11 重新设计之前建的项目。

- 项目的环境。研究项目里的 `rl` 命令都在项目自己的 `.venv` 上运行：代码来自插件（`src/`，不装进项目），依赖（`latticedb`、`pyyaml`）是项目 `uv.lock` 锁定的版本。任务 worktree 里的命令也找到主 checkout 的项目，用它的 `.venv`。插件升级后 rl 的依赖变了时，项目里第一条命令先 `uv add` 新的依赖（几个命令同时来时只做一次），并提示提交 `pyproject.toml` 和 `uv.lock`；会话开始的 hook 在后台做，不等它。删掉 `.venv` 也没关系，下一条命令会重建。
- 插件自己的环境。每个插件 build 一个（`$SMOOTH_RESEARCH_HOME/env-<build>`），只给研究项目以外的命令和还没有自己环境的项目用。会话开始的 hook 在后台开始构建，第一条要用它的命令等它构建完；几个会话同时启动时只构建一次。`<plugin>/bin/rl setup` 强制重建它，在项目里还更新项目的环境。需要 uv。
- 记录格式 5 以前的项目不打开。2026-11 重新设计之前建的项目（记录格式低于 5）打开时报 UNSUPPORTED：用建它的插件版本继续，或者从它的计划新建一个项目（`rl init`，再 `rl start --plan <计划>`），旧记录不带过来。
- 之后的格式自动升级。新版本的 CLI 第一次打开记录格式较旧（5 或以上）的项目时，在写锁下先把数据库文件复制到 `research/state/backups/schema-<旧格式>-<时间>/`，再在一个事务里运行旧格式到当前格式之间的全部迁移（`upgrade.MIGRATIONS`），记一条 `project.upgrade` 事件。迁移只补充和填写，不删除记录，不改记录下来的事实，不碰封存的文档。`--read-only` 遇到较旧的格式时拒绝（READ_ONLY），不升级。现在的格式是 12：5 → 6 的迁移去掉并行上限和阶段的科学家上限，把升级了的或已审过两次的审核轮次和等顾问裁决的单子改为结束，补上批准的选项（approve 或 change）和空的标记字段；拆树任务、树审核和复合假设留着，照读（设计 2026-11-27 第 9 章）。6 → 7：验收只合并，标记写明它说的是什么，后来轮次关掉的发现照记。7 → 8（设计 2026-11-30 bugfix 010–012）：attempt 记下预计时长（`minutes`）、开始运行的时刻（`started_at`，从第一条被采用的 running 观察补）和对结束的处置（`disposed_at`、`disposed_of`，按记录能说明的补），资源位置写明 `layout` 与 `source`（旧的远程 attempt 是 `snapshot`，本机的是 `checkout`）。8 → 9（设计 2026-12-01）：记录库换成 LatticeDB 0.18（存储格式的切换见下面 0.8.0 的升级说明）；项目得到随机的 `project_id`（新建的项目还记 `branch_prefix`，分支与 worktree 名由它带上项目 ID；旧项目没有，名字不变）；新字段 `Session.needs_decision_id`、`Attempt.namespace`、`Task.deliveries`，旧记录里没有，照旧规则读，不回填历史。 9 → 10：任务可明确记录派发等待，旧任务默认无等待。10 → 11（设计 2026-12-03 的 020–040 修复）：新字段 `Decision.tree_handoff`（建树批准的交接：批准、请求、约束、建树者会话，以及协调者接手的时刻）、`Session.prompt_deliveries`（尚未确认送达的首条提示）、`Session.tree_close_retry` 与 `Session.tree_closing_until`（建树者会话关闭的重试）；迁移不填任何旧记录，旧记录里没有这些字段，照旧规则读。旧树没有交接记录，所以没有 tree-approval 待办，协调者用 `rl tree receive D-x` 显式接手（它按该决定上已批准的请求补记交接，不替旧树推出会话实例）。11 → 12（设计 2026-12-07 顾问与直接改树）：新字段 `Ticket.routes`（咨询指名的路线）和评审种类 `plan`（科学家为自己的路线、凭证据想出的 stage 所做的评审，对象是路线决定的草稿）；迁移不填任何旧记录：旧咨询没有 `routes`，照旧规则读（不指名路线的咨询），旧评审的种类不变。已有启动器的项目通过新插件的 `<plugin>/bin/rl upgrade --use-this` 升级。迁移提交前即更换启动器，中断后由新启动器接着完成。
- 更新的项目只读。项目由更新的插件写过（记录格式比 CLI 新）时，CLI 照常读取，但拒绝写入（UNSUPPORTED），提示更新插件。
- `rl upgrade` 显示项目的记录格式和插件 build、Python 环境、最近的升级和调整、配置警告、找不到的文档和记录问题，补建新布局要的目录，并说明 agent 可以自己调整什么；运行后记下当前 build。`--note "<改了什么>"` 记下 agent 手工做的调整（`project.adjusted` 事件）。`--move <旧> <新>` 移动文件或目录，并在同一个事务里改写记录里的路径；事务失败时文件移回原处。数据库和封存对象（`research/state/`、`research/documents/`）不能移动。
- agent 自己调整旧资产，不用问用户：可以改配置文件、只是格式变了的约束文档措辞、旧布局里的文件位置、任务工作目录里未封存的草稿、worktree 和分支，也可以用 `rl` 命令补上新版本需要的记录。只有会改变研究目标、结论范围、数据或预算的调整才问用户。记录下来的事实（观测、结果、证据、决定、审查）和封存的文档不改：新版本要求另一种形式时，新增一条引用旧记录的记录或修订。改完用 `rl upgrade --note` 记下来并提交。
- 一个项目只跑一份 rl：`research/state/rl` 写着项目选定的插件 `bin/rl`。`rl start` 写成启动项目的那份，`<plugin>/bin/rl upgrade --use-this` 改成执行它的那份（插件更新后、或在 dist 和安装版之间切换时用）；没有可用的选择时，第一个写记录的命令写成自己。每个 `bin/rl`、hook 和 `~/.local/bin/rl` 在做任何事之前都转到选定的那份（同一源码的两份构建不转）；`rl start`、`rl upgrade --use-this`、`init` 和 `setup` 不转。`rl status` 显示项目用的 rl 和观察者跑的代码。
- 0.7.0（记录格式 8）的升级说明：旧的验收流程在 `<项目>-worktrees/` 下为合并建过临时 checkout（`sr-accept-*/co`），验收中断时会留下来；新流程不再建它，也不自动删。旧项目的 `git worktree list` 里还有 `*/sr-accept-*/co` 时，先确认没有正在进行的验收（`rl status` 里没有合并中的任务）、目录里没有要保留的东西，再 `git worktree remove --force <路径>`；必要时删掉目录再 `git worktree prune`。远程 workspace 里旧的 `snapshots/<commit>/` 由旧 attempt 记着，`rl compute steps --cleanup` 列出它们的路径和删除命令，确认没有作业在用之后再删。
- 0.8.0（记录格式 9：记录库换成 LatticeDB 0.18，存储格式与 0.15 不能互相打开）的升级说明：
  1. **切换是单向的。** 有 pin、所指构建还在的项目，由你选时机，用新插件的 `<plugin>/bin/rl upgrade --use-this`；没有 pin 的项目（最后由 0.6.0 之前的插件写过）在新插件的第一条命令就切换，所以先把这类项目所有会话的插件升级，再在其上运行新插件。切换在写锁内按顺序做：核对已加载的引擎精确等于本构建锁定的版本；先写切换记录 `research/state/switch.json`（意图：它写明备份要去的目录，所以被杀后重来沿用同一个位置）；备份（整组库文件，主文件与 WAL；原来的 pin、它所指构建的 id、最后一个用过这个项目的插件构建的 id（`last_build`）和它的不可变入口（`pin_entry`，见下面的回退）；项目的 `pyproject.toml` 与 `uv.lock`）到 `research/state/backups/schema-8-<时间>-<pid>/`，写完 `backup.json` 才算完整；把 pin 改成本构建；迁移到 9 并记 `project.upgrade` 事件（写明备份位置、原 pin）；最后写格式标记 `research/state/rl-format`（内容 2；没有这个文件算 1）并删掉切换记录。每一步被杀之后，下一条命令接着做，沿用同一份备份与原 pin，不重复备份；输出和事件都写明备份在哪里。
  2. **切换后各类会话。** 0.8.0 及以后的会话、hook、命令转发到 pin，pin 低于格式标记时在自己的构建上运行，下一条写命令把 pin 修好（记一条 `project.rl`）。0.6.0、0.7.0 的会话、hook、命令转发到 pin，照常工作。它们的 `rl start`/`init`/`setup` 不转发，旧代码打不开新库，命令失败、不改记录（`setup` 可能把项目环境降回 0.15，新 rl 会再装回来）：切换时不要同时用旧插件运行这些命令，切换后只用新插件执行。0.6.0 之前的插件没有转发，它们的命令打不开库，并会把项目环境改回 0.15（新 rl 再改回来），这个限制改不了，由你决定何时切换。旧观察者下一拍打开库失败后退出，`rl resume` 按 pin 开新的；交接在观察者不在时照样通知。
  3. **适用条件。** 切换前，pin 指向旧构建的项目，`.venv` 里实际加载的引擎要与旧构建配套（0.15）：不要把它的 `uv.lock` 换成含 0.18.1 的版本再 `uv sync`，也不要设 `LATTICE_LIB_PATH`；光看 `uv.lock`、依赖戳或包名不足以确定实际引擎，已发布的旧启动器只看依赖戳，不配套时会在 0.18.1 上无备份地写库，新版本补不了。直接运行包里的控制台脚本 `rl`/`smooth-research`（不经 `bin/rl`）遇到需要切换的项目时，在写库之前停下，说用哪个插件的 `bin/rl` 执行 `rl upgrade --use-this`；不需要切换的命令照常。
  4. **回退**是回到备份那一刻的时间点，不是无损撤销：切换后新写的记录和计数器会回到备份时的状态，而作业结束文件、git 主线、外部产物使用的 ID 可能已经向前走了。所以只适用于切换失败，或切换后还没有新记录的情形；已有新记录时优先向前修复，用户仍要回退时先比较两边的最后一条事件 id，列出备份之后的事件。步骤：(1) 停掉会话与观察者；(2) 把升级后的库整组、`research/state/switch.json`（有的话：它是一次没做完的切换的记录，放弃升级就把它移开，否则启动器会照它接着升）、以及升级后的 `pyproject.toml` 与 `uv.lock`（里面可能有你切换之后写的设置）移到旁边保留，不覆盖；(3) 把备份目录里的库文件整组复制回 `research/state/`；(4) 恢复 pin：写成备份里的 `pin_entry`（最后一个用过这个项目的构建在 `dist/.builds/<宿主>-<id>/…/bin/rl` 的不可变入口，`rl upgrade` 的事件和备份里都写着；旧布局的 pin 的路径现在经链接通向新构建，直接写回会被再次升级）；没有 `pin_entry` 时用备份里的原 pin，但要先确认它指向的是旧构建（它的 `.build-id` 等于 `last_build`）；原来没有 pin 的：删掉 pin 文件只适用于以后只用旧插件的情形；这台机器上还装着新插件时，它的入口会在没有 pin 的项目里第一条命令就再升一次，所以要给回退后的库选一个核验过能打开旧格式的旧插件入口，把它的 `bin/rl` 路径写进 pin 文件（旧插件有 `upgrade --use-this` 就用它；0.5.0 这类没有的，直接写路径，新插件的入口会转发过去）；再删掉格式标记 `research/state/rl-format`；(5) 恢复项目环境：把备份里的 `pyproject.toml` 与 `uv.lock` 放回；备份记为“不存在”的就删掉它们，也不要运行 `uv sync`（旧插件自己的环境就能打开项目，项目里没有环境文件时 `uv sync` 会去动上一级的 uv 项目）；有的才运行 `uv sync`，并用 `latticedb.version()` 核对是 0.15（不用 `git restore`，以免覆盖你之后的依赖修改）；原 pin 所指的构建已经不在时，按备份里的构建 id，或源码路径与 HEAD 重新取得，取不回来就如实说明，改用一个已核实能打开格式 8 的旧构建，先在副本上演练；(6) 先在库的副本上用原插件以读写方式打开一次，让 WAL 回放（只读打开看不到 WAL 里最后提交的事务），核对最后一条事件，没问题再对正式文件做同样的事；(7) 验收：旧插件和仍装着的新插件各运行一次 `rl status`，都还是回退前的格式（新插件的入口按 pin 转发到旧构建），备份目录的个数没有增加（已有更早备份的项目也一样）；任何一个把库又升成 9，就是 pin 或切换记录没有处理好，回到 (2)。
  5. 从 JSON 快照恢复的项目是当前引擎建出的库，迁移备份并不是 0.15 写出的文件；它的回退要用原快照和对应的旧版本重建。
  6. 发布版本是 0.8.0：0.7.0 的构建 id 已经出现在开发项目的 pin 里，换一个版本号避免混淆。构建放在不可变的目录里（`dist/.builds/<宿主>-<构建 id>/`，`dist/<宿主>` 是指向它的链接），旧构建不会被自动删除：它们可能被某个项目的 pin 选用、回退时需要，或出现在已经打印出去的作业脚本里。
- 0.9.0（记录格式 11）的升级说明：一次发布格式 11、llm-opt 020–040 的修复和 2026-12-07 精简计划。存储格式不变，仍是 LatticeDB 0.18，所以没有 0.8.0 那样的引擎切换，只是记录格式升级。
  1. **什么时候升级。** 有 pin 的项目（`research/state/rl` 指向一个可用的 `bin/rl`，例如固定在 0.8.0 构建上的项目）继续在那个构建上运行，新插件的 `bin/rl` 把命令转给它，记录格式不动；你在该项目里用新插件执行一次 `<plugin>/bin/rl upgrade --use-this`，才升级并改用新构建，只此一次。没有 pin 的项目（或 pin 已不可用）在新插件的第一条命令就升级（`--read-only` 不升级，会拒绝），之后第一个写记录的命令把 pin 写成新插件。不经 `bin/rl` 直接运行的 rl 遇到有 pin 的旧格式项目，报 UPGRADE_NEEDED 并指向 `upgrade --use-this`，不改记录。
  2. **升级是单向的。** 升级在写锁内做：先把数据库复制到 `research/state/backups/schema-10-<时间>-<pid>/`；有 pin 的项目还先写切换记录并改 pin，被杀后下一条命令接着做；然后迁移到 11，记一条 `project.upgrade` 事件。之后 0.8.0 及更早的构建读得了这个项目，写入被拒绝（UNSUPPORTED）；还在跑的 0.8.0 观察者因此写不了记录，升级后用 `rl resume` 按 pin 开新的。回到格式 10 只能用备份回到升级那一刻，之后新写的记录随之丢掉，所以先备份再升级，已有新记录时向前修。
  3. **各角色看到的变化。**
     - 路线和阶段：一条路线是一个路线节点（kind 为 main 或 competing），带一份假设任务、一份预算（档位上限或 `--envelope`）和一位科学家（`scientist-<路线标签>`）；计划里的阶段是它下面 `kind: stage` 的节点，由这位科学家用 `rl hypothesis add --kind stage --parent H-x` 添加、分支、撤下，不分档、不进排程，也不再记 `parent-not-supported` 旗标。已记下的旧树（阶段是 main 节点）照旧，各算一条路线。
     - 排程表：协调者 pack、`rl tree receive`、`rl status` 和假设任务验收的输出里有一张排程表，一行一条路线，写明现在可排（`rl task create` 能照原样建任务），或者在等任务、暂缓、疑问、批准、档位、档位上限、上级；它只给信息，排哪条由协调者定。逐条路线的 tree-recorded、tier-undecided、candidate-ready、tree-unapproved、tree-revision-pending、tree-repository 待办不再产生。
     - 角色卡和 pack：卡缩短（上限：协调者 4,500 字符，科学家 5,500，研究员 4,500，评审 3,800，建树者 3,000，顾问 2,000，公共段 1,300），pack 按整包计量，卡加正文不超过各角色的上限；超出时先裁可省的、再裁有用的，必留的最后才动（先缩短，再折叠成带 ID 和取回命令的一行；卡、`--at`、设计提交这类整块必留的不动）；每处裁剪写明行数、记录 ID 和取回命令，某一段出错时只换成一行说明。
     - Stop 钩子：只递交接，即别人交给这个会话、等它处理的工作；排程表、worktree 清理之类只列在 `rl inbox`、pack 和 `rl status` 里，不拦回合、不打字，用户发话时的提示也只附交接；研究员自己提交的排队作业不再变成它自己的待办。
     - 测试记录和派发说明：测试作业的日志（`rl task test --record --log`）是调用者自己的文件，记录结果时读到的样子（读到、空、读不到）连同它的尾部一起保存；评审请求和评审 pack 列出被评提交上的测试记录，分成同一设计、别的设计、没记设计，一次通过的设计评审记下它计入的测试命令，换了命令的记录只作背景。同一任务派发多次时，每条派发说明只管它那一批运行产物，没有说明覆盖的文件保留原样。
     - `rl status` 的旗标：代码和正文都相同的旗标合成一行，写明条数、涉及的记录（压缩成区间，太长时以“还有几条”收尾）和一个 `rl show` 例子，已结清的计入“settled later”；`rl --json status` 给出每一组的全部记录。
  4. **不预备回退用的构建。** 出了问题向前修；需要回到格式 10 时只有上面的备份。
- 记录格式 12（尚未发布，版本号随发布定）的升级说明：设计 2026-12-07 的顾问与直接改树，和同一份设计里的角色卡缩短。存储格式不变（LatticeDB 0.18），只是记录格式升级。
  1. **什么时候升级、怎么备份。** 与 0.9.0 的第 1、2 点相同：有 pin 的项目继续在原构建上运行，用新插件的 `<plugin>/bin/rl upgrade --use-this` 升级一次；没有 pin 的项目在新插件的第一条命令升级。备份在 `research/state/backups/schema-11-<时间>-<pid>/`，升级单向；之后格式 11 的构建读得了这个项目，写入被拒绝。不预备回退用的构建，出了问题向前修。
  2. **各角色看到的变化。**
     - 咨询和顾问：`rl advise ask --routes H1,H3|all`（科学家不指名时默认自己的路线）；顾问 pack 多一段“路线：stage、判定、证据”（正文预算 12,000），逐条路线写明各 stage 的判定或停止；`rl hypothesis evidence [H-x…|all]` 打印同一份账（科学家不指名时是自己的路线），太长时把证据行折叠成编号和取回命令。
     - 顾问答复后：给范围内、假说任务还开着的路线的科学家各一条 advice 交接（科学家会话关着时，答复命令打开它）；记下基于该答复（`--based-on AD-x`）的决定后消失；提问的协调者已把答复交给建树者（`rl tree open --from`）时，协调者那条也消失。
     - 没有可做的 stage：最后一个 stage 判定或停止后，定稿的输出和科学家的 pack 写明“没有可做的 stage”，指向 `rl guide extend-route`（不加待办）。科学家复盘证据后，把拟加的 stage 写成路线决定草稿（`rl decide --kind route --draft --targets H-x --rationale-file <分析> --based-on EV-..`），`rl review request D-x` 请求评审（种类 `plan`），通过后 `rl decide --final D-x`，再用 `rl hypothesis add --kind stage --parent H-x --motivated-by D-x` 添加。没有通过的 plan 评审就定稿，照样记，打 `unreviewed` 旗标；没有显著必要时，评审不通过，科学家停下并经协调者问用户。
     - `rl guide [主题] [--role R]`：把少见情况的做法放在命令里，卡的末尾只有一行 “When: <情况>: rl guide <主题>”（由同一份清单生成）；主题不存在时打印列表；不写记录。
     - 角色卡缩短：卡上限协调者 3,100 字符，科学家 5,100，研究员 3,600，评审 3,300，建树者 2,450，顾问 2,000，公共段 900；评审员和顾问的段落（评审种类的标准；带范围的咨询）由 pack 按种类放入；pack 的整包上限相应是卡的上限加正文预算。
     - `rl tree check` 对挂在在测路线下的 stage 给出提醒，指名那位科学家，不拒绝；“could not notify”的各种输出补上“记录已保存”。
- 记录格式 13（尚未发布，版本号随发布定）的升级说明：设计 2026-12-08 的下一步提示、分支清理和产物清理。
  0. **合并走向（设计 2026-12-08 第 3.2 节，已实现）。** 任务并入上一级的分支：沿 `part_of` 往上，最近一个还没结束（open、active、blocked；已交付的路线不再收子任务）且有分支的任务；没有就是主线。研究员的 execute、prep 任务和科学家自己的 prep 任务并入路线（假设任务）的分支，假设任务和协调者的公共 prep 任务并入主线。
     - 新字段 `Task.merge_into`：验收（“merging”那一次写入）时记下并入的分支名，并入主线的不记；旧记录没有它，一律读作主线（`tasks.merge_target`、`tasks.target_label`）。测试记录多一项 `target_tip`（记录当时合并目标的末端；只有旧的 `mainline` 时照旧读）。迁移只升版本号，不填任何旧记录。
     - 任务的分支从合并目标的末端开（`gitops.make_worktree` 的 `start`）；路线分支不含主线末端时，`rl task create` 给出一条警告，科学家自己决定要不要先把主线并进来；`rl task deliver` 交付假设任务时路线分支不含主线末端也提示一次（冲突在协调者验收时才出现，退回科学家）。
     - 验收：合并提交由交付提交和合并目标的末端合成（`gitops.merge_candidate`）；移动合并目标是 `gitops.move_target`：主线在主 checkout 里快进，路线分支在检出它的工作树里 `git merge --ff-only`（科学家的工作树里马上有子任务的代码），没有工作树检出它就 `git update-ref`。工作树里有未提交的改动挡住时记为没合并，说明是哪个工作树，提交或暂存后再验收。合并检查、`merge-failed` 的撤回（`git -C <路线工作树> revert -m 2`）、`rl task check` 的“protected on …”和 merge 一行、pack 的“merges into”一行和等前置任务的一行、研究员的下一步提示都按合并目标写。
     - 前置任务：同一路线下的兄弟，后继的分支从路线分支开，已有前置的代码；前置的合并目标不是后继的起点时（比如公共 prep 在主线、后继在路线分支下），验收的输出提示把前置并入的分支并进后继的分支，已开工的后继在它的 `task-card` 里得到同样的提示。
     - `rl task deliver` 交付假设任务时的 `outside-work-dir` 只看科学家自己的非合并提交（`gitops.own_paths`），已并入路线分支的子任务的代码不算。
  0b. **分支和工作树的清理（设计 2026-12-08 第 3.3–3.6 节，已实现；rl 只给 git 的命令，从不删）。**
     - 已结束（验收或取消）的任务：`tasks.worktree_hint` 给出工作树的删除命令，其后是分支的删除命令（`branches.deletion_lines`）。本地分支只在合并目标已含分支末端的提交时给 `git update-ref -d refs/heads/<分支> <提交>`（分支之后又动了，命令报错，什么也不丢；不用 `git branch -d`，因为被 `rl compute sync -u` 推送过的分支按上游判断）；`rl compute sync` 推送的远端也有该分支且留着的合并目标分支已含它时，接着给 `git push <远端> --delete <分支>`，还不含时先提示推送合并目标。合并目标不含它（取消的任务，或验收后又有提交）时不给删除命令，列出至多 5 个提交和登记在其上的运行，留不留由人定。工作树里还有别的工作树时先列出它们；持有者（取消的任务）或科学家（协调者验收的路线）的会话要先停。`rl task cancel` 的输出带同一段；收件箱的 `cleanup-worktree` 和 `cleanup_waits` 也覆盖取消的任务（010-012 设计 5.3 的“不扩展到取消的任务”在此作废）。
     - `rl task test`（通过时）、`rl task deliver`、科学家交付假设任务：`branches.extras` 列出不是任何任务的工作树的 linked worktree（rl 的 staged source 不算）和带着主线没有的提交的本地分支（`sr/`、`sr-accept/` 开头的 rl 自己的名字不算），能看出属于本任务的（在它的工作树里面，或和它的分支共有提交）排在前面，各附 git 命令；只是警告，不拒绝，不记旗标。科学家交付时还列出子任务留下的工作树和分支。
     - `rl doctor`：已结束任务还在的工作树和分支、上面的两类、主线已含的非 rl 分支（删了不丢提交）、目录已不在而 git 还记着的工作树（只列出，写明 `git worktree prune` 会清掉记录，连同 `.git/worktrees/<名>/modules/` 下的子模块仓库）；JSON 多 `kept_branches`、`extra_worktrees`、`merged_branches`、`prunable_worktrees`。
     - 合并补测的重建步骤是 `git worktree add --detach <路径> <合并目标末端>`，不依赖分支还在。`rl guide subagents` 科学家和研究员共用：一个子代理在任务的工作树里干活；同时改代码的几个子代理各得一个工作树和分支，交付前并回任务分支再删掉。
  1. **各角色看到的变化（已实现的部分：下一步提示，记录格式不变）。**
     - 关键命令（`rl task create|claim|dispatch|test|deliver|accept`、`rl experiment add|set`、`rl run register|record|import-result`、`rl evidence add`、`rl decide --final`、`rl review answer`、`rl advise answer`）在自己的结果后面多打印最多 3 条 `next:`，写明下一条命令，ID 已填好；`--json` 的 `next` 数组里是同样的行。这些行从记录现算（`progress.py` 的 `next_steps`），只给提示：不记录、不拒绝；它在命令自己的记录写完、交接发出之后才算，总共最多 `progress.HINT_SECONDS`（8）秒，git 的提问在记录锁之外；算不出来（git 没回答、超时、出错）就一行也不打。researcher 只看自己持有的任务，测试作业（带 `--purpose` 的运行）不算它的；`compute.tests: job` 时测试一步是登记测试作业，不是裸的 `rl task test`。
     - `rl pack`：researcher 和 scientist 的 pack 多一个 “Next” 块（必留），内容是同一个函数给出的同样的行，重启后的会话不翻卡也知道做到哪一步；协调者的排程表上方多一行建任务的命令（`rl task create --kind hypothesis …`、`rl task release T-x`）。
     - 角色卡改成骨架（核心流程的各步名称，不再抄命令的选项），上限：协调者 3,050 字符，科学家 4,500，研究员 3,100（12-08：加一行 `rl guide subagents`），评审 3,300，建树者 2,450，顾问 2,000，公共段 900；`tests/measure_commands.py` 把 `next:` 行和 pack 的 “Next” 块里点名的命令也算作角色看到的命令，pack、inbox_item、help 的数目不增。
- 开发规则。改记录格式时提高 `SCHEMA_VERSION`，在 `upgrade.MIGRATIONS` 里加迁移，并在 `tests/fixtures/projects/schema-<n>` 冻结一份旧格式的项目；已有的冻结项目都保留，测试用每一份恢复项目、运行命令。不要删除读取格式 5 及以后项目的能力，也不要用一次性脚本代替迁移。
