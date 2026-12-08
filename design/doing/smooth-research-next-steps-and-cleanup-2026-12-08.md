# Smooth Research：关键命令之后给下一步；分支、工作树和实验产物谁开谁收

2026-12-08 · 建议方案，代码未动 · 基线：分支 `big-change/1201` 的 HEAD `8f83fb8`（记录格式 12，dist 构建 `2a0cc260b81831a8`，版本号 0.9.0）

用户 12-08 提出两点：

1. 在关键的 `rl` 调用之后给 agent 呈现下一步的提示，而不是一开始全部塞到上下文包里。
2. 重新梳理 git 分支清理和实验产物清理：
   1. 每个角色负责自己那部分的分支和工作树。研究员交付时只剩自己的一个分支和工作树，自己子代理的分支由它合并、清理；科学家和协调者在发出去的任务完成后，合并并清理分出去的分支和工作树。
   2. 每种生成产物的代码都配套删除产物的代码。怎么调用、给什么参数，由科学家决定。通常只保留统计数据和关键日志，删掉后续用不到的 checkpoint。

第 1 节是读当前代码得到的现状，第 2 到第 4 节是建议，第 7 节是要用户定的事。按 AGENTS.md 第 4 条，本文是事前的参考，实现时按实际情况调整，改完再回写本文。

## 结论

- **改动一：关键命令之后给下一步。** 现在的角色卡全是做法，每次开会话、每次压缩之后都整段重读；命令之间又有几处断开（导入结果之后、写完证据之后、评审答完之后都没有下一步）。建议加一个从记录现算“这个任务下一步做什么”的函数，关键命令的输出和 pack 用同一个函数：命令之后打印当前这一步的确切命令（ID 填好），pack 开头放一块 “Next”。卡上的核心流程缩成骨架。科学家卡约从 5,000 缩到 4,200 字符，研究员卡约从 3,540 缩到 3,060。不改记录格式。
- **改动二：分支和工作树谁开谁收。** rl 替发出任务的一方建分支和工作树，任务结束后由这一方（就是现在的验收者）删工作树和分支；会话给自己的子代理另开的分支和工作树，由这个会话在交付前并回、删掉。rl 仍然不自己删，只在交付前的测试、交付、验收、取消时打印命令，列出还留着的。分支不再保留。不改记录格式。
- **改动三：生成产物的代码配删除代码，由科学家定怎么调。** 实验 manifest 加一个 `cleanup`，写调用删除代码的命令和参数，随设计封存、经设计评审。执行者导入每次尝试的结果之后，按导入输出里填好的命令调用，再用新命令 `rl run cleanup --record` 记下来。记录格式升到 13（新字段可选，迁移只改格式号）。

研究数据库、实验封存、独立评审、运行核账、合并方式（交付直接并入主线）都不变。三处改动都只是引导和记录：不拒绝任何操作，不加会叫醒会话的条目。

## 1. 现状（读当前代码得出）

### 1.1 下一步提示和 pack

- **命令结果。** 每条命令返回一个 dict。`next` 是一串下一步，默认文本输出逐条打印成 `next: …`（`cli.py:1551-1552`）；`summary` 里也常夹着下一步。出错时 `RLError` 的消息就是下一步（`util.py:28`）。验收后的下一步集中在 `_after_accept`（`tasks.py:961-1030`）：后继任务、假设任务的排程表行、阶段结论、工作树提示。
- **已经给下一步的命令：**
  - init；
  - `task claim`：分支早于前置任务时，提示合并主线；
  - `task deliver`：交付提交不含主线时；
  - `task accept`、`task cancel`；
  - `task test`：补测通过后的工作树提示；
  - `request answer`、`link depends_on`；
  - `decide` 的草稿和定稿（`research.py:753-860`，定稿后路线无事可做时指向 `rl guide extend-route`）；
  - `review request`、`review reject`；
  - `tree open`、`tree check`、`tree record`；
  - `compute repo`。
- **下一步只写在 `summary` 里的：**
  - `run register`：“Nothing was started … rl run record”（`runs.py:207`）；
  - `run import-result`：不一致的说明和 staged source 的清理脚本（`runs.py:840-873`）；
  - `run handled`、`tree receive`；
  - `compute steps`：整个输出就是步骤。
- **成功后什么也不说的：**
  - `task return`、`block`、`set`；
  - `review answer`、`advise ask`、`advise answer`；
  - `question`、`reply`、`discuss`；
  - 假设、实验、证据的各条命令；
  - `run record`、`ended`、`usage`；
  - `session open`、`session close`。
- **因此核心流程在命令之间是断的。** 下面几处，下一步现在只写在卡上，或者根本没写：
  - 研究员：导入结果 → 写证据 → `rl task test` → 交付；
  - 科学家：建实验 → 建任务 → `experiment set` → `task test` → 请求评审 → 派发；
  - 协调者：建假设任务 → 放行；
  - 评审和顾问答完之后，可以结束回合。
  - `runs.executor_hint`（`runs.py:614`）定义了却没有调用方。
- **pack。** pack 由头部几行、整张角色卡和按预算裁剪的正文组成（`pack.py:376-406`）。
  - 卡全是做法；正文基本是记录的状态。正文里的做法只有少数几行：`NONE_WAITS`、科学家的文档目录一行（`pack.py:719`）、路线空闲一行（`research.IDLE_NEXT`）、研究员“已准备、未提交的尝试”一行，以及计算资源段的规则。
  - 收件箱段只显示条目的 `ask`，不显示 `cmd`（`pack.py:339-373`）；`rl inbox --item N` 才打印 `next: <cmd>`。
- **卡长**（`cards.card(role)`，含公共段和 When 行；上限见 `cards.py:201`）：

  | 角色 | 长度 | 上限 |
  | --- | ---: | ---: |
  | 协调者 | 3,084 | 3,100 |
  | 科学家 | 5,000 | 5,100 |
  | 研究员 | 3,540 | 3,600 |
  | 评审 | 2,849–3,227 | 3,300 |
  | 顾问 | 1,446–1,993 | 2,000 |
  | 建树者 | 2,394 | 2,450 |

  科学家卡第 2、3、5、6 步共约 2,000 字符，研究员卡执行任务的第 2–5 步约 1,250 字符，写的都是逐步的命令和参数。
