# Smooth Research：关键命令之后给下一步；逐级合并；分支、工作树和实验产物谁开谁收

2026-12-08 · 第二版，第 7 节六项都已由用户定下；四个阶段已按第 8 节实现并各经评审（第 9 节记实际做法和偏离） · 基线：分支 `big-change/1201` 的 HEAD `8f83fb8`（记录格式 12，dist 构建 `2a0cc260b81831a8`，版本号 0.9.0）

用户 12-08 提出两点：

1. 在关键的 `rl` 调用之后给 agent 呈现下一步的提示，而不是一开始全部塞到上下文包里。
2. 重新梳理 git 分支清理和实验产物清理：
   1. 每个角色负责自己那部分的分支和工作树。研究员交付时只剩自己的一个分支和工作树，自己子代理的分支由它合并、清理；科学家和协调者在发出去的任务完成后，合并并清理分出去的分支和工作树。
   2. 每种生成产物的代码都配套删除产物的代码。怎么调用、给什么参数，由科学家决定。通常只保留统计数据和关键日志，删掉后续用不到的 checkpoint。

**第二版改了什么。** 第一版（`750dbcf`）末尾留了六项待定，用户 12-08 都给了答复（第 7 节）。第一版建议保留“交付直接并入主线”、不删远端分支；用户定为：子任务并入上一级的分支，远端分支也删。所以第 3 节重写，并加了第 3.2 节。第 7 节第 3 项是用户问的建议，写在 4.3，用户随后确认按建议做。

**怎么读。** 第 1 节是读当前代码得到的现状，第 2 到第 4 节是方案。按 AGENTS.md 第 4 条，本文是事前的参考，实现时按实际情况调整，改完再回写本文。

## 结论

- **改动一：关键命令之后给下一步。**
  - 现状：角色卡全是做法，每次开会话、每次压缩之后都整段重读；命令之间又有几处断开，比如导入结果之后、写完证据之后、评审答完之后，都没有下一步。
  - 做法：加一个函数，从记录现算“这个任务下一步做什么”。关键命令的输出和 pack 用同一个函数：命令之后打印当前这一步的确切命令（ID 填好），pack 开头放一块 “Next”。
  - 卡上的核心流程缩成骨架：科学家卡约从 5,000 缩到 4,300 字符，研究员卡约从 3,540 缩到 3,100。
  - 不改记录格式。
- **改动二：逐级合并；分支和工作树谁开谁收。**
  - 合并走向：子任务验收时并入上一级任务的分支。研究员的任务和科学家自己的准备任务并入路线（假设任务）的分支；路线被验收时，整条并入主线。没有上一级的任务（假设任务、协调者的公共准备任务）照旧并入主线。任务的分支从上一级的分支开。
  - 谁开谁收：分支和工作树由发出任务的一方（即验收者）在验收或取消后删除，远端的任务分支也删；子代理的分支由开它的会话在交付前并回、删掉。
  - rl 仍然不自己删，只打印命令、列出剩下的。
- **改动三：生成产物的代码配删除代码，由科学家定怎么调。** 实验 manifest 加 `cleanup`，里面是调用删除代码的命令和参数，随设计封存，经设计评审。
  - 执行者在导入每次尝试的结果之后调 `command`，用 `rl run cleanup --record` 记下来。
  - 要留给后面用的 checkpoint 写在 `keep` 里；路线结束时，由科学家按 `release` 放掉。
- **记录格式升到 13。** 任务记下自己并进了哪个分支（`merge_into`），尝试记下清理（`cleanups`）。两个字段都可选，迁移只改格式号。

研究数据库、实验封存、独立评审、运行核账都不变。三处改动都只是引导和记录：不拒绝任何操作，不加会叫醒会话的条目。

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
- **合并。** 验收用 `merge_candidate`（`gitops.py:325-345`）把交付提交和主线合成一个合并提交，再用 `move_mainline`（`gitops.py:394-411`）在主 checkout 里快进主线。工作树还停在交付提交上时，`follow`（`gitops.py:386-391`）把任务分支快进到合并提交。
  - 所有交付都直接并入主线。
  - 科学家从不把研究员的分支并进自己的分支，它在验收后把主线并进自己的分支，才看到这些工作（`pack.py:614`）。
  - 测试记录里存着当时主线的末端（`tasks.py:504`、`537`）。合并检查（`merge_state`，`tasks.py:885`）把“后来真的当过主线末端、又包含合并提交”的那些结果也算进去。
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

每一步的确切命令和参数，由前一步的命令打印出来，ID 已经填好。重开会话或压缩之后，pack 的 “Next” 块说明现在走到哪一步，代理不用回头重读整段流程（用户 12-08 同意，第 7 节第 6 项）。

- **一个函数，两处用。** 新模块 `progress.py` 里写一个函数 `next_steps(tx, project, task, role)`，从任务的记录算出下一步。关键命令的输出和 pack 都调用它，两处说的一定一样。
  - 只算自己手上的活。交接仍是收件箱条目（交付待查、作业结束、评审结论），`next_steps` 跳过已经是条目的事，不说第二遍。
  - 一次最多 3 行，约 400 字符。每行是一条能直接运行的命令，参数用记录里的值填好，填不了的留 `<…>`，后面跟半句为什么。
  - 调用者不是这个任务的持有者时（比如科学家替研究员导入结果），不打印这一块。
- **已有的 `next` 行不动。** 合并、排程表、extend-route、工作树这些行照旧，新行接在后面。
- **pack 的 Next 块**（KEEP，不裁），只给研究员和科学家。协调者的排程表本来就是它的 Next；评审和顾问的 pack 本身就是这一次的活。

`next_steps` 的算法：

- **研究员的 execute 任务**，按顺序取第一个没做完的：
  1. 封存设计里还有没登记的臂和种子：`rl run register --task T-x --request-id <unique> --arm A --seed s --minutes <expected>`。远端资源再接一句 `rl compute steps --attempt ATT-x`。
  2. 有在跑的尝试：说明它结束时会来条目，可以结束回合。
  3. 结束了、结果没导入的尝试（不是条目时）：`rl run import-result --attempt ATT-x --request-id <unique> --manifest @<运行目录>/manifest.json`，运行目录取自尝试登记时 rl 安排的位置。
  4. 导入了、还没记清理的尝试（改动三）：清理命令。
  5. 没有证据：`rl evidence add --task T-x --summary .. --level .. --results <这个任务可用的 RES>`。
  6. HEAD 上没有通过的测试：提交，把合并目标并进来（3.2），再 `rl task test T-x`。
  7. 以上都做完：`rl task deliver T-x --conclusion .. --limitations ..`，前面附上任务之外的分支和工作树（3.3）。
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
  - 路线的判定已经定稿，按顺序给出：
    1. 留了文件、还没 release 的尝试（4.3）；
    2. 名下还在的工作树和分支（3.4）；
    3. 路线分支不含主线末端时，先把主线并进来（3.2）；
    4. 最后 `rl task deliver T-x --conclusion ".."`。