- **guide。** 共 12 份。只有两份在情况出现时被点名：`extend-route`（定稿输出、pack 空闲行、plan 评审没通过的条目）和 `plugin-problem`（pack 头部、意外错误）。其余 10 份只能从卡末的 When 行找到。
- **12-07 留下的决定。** 顾问设计 6.1 第 4 类把核心流程留在卡上，理由是：指引打印一次就留在上下文里，还多一次工具调用。

### 1.2 分支和工作树

- **创建。** 只有 `gitops.make_worktree`（`gitops.py:122-132`）建任务的分支和工作树。
  - 分支 `sr/<项目 id>/T-x` 从主线建，工作树在 `<仓库>-worktrees/<项目 id>/T-x`。
  - 唯一的调用方是 `_claim_changes`（`tasks.py:243`），由以下命令触发：
    - `create`：科学家建的 execute、prep 任务当场持有；
    - `claim`；
    - `release`：假设任务、协调者的公共 prep 任务；
    - `dispatch`：还没有工作树的 prep 任务；
    - `_after_accept`：前置任务刚被接受的后继任务。
  - 每个任务都从主线开分支；子任务不从假设任务的分支开。
  - 科学家的会话目录是假设任务的工作树（`sessions.py:214-242`）。它在子任务的工作树里写实验设计，派发后研究员在同一个工作树里干活。
- **合并。** 验收用 `merge_candidate`（`gitops.py:325-345`）把交付提交和主线合成一个合并提交，再用 `move_mainline` 快进主线。工作树还停在交付提交上时，`follow`（`gitops.py:386-391`）把任务分支快进到合并提交。
  - 所有交付都直接并入主线。
  - 科学家从不把研究员的分支并进自己的分支，它在验收后把主线并进自己的分支，才看到这些工作。
- **谁验收。** 由 `decider()`（`tasks.py:942`）决定：
  - 公共 prep 任务：协调者；
  - 科学家建的 execute、prep 任务：科学家；
  - 假设任务：协调者。
- **验收之后。** 验收的输出、补测通过的 `rl task test` 和 `rl doctor` 里都有 `worktree_hint`（`tasks.py:1074-1102`）：
  - 先列出还要在这里做的事（`cleanup_waits`，`tasks.py:1036-1062`）：合并补测、没结束的子任务、没结束或结果没处理的作业。
  - 没有要做的事时，给出 `git worktree remove <path>`（不加 `--force`），并写明“分支保留”（`removal_text`，`tasks.py:1065-1071`）。
  - 收件箱给验收者一条 `cleanup-worktree`，只列出、不叫醒（`inbox.py:508-528`）。
  - `rl doctor` 列出已验收任务还在的工作树（`snapshot.py:281-288`）。
- **rl 从不删任务分支和工作树。**
  - 本地的 `sr/…` 只增不减。
  - `rl compute sync` 用 `-u` 推送调用者当前的分支（`compute.py:1098-1119`），远端的任务分支也只增不减，而且本地分支带上了上游。
  - 唯一被删的分支是 `sr-accept/…` 候选分支，由记录驱动（`gitops.py:372-383`）。
- **取消的任务。** `cancel` 不做任何 git 操作（`tasks.py:322-355`），没有提示，没有条目，`rl doctor` 也不列（010-012 设计 5.3 有意不扩展到取消的任务）。
- **工作树不在时：**
  - 进行中的任务拒绝开会话，并给出重建命令；
  - 已结束的任务在项目根目录开新对话，pack 写 `(missing; …)`（`pack.py:618-627`）；
  - 合并补测的重建步骤是 `git worktree add <path> <branch>`（`inbox.py:1492-1527`），要求分支还在。
- **子代理。**
  - 只有科学家的 `rl guide subagents`（`guides.py:58`）讲到子代理：一个子代理单独在任务的工作树里干活；Claude 不用 `isolation: worktree`（“那会建一个 rl 不知道的工作树”）；Codex 每个工作树一个子代理。
  - 研究员卡和 guide 都没提子代理，也没有任何地方提到子代理的分支，或者把子代理的工作并回来。
  - 交付只检查三件事：工作树的 HEAD、输出是否在交付提交里、有没有未提交的改动（只警告）（`tasks.py:1394-1530`）。它不看别的分支和工作树；`git worktree list`、`git branch` 在代码里都没有用到。
- **本仓库现在就有一例。** `.claude/worktrees/agent-ad08ae1ed9f3db8b7` 加分支 `worktree-agent-ad08ae1ed9f3db8b7`：一个 Claude Code 子代理用 `isolation: worktree` 留下的，目录已经不在了，git 记作 prunable。

### 1.3 实验产物

- **实验 manifest。** 只有 `arms`、`metrics`、`allowed`、`stop_when`（`manifest.py:1-54`，workflow.md《The experiment manifest》），没有命令、输出或清理的字段。`manifest.parse` 不拒绝未知的顶层键：它们随设计在派发时封存、计入摘要（`tasks.py:1192-1217`），但没有代码读。
- **结果 manifest。**
  - `artifacts` 逐项写 `path` 加 `digest`，或 `uri` 加 `role`。
  - `import_result`（`runs.py:785-873`）读取并摘要每个本地文件，放在共享文件系统上的 checkpoint 也要整份读一遍；`uri` 只登记。
  - 记录里没有文件大小，也没有“保留”或“已删”的状态。
- **处置全靠文字。**
  - 派发说明写保留什么、导入后可以删什么（12-07 改动五）。
  - `rl task check` 按派发说明把产物地址分批列出（`verify.py:106-144`）。
  - 交付待办附一句“检查派发说明没覆盖的原始产物”（`inbox.py:605`）；失败尝试的作业结束条目要求先把留下的文件记进部分结果（`inbox.py:958`）。
  - 研究员卡第 3 步和 `rl guide artifacts` 说“按派发说明处置，只删有人决定过的”。
- **rl 不删也不核对任何产物。**
  - `rl doctor` 只在文件还在而摘要变了时报“导入后被改动”，文件被删不报（`snapshot.py:248-289`）。
  - 唯一的删除代码是 staged source（远端 `<ws>/src/<commit>`）的清理脚本：rl 只打印，由代理去跑（`rl compute steps --cleanup`，`compute.py:1358-1422`）。import-result、handled、`test --record` 之后会自动附上这段脚本（`cleanup_hint`，`compute.py:1329`）。
- **运行目录。**
  - 远端作业只写 `<ws>/runs/<项目 id>/<ATT>/`，以 `manifest.json` 结尾；本地运行写 `research/artifacts/<ATT>`（`compute.py:187-201`）。这些目录没有代码删。
  - rl 自己还要从运行目录读两样东西：`end.observation.json`，以及 `source_check.start` 和 `.end`。它们在 import-result 和 `rl task test --record` 时读（`runs.py:804-805`，`tasks.py:598-627`）。
- **`docs/constraints.md`。** 模板（`tree.py:1420-1444`）里没有存储或保留的小节。

## 2. 改动一：关键命令之后给下一步

### 2.1 做法

卡上留这几样：
- 身份；
- 负责什么、什么交给别人；
- 交接时要做的判断；
- 防过实际损失的规则；
- 核心流程的骨架：一句话说出几个步骤的名字。

每一步的确切命令和参数，由前一步的命令打印出来，ID 已经填好。重开会话或压缩之后，pack 的 “Next” 块说明现在走到哪一步，代理不用回头重读整段流程。

- **一个函数，两处用。** 新模块 `progress.py` 里写一个函数 `next_steps(tx, project, task, role)`，从任务的记录算出下一步。关键命令的输出和 pack 都调用它，两处说的一定一样。
  - 只算自己手上的活。交接仍是收件箱条目（交付待查、作业结束、评审结论），`next_steps` 跳过已经是条目的事，不说第二遍。
  - 一次最多 3 行，约 400 字符。每行是一条能直接运行的命令，参数用记录里的值填好，填不了的留 `<…>`，后面跟半句为什么。
  - 调用者不是这个任务的持有者时（比如科学家替研究员导入结果），不打印这一块。
- **已有的 `next` 行不动。** 合并主线、排程表、extend-route、工作树这些行照旧，新行接在后面。
- **pack 的 Next 块**（KEEP，不裁），只给研究员和科学家。协调者的排程表本来就是它的 Next；评审和顾问的 pack 本身就是这一次的活。

`next_steps` 的算法：

- **研究员的 execute 任务**，按顺序取第一个没做完的：
  1. 封存设计里还有没登记的臂和种子：`rl run register --task T-x --request-id <unique> --arm A --seed s --minutes <expected>`。远端资源再接一句 `rl compute steps --attempt ATT-x`。
  2. 有在跑的尝试：说明它结束时会来条目，可以结束回合。
  3. 结束了、结果没导入的尝试（不是条目时）：`rl run import-result --attempt ATT-x --request-id <unique> --manifest @<运行目录>/manifest.json`，运行目录取自尝试登记时 rl 安排的位置。
  4. 导入了、还没记清理的尝试（改动三）：清理命令。
  5. 没有证据：`rl evidence add --task T-x --summary .. --level .. --results <这个任务可用的 RES>`。
  6. HEAD 上没有通过的测试：提交、合并主线、`rl task test T-x`。
  7. 以上都做完：`rl task deliver T-x --conclusion .. --limitations ..`，前面附上任务之外的分支和工作树（改动二）。
- **prep 任务**：HEAD 上的完成检查没通过时，`rl task test T-x`；通过了，`rl task deliver T-x`。
- **科学家的假设任务**，看路线上第一个没定的 stage S：
  - S 上还没有实验或任务：`rl experiment add --title .. --question .. --hypotheses S`，或 `rl task create --kind prep ..`。
  - S 上有科学家还在设计的 execute 任务，依次是：
    1. `rl experiment set E-x --manifest <path> --protected .. --semantic-tests ".."`；
    2. 设计提交上 `rl task test T-y`；
    3. `rl review request T-y`；
    4. 评审通过后 `rl task dispatch T-y --note ".."`。
  - S 的任务都结束了、S 还没有判定：`rl decide --kind verdict --targets S --status .. --rationale .. --supports|--challenges <S 的证据>`，证据 ID 列出来。
  - 所有 stage 都定了、路线还没有判定：现有的 `IDLE_NEXT`。
  - 路线的判定已经定稿：先给改动二的“名下还在的工作树和分支”，然后 `rl task deliver T-x --conclusion ".."`。

### 2.2 关键命令和之后打印的内容

| 角色 | 命令 | 之后打印 |
| --- | --- | --- |
| 研究员 | `rl task claim`、`rl pack` | 第一步（`next_steps`） |
| 研究员 | `rl run register` | 怎么启动、怎么记开跑（现在在 `summary` 里，移到 `next`）；远端给 `rl compute steps` |
| 研究员 | `rl run record --state ended` | 导入命令，manifest 路径填好（执行器报的结束由 `rl run ended` 记，研究员看到的是作业结束的条目，条目本来就给导入命令） |
| 研究员 | `rl run import-result` | 清理命令（改动三）；还有没导入的尝试就列出来，否则写证据 |
| 研究员 | `rl evidence add` | 提交、合并主线、`rl task test` |
| 研究员 | `rl task test`（通过） | 任务之外的分支和工作树（改动二）；`rl task deliver` |
| 研究员 | `rl task deliver` | 没记清理的尝试（改动三）；任务之外的分支和工作树；“科学家会收到，你可以结束回合” |
| 科学家 | `rl experiment add` | 建 execute 任务的命令 |
| 科学家 | `rl task create --kind execute` | 在它的工作树里写代码、manifest（含 `cleanup`）和语义测试，然后 `rl experiment set` |
| 科学家 | `rl experiment set` | 设计提交上 `rl task test`，然后 `rl review request` |
| 科学家 | `rl task test`（设计提交，通过） | `rl review request T-y` |
| 科学家 | `rl task dispatch` | 设计里没有 `cleanup` 时提醒一句（改动三）；“研究员会收到，你可以结束回合” |
| 科学家 | `rl task accept`（子任务） | 没清理的尝试（改动三）；工作树和分支的删除命令（改动二）；这个 stage 的下一步 |
| 科学家 | `rl task cancel` | 工作树和分支（改动二） |
| 科学家 | `rl decide --final`（路线的判定） | 名下还在的工作树和分支（改动二）；`rl task deliver` |
| 协调者 | `rl task create --kind hypothesis` | `rl task release T-x` |
| 协调者 | `rl task accept`（假设任务） | 排程表（已有）；路线的工作树和分支，等科学家的会话关了再删（改动二） |
| 评审 | `rl review answer` | “作者会收到”；还有别的条目就说有几条，没有就说可以结束回合 |
| 顾问 | `rl advise answer` | 同上 |