### 2.2 关键命令和之后打印的内容

| 角色 | 命令 | 之后打印 |
| --- | --- | --- |
| 研究员 | `rl task claim`、`rl pack` | 第一步（`next_steps`） |
| 研究员 | `rl run register` | 怎么启动、怎么记开跑（现在在 `summary` 里，移到 `next`）；远端给 `rl compute steps` |
| 研究员 | `rl run record --state ended` | 导入命令，manifest 路径填好（执行器报的结束由 `rl run ended` 记，研究员看到的是作业结束的条目，条目本来就给导入命令） |
| 研究员 | `rl run import-result` | 清理命令（改动三）；还有没导入的尝试就列出来，否则写证据 |
| 研究员 | `rl evidence add` | 提交、合并目标并进来、`rl task test` |
| 研究员 | `rl task test`（通过） | 任务之外的分支和工作树（改动二）；`rl task deliver` |
| 研究员 | `rl task deliver` | 没记清理的尝试（改动三）；任务之外的分支和工作树；“科学家会收到，你可以结束回合” |
| 科学家 | `rl experiment add` | 建 execute 任务的命令 |
| 科学家 | `rl task create --kind execute` | 在它的工作树里写代码、manifest（含 `cleanup`）和语义测试，然后 `rl experiment set`；路线分支不含主线末端时的提醒（3.2） |
| 科学家 | `rl experiment set` | 设计提交上 `rl task test`，然后 `rl review request` |
| 科学家 | `rl task test`（设计提交，通过） | `rl review request T-y` |
| 科学家 | `rl task dispatch` | 设计里没有 `cleanup` 时提醒一句（改动三）；“研究员会收到，你可以结束回合” |
| 科学家 | `rl task accept`（子任务） | 并进了路线分支；没清理的尝试（改动三）；工作树和分支的删除命令（改动二）；这个 stage 的下一步 |
| 科学家 | `rl task cancel` | 工作树和分支（改动二） |
| 科学家 | `rl decide --final`（路线的判定） | 2.1 的四项 |
| 协调者 | `rl task create --kind hypothesis` | `rl task release T-x` |
| 协调者 | `rl task accept`（假设任务） | 排程表（已有）；路线的工作树和分支，等科学家的会话关了再删（改动二） |
| 评审 | `rl review answer` | “作者会收到”；还有别的条目就说有几条，没有就说可以结束回合 |
| 顾问 | `rl advise answer` | 同上 |

协调者的排程表里，“现在可排”的行附上 `rl task create --kind hypothesis --targets H-x --priority .. --reason ".."`。12-07 的实现记录说过：表里不打印这条命令，卡上就得留着排程命令。表里有了，卡上那段就能缩。

### 2.3 卡上移走什么

| 卡 | 段落 | 现长 | 之后 | 去处 |
| --- | --- | ---: | ---: | --- |
| 科学家 | 第 2 步（开任务、选谁做、prep 和实验的命令） | 1,192 | 约 680 | 留“选谁做”的判断，加产物删除代码一句（改动三）；命令和参数交给 2.2 的输出 |
| 科学家 | 第 3 步（交付） | 493 | 约 340 | 条目本来就给命令；关于原始产物的一句由改动三替换；加一句验收并进路线分支、收工作树和分支 |
| 科学家 | 第 5、6 步（判定、交付） | 329 | 约 220 | 命令由前一步的输出给；加一句路线由协调者验收并入主线 |
| 研究员 | 执行任务第 1–5 步和准备任务一段 | 1,551 | 约 960 | 留防过损失的几条规则（先提交再登记、`--minutes` 只用于提醒、执行器报的结束不再记、说不清跑了什么的结果不算证据），命令交给输出；加清理一句、子代理一句 |
| 协调者 | Scheduling 段 | 391 | 约 150 | 排程表的行给命令 |

估计：
- 科学家卡约从 5,000 缩到 4,300；
- 研究员卡约从 3,540 缩到 3,100（含新加的 `subagents` When 行）；
- 协调者卡约从 3,084 缩到 2,850。

附录是科学家卡和研究员卡的草稿，按草稿实测。英文约 4 个字符一个 token：科学家每次回复少读约 175 个 token，研究员约 110 个。

### 2.4 guide 在情况出现时点名

能从记录看出来的情况，由命令输出或条目写出 `rl guide <主题>`，不再只靠卡末的 When 行：

| guide | 点名的地方 |
| --- | --- |
| `review-talk` | 评审结论条目，这一轮留下未结的中、高级发现时 |
| `remote-runs` | `rl run register --resource R`，R 是远端资源时 |
| `stages` | stage 的判定以 challenged 定稿时 |
| `budget` | 协调者的 usage-line 条目 |
| `subagents` | 科学家 `rl task create --kind prep` 时（研究员靠 When 行；交付前没收掉的，`rl task test` 和交付会列出来，见 3.3） |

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

## 3. 改动二：逐级合并；分支和工作树谁开谁收

### 3.1 规则

- **子任务进入上一级的分支**（用户 12-08）。层级是：子代理的分支 → 任务的分支 → 路线（假设任务）的分支 → 主线。没有上一级的任务直接并入主线。
- **谁开谁收。** rl 在建任务、放行、认领、派发时，替发出任务的一方建分支和工作树：
  - 协调者放行的：假设任务、公共准备任务；
  - 科学家建的：execute 任务、它自己的准备任务。

  任务结束后由这一方收：验收时并入上一级（`rl task accept`），然后删工作树和分支，本地和远端都删。取消的任务由取消的一方收。会话给自己的子代理另开的分支和工作树，由这个会话在交付前并回任务分支、删掉；交付时，这个任务只剩自己的一个分支和一个工作树。
- **rl 仍然不自己删。** 11-30 设计 2.2 的理由不变：有没有会话或后台进程还在用、子模块里有没有只在本地的历史、被忽略的已登记结果有没有副本，验收者看得到，rl 看不到。rl 在该收的时候打印确切的命令，并列出还留着的。