协调者的排程表里，“现在可排”的行附上 `rl task create --kind hypothesis --targets H-x --priority .. --reason ".."`。12-07 的实现记录说过：表里不打印这条命令，卡上就得留着排程命令。表里有了，卡上那段就能缩。

### 2.3 卡上移走什么

| 卡 | 段落 | 现长 | 之后 | 去处 |
| --- | --- | ---: | ---: | --- |
| 科学家 | 第 2 步（开任务、选谁做、prep 和实验的命令） | 1,192 | 约 700 | 留“选谁做”的判断，加产物删除代码一句（改动三）；命令和参数交给 2.2 的输出 |
| 科学家 | 第 3 步（交付） | 493 | 约 300 | 条目本来就给命令；关于原始产物的一句由改动三替换；加一句收工作树和分支 |
| 科学家 | 第 5、6 步（判定、交付） | 329 | 约 150 | 命令由前一步的输出给 |
| 研究员 | 执行任务第 1–5 步 | 1,362 | 约 800 | 留防过损失的几条规则（先提交再登记、`--minutes` 只用于提醒、执行器报的结束不再记、说不清跑了什么的结果不算证据），命令交给输出；加清理一句、子代理一句 |
| 协调者 | Scheduling 段 | 391 | 约 150 | 排程表的行给命令 |

估计：
- 科学家卡约从 5,000 缩到 4,200；
- 研究员卡约从 3,540 缩到 3,060（含新加的 `subagents` When 行）；
- 协调者卡约从 3,084 缩到 2,850。

附录是科学家卡和研究员卡的草稿，按草稿实测。英文约 4 个字符一个 token：科学家每次回复少读约 200 个 token，研究员约 120 个。

### 2.4 guide 在情况出现时点名

能从记录看出来的情况，由命令输出或条目写出 `rl guide <主题>`，不再只靠卡末的 When 行：

| guide | 点名的地方 |
| --- | --- |
| `review-talk` | 评审结论条目，这一轮留下未结的中、高级发现时 |
| `remote-runs` | `rl run register --resource R`，R 是远端资源时 |
| `stages` | stage 的判定以 challenged 定稿时 |
| `budget` | 协调者的 usage-line 条目 |
| `subagents` | 科学家 `rl task create --kind prep` 时（研究员靠 When 行；交付前没收掉的，`rl task test` 和交付会列出来，见 3.2） |

`artifacts` 由改动三的导入输出取代，只留给没有 `cleanup` 的旧设计。`ask-advisor`、`tree-edits`、`tree-inplace`、`blockers`、`plugin-problem` 只在对话里或代理自己判断时才知道，继续放在 When 行上。

### 2.5 代价和风险

- **省下的不多，主要好处在时机。** 打印过的提示也留在上下文里，直到压缩；一个会话走完整个流程时，从卡挪到输出省不了多少。真正省的有三处：
  - 卡在每次开会话、每次压缩后都整段重读，Next 只打印当前这一步；
  - 走不到某一步的会话，不用为那一步付字数；
  - 输出带着填好的 ID 和参数，少查 `--help`，也少因为参数写错再跑一回合。
- **12-07 的顾虑在这里不成立。** 12-07 担心查 guide 要多一次工具调用。这里的提示随代理本来就要跑的命令一起出来，不多调用。
- **代理不跑关键命令，就看不到提示。** 三个对策：
  - `next_steps` 按记录算，代理跑了哪条关键命令都能拿到当前该做的事，不依赖顺序；
  - pack 的 Next 块在重开和压缩后补上；
  - 卡上留着骨架。
- **输出变长。** 每次最多 3 行。
- **两处说法会不会走样。** 不会：命令输出和 pack 用同一个函数，流程测试逐角色走一遍。

### 2.6 验收

- 新的流程测试（`tests/flow.py`）：只按 `next:` 行和收件箱条目的 `cmd` 往下走，以下几条都能走完，过程中不查 `--help`：
  - 研究员的 execute 任务和 prep 任务，走到交付；
  - 科学家的一条路线（一个 stage、一个实验），走到验收和路线判定；
  - 协调者的一条路线，从排程到验收。
- `tests/measure_commands.py` 的三个数（pack 5、inbox_item 13、help 4）不增加。各角色的 pack 大小前后对比，Next 块计入。
- `tests/measure_handoffs.py` 的 Stop 拦截次数不变：Next 不是条目，不叫醒任何会话。
- 卡长测试按新长度改上限。

**原则 4。**
- **防的损失：**
  - 每次请求都带着的固定文字（12-03 审计：98% 的输入是缓存读取）；
  - 命令之间断开处要回头查卡或 `--help`（`measure_commands` 记的 4 次 help）；
  - 卡上写过却被跳过的步骤：11-30 卡上加过一句验收后清理工作树，12-07 又删了；原始产物的处置也是一例。
- **更短的做法：** 这件事本身就是把卡上的字挪到用到的那一刻。新加的只有一个函数和 pack 的一块。

## 3. 改动二：分支和工作树，谁开谁收

### 3.1 规则

- **任务的分支和工作树，由发出任务的一方收。** rl 在建任务、放行、认领、派发时，替发出任务的一方建分支和工作树：
  - 协调者放行的：假设任务、公共 prep 任务；
  - 科学家建的：execute 任务、它自己的 prep 任务。

  任务结束后由发出的一方收，也就是现在的验收者 `decider()`。先验收：`rl task accept` 并入主线，这一步不变。再删工作树和分支。取消的任务由取消的一方收。