### 3.2 合并走向：并入上一级的分支

**合并目标。** 每个任务有一个合并目标：沿 `part_of` 往上，最近一个还没结束、有分支的上级任务的分支；没有这样的上级时就是主线。
- 研究员的 execute、prep 任务，以及科学家自己的 prep 任务：路线的分支。
- 假设任务、协调者的公共 prep 任务、旧记录里的 phase 和 tree 任务：主线。
- 上级已经结束时（比如路线先交付、被验收了，名下还有任务）：再往上找，最后是主线。

**分支的起点。** 任务的分支从合并目标的末端开。现在一律从主线开（`gitops.make_worktree`）。
- 上级分支不含主线末端时，`rl task create` 提醒科学家先把主线并进路线分支，新任务才有那些代码。这种情况多见于两种：升级前就开始的路线；路线依赖的公共 prep 任务刚并入主线。

**验收。**
- **合并提交**由交付提交和合并目标的末端合成。现在 `merge_candidate` 固定用主线。
- **移动合并目标：**
  - 目标是主线：同现在，在主 checkout 里快进（`move_mainline`）。
  - 目标是上级任务的分支：在检出这个分支的工作树里 `git merge --ff-only`，科学家的工作树里马上就有子任务的代码。没有工作树检出它时，用 `git update-ref refs/heads/<分支> <新> <旧>`。
  - 工作树里有未提交的改动挡住时，和现在主 checkout 拒绝一样，记为没合并，并说明是哪个工作树、怎么办（提交或暂存后再 `rl task accept`）。
- **记下并进了哪个分支。** 任务的新字段 `Task.merge_into`；旧记录没有它，就是主线。
- **合并检查**（merge-check、merge-failed）照旧，对象换成合并目标：
  - 合并提交没有通过的测试时，验收者在子任务的工作树里检出合并目标的末端再测。
  - 测试记录多记一项：当时合并目标的末端。现在记的是主线末端（`tasks.py:504`、`537`），旧记录照旧读。
  - 撤回一次合并（`git revert -m 2`）也在合并目标上做。
- **其余照旧。** 合并冲突退回交付者：“把 <合并目标> 并进你的分支，测试后再交付”。`follow` 把子任务分支快进到合并提交。

**路线的验收。** 协调者验收假设任务时，整条路线的代码一次并入主线。假设任务没有测试命令，这一步没有合并检查；现在也没有，只是以前路线分支里只有文档。为了少出问题：
- 科学家交付假设任务时，路线分支不含主线末端，就提示先把主线并进路线分支、解决冲突，再交付。研究员交付时得到的也是这条提示。
- 协调者验收时主线又动了、合出冲突：照旧退回科学家。
- 语义上的冲突没有专门的测试，会在之后从主线开的任务的测试里出现。

**前置任务。**
- 同一上级下的兄弟任务：前置任务一验收，后继任务的分支从上级分支开，就已经有它。现在 `_after_accept` 说的是“从主线开”。
- 前置任务的合并目标不是后继任务的起点时（比如前置是公共 prep 任务，在主线；后继在路线分支下），提示改成“把 <前置任务的合并目标> 并进你的分支”。后继任务已经开工的，也给同样的提示。

**用户要的效果和代价。**
- 路线的代码在路线结束前不进主线，别的路线看不到它；科学家的工作树里能看到整条路线的代码。
- 路线之间的集成推迟到路线结束：文本冲突在协调者验收时出现，语义问题没有专门的合并测试。
- 一条路线跑得越久，路线分支离主线越远。路线要用主线上的新东西（比如公共 prep 任务）时，科学家把主线并进来。

**要改的地方**（按模块列范围，实现时逐个核对）：
- **gitops**：
  - `make_worktree` 的起点；
  - `merge_candidate`、`move_mainline` 加上合并目标；
  - `fork_point` 改成和合并目标的分叉点。评审的差异、受保护范围的改动都从这里算；按主线算，会把上级分支里别的子任务的改动也算进来。
- **tasks**：
  - `_merge`、`_record_accept`：目标、`merge_into`、移动失败的说法；
  - `merge_state`：“后来真的当过末端的提交”改按目标算；
  - `test` 记下目标末端；
  - `_after_accept` 里后继任务的起点；
  - `claim`、`_deliver_work` 里的合并提示；
  - `_deliver_scientist` 的 `outside-work-dir`：只看科学家自己的非合并提交，子任务带进来的改动不算；
  - 冲突的说法。
- **inbox**：merge-check、merge-failed、merge-conflict、prerequisites-accepted 的说法和步骤（`inbox.py:456-490`、`557`、`602`、`1478-1527`）。
- **verify**（`rl task check`）：mainline 一行、受保护范围一行（`verify.py:49-62`、`225-238`）。
- **pack**：
  - 任务段写出合并目标（研究员卡草稿里的 “the pack names it”）；
  - 等前置任务的一行（`pack.py:580`）：现在写“然后把主线并进来”“分支从主线开”；
  - 交付物路径的一行（`pack.py:614`）：现在写“验收并合并主线之后，在你自己的 checkout 里”；并入路线分支后，验收完就在科学家的工作树里。
- **refs**：“主线在它之后有 N 个提交”（`refs.py:189`）。
- **文字**：cards、guides、workflow.md、`rl task create --help`（`cli.py:1197`）里“合并主线”的说法。
- **不变**：协调者的 explanations 和 glossary 直接提交在主线（`research.py:1125-1139`）；候选分支 `sr-accept/…`；公共 prep 任务交付即验收。

**进行中的项目。** 升级以后：
- 已经并入主线的子任务不动；
- 之后验收的子任务并入路线分支；
- 之后新建的子任务从路线分支开。

路线分支如果早于那些已并入主线的子任务，新任务会缺它们的代码。上面“分支的起点”里 `rl task create` 的提醒，就是为这种情况准备的。

### 3.3 研究员（以及用子代理干活的科学家）

- **何时另开工作树**（用户 12-08 同意，第 7 节第 5 项）。只有一个子代理时，照旧在任务的工作树里干活，不另开分支。要同时让几个子代理改代码时，可以给每个子代理一个自己的工作树：Claude 用 `isolation: worktree`，Codex 从任务分支 `git worktree add -b <名字> <路径>`。条件是交付前把它们的分支 `git merge` 进任务分支，再删掉它们的工作树和分支。
  - `rl guide subagents` 改成科学家和研究员共用，写上这一条；研究员卡因此多一行 When。
  - 12-07 那句“Claude 不用 `isolation: worktree`”改掉。
- **rl 列出任务之外的分支和工作树。** 在 `rl task test`（交付前最后一步）和 `rl task deliver` 的输出里列出，只警告，不拒绝，也不记旗标：
  - (a) rl 没建的 linked worktree：不是记录里的任务工作树，也不是 rl 的 staged source。
  - (b) 本地分支里，除了主线和 rl 自己的名字（`sr/…`、`sr-accept/…`），带着主线没有的提交的分支，一次 `git branch --no-merged <主线>` 就能取到。
  - 每项附上命令：并进来 `git -C <任务工作树> merge <分支>`；删掉 `git worktree remove <路径>`、`git branch -d <分支>`（并进任务分支以后，在任务工作树里 `-d` 能删）。
  - 能看出和这个任务有关的排在前面，标成“这个任务的”：工作树在这个任务的工作树里面，或者分支和这个任务分支共有主线之外的提交。其余标“仓库里别处的”，可能属于别的会话，由研究员自己判断。
  - 判断不依赖 Claude 把工作树放在哪里（本仓库那一例在调用者仓库顶层的 `.claude/worktrees/` 下）。
- **为什么不记旗标。** 留下的分支和工作树，看磁盘和 git 就知道；验收者删工作树时 rl 会再查一次（3.4），`rl doctor` 也会列。再记一个旗标，防不了更多的损失（原则 4）。

### 3.4 科学家和协调者：验收或取消之后收掉

- **验收。** `worktree_hint` 改两处：
  1. 没有要等的事时，除了 `git worktree remove <path>`，再给删分支的命令，本地和远端都给（3.5），去掉“分支保留”。
  2. 工作树里面还有别的工作树时（3.3 的 (a)），先列出它们，因为 `git worktree remove` 遇到它们会拒绝。

  其余照旧：还有要等的事（合并补测、子任务、作业、结果）就先列出，等它们结束；从这个工作树读过的已登记结果照旧列出。
- **协调者验收假设任务。** 同样的提示，多一句：等 `scientist-Hx` 的会话关了再删，因为它的会话目录就是这个工作树。验收本来就会关掉这个会话，或者给出关掉它的命令（`_after_accept` 的 `close`）。科学家名下还留着的子任务工作树和分支也一并列出：它们挡不住删路线的工作树，但说明科学家没收完，协调者可以替它收，也可以去问。
- **取消。**
  - `rl task cancel` 的输出给同一段提示，前面多一句：等持有者的会话停下再删。
  - 分支上有合并目标没有的提交时（取消的任务通常如此），提示列出这些提交，删不删由取消的一方决定（3.5）。
  - `cleanup_waits`、`cleanup-worktree` 条目和 `rl doctor` 都覆盖取消的任务。010-012 设计 5.3 说过“不扩展到取消的任务”，这里改掉：用户这次的规则覆盖所有发出去的任务。
- **科学家交付假设任务。** `rl task deliver` 给出 2.1 路线定稿后的前三项（`rl decide --final` 给路线定稿时先提一次）。都是警告，不拒绝。这样“交付时只剩自己的一个分支和工作树”对科学家也成立。
- **收件箱。** `cleanup-worktree` 条目照旧只列出、不叫醒，内容同上，加上分支。

### 3.5 删分支的命令（本地和远端）

- **本地：能删的时候。** 只在合并目标已经包含分支末端的提交时给删除命令。命令是 `git update-ref -d refs/heads/<分支> <提交>`：只有分支还停在 rl 刚核对过的那个提交上才删；之后又有了提交，命令就报错，什么也不丢。
- **为什么不用 `git branch -d`。** 任务分支被 `rl compute sync` 推送过（带 `-u`）之后有了上游，`-d` 改按上游判断是否已合并。`follow()` 把本地分支快进到合并提交以后，上游就落后了，`-d` 会拒绝删一个合并目标已经包含的分支。
- **远端**（用户 12-08：删）。本地删除命令之后，如果 `rl compute sync` 推送的那个远端也有这个分支，接着给 `git push <远端> --delete <分支>`。
  - 前提：远端上有一个留着的分支已经包含它，也就是合并目标在远端的那份。判断按上次推送或获取时的远端跟踪分支（`git branch -r --contains <提交>`）。
  - 还不包含时，先提示推送合并目标（在它的工作树里 `rl compute sync`），再删。
  - 理由：远端工作区的裸仓库 `fetch --prune` 远端的全部分支（`compute.py:869-878`），远端作业按提交取代码；提交只要还在远端的某个分支上，就取得到。
- **不能删的时候。** 合并目标没有包含它时（取消的任务，或者验收后分支上又有了提交），rl 不给删除命令，只列出那些提交，最多 5 个。
  - 这些提交上登记过运行的，再列出运行的编号：删掉分支，这些运行的代码就只剩记录里的提交号，迟早被 git 回收。
  - 留不留由取消的一方定；要留就打个标签，要删就自己写 `git branch -D`。
- **合并补测的重建步骤不再依赖分支。** 改成 `git worktree add --detach <path> <合并目标的末端>`。现在的写法是先按分支建，再 detach。

### 3.6 rl doctor

“worktrees of accepted tasks still there” 扩成以下几项：
- 已结束任务（验收的或取消的）还在的工作树和分支，本地分支和远端跟踪分支都算；
- 3.3 的 (a)、(b)；
- rl 名字之外、已经并进主线的分支（删了不丢提交）；
- 目录已经不在、git 里还记着的工作树（prunable）。这一项只列出，并写明 `git worktree prune` 会清掉它们的记录，连同 `.git/worktrees/<名字>/modules/` 下的子模块仓库一起清掉（11-30 设计 2.1）。

JSON 加 `kept_branches` 和 `extra_worktrees`。

### 3.7 验收