- **子代理的分支和工作树，由开它的会话收。** 会话给自己的子代理另开的分支和工作树，由这个会话在交付前并回任务分支、删掉。交付时，这个任务只剩自己的一个分支和一个工作树。
- **rl 仍然不自己删。** 11-30 设计 2.2 的理由不变：有没有会话或后台进程还在用、子模块里有没有只在本地的历史、被忽略的已登记结果有没有副本，验收者看得到，rl 看不到。rl 在该收的时候打印确切的命令，并列出还留着的。

“合并”按现在的意思理解：并入主线，也就是验收。不改成子任务先并进假设任务的分支（待确认 1）。

### 3.2 研究员（以及用子代理干活的科学家）

- **何时另开工作树。** 只有一个子代理时，照旧在任务的工作树里干活，不另开分支。要同时让几个子代理改代码时，可以给每个子代理一个自己的工作树：Claude 用 `isolation: worktree`，Codex 从任务分支 `git worktree add -b <名字> <路径>`。条件是交付前把它们的分支 `git merge` 进任务分支，再删掉它们的工作树和分支。
  - `rl guide subagents` 改成科学家和研究员共用，写上这一条；研究员卡因此多一行 When。
  - 12-07 那句“Claude 不用 `isolation: worktree`”改掉（待确认 5）。
- **rl 列出任务之外的分支和工作树。** 在 `rl task test`（交付前最后一步）和 `rl task deliver` 的输出里列出，只警告，不拒绝，也不记旗标：
  - (a) rl 没建的 linked worktree：不是记录里的任务工作树，也不是 rl 的 staged source。
  - (b) 本地分支里，除了主线和 rl 自己的名字（`sr/…`、`sr-accept/…`），带着主线没有的提交的分支，一次 `git branch --no-merged <主线>` 就能取到。
  - 每项附上命令：并进来 `git -C <任务工作树> merge <分支>`；删掉 `git worktree remove <路径>`、`git branch -d <分支>`（并进任务分支以后，在任务工作树里 `-d` 能删）。
  - 能看出和这个任务有关的排在前面，标成“这个任务的”：工作树在这个任务的工作树里面，或者分支和这个任务分支共有主线之外的提交。其余标“仓库里别处的”，可能属于别的会话，由研究员自己判断。
  - 判断不依赖 Claude 把工作树放在哪里（本仓库那一例在调用者仓库顶层的 `.claude/worktrees/` 下）。
- **为什么不记旗标。** 留下的分支和工作树，看磁盘和 git 就知道；验收者删工作树时 rl 会再查一次（3.3），`rl doctor` 也会列。再记一个旗标，防不了更多的损失（原则 4）。

### 3.3 科学家和协调者：验收或取消之后收掉

- **验收。** `worktree_hint` 改两处：
  1. 没有要等的事时，除了 `git worktree remove <path>`，再给删分支的命令（3.4），去掉“分支保留”。
  2. 工作树里面还有别的工作树时（3.2 的 (a)），先列出它们，因为 `git worktree remove` 遇到它们会拒绝。

  其余照旧：还有要等的事（合并补测、子任务、作业、结果）就先列出，等它们结束；从这个工作树读过的已登记结果照旧列出。
- **协调者验收假设任务。** 同样的提示，多一句：等 `scientist-Hx` 的会话关了再删，因为它的会话目录就是这个工作树。验收本来就会关掉这个会话，或者给出关掉它的命令（`_after_accept` 的 `close`）。科学家名下还留着的子任务工作树和分支（见下面“科学家交付假设任务”）也一并列出：它们挡不住删假设任务的工作树，但说明科学家没收完，协调者可以替它收，也可以去问。
- **取消。**
  - `rl task cancel` 的输出给同一段提示，前面多一句：等持有者的会话停下再删。
  - 分支上有主线没有的提交时（取消的任务通常如此），提示列出这些提交（最多 5 个），删不删由取消的一方决定。
  - `cleanup_waits`、`cleanup-worktree` 条目和 `rl doctor` 都覆盖取消的任务。010-012 设计 5.3 说过“不扩展到取消的任务”，这里改掉：用户这次的规则覆盖所有发出去的任务。
- **科学家交付假设任务。** `rl task deliver` 列出它名下（`part_of`）已经结束、工作树或分支还在的任务，附上命令（警告，不拒绝）。这样“交付时只剩自己的一个分支和工作树”对科学家也成立。`rl decide --final` 给路线定稿时，先提一次。
- **收件箱。** `cleanup-worktree` 条目照旧只列出、不叫醒，内容同上，加上分支。

### 3.4 删分支的命令

- **能删的时候。** 只在主线已经包含分支末端的提交时给删除命令。命令是 `git update-ref -d refs/heads/<分支> <提交>`：只有分支还停在 rl 刚核对过的那个提交上才删；之后又有了提交，命令就报错，什么也不丢。
- **为什么不用 `git branch -d`。** 任务分支被 `rl compute sync` 推送过（带 `-u`）之后有了上游，`-d` 改按上游判断是否已合并。`follow()` 把本地分支快进到合并提交以后，上游就落后了，`-d` 会拒绝删一个主线已经包含的分支。
- **不能删的时候。** 主线没有包含它（取消的任务，或者验收后分支上又有了提交）时，rl 不给删除命令，只列出那些提交。取消的一方决定要删，就自己写 `git branch -D`。
- **远端。** origin 上的任务分支这次不删（待确认 4）。
- **合并补测的重建步骤不再依赖分支。** 改成 `git worktree add --detach <path> <主线提交>`。现在的写法是先按分支建，再 detach。

### 3.5 rl doctor

“worktrees of accepted tasks still there” 扩成以下几项：
- 已结束任务（验收的或取消的）还在的工作树和分支；
- 3.2 的 (a)、(b)；
- rl 名字之外、已经并进主线的分支（删了不丢提交）；
- 目录已经不在、git 里还记着的工作树（prunable）。这一项只列出，并写明 `git worktree prune` 会清掉它们的记录，连同 `.git/worktrees/<名字>/modules/` 下的子模块仓库一起清掉（11-30 设计 2.1）。

JSON 加 `kept_branches` 和 `extra_worktrees`。

### 3.6 验收

- **子代理留下的。** 研究员用一个 `isolation` 工作树的子代理改代码：并回并删除之后，`rl task test` 和交付都不再列出；没删时会列出，路径和分支名都对，并标成“这个任务的”。
- **doctor。** 像本仓库那样的 prunable 记录会出现在 `rl doctor` 里。
- **删分支。**
  - 分支被 `follow` 快进过、又带上游（测试里 `push -u` 到一个本地裸仓库）：打印的 `update-ref` 命令能删掉它。
  - 打印之后分支又提交了一次：命令失败，那次提交还在。
- **取消。** 取消的任务有自己的提交：不给删除命令，列出这些提交。
- **科学家交付。** 子任务的工作树还在时，科学家交付假设任务会列出它；删掉之后不再列。
- **合并补测。** 工作树和分支都删了，按提示重建之后，`rl task test` 能跑。
- **改已有的测试。** `tests/test_worktree_cleanup.py` 按新文字改；去掉“the branch stays”的断言，`tests/test_cards.py:122` 也要改。

**原则 4。**
- **防的损失：**
  - llm-opt 累计 30 个工作树，每个带一个 `.venv`，都在 NFS 上，用户只好手写规则（11-30 设计 009）；
  - 分支从来不删，本地和远端都只增不减；
  - 子代理留下的工作树和分支，本仓库就有一个。
  - 研究员交付时只剩一个分支和工作树，是用户这次提出的要求。
- **更短的做法：** rl 不删，只在交付前的测试、交付、验收、取消时给出 git 自己的命令，并列出剩下的。不加记录，不加旗标。

## 4. 改动三：生成产物的代码配删除代码，科学家定怎么调

### 4.1 规则

- **写产物的代码配删除代码。** 写出运行产物的代码，在同一个提交里带着删除这些产物的代码。删除代码要满足：
  - 只动交给它的运行目录，以及生成代码自己写到别处的缓存；
  - 默认留下统计（指标、评测表、结果 manifest）和关键日志（训练日志、结束观察、source check），删掉 checkpoint 和其他大的中间文件；
  - 能先空跑，列出会删什么、留什么；
  - 跑两次和跑一次结果一样；
  - 最后打印删了什么、留了什么、腾出多少空间；
  - 只删文件，不改写已经导入的文件。改写会被 `rl doctor` 记成“导入后被改动”。
- **科学家决定怎么调。** 调用写在实验 manifest 的 `cleanup` 里（4.2）。它是设计的一部分，设计评审会看：生成产物的代码没有配删除代码，或者删除会删掉分析要用的东西，算 method 发现，严重度至少中级。
- **准备任务。** 准备任务写到 Git 之外的大文件（数据缓存、下载的模型）也配删除代码，在交付说明里写明怎么调；什么时候删由验收者决定。rl 不为它加记录。
- **科学家自己的试跑。** 用同一个删除代码，自己调。

### 4.2 manifest 的 `cleanup`

```yaml
arms: [...]
metrics: [dev_acc]
cleanup:
  command: python -m e1.clean --run "$SR_RUN_DIR" --arm "$SR_ARM" --keep-final-checkpoint-of w02
  keep: w02 的最终 checkpoint，留给 stage H-0007 评测     # 可选：统计和关键日志之外还留什么、留给谁用
```

- **`command`。** 一条 shell 命令，在运行目录所在的机器上、在项目代码的目录里跑。rl 打印时先设好这几个环境变量：
  - `SR_RUN_DIR`：这次尝试的运行目录，取自尝试登记时 rl 安排的位置（`Attempt.resource.run_dir`）；
  - `SR_ATTEMPT_ID`、`SR_ARM`、`SR_SEED`。

  打印出来的是一个子 shell：先 `export` 这些变量，再 `cd` 到代码目录，最后执行命令。用环境变量和结果 manifest 已有的 `$SR_ATTEMPT_ID`、`$SR_SPEC_DIGEST` 一致，不另造占位符语法。注意不能写成 `VAR=x cmd "$VAR"`：同一行里的 `$VAR` 会先展开成空。
- **`keep`。** 只写例外，比如要留给后面哪个 stage 用的 checkpoint。统计和关键日志不用写。
- **简写。** `cleanup` 也可以只是一条字符串，就是 `command`。
- **按臂不同。** 命令里用 `$SR_ARM`，交给删除代码自己分。
- **解析。** `manifest.parse` 检查：`cleanup` 是字符串，或者是带字符串 `command` 的映射。它随设计封存、计入摘要（现在未知键已经是这样）；改它就是实验的一次新修订。
- **没写 `cleanup` 的设计照旧可以派发。** `rl task dispatch` 的输出提醒一句：没有 cleanup，派发说明要写原始产物怎么处理。不拒绝，不记旗标。设计评审也会指出来。

### 4.3 谁在什么时候调

- **默认由执行者在导入之后调。** 执行者是研究员，或者做试跑的科学家。每次尝试的结果导入之后：
  - `rl run import-result` 的 `next` 打印填好的命令和在哪里跑：本地就是本地；远端资源按它的连接方式包好，和 `rl compute steps --cleanup` 一样。
  - 失败的尝试，在导入部分结果或 `rl run handled` 之后同样调；还要从它的 checkpoint 接着跑时，等重试结束再调。
- **想先看结果再删。** 科学家在派发说明里写“验收后再删”，执行者就不调。`rl task accept` 的输出列出还没清理的尝试和命令，由科学家自己调。默认选哪个，见待确认 3。
- **导入之前不能调。** 导入时 rl 还要读运行目录里的 `manifest.json`、`end.observation.json` 和 `source_check.*`。删除代码默认也留下它们：文件小，而且是出处。
- **staged source 放在产物之后清。** 在远端调删除代码，要用 staged 的那份代码。`compute.cleanup_hint` 和 `rl compute steps --cleanup` 判断一个 stage 能不能删时，用的是 `runs.settled`（`compute._done`，`compute.py:1266`）。对 manifest 里有 `cleanup` 的尝试，再加一个条件：它的清理已经记下（4.4）。

### 4.4 记录：`rl run cleanup`