- **合并走向：**
  - 研究员的任务验收后，路线分支（科学家的工作树）快进到合并提交，主线不动；路线验收后，主线才有这些代码。
  - 科学家工作树里有未提交、又和合并冲突的改动：验收记为没合并，说明是哪个工作树。不冲突的未提交改动照样快进。
  - 兄弟任务的前置关系：后继任务的分支从路线分支开，含前置任务的代码；前置是公共 prep 任务时，提示把主线并进来。
  - 合并检查：子任务的合并提交没测过时，merge-check 的步骤是在子任务的工作树里检出路线分支的末端；测试记录记下目标末端；merge-failed 的撤回在路线分支上做。
  - 评审：子任务设计评审的差异和受保护范围，从和路线分支的分叉点算，不含兄弟任务的改动。
  - `outside-work-dir`：路线分支里有子任务的代码，不报；科学家自己在路线分支上改了代码，照报。
  - 上级先结束：路线已被验收，名下还有一个任务，后来被验收时并入主线。
  - 进行中的项目：格式 12 的项目升级后，已并入主线的子任务照旧；新子任务并入路线分支；路线分支缺主线末端时，`rl task create` 会提醒。
- **子代理留下的。** 研究员用一个 `isolation` 工作树的子代理改代码：并回并删除之后，`rl task test` 和交付都不再列出；没删时会列出，路径和分支名都对，并标成“这个任务的”。
- **doctor。** 像本仓库那样的 prunable 记录会出现在 `rl doctor` 里。
- **删分支：**
  - 分支被 `follow` 快进过、又带上游（测试里 `push -u` 到一个本地裸仓库）：打印的 `update-ref` 命令能删掉它。
  - 打印之后分支又提交了一次：命令失败，那次提交还在。
  - 远端：合并目标已推送时给出 `push --delete`，能删掉；没推送时先提示推送。
- **取消。** 取消的任务有自己的提交、上面还登记过运行：不给删除命令，列出提交和运行。
- **科学家交付。** 子任务的工作树还在时，科学家交付假设任务会列出它；删掉之后不再列。
- **合并补测。** 工作树和分支都删了，按提示重建之后，`rl task test` 能跑。
- **改已有的测试。** `tests/test_worktree_cleanup.py` 按新文字改；`tests/test_cards.py:122` 和所有断言“the branch stays”或“并入主线”的测试都要改。

**原则 4。**
- **防的损失：**
  - llm-opt 累计 30 个工作树，每个带一个 `.venv`，都在 NFS 上，用户只好手写规则（11-30 设计 009）；
  - 分支从来不删，本地和远端都只增不减；
  - 子代理留下的工作树和分支，本仓库就有一个。
- **用户的决定：** 合并走向和删远端分支由用户 12-08 决定。用户要的是路线的代码在路线结束前留在路线里，科学家在自己的工作树里看到整条路线。
- **更短的做法：** rl 不删，只在交付前的测试、交付、验收、取消时给出 git 自己的命令，并列出剩下的。新记录只有 `merge_into` 一个字段，不加旗标。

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
  command: python -m e1.clean --run "$SR_RUN_DIR" --arm "$SR_ARM" --keep-final-checkpoint-of w02   # 导入后，执行者调
  keep: w02 的最终 checkpoint，留给 stage H-0007 评测                                               # 可选：例外
  release: python -m e1.clean --run "$SR_RUN_DIR"                                                   # 有 keep 时写：放掉留下的文件