- **打印。** `rl run cleanup ATT-x [ATT-y…]` 只读，打印每个尝试的命令（变量填好）、在哪里跑，以及 manifest 里的 `keep`。
- **记录。** `rl run cleanup ATT-x --record --exit N [--log <文件>]` 记下谁、什么时候、跑了哪条命令、退出码，以及输出的最后几行，做法和 `rl task test --record` 记测试输出一样。
  - 记在尝试的新字段 `cleanups` 上，是一个列表，同一次尝试可以清理多次；另写一条 `run.cleanup` 事件。
- **显示。**
  - `rl task check` 和 `rl show RES-x` 在产物行旁写“已由 ATT-x 的清理处理”，带时间和退出码。
  - `rl task deliver` 对 manifest 里有 `cleanup`、却没记清理的尝试给警告（不拒绝，不记旗标）；`rl task accept` 列出这些尝试和命令。
- **记录格式升到 13。** 新字段是可选的，迁移只改格式号，和 11、12 一样；冻结 `tests/fixtures/projects/schema-13`。
- **为什么要记（原则 1、4）。** 产物删了以后，结果记录里还写着“本地核对过，摘要是 …”。没有清理记录，后来读记录的人（科学家、评审、用户）分不清是有意删的还是丢了，`rl task check` 也会一直把删掉的地址当成还在。记下来，显示时才能如实说。不记的做法见待确认 2。

### 4.5 和已有流程的关系

- **派发说明。** manifest 有 `cleanup` 时，派发说明只写例外；没有时照旧写处置（12-07 改动五）。
- **`rl guide artifacts` 改写成三步：**
  1. 先跑导入时打印的清理命令；
  2. 清理没覆盖的文件，按派发说明处理；
  3. 两者都没覆盖的，保留原样。
- **卡。**
  - 研究员卡第 3 步的两句（“按派发说明处置”“只删有人决定过的”）换成：跑导入时打印的清理命令，并记下来。
  - 科学家卡第 2 步加一句，写 4.1 的规则和默认保留什么；第 3 步关于原始产物的那句删掉，因为验收输出会列出没清理的尝试。
  - 评审卡的设计评审部分加一句，写 4.1 的规则。
- **工作树。** 本地运行的输出放在任务工作树里时，删工作树会把留下的统计和日志一起删掉，被忽略的文件也一样。验收的工作树提示照旧列出“从这个工作树读取过的已登记结果”。删除代码留下的东西，要放在工作树之外，或者小到可以提交。
- **`rl doctor`。** 被清理删掉的文件不报，现在就不报；清理改写了留下的文件会报，现在就会。

### 4.6 验收

- **manifest。** 带 `cleanup` 的解析通过，并随设计封存；不带的，派发输出会提醒。
- **导入后打印的命令。**
  - 本地运行：`SR_RUN_DIR` 指向 `research/artifacts/ATT-x`；
  - 远端运行：按连接方式包好；
  - 没有 rl 安排的运行目录时：说明要自己设 `SR_RUN_DIR`。
- **用一个假的删除脚本走一遍。** 正常走：导入 → 清理 → `--record` → `rl task check` 显示已处理 → 交付不警告。漏掉一个尝试时：交付警告，验收列出。
- **staged source。** 有 `cleanup` 的尝试没记清理时，它的 staged source 不列为可删；记了以后列出。
- **拿现场的两组情形核对新文字。**
  - MSG-0239–0241：18 个 checkpoint 按新规则在导入后由删除代码处理，不再等人决定。
  - MSG-0351/0352：要保留的 126 个原始单元写在 `keep` 里。
- **schema-13。** 冻结项目；从 12 升级。

**原则 4。**
- **防的损失：**
  - MSG-0239–0241 的 18 个 checkpoint 一直没人决定；
  - 以 RES 为主题的问题有 28 条（12-07 计划第 1 节）；
  - 派发说明是文字，每个执行者都要自己把它解释成删除操作。
- **更短的做法：** 删除本身交给项目代码，这是确定性的工具。rl 只加一个 manifest 键、一条命令（打印和记录）和一个字段。

## 5. 三处怎么串起来

| 时刻 | 输出里有什么 |
| --- | --- |
| `rl run import-result` | 清理命令（改动三）；然后的下一步：还有没导入的尝试，或者写证据（改动一） |
| `rl evidence add` | 提交、合并主线、`rl task test`（改动一） |
| `rl task test`（研究员，通过） | 任务之外的分支和工作树（改动二）；`rl task deliver`（改动一） |
| `rl task deliver`（研究员） | 没记清理的尝试（改动三）；任务之外的分支和工作树（改动二）；可以结束回合 |
| `rl task accept`（科学家） | 没清理的尝试（改动三）；工作树和分支的删除命令（改动二）；这个 stage 的下一步（改动一） |
| `rl task cancel` | 工作树和分支（改动二） |
| `rl decide --final`（路线的判定） | 名下还在的工作树和分支（改动二）；`rl task deliver`（改动一） |
| `rl task deliver`（科学家，假设任务） | 名下还在的工作树和分支（改动二） |
| `rl task accept`（协调者，假设任务） | 排程表（已有）；路线的工作树和分支，等科学家的会话关了再删（改动二） |
| `rl pack`（研究员、科学家） | Next 块：同一个 `next_steps` |

## 6. 不做的事

- rl 自己删工作树、分支或产物（11-30 设计 2.2）。rl 的作业包装也不接上清理：它只管开始和结束的观察。科学家想让作业跑完就清，把删除代码写进项目自己的程序即可。
- 不改合并的走向，比如让子任务先并进假设任务的分支（待确认 1）。
- 不删远端的任务分支（待确认 4）。
- 不给留下的分支、没清理的尝试记旗标，也不因此拒绝交付。
- 不加会叫醒会话的条目：和清理有关的条目都只列出。
- rl 不提供通用的产物删除器：哪些文件是产物、写在哪里，只有项目代码知道。
- 不改准备任务的记录。

## 7. 待确认事项

1. **“合并”的含义。**
   - 现状：所有交付在验收时直接并入主线；科学家从不把研究员的分支并进自己的分支。
   - 用户说“合并并清理分出去的分支”。若是指先把子任务并进假设任务的分支、路线结束时再并入主线，合并补测、候选分支、派发等待都要重做，而且看不出要防的损失。
   - 建议：合并就是现在的验收（并入主线），清理是验收之后的事。
2. **清理要不要记录。**
   - 建议记：`rl run cleanup --record`，格式 13。理由见 4.4。
   - 另一种：不加命令、不升格式，只在交付说明里写清理过哪些尝试。代价是 `rl task check` 继续把删掉的地址当成还在，交付和验收也列不出漏掉的尝试。
3. **默认谁、什么时候调删除代码。**
   - 建议：执行者在导入之后调。存储最早腾出来，也省一轮往返；要先看结果的，科学家用参数留下，或者在派发说明里写“验收后再删”。
   - 另一种：一律由科学家在验收后调。科学家能看完结果再定，但 checkpoint 要多留一段时间，验收也多一步。
4. **远端 origin 上的任务分支。**
   - 现状：`rl compute sync` 会推送任务分支，从来不删。
   - 建议这次不删。远端那份相当于备份；要删，得先确认主线已经推上去，否则远端作业按提交取代码会取不到。
5. **子代理的独立工作树。**
   - 12-07 的 guide 让 Claude 子代理不用 `isolation: worktree`。用户这次说研究员要合并、清理自己子代理的分支。
   - 建议：只有一个子代理时，照旧在任务工作树里干活；几个子代理同时改代码时，允许各开一个工作树，交付前收掉（3.2）。
6. **核心流程从卡上移走多少。**
   - 12-07 把核心流程留在卡上。
   - 建议：卡上留骨架，步骤的命令和参数交给命令输出和 pack 的 Next 块（2.3）。
   - 另一种：卡不动，只补 2.2 里断开的几处 `next`。这样省不了字数，但改动最小。

## 8. 实施顺序、评审与发布

1. **改动一**（不改记录格式）：`progress.py`；各关键命令接上；pack 的 Next 块；缩短卡；guide 在情况出现时点名；流程测试。评审点 1。
2. **改动二**（不改记录格式）：`worktree_hint` 和 `removal_text`；`rl task test` 和 deliver 里的列出；取消；`rl doctor`；合并补测的重建；`rl guide subagents` 和卡。配测试。评审点 2。
3. **改动三**（格式 13）：manifest 的 `cleanup`；`rl run cleanup`；import、deliver、accept 的输出；staged source 的判断；workflow.md 和 configuration.md；冻结 schema-13。配测试。评审点 3。

改动一先做，因为改动二、三的提示都挂在它上面。每个评审点按 AGENTS.md 第 5 条，复用现有的 codex 评审窗口，最多三轮。版本号、dist 重建和 llm-opt 升级的时间由用户定。本文本身还没有送评审。

## 附录：卡片草稿（英文，与现有卡同语言）

只给改动最大的两张卡的主体部分。公共段、AUTHOR 段和 When 行由 `cards.card()` 照旧拼接。科学家主体从 3,181 字符缩到 2,365，研究员从 1,875 缩到 1,325。

```
# Role: scientist
You own the test of one route, from its release to its verdict. You plan everything it takes as tasks under your
hypothesis task; researchers or your subagents, on cheaper models, build and run. You never judge your own work:
reviewers do. Read the hypothesis's source document and docs/constraints.md (the pack names both) whole, once, at the
start. Each rl command prints your next step; the pack's "Next" says where you stand.
1. Aim: support or refute the hypothesis at the least time and compute: the cheapest test that could change your next
   decision first. The decision rule the document states is used as it is. A plan document is a reference, not a script.
   Plans go in research/work/T-x/; a choice worth keeping: `rl decide --kind route --targets H-x ..`. Pieces of
   the test are tasks, not new hypotheses.
2. Open a task when its work is at hand and choose who does it: a researcher (`rl task dispatch`) for evidence runs
   (dispatch seals the design), work that waits on remote jobs or must go on when your session stops, more than one
   or two tasks at once; a subagent of your own for work of minutes. Engineering: `rl task create --kind prep`; an
   experiment: `rl experiment add`, then its execute task, whose worktree takes your code, manifest and semantic tests.
   Code that writes outputs comes with code that deletes them; the manifest's `cleanup` is how you call it: keep
   statistics and key logs, delete checkpoints no later stage needs.
3. A delivery: check it, then accept or return it (the item gives the commands). What the user set (decision rule,
   scope, budget, constraints) is not yours: `rl request --stuck .. --options .. --recommend ..`. Once a task of yours
   is accepted or cancelled, remove its worktree and branch as the output says.
4. Your hypothesis is a route; its stages are yours. The tree may hold its first stages (kind stage, each statement
   a gate); add one as you go on, under the route or the stage you continue from: `rl hypothesis add --kind stage
   --parent H-x --title .. --statement "<what passes, what fails>" --purpose .. --cost ".."`. Experiments test it
   (`--hypotheses H-y`), its result is a verdict on it.
5. Verdict: a draft, a review, then final (the output of each gives the next). Deliver your task last, with no
   worktree or branch of yours left but its own.
```

```
# Role: researcher
You run one task in its worktree: an execute task (run the sealed experiment, record results and evidence) or a
preparation task (write code until its done check passes). You may fix engineering problems; the design (protected
scope, manifest, semantic tests) is not yours: a design problem is a blocker. Each rl command prints your next step;
the pack's "Next" says where you stand.
Execute task: runs follow the sealed manifest's arms and seeds: register, run, record, import, clean up, evidence,
test, deliver.
- Commit before registering an evidence run. --minutes is the expected duration for the overdue reminder, no cost.
- A job's end the executor reports (`rl run ended`) is not recorded again; while a long job runs you may end your turn.
- A result that does not say what it ran is not evidence. List every raw output, failed attempts' too, under
  `artifacts`. After an import, run the cleanup it prints and record it; delete nothing else nobody decided on.
- Checkpoints and other raw files stay out of Git.
Preparation task: write the code, commit, merge the mainline, `rl task test T-x` until the done check passes, deliver.
Before you deliver, merge your subagents' branches into the task's branch and remove their worktrees and branches.
Delivery and acceptance run no test: yours counts.
```