```

- **`command`。** 一条 shell 命令，在运行目录所在的机器上、在项目代码的目录里跑。rl 打印时先设好这几个环境变量：
  - `SR_RUN_DIR`：这次尝试的运行目录，取自尝试登记时 rl 安排的位置（`Attempt.resource.run_dir`）；
  - `SR_ATTEMPT_ID`、`SR_ARM`、`SR_SEED`。

  打印出来的是一个子 shell：先 `export` 这些变量，再 `cd` 到代码目录，最后执行命令。用环境变量和结果 manifest 已有的 `$SR_ATTEMPT_ID`、`$SR_SPEC_DIGEST` 一致，不另造占位符语法。注意不能写成 `VAR=x cmd "$VAR"`：同一行里的 `$VAR` 会先展开成空。
- **`keep`。** 只写例外：统计和关键日志之外还留什么、留给谁用。
- **`release`。** 有 `keep` 时写：没有谁再用那些文件时，删掉它们的调用。通常是同一份删除代码，换参数。设计评审时，有 `keep` 却没有 `release`，算低级发现。
- **简写。** `cleanup` 也可以只是一条字符串，就是 `command`。
- **按臂不同。** 命令里用 `$SR_ARM`，交给删除代码自己分。
- **解析。** `manifest.parse` 检查：`cleanup` 是字符串，或者是带字符串 `command` 的映射；`keep`、`release` 是字符串。它随设计封存、计入摘要（现在未知键已经是这样）；改它就是实验的一次新修订。
- **没写 `cleanup` 的设计照旧可以派发。** `rl task dispatch` 的输出提醒一句：没有 cleanup，派发说明要写原始产物怎么处理。不拒绝，不记旗标。设计评审也会指出来。

### 4.3 谁在什么时候调（用户 12-08 确认）

用户的倾向：执行者在导入后调，由科学家告诉执行者要留什么（checkpoint 等大文件留给后面用）；科学家验收后再调，会增加科学家的工作量。我照这个方向建议分三层，用户确认按此做：

- **平常的删除：执行者在导入后调 `command`。**
  - 执行者是研究员，或者做试跑的科学家。
  - `rl run import-result` 的 `next` 打印填好的命令和在哪里跑：本地就是本地；远端资源按它的连接方式包好，和 `rl compute steps --cleanup` 一样。
  - 失败的尝试，在导入部分结果或 `rl run handled` 之后同样调；还要从它的 checkpoint 接着跑时，等重试结束再调。
- **科学家怎么告诉执行者留什么。**
  - 设计时写进 manifest：用 `command` 的参数和 `keep`。它们随设计封存，评审看得到，执行者每次导入都拿到同一份。
  - 派发时才想到要多留的，写在派发说明里。执行者照办，`--record` 时写实际跑的命令（4.4），记录如实。
  - 科学家不用每次验收都去删。
- **留下的大文件：路线结束时放。**
  - 科学家交付假设任务时，rl 列出这条路线下留了文件、还没记 release 的尝试，以及填好的 `release` 命令。
  - 科学家自己跑，或者交给子代理，然后记下来（`rl run cleanup ATT-x --release --record ..`）。
  - 后面的路线还要用的，就不跑，在交付说明里写给谁用。
  - `rl doctor` 列出路线已结束、留下的文件还没 release 的尝试。
- **为什么这样分。** 科学家的工作量是：设计时多写一两个参数，每条路线结束时跑一组打印好的命令。其余删除都由执行者在导入后做，存储最早腾出来，也没有往返。让科学家验收后再调，工作量随尝试数增长，checkpoint 也要多留一段时间。
- **导入之前不能调。** 导入时 rl 还要读运行目录里的 `manifest.json`、`end.observation.json` 和 `source_check.*`。删除代码默认也留下它们：文件小，而且是出处。
- **staged source 放在产物之后清。** 在远端调删除代码，要用 staged 的那份代码。`compute.cleanup_hint` 和 `rl compute steps --cleanup` 判断一个 stage 能不能删时，用的是 `runs.settled`（`compute._done`，`compute.py:1266`）。对 manifest 里有 `cleanup` 的尝试，再加一个条件：它的 `command` 已经记下清理（4.4）。`release` 晚得多，不等它；那时代码可以从合并目标再 stage 一次。

### 4.4 记录：`rl run cleanup`

- **打印。** `rl run cleanup ATT-x [ATT-y…] [--release]` 只读，打印每个尝试的命令（`command`，或者带 `--release` 时的 `release`）、变量填好、在哪里跑，以及 manifest 里的 `keep`。
- **记录。** `rl run cleanup ATT-x --record --exit N [--release] [--ran "<实际跑的命令>"] [--log <文件>]`，记下：
  - 谁、什么时候；
  - 哪一种调用（`command`、`release`，或者跑的命令和这两种都不一样时记 `other`，并附上实际的命令；实现时的字段见 9.4）；
  - 退出码；
  - 输出的最后几行（和 `rl task test --record` 记测试输出的做法一样）。

  记在尝试的新字段 `cleanups` 上，是一个列表，同一次尝试可以清理多次；另写一条 `run.cleanup` 事件。
- **显示。**
  - `rl task check` 和 `rl show RES-x` 在产物行旁写“已由 ATT-x 的清理处理”，带时间、哪一种调用和退出码；留了文件的写 `keep` 的原文。
  - `rl task deliver` 对 manifest 里有 `cleanup`、却没记 `command` 清理的尝试给警告（不拒绝，不记旗标）；`rl task accept` 列出这些尝试和命令。
- **记录格式升到 13**，和 `Task.merge_into`（3.2）一起升。新字段都是可选的，迁移只改格式号，和 11、12 一样；两部分都做完后，冻结 `tests/fixtures/projects/schema-13`。
- **为什么要记**（用户 12-08 同意，第 7 节第 2 项）。产物删了以后，结果记录里还写着“本地核对过，摘要是 …”。没有清理记录，后来读记录的人（科学家、评审、用户）分不清是有意删的还是丢了，`rl task check` 也会一直把删掉的地址当成还在。记下来，显示时才能如实说。

### 4.5 和已有流程的关系

- **派发说明。** manifest 有 `cleanup` 时，派发说明只写例外（要多留的）；没有时照旧写处置（12-07 改动五）。
- **`rl guide artifacts` 改写成三步：**
  1. 先跑导入时打印的清理命令；
  2. 清理没覆盖的文件，按派发说明处理；
  3. 两者都没覆盖的，保留原样。
- **卡。**
  - 研究员卡第 3 步的两句（“按派发说明处置”“只删有人决定过的”）换成：跑导入时打印的清理命令，并记下来。
  - 科学家卡第 2 步加一句，写 4.1 的规则、`keep` 和 `release`；第 3 步关于原始产物的那句删掉，因为验收输出会列出没清理的尝试。
  - 评审卡的设计评审部分加一句，写 4.1 的规则。
- **工作树。** 本地运行的输出放在任务工作树里时，删工作树会把留下的统计和日志一起删掉，被忽略的文件也一样。验收的工作树提示照旧列出“从这个工作树读取过的已登记结果”。删除代码留下的东西，要放在工作树之外，或者小到可以提交。
- **`rl doctor`。** 被清理删掉的文件不报，现在就不报；清理改写了留下的文件会报，现在就会。

### 4.6 验收

- **manifest。** 带 `cleanup`（字符串形式和映射形式都试）的解析通过，并随设计封存；不带的，派发输出会提醒。
- **导入后打印的命令。**
  - 本地运行：`SR_RUN_DIR` 指向 `research/artifacts/ATT-x`；
  - 远端运行：按连接方式包好；
  - 没有 rl 安排的运行目录时：说明要自己设 `SR_RUN_DIR`。
- **用一个假的删除脚本走一遍。** 正常走：导入 → 清理 → `--record` → `rl task check` 显示已处理 → 交付不警告。漏掉一个尝试时：交付警告，验收列出。
- **派发说明里多留的。** 执行者跑了别的命令，`--record --ran ..` 记成 `other`，显示时有实际的命令。
- **release。** 路线交付时列出留了文件的尝试和 `release` 命令；记下以后不再列；路线结束、还没 release 的，`rl doctor` 会列。
- **staged source。** 有 `cleanup` 的尝试没记清理时，它的 staged source 不列为可删；记了以后列出。
- **拿现场的两组情形核对新文字。**
  - MSG-0239–0241：18 个 checkpoint 按新规则在导入后由删除代码处理，不再等人决定。
  - MSG-0351/0352：要保留的 126 个原始单元写在 `keep` 里，路线结束时按 `release` 放掉。
- **schema-13。** 冻结项目；从 12 升级。

**原则 4。**
- **防的损失：**
  - MSG-0239–0241 的 18 个 checkpoint 一直没人决定；
  - 以 RES 为主题的问题有 28 条（12-07 计划第 1 节）；
  - 派发说明是文字，每个执行者都要自己把它解释成删除操作。
- **更短的做法：** 删除本身交给项目代码，这是确定性的工具。rl 只加 manifest 的三个键、一条命令（打印和记录）和一个字段。

## 5. 三处怎么串起来

| 时刻 | 输出里有什么 |
| --- | --- |
| `rl run import-result` | 清理命令（改动三）；然后的下一步：还有没导入的尝试，或者写证据（改动一） |
| `rl evidence add` | 提交、合并目标并进来、`rl task test`（改动一） |
| `rl task test`（研究员，通过） | 任务之外的分支和工作树（改动二）；`rl task deliver`（改动一） |
| `rl task deliver`（研究员） | 没记清理的尝试（改动三）；任务之外的分支和工作树（改动二）；可以结束回合 |
| `rl task accept`（科学家） | 并进了路线分支（改动二）；没清理的尝试（改动三）；工作树和分支的删除命令（改动二）；这个 stage 的下一步（改动一） |
| `rl task cancel` | 工作树和分支（改动二） |
| `rl decide --final`（路线的判定） | 留下的文件和 `release`（改动三）；名下还在的工作树和分支、主线并进路线分支（改动二）；`rl task deliver`（改动一） |
| `rl task deliver`（科学家，假设任务） | 上一行除 `rl task deliver` 以外的各项（警告） |
| `rl task accept`（协调者，假设任务） | 排程表（已有）；路线并入主线；路线的工作树和分支，等科学家的会话关了再删（改动二） |
| `rl pack`（研究员、科学家） | Next 块：同一个 `next_steps` |

## 6. 不做的事

- rl 自己删工作树、分支或产物（11-30 设计 2.2）。rl 的作业包装也不接上清理：它只管开始和结束的观察。科学家想让作业跑完就清，把删除代码写进项目自己的程序即可。
- rl 不替路线分支合并主线。路线分支要主线上的东西时，由科学家自己合并：rl 不在任何分支上自动做合并提交，验收的合并除外。
- 路线并入主线时不加专门的合并测试（3.2 的代价）。
- 不给留下的分支、没清理的尝试记旗标，也不因此拒绝交付。
- 不加会叫醒会话的条目：和清理有关的条目都只列出。
- rl 不提供通用的产物删除器：哪些文件是产物、写在哪里，只有项目代码知道。
- 不改准备任务的记录。

## 7. 用户的决定（12-08）

1. **合并走向：子任务进入上一级的分支。** 用户：“让子任务进入上一级的分支”。见 3.2。第一版建议保留“直接并入主线”，没有采纳。
2. **清理要记录：** `rl run cleanup --record`，格式 13。用户：“记录”。见 4.4。
3. **谁调删除代码。** 用户：“执行者在导入后调的话，科学家可以告诉他需要保留什么（checkpoint 等大型文件留给后续要用），科学家验收后再调的话增加科学家工作量，你怎么建议”。建议写在 4.3，用户确认：“3 按建议”。即：
   - 执行者在导入后调；
   - 科学家在设计时用参数和 `keep` 定留什么，派发说明可以再加；
   - 留下的大文件，路线结束时按 `release` 放掉。
4. **远端 origin 上的任务分支：删。** 用户：“删掉”。见 3.5，前提是远端上的合并目标已经包含它。
5. **子代理可以各开工作树。** 用户：“可以”。交付前收掉，见 3.3。
6. **卡上留骨架。** 步骤交给命令输出和 pack 的 Next 块。用户：“按建议”。见 2.3。

## 8. 实施顺序、评审与发布

1. **改动一**（不改记录格式）：`progress.py`；各关键命令接上；pack 的 Next 块；缩短卡；guide 在情况出现时点名；流程测试。评审点 1。
2. **改动二 A：合并走向**（格式 13 的 `Task.merge_into`）：3.2 列的各处，配测试。评审点 2。这是三处里最大的一处：验收、合并检查、测试记录、评审差异、前置任务的提示都要跟着改。
3. **改动二 B：分支和工作树的清理**（本地和远端）：`worktree_hint`、`rl task test` 和交付的列出、取消、`rl doctor`、合并补测的重建、`rl guide subagents` 和卡，配测试。评审点 3。
4. **改动三**（格式 13 的 `Attempt.cleanups`）：manifest 的 `cleanup`；`rl run cleanup`；import、deliver、accept 和路线交付的输出；staged source 的判断；workflow.md 和 configuration.md。评审点 4。

改动一先做，因为后面的提示都挂在它上面；合并走向先于清理，因为删分支的条件（“合并目标已包含”）依赖它。格式 13 只升一次，两个字段一起，冻结 schema-13 放在最后。每个评审点按 AGENTS.md 第 5 条，复用现有的 codex 评审窗口，最多三轮。版本号、dist 重建和 llm-opt 升级的时间由用户定。本文本身还没有送评审。

## 9. 实施记录与偏离（12-08）

四个阶段都在分支 `big-change/1201` 上做完，各经一个评审点（`gpt-6.2-astra` 或 `gpt-6.2-sol xhigh`，复用同一个 codex 窗口，每点三轮）。末次全量测试 1322 项通过（222ed28）。版本号、dist 重建、llm-opt 升级都没动，时间由用户定。记录格式 13 现在包含三个可选字段：`Task.merge_into`、`Attempt.cleanups`、`Run.cleanup`；迁移只改格式号，`tests/fixtures/projects/schema-13` 已带 `cleanups` 重新冻结。本文本身还没有送评审。

| 阶段 | 提交 | 评审点 |
| --- | --- | --- |
| 改动一 | 9dc4e00，c947e1b、1a1a77d、7d1ac82 | 1（三轮） |
| 改动二 A | 761755c，f7f700c、d95d983、d208b50 | 2（三轮） |
| 改动二 B | ee8c599，66295ca、387f404、2757e30 | 3（三轮） |
| 改动三 | d8fe8d9，d43774d、55f29a0、222ed28 | 4（三轮） |

### 9.1 改动一

- **提示有时间预算。** 一整条提示共用一个期限；git 的问题放在记录锁之外、交接之后算；超时或出错时只是少一句提示，命令本身照常完成（原则 2：提示不能卡住命令）。2.1 没写这一点，是评审点 1 的结论。
- **各状态跟着记录走。** 测试模式、评审轮、判定、stage 和路线草稿、被替换或已退役的路线，提示都从记录里现算。评审轮按提交、设计和草稿对应。
- **测量只算命令之前出现的内容。** 同一个会话的 pack 一个会话只读一次。
- **卡。** 研究员卡的字数上限先在 2B 里提到 3100，改动三又提到 3150（总上限 10150），已同步 `docs` 和测试；科学家卡和评审卡仍在原上限内。

### 9.2 改动二 A：合并走向

按 3.2 实现，补了几处设计没写透的：

- 已交付或已结束的路线不再是合并目标。验收时第一次记合并，会再问一次实时的目标；这期间路线被交付或删掉的，改并到再往上的目标。
- `tasks._behind_mainline`：路线分支不含主线末端时，`rl task create` 提醒（3.2 已写，这是实现的名字）。
- `gitops.own_paths`：路线自己的交付只数科学家自己的提交，按路径把子任务合并带进来的东西排除在外。
- 合并的快进不覆盖被忽略的输出（`--no-overwrite-ignore`）；路线交付时还有子任务的合并检查没完成，标 `open-children`；验收进主线时，说一句期间结束的路线带进来了什么。

没采纳的评审意见和理由：

- **第 2 轮 #1，子任务验收和路线验收的竞争。** 要在两次写之间崩溃，或者同时跑两条命令；单用户流程里不会出现。路线在子任务合并还没完成时交付，已经标 `open-children`。
- **第 2 轮 #6，取消的路线在验收时不再提醒。** 取消路线的人知道它带着什么。
- **第 3 轮 #2，从切到别的分支的工作树交付路线。** 交付已经警告；把工作树切走是科学家自己的偏离。
- **路线已发布之后的回退去向。** 照原样；已发布的情形由修复任务处理。

### 9.3 改动二 B：分支和工作树的清理

新模块 `src/smooth_research/branches.py`，测试在 `tests/test_leftovers.py`。三轮评审之后，和 3.5 相比定下的做法：

- **远端分支。** 按远端自己的提交判断，推送删除时带 lease；没有保留的分支持有的远端末端不提供删除。
- **嵌套的工作树。** 按路径点名；父目录的删除命令说明会带走它，先删嵌套的。游离的提交（没有分支持有）在删工作树之前点名。
- **被检出的分支。** 别的工作树检出的分支等着；主检出上的分支（`Facts.on_main`）不拿自己和自己比，不给删除命令，改给一行“把主检出切回去”。
- **归属只按路径。** 主检出之外的工作树是不是这个任务的，只看路径：工作从哪里开始没有记录，早先按起点推断的做法去掉了。
- **不截断，也不乱给命令。** 条目视图给出完整的说明和每个嵌套工作树的游离提交；嵌套检查或游离提交检查被超时截断时，不给删除命令，只说“git 没答”。
- **不在锁里问 git。** 收件箱的合并命令用 `merge_where`（先探测）；交接、hook、观察者的一拍在待办计算里不列清理（`gitops.work_only`）。合并命令只出现在任务分支所在的检出里。git 输出宽容解码。

### 9.4 改动三：产物清理

- **清理的位置跟着 run 走。** `Run.cleanup = {design: <manifest 摘要>, cleanup: …}` 在登记时写下（试跑也一样），不放进 `spec`：放进去会改变重试的比较（评审点 4 第 2 轮）。没有这个字段的 run，只在 `spec.design.manifest_digest` 和任务封存的设计一致时才读任务的设计，否则当作没有。
- **清理记录的字段。** `{at, by, for: "command"|"release", exit, ran?, tail?}`。4.4 设想的第三种 `other`，实现成：`ran` 只在实际跑的命令和 manifest 不同时才记，显示时说“other”。只有退出码 0 算数；失败的显示为失败，欠的清理照旧列出。
- **“欠清理”。** 写过东西的尝试（已开始、结局是成功或失败、或有结果）、设计里有 `cleanup`、没有成功的 `command` 记录。staged source 的 `compute._done` 另要求不欠，按触及的 stage 分组算。
- **打印出来的块。** 一个子 shell：`export` 四个变量（rl 没安排运行目录时不设 `SR_RUN_DIR`），然后 `cd <代码目录> || exit 1`，最后是 manifest 的原文，不加缩进（里面的 heredoc 要能整段运行）。`cd` 失败就停，不管命令有几条语句。包远端或共享文件系统的 heredoc，分隔符取命令里没有的（`SR_EOF`，有冲突时加 `_`）。rl 没有给它安排位置的尝试不猜目录：不写 `cd`，说明要自己设 `SR_RUN_DIR`、在用过的检出里跑。代码检出已经没了（任务验收后工作树被收掉）时，块后说明：换一个代码检出跑，`SR_RUN_DIR` 不变，改 `cd` 那一行。
- **什么时候打印。** `import-result` 和 `handled` 只对已结束的尝试打印；还在跑的，它结束时再给命令。导入时只问它触及的 stage。
- **staged source。** 目标移除（`rl compute steps --cleanup --attempt`）只警告，不拒绝：列出同一份源码上所有还欠清理的尝试，命令照样打印。一个 stage 按“怎么到达”算同一个地方（`compute._reach`）：本地连接没有别的主机，两个主机标签的同一个共享文件系统是一个 stage；ssh 和 pi-env-mcp 带上主机和传输。
- **路线结束的列表。** 留了文件、还没记 release 的尝试，每一个都点名（前五个带 `keep` 原文，其余只列编号）；没写 `release` 的也列，并说明自己记 `--release --record`。
- **`rl run cleanup`** 的编号逗号或空格分开都行。

没采纳或缩减的：

- 记下 release 之后不提示删 stage，rl 也不替人重新 stage；块里只用文字说明（stage 可能已经没了，重新 stage 后记得放掉那一步写下的 claim）。
- 不保留被替换设计的历史 manifest：run 记下的是它登记时的 cleanup。
- 评审点 4 第 3 轮：只活过一个提交的 `spec.design.cleanup` 形状（d43774d）不迁移，那个形状没发布过。
- 运行用了和登记时不同的检出时，不为清理加“选检出”的选项：打印的 `cd` 一行就是要改的地方。

## 附录：卡片草稿（英文，与现有卡同语言）

只给改动最大的两张卡的主体部分。公共段、AUTHOR 段和 When 行由 `cards.card()` 照旧拼接。科学家主体从 3,181 字符缩到 2,479，研究员从 1,875 缩到 1,363。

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
   statistics and key logs, and only the checkpoints a later stage needs (`keep`, `release`).
3. A delivery: check it, then accept or return it (the item gives the commands). An accepted task merges into your
   route's branch, in your worktree; then remove its worktree and branch as the output says. What the user set
   (decision rule, scope, budget, constraints) is not yours: `rl request --stuck .. --options .. --recommend ..`.
4. Your hypothesis is a route; its stages are yours. The tree may hold its first stages (kind stage, each statement
   a gate); add one as you go on, under the route or the stage you continue from: `rl hypothesis add --kind stage
   --parent H-x --title .. --statement "<what passes, what fails>" --purpose .. --cost ".."`. Experiments test it
   (`--hypotheses H-y`), its result is a verdict on it.
5. Verdict: a draft, a review, then final (the output of each gives the next). Deliver your task last, with no
   worktree or branch of yours left but its own; the coordinator's acceptance takes your route to the mainline.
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
Preparation task: write the code, commit, merge the branch your task goes into (the pack names it), `rl task test
T-x` until the done check passes, deliver. Before you deliver, merge your subagents' branches into the task's branch
and remove their worktrees and branches. Delivery and acceptance run no test: yours counts.
```
