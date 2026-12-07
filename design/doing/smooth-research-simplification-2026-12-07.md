# Smooth Research 精简计划：理清路线和阶段，只在交接时打扰，开场更短，少复述

2026-12-07 · 实施计划，代码未动 · 依据：[token 审计](../analysis/llm-opt-token-audit-2026-12-03.md)、[精简提案](../analysis/llm-opt-simplification-2026-12-03.md)、[定向审查](../../reports/DOING/code_review/gpt-6.2-astra_7dc6642_261203-1504.md)。各项选择由用户 12-07 定下（第 11 节）。

基线是分支 `big-change/1201` 的 HEAD `7dc6642`：记录格式 11，版本号仍为 0.8.0。`dist/` 仍指向构建 `30623f5f…`（格式 10），llm-opt 也固定在这个构建上。格式 11 和 020–040 的修复都还没发布。本计划自身不改记录格式（阶段节点用假设记录已有的 `kind` 字段区分）。按用户 12-07 的决定，格式 11、020–040 的修复和本计划全部改完后一起发布（第 9 节）。

## 结论

插件造成的 token 开销有三个来源：插件让模型多跑的回合，每次请求都带着的固定文字，以及插件规则要求的往返。审计显示 98.28% 的输入是缓存读取，多一个回合就要把整段上下文再读一遍；038 那两个旧任务卡回合计入了 747,822 输入。因此先减回合，再缩文字，最后去掉重复填报。

另有一处结构要先理顺。11-29 起，计划里的每个阶段都记成一个独立的假设，排程、科学家会话和预算都按阶段切开：协调者逐个阶段排程、被逐个阶段叫醒，每进一个阶段换一位科学家。这和“一个假设由一位科学家负责到底”的设计不合。

具体改六处：

1. **路线和阶段。** 假设树里分两种节点。路线节点是一个研究判断，整条交给一位科学家，带一份预算。阶段节点是路线里的一步，由这位科学家在预算内添加、分支、撤下；协调者不排，插件也不因上级没通过而藏起它或记越序。
2. **只有交接叫醒会话。** 逐条路线的排程建议（tree-recorded、candidate-ready、tier-undecided 等六种）不再作为待办项。它们合成一张排程表，出现在协调者 pack、`rl tree receive` 和假设任务验收的输出里。研究员自己提交排队作业，也不再给自己生成一张“新”任务卡。
3. **角色卡缩到一半，pack 按整包计量。** 卡只写职责和每种交接到手后做什么，日常命令保留最短写法，低频分支只留一句指向。pack 按重要性裁剪，被裁的部分给出可以取回的 ID。
4. **评审请求自带测试记录。** 评审 pack 显示被评提交上记下的测试命令和输出尾部。作者不再手抄测试数，评审也不再拿手抄的数核对。
5. **原始产物的处置在派发时写清。** 取消“每次交付都问一轮删什么、留什么”的硬性要求，没写清的文件保留原样。
6. **`rl status` 按原因合并旗标。** 代码和正文都相同的旗标合成一行，并列出全部成员。

研究数据库、实验封存、独立评审、运行核账、交接回执和空闲会话回收都保持原样。不删持久层代码，也不升记录格式。代码量大致持平；减少的是会叫醒模型的路径、卡上的固定文字和必须走的往返。

## 1. 依据

- **用量分布。** 科学家和研究员占输入的 80.2%，协调者占 10.2%，评审占 8.0%。插件写进上下文的文字和插件引发的回合，都要乘以这些会话的上下文长度。
- **建议类待办会被放大（读当前代码得出）。** Stop 钩子每次只把展示出来的 4 条记为已告知（`hooks.py:183`，`SHOWN = 4`），所以 N 条未告知的建议最多会让同一个会话结束回合时被拦 ⌈N/4⌉ 次。对已告知、仍在列表里、等了 20 分钟以上的事项，observer 还会再提醒一次（`watch.py:290`，默认 `deadlines.default = 20`）。现场 12-03 窗口共有 1,032 条 notice 事件，其中 162 条由 Stop 告知；这 162 条里有 44 条是同一秒发出的逐节点建议（审查第 1 条）。
- **阶段被当成独立假设（读当前代码和 11-29 设计得出）。** 11-29 的规则把计划里带门槛的阶段建成一条父子线，每个阶段一个假设（`rl tree prompt` 的“Stages with gates”，`tree.py:1029`）。协调者逐个阶段建任务、放行（协调者卡第 3 步）。科学家会话按假设任务第一个目标的标签命名（`tasks.py:127`），所以每进一个阶段就换一位新科学家。父节点没被支持时，后一阶段不进建议（`inbox.py:1155–1157`）；提前放行记 `parent-not-supported`（`tasks.py:289–294`）。每个阶段各有档位，未定的要分别等用户给。033 里协调者一次看到 44 条建议，其中 43 条在尚未过门的阶段之下；D-0081 里，父阶段受挑战时，独立的 C 方向从建议里消失，放行又被记成越序。
- **研究员的任务卡会被自己的操作刷新。** 只要有排队中的尝试，任务卡的键就带上这些尝试的 ID（`inbox.py:65、561`）。研究员自己提交作业或记录开跑都会改变这个键，Stop 便把同一张卡当作新事再递一次。
- **固定文字。** 当前卡长：协调者 9,628 字符，科学家 10,153，研究员 8,084，评审 6,754，其中公共段 2,510。卡不计入 pack 预算（`pack.py:110`），inbox 段又不可裁（`pack.py:104`），所以实际 pack 等于卡长加上正文预算，还可能更长。
- **往返。** 科学家卡要求评审前把测试的运行数、跳过数、取消选择数写进请求，评审卡要求按这些数核对；可是 `rl task test` 本来就把输出最后几行记进了测试记录。研究员卡要求每次交付都就原始产物问科学家，科学家的试跑还要再问协调者。现场以 RES 为主题的问题有 28 条，其中一部分是已有指令覆盖的重复确认（MSG-0351/0352）。
- **目标行为。** `design/research-workflow.md` 末段写的是“在实际交接时通知接手者”。

## 2. 改动一：路线和阶段

### 2.1 用户的要求

用户 12-07 的原话：

> 将一个大假设的步骤0-3 拆成子假设, 其实是不太符合一开始的设计的, 我想能不能在这次修改里把这个关系理一下, 一个大的路线初始有0-》1-》2-》3 ,然后可能在p1就走不下去, 这时候可能可以增加一个节点是P0的子节点, 也可能完全开启新路径. 然后我的想法是一条大的路线是完全交给科学家角色的, 其中只要不超过资源预算,就完全由科学家自己决定.

我先提出只用路线决定记录阶段、阶段不进树。用户否了：“这么做的话, 就无法将H*路线下的各个分支记录成数据库的树状节点, 相当于变成假设树只剩一层了”。下面的做法，用户 12-07 回答“这里都按你的建议”。

它改写 `design/old/smooth-research-tree-stages-2026-11-29.md` 第 1 节的第 1 条（每个阶段一个假设，连成一条线）、第 3 条里“科学家建立父子节点”的部分和第 4 条（按节点分档）。第 2 条（共同准备作根）不变。

### 2.2 两种节点

| | 路线节点（kind: main / competing） | 阶段节点（kind: stage） |
| --- | --- | --- |
| 是什么 | 一个研究判断：主假设、竞争解释、裁决引出的新问题。多个假设共用的准备照旧作根 | 路线里的一步，陈述写这一步的过关标准；挂在路线节点或同一路线的另一个阶段下面 |
| 谁建 | 建树时建，用户批准；之后由协调者添加，或由科学家提出、协调者安排 | 建树时按计划建出最初的阶段，随树批准；之后由这条路线的科学家随时添加、分支、撤下 |
| 谁做 | 协调者为它建一张假设任务卡，交给一位科学家（scientist-<路线标签>），直到最终裁决 | 同一位科学家，用同一张任务卡，不另开会话 |
| 预算 | 每条路线一份：档位的上限或 `--envelope`，写在任务卡上 | 不分档，只写预计花费（`cost`）；在路线预算内由科学家分配 |
| 排程 | 协调者排；排程表一行一条路线 | 不进排程表，协调者不排；插件不因上级没通过而藏起它，也不记越序 |
| 结果 | 路线的最终裁决，照旧经结论评审 | 这一步过没过，同样用裁决记（supported / challenged / inconclusive）；不强制评审，进入更贵的阶段之前请评审 |

例子：

```text
H3 路线：方法 X 在 1B 规模上优于 AdamW · 预算 200 node·h · scientist-H3
├─ H3.1 阶段 P0 CPU 机制 ✓
│  ├─ H3.1.1 阶段 P1 单卡小模型 ✗
│  │  └─ H3.1.1.1 阶段 P2（P1 没过，已撤下）
│  └─ H3.1.2 阶段 P1' 换一种预热（进行中）
└─ H3.2 阶段 另一种做法（判断不变，从头另起）
```

阶段和任务的关系：实验用 `--hypotheses` 指向它检验的阶段，证据和裁决也落在阶段上，所以树上每个阶段都能看到自己的实验、证据和结论。任务照旧挂在路线的假设任务卡下（`part_of`）；执行任务经它的实验对应到阶段，工程准备任务不必对应阶段。几个阶段可以同时推进（例如上图的 P1' 和 H3.2），由科学家安排。

### 2.3 谁决定什么

- **用户**：批准树（包括每条路线的预算和最初的阶段）和约束。路线追加预算后会超出项目总预算，或者项目没设总预算时，由用户批。
- **协调者**：把路线交给科学家；在项目总预算以内批追加（答复科学家的请求，再 `rl task set T-x --envelope ..`）；安排新的路线。
- **科学家**：路线内的一切，包括阶段的顺序、分支和停止，怎么分任务，什么时候下最终裁决。要超出路线预算之前，先用 `rl request` 申请；真的超了也只按 `limits.envelope_lines` 打标记，什么都不拦。
- **新路径**分两种。判断不变、只换做法，就是路线内的新阶段（挂在路线节点下，或挂在某个可以接着做的阶段下），科学家自己定。换的是判断本身（新的研究问题、另一种解释），就是新的路线节点：科学家用 `rl hypothesis add` 提出，作为候选，由协调者安排，另有预算和科学家；不超出项目总预算就不必问用户（11-27 的规则，不变）。
- **共同准备**照旧作根。它下面的路线要等它通过，这一点只在排程表里作说明。

### 2.4 记录方式

- 阶段节点就是假设记录，`kind` 取 `stage`。`kind` 字段没有枚举（`schema.py`），记录格式不变；草稿检查目前只认 main 和 competing（`tree.py:66`），要加上 stage。编号、树的显示、证据、裁决和研究页都照用。
- 阶段的陈述写过关标准。实验的 manifest 在派发时封存，阶段的判据也就在运行前定下。
- 阶段的结果用裁决记：`rl decide --kind verdict --targets <阶段>`，再 `rl decide --final D-x`。不再做的阶段用 stop 撤下（`--status retired`，`--based-on` 让它不再做的那条裁决）。
- 最初的阶段由建树者按计划建出：草稿里写 `kind: stage`，`parent` 指向路线或前一阶段，随树一起批准。之后的阶段由科学家添加，`rl hypothesis add --kind stage --parent H-x ..`，添加后直接生效。

### 2.5 代码改动

1. **建树说明（`tree.py` 的 RULES、FORMAT、TALK）。** “Stages with gates: a line of entries”和“No stages in the plan”两节合成“路线和阶段”。计划把一个方向分成带门槛的阶段时，建一个路线条目，陈述写这个方向最终要证明的判断和计划的判定规则；各阶段作为它下面的 `kind: stage` 条目。计划没分阶段时只建路线条目，阶段由科学家执行时添加。档位只给路线，阶段写 `cost` 估算即可；疑问只挂在路线上。共同准备一节不变。FORMAT 的示例换成一条路线带两个阶段。
2. **草稿检查和记录（`tree.py`）。** `KINDS` 加上 `stage`。stage 条目必须有 parent（草稿条目或已记下的节点均可）。只查这一条：从阶段往上第一个不是阶段的节点就是它的路线，所以“同一路线”不必另查（实现时定，12-07）；stage 条目上写的 tier 给警告，不使用。记录时 stage 条目直接为 active（`starts_active`，`tree.py:312`）。`rl tree check` 的逐行输出把阶段缩进在路线下面。
3. **添加阶段（`research.add_hypothesis`）。** 增加 `--kind stage`：必须给 `--parent`；直接为 active，不作候选，也不通知协调者；事件写明它属于哪条路线。
4. **路线归属。** 新增 `route_of(tx, hid)`：从节点往上找，第一个不是阶段的节点就是它的路线。排程、pack、研究页和 `rl status` 都用它。
5. **排程（与改动二一起做）。** 阶段节点不产出任何协调者待办，也不进排程表。排程表的路线行写明当前阶段（未检验、未撤下的阶段）和预算用量。批准覆盖的检查（`approval_for`）只看路线节点：科学家后加的阶段不需要批准。
6. **放行。** 删去 `parent-not-supported` 旗标（`tasks.py:289–294`），上级没通过只在排程表里作说明。旗标代码留在 `flags.py` 的表里，旧记录照常显示。协调者为阶段节点建假设任务时给一条警告（它属于 H-r 的路线，由那位科学家做），不拒绝。
7. **定论。** 阶段的裁决不记 `unreviewed`（`reviews.conclusion_flags`），`no-evidence` 照旧；阶段裁决不叫醒协调者（`research.py:782–786` 的计算整段删去，见 3.2 第 4 点）。路线节点的裁决一切照旧。
8. **交付。** 科学家交付路线任务时，路线下还有未检验、未撤下的阶段，就给警告并列出这些阶段，不拒绝。
9. **pack。** 科学家 pack 列出自己路线下的整棵阶段子树（状态、cost、检验它的实验），并把各阶段上的决定并入决定一段（`pack.py:345–372` 目前只列本假设和它的祖先）。设计评审的 pack 增加两行：被评实验检验的阶段和它的过关标准，以及这个阶段之前最近一个已有结论的阶段，方便评审在进入更贵的阶段之前一并核对。协调者 pack 的树里，阶段折叠在路线行下，只显示当前阶段和已有结论的阶段数，全树用 `rl tree` 看。
10. **研究页（`page.py:136`）。** kind 增加“阶段”，阶段节点在路线下缩进显示。
11. **`rl status`。** compute 一节的“未检验假设的档位”只列路线。
12. **卡和文档。** 科学家卡第 4 条“把下一阶段建成子假设”换成阶段的写法（附录有草稿）。协调者卡删去“阶段线一个一个排”，加上预算追加的处理。`README.md`（“A plan's stages … line of hypotheses”一段）、`docs/configuration.md` 的“假设树”一节、技能参考 `workflow.md` 里讲 envelope 的一段，都照此改写。

### 2.6 旧记录

llm-opt 等已记下的树里，阶段是按 11-29 规则记成的 main 节点。它们照旧各算一条路线：协调者照旧逐个安排，排程表注明上级是否通过，放行不再记旗标。要不要把它们改成阶段节点、收到各方向的路线下面，由用户决定；本计划不改已有记录。

### 2.7 验收

按 `tests/test_replay.py` 的写法做回放测试：

1. 一份计划，两个方向，各分 P0→P3。建树草稿是两条路线，各带四个阶段节点。记录之后，协调者只收到一次 tree-approval，排程表只有两行，阶段节点不产出任何待办。
2. 路线的科学家把 P1 记为 challenged，在 P0 下加 P1'，撤下 P2、P3。整个过程中协调者不收到待办，也不产生 `unreviewed` 和 `parent-not-supported`；树和科学家 pack 都显示这个分支。
3. P1' 的实验请求设计评审时，评审 pack 显示它检验的阶段、过关标准和 P0 的结论。
4. 用量越过路线预算的某条线时，照旧提醒持有者。科学家用 `rl request` 申请追加，协调者答复并 `rl task set --envelope`，之后的线按新预算计算。
5. 科学家根据某个阶段的结论提出一个新判断（`rl hypothesis add`，不带 `--kind stage`）。它是候选，进排程表；协调者安排后，由新的科学家会话负责。
6. D-0081 回放（旧式的树，阶段是 main 节点）：父节点 challenged 时，C 仍在排程表里，并写明父节点的状态；手动放行 C 不记旗标。
7. 打开格式 10、11 的冻结项目，除了不再记这条旗标，行为都不变。

受影响的测试：断言 `parent-not-supported` 的改为断言没有这条旗标；建树说明的文字测试改写；tier-undecided 的测试只留路线的情形（与改动二一起改）。

## 3. 改动二：只有交接叫醒会话

### 3.1 待办分三类，用一张表规定

把 `REPORT_TYPES`、`STOP_TYPES`、`WAIT_ON_USER`（`inbox.py:1325–1332`）合成一张 `DELIVERY` 表，每种待办类型归入一类：

| 类别 | 效果 | 类型 |
| --- | --- | --- |
| 交接 | 会话结束回合时 Stop 拦一次；空闲时由命令或 observer 打进 pane；没有会话时打开一个；超期提醒一次；计入 `rl status` 的“有活没会话” | task-card、hypothesis-task、prep-task、returned、merge-conflict、prerequisites-accepted、dispatch-resumed、design/mandate/question-block、prep-to-scientist、task-conclusion、hypothesis-conclusion、acceptance-unfinished、merge-check、merge-failed、review-request、review-verdict、question、answer、review-discussion、consultation、advice、decision-request、request-answered、upstream-changed、usage-line、job-ended、test-job-ended、job-overdue、session-needs-decision、build-tree、tree-build、tree-draft（等用户，不提醒）、tree-approval、phase-ended，以及只出现在旧记录里的 children-settled、old-tree-task |
| 停手 | 只告知一次，不算有活 | task-cancelled、task-taken |
| 列出 | 只出现在 `rl inbox`、pack 和 `rl status` 里 | cleanup-worktree、dispatch-wait、close-session（observer 在目标空闲时把关闭指令交给属主，这条现有路径不变） |

用户自己的待办（approval、phase-report、candidate-doubt）不属于任何会话，实现时归入交接：它们不叫醒谁，照旧列在 `rl status` 和 `rl inbox` 里（12-07）。

新增的类型必须进表。加一个测试，遍历 `Rules.run()` 可能产出的类型，查不到就失败。“什么会叫醒模型”从此只在这一处规定。

usage-line、merge-check、job-overdue 继续算交接：它们是每次越线、每次验收或每个作业只出一次的告警或检查，提案和现场报告都没有指出它们造成重复回合。

### 3.2 排程建议改成排程表

现状：`Rules.tree_item` 对每个已登记的假设调用 `tree_dispatch`（`inbox.py:1147–1187`），产出 tree-recorded、tier-undecided、tree-unapproved、tree-revision-pending。全项目没有在途假设任务时，`candidates` 再产出 candidate-ready（`inbox.py:1197` 起）。`tree-repository` 也单独一条（`inbox.py:1133–1138`）。这些都是“按当前状态推测下一步”，每条有自己的键，上游稍有变化就成了新事。033 一次出现 44 条，其中 43 条位于尚未过门的阶段之下；D-0081 则说明，仅凭父门把节点从建议里拿掉也会出错。

改法：

1. 新增纯函数 `schedule_rows(tx, project)`，放在 `tree.py` 里 `approval_for` 旁边。它对每个未检验、未退休的路线节点给出一行（阶段节点不列，见 2.5 第 5 条）：ID、标签、标题、tier、状态。状态按下列顺序取第一个成立的：已有任务（T-x 及其状态，加上当前阶段和预算用量）；暂缓或暂停（原因或决定）；候选，疑问待用户决定；候选，作为竞争解释等需要时再排；当前修订未被批准覆盖（路线 D-x）；tier 未定，需先问用户；上级 H-p 尚未 supported（写出它的状态）；现在可排。
2. 上级只作说明。上级没通过的路线照样列出，并写明上级的状态，由协调者决定；放行不再记旗标（2.5 第 6 条）。D-0081 那样的情形，在新树里本来就是一条路线内部的事；在旧树里由协调者看说明决定（对应审查第 3 条）。
3. 排程表出现在四处：
   - 协调者 pack：用“排程”一段替换“Candidate and paused hypotheses”和“Tree, phase and public tasks”里的路线等待行（`pack.py:158–173`）。“现在可排”的行不裁，其余可裁。
   - `rl tree receive D-x` 的输出：列出这次批准覆盖的各条路线的状态和计数，并说明 `rl compute repo` 是否还没做。一次批准只交接一次，路线再多也只叫醒协调者一次。
   - 假设任务的验收（`tasks._after_accept`，`tasks.py:843` 起）：next 里列出“现在可排”的行，其余只给计数并指向 `rl pack`。
   - `rl status`：加一行“可排（由协调者决定）：H-a、H-b”，用户能看出为什么没有东西在跑。
4. 删除：`Rules.tree_dispatch`；`Rules.candidates` 里交给协调者的分支；`tree_item` 中逐个假设的部分和 tree-repository 项；`research.finalize` 末尾为这些类型叫醒协调者的计算（`research.py:782–786`，upstream-changed 的唤醒保留）。`tree record` 的 next 改为指向 `rl tree receive`。candidate-doubt 仍是用户的待办，但不再受“全项目没有在途任务”这个条件限制，只要有未决的疑问就列给用户。
5. 保留：以 D 为键的 tree-approval、receive 的接手和关闭建树者、build-tree/tree-build/tree-draft，以及批准回执的全部逻辑。

批准交接和假设结论本来就会叫醒协调者，排程信息跟着它们的输出一起到；其余时候在 pack 里随时可查，不再单独叫醒。

### 3.3 研究员的排队作业不再刷新任务卡

`Item.key` 去掉 `+queued`（`inbox.py:65`），`researcher_tasks` 不再把排队尝试写进 `extra`（`inbox.py:561`）。排队信息照旧写在 ask 和 note 里，pack 也照旧显示。`notice_line` 中“Check whether … still appears there as queued”一句随之删去（`sessions.py:91–96`）。作业结束仍由执行器的 `rl run ended` 或研究员自己的记录产生 job-ended；作业开跑后超过预期时长，仍有 job-overdue。

### 3.4 用户说话时只附带交接

`hooks.user_prompt` 改用 `work_only=True`（`hooks.py:219`）。worktree 清理之类的提示留在协调者的 inbox 和 `rl status` 里，不再插进用户和协调者的对话。

### 3.5 改正提醒语

observer 提醒的尾句写着“or say in rl inbox why not”（`watch.py:318`），而 inbox 并没有这种操作。改为：如果决定先不处理，可以结束回合，它们仍在 `rl inbox` 里。

### 3.6 验收

1. 关闭 observer，在临时项目里让协调者处于 working、一位评审未打开、一位研究员空闲。同时产生一份覆盖 12 条可排路线的批准、一条评审请求和一张任务卡。断言：评审被打开，首条提示里有 RV-x；研究员收到 T-x；协调者结束回合时只被 Stop 拦一次（tree-approval）；12 条路线只出现在 receive 输出和 pack 的排程段；只有展示过的交接被记为已告知。
2. 只有排程信息、没有交接时，协调者的 Stop 返回空；observer 跨两个 beat 既不打字，也不开会话、不提醒。
3. 批准覆盖的路线全部暂不可派（有的在等上级，有的 tier 未定，有的已有任务），同时下一次建树请求已经打开。协调者仍收到一次 tree-approval，receive 输出列出每条路线的状态。重复 receive 不重复接手（020–040 已有的测试保留）。上级受挑战的情形见 2.7 第 6 条。
4. 研究员登记、提交排队、记录开跑，结束回合时 Stop 不拦；执行器 `rl run ended` 之后，研究员收到 job-ended。
5. 在步骤 0 的固定场景里比较改动前后的 Stop 拦截次数和打进 pane 的条数。

受影响的测试约 30 处引用：tree-recorded 7 个文件 13 处，candidate-ready 2 个文件 8 处，tier-undecided 3 处，tree-repository 3 处，另有若干处 queued 键。这些改为断言排程行或 receive 输出；tree-approval 的测试不动。`docs/configuration.md` 第 99、301 行提到的 tier-undecided 和 tree-recorded 一并改写。

## 4. 改动三：角色卡缩到一半，pack 按整包计量

### 4.1 卡的写法

每张卡只回答四件事：你负责什么；什么交给别人；每种交接到手后做什么（一种一行，确切命令由 `rl inbox --item N` 给出）；几条防过现场损失的规则。日常命令保留最短的可用写法，免得为了查语法多调一次 `--help`；低频分支只留一句指向。

| 卡 | 现长 | 目标（含公共段） | 移走的内容和去处 |
| --- | ---: | ---: | --- |
| 公共段 | 2,510 | ≤ 1,300 | 插件问题报告的细节移到技能 `references/team.md`，卡上留四行：位置、命名、内容、写完继续工作 |
| 协调者 | 9,628 | ≤ 4,500 | 阶段线逐个排的说明删除（改动一）；项目级 phase 的命令和 highlights JSON 不再上卡（`rl phase --help`、`rl decide --help` 里有）；没有 herdr 时怎么手动开建树者，改由 `rl tree open` 的输出给出（`sessions._wake` 在 herdr 不可用时的提示加上 `rl session open NAME --print`）；observer 看到的磁盘和阶段源码清理交给 `rl status` 自己的说明；首棵树的接手步骤由 receive 输出给出；替科学家决定试跑产物的一句删除（改动五） |
| 科学家 | 10,153 | ≤ 5,500 | 第 4 条换成阶段的写法（改动一，附录有草稿）；manifest 示例移到 workflow.md《The experiment manifest》；测试计数一段删除（改动四）；产物处置改写（改动五）；依赖和提前开会话的细节交给 `rl task dispatch --help` |
| 研究员 | 8,084 | ≤ 4,500 | 结果 manifest 的字段说明移到 workflow.md《Result manifest》（已有）；`--config`/`--deviation` 和远端步骤交给 `rl run register --help` 与 `rl compute steps`；submodule 的步骤由 claim/dispatch 的输出给出 |
| 评审 | 6,754 | ≤ 3,800 | 两个 JSON 示例留一个；按手抄测试数核对改为核对 pack 里的测试记录（改动四）；宿主拒绝时怎么办缩成一句 |
| 建树者 | 4,039 | ≤ 3,000 | 去掉与 `rl tree prompt` 重复的说明 |
| 顾问 | 2,965 | ≤ 2,000 | 只随公共段变短 |

留在卡上的规则，每一条都防过现场的损失：记录才是事实，结论不能只留在聊天里；没有事等你时可以结束回合；证据运行只能经 dispatch（它封存设计）；不评判自己的工作；登记证据运行前先提交；不说明自己跑了什么的结果不算证据；只有协调者和用户对话；旗标不阻止任何操作；插件问题要写成文件。项目级的 phase（`rl phase`，和路线里的阶段不是一回事）在样本里没有用过，名字又和阶段相同，卡上不再提，命令和旧记录保留；Paper 记录和顾问咨询各只有一条，卡上各留一句指向（提案“取舍顺序”一节）。

删一段之前，先确认这条信息在用到的那一刻另有来源：CLI 的拒绝或提示、待办的 cmd、`--help` 或技能参考。没有来源，就先补上再删。`test_card_commands.py` 继续检查卡和技能里的命令都能被解析。附录给出公共段、协调者卡和科学家卡第 4 条的草稿，用来说明目标长度做得到。

### 4.2 pack

1. **整包计量。** `build()` 的预算把头部和卡也算进去（`pack.py:104–110`）。各角色的正文预算（`BUDGETS`）不变，另设整包上限，等于新卡上限加原正文预算，例如协调者 4,500 + 6,000 = 10,500。卡缩短省下的字数不挪给正文。
2. **按重要性裁剪。** `_fit` 的块从“可裁/不可裁”两级改为三级：必留、有用、可省。先裁可省，再裁有用；同一级内仍从最大块的最旧行裁起。必留内容如下：
   - 评审：目标和 `--at`；该提交上的测试记录（改动四）；被评实验检验的阶段和过关标准（改动一）；已失效的依据；本轮和之前轮次未结的中、高级发现；封存设计的 ID、修订和提交。
   - 研究员：任务卡；在途尝试；未结的中、高级发现；封存设计。
   - 科学家：路线任务卡；路线下的阶段子树；其下任务及状态；路线和各阶段上的决定。
   - 协调者：目标和约束的位置；待接手的批准；排程表里“现在可排”的行。
3. **inbox 段设上限。** 前 6 条完整显示，其余每条一行，末尾指向 `rl inbox`。
4. **裁剪说明要能用。** 形如“(裁掉 N 行：H-3 H-7 …；rl tree)”：列出被裁行开头的记录 ID（最多 10 个）和这一段的取回命令。
5. **各段分开构建。** 某一段出错时只把这一段换成一行错误说明和取回命令，其余照常输出。022 的顾问 pack 就是因为一处出错而整包失败。

### 4.3 验收

- 测试断言每张卡不超过目标长度。
- 新增压力测试：长 inbox、长评审历史、已失效的证据、长设计文档同时出现。逐个角色断言整包不超上限、必留内容都在、裁剪说明里有 ID。这一条对应审查第 6 条。
- 用 `tests/flow.py` 跑一遍完整的假设流程，记下每个角色为拿到当前工作要执行几次命令（pack、`inbox --item`、`--help`），比较改动前后，次数不能变多。

## 5. 改动四：评审请求自带测试记录

`rl task test` 已经把命令输出的最后 6 行（不超过 400 字符）记在测试记录的 `detail` 里（`tasks.run_check`、`tasks._tested_here`），pytest 的汇总行通常就在其中。可是评审 pack 目前只显示“tests at this commit: pass”（`pack.py:460–462`）。

1. 评审 pack 列出该提交上的每条测试记录：结果、命令、记录人和时间、输出尾部。测试作业的 `--log` 指向本机可读的文件时，同样记下文件尾部；读不到时只显示日志位置，评审自己去看，或者用 `rl discuss` 问作者。这一行属于必留。
2. `rl review request T-x` 在该提交没有测试记录时给出警告（不拒绝）：评审将看不到测试，请先 `rl task test`。输出里同时列出评审将看到的测试记录。
3. 科学家卡里“读运行数、跳过数，写进请求”整段换成：让 `--semantic-tests` 覆盖 manifest 里的测试臂，在设计提交上运行 `rl task test`（超过 30 分钟的改用测试作业），评审会看到记下的输出。
4. 评审卡里“按请求中的计数核对”换成：核对 pack 里的测试记录确实跑了 manifest 的测试臂。没有记录、范围更窄或数目对不上，记一条 method 发现，严重度中级以上。
5. 不变的部分：评审保持独立；判定绑定被评的提交和设计（审查第 4 条）；`--question` 仍可用来写“我想请你判断什么”。

验收：007 那种“581 个测试只跑了 2 个”能在评审 pack 里直接看到；在“同一提交换了设计”和“等待评审期间换了提交”两种情形下，pack 显示的测试记录都属于实际被评的那个提交。

## 6. 改动五：原始产物的处置在派发时写清

只改卡、技能参考和一条待办文字，不改代码路径。

- 科学家在派发说明里写清原始产物怎么处理：保留什么、留着做什么，导入后哪些可以删。交付中出现说明没覆盖的文件，只就这些文件回复。科学家自己的试跑产物，按 `docs/constraints.md` 自行处理，不再问协调者。
- 研究员把所有原始产物（包括失败尝试留下的）列进结果 manifest，按派发说明处置。说明没覆盖的文件保留原样，并在交付里写明位置。删除之前，必须有人对这些具体文件做过决定。
- 一次决定只覆盖它点名的文件、范围和用途。远端的额外副本、超出存储配额的部分、别人还可能要重放的文件，以及 `docs/constraints.md` 留给用户决定的事，仍交给有权决定的人：科学家，或者由协调者去问用户。授权不清时保留原件，分析照常进行（审查第 5 条）。
- 协调者卡删去“替科学家决定试跑产物”的一句；task-conclusion 待办的 ask 改为“检查派发说明没覆盖的原始产物”（`inbox.py:598`）；workflow.md《Raw artifact handoff》按以上各点改写。

验收：拿两组现场情形核对新文字。MSG-0351/0352 中，派发时已写明保留 126 个原始单元，按新文字交付后不需要再问答。MSG-0239–0241 中，有 18 个 checkpoint 没有得到决定，按新文字它们保留原样，交给用户决定。

## 7. 改动六：`rl status` 按原因合并旗标

`cli.py:334–341` 现在先筛出未结清的旗标，再显示最后 20 条。改为先按（代码、正文、是否结清）分组，再截取。每组一行：次数、成员 ID（压缩成区间，例如 `RUN-0119..0130, 0132..0300`）和一个 `rl show` 例子。正文不同就分开列，所以 RUN-0018 那条会单独一行。记录上的旗标、`rl show`、历史和快照都不变。

验收：构造 181 条同文的 unreviewed、1 条正文不同的 unreviewed、1 条已结清的 open-findings。状态页上，181 条合成一行并列出全部成员，正文不同的那条单列，已结清的那条计入“settled later”。展开后的条数和去重后的 RUN 数分别核对（审查第 7 条）。

## 8. 不做的事

- 不换数据库，不改记录格式，不删持久层代码。
- 不给阶段另立一种记录：那要改记录格式，还要把编号、证据、裁决和显示再做一遍。
- 不改已记下的树（2.6）。
- 不取消角色分工、独立评审、运行核账、交接回执和空闲会话回收。独立评审占 8.0% 的输入，但 117 轮里有 61 轮至少一项中、高级发现被实际修复。
- 不自动建任务，也不自动排程。排程表只提供信息。
- 交接回执、重投和首条提示（020–040 新加的部分）这次不动。改动二上线后，看真实交接里还有多少回执和重投，再决定能不能简化。

## 9. 实施顺序、评审与发布

| 步 | 内容 | 评审 |
| --- | --- | --- |
| 0 | 基线。在测试里固定一个场景：一份覆盖 12 个节点的批准、研究员的排队作业、带长历史的评审。记下各角色 pack 的字符数、Stop 拦截次数、打进 pane 的提示条数 | 无 |
| 1 | 改动一、二（排程表建立在路线之上，两者一起做） | 评审点 1 |
| 2 | 改动三、四、五 | 评审点 2 |
| 3 | 改动六 | 并入评审点 2 的复查 |
| 4 | 统一发布格式 11、020–040 的修复和本计划（例如 0.9.0）；在 `docs/configuration.md` 写升级说明；重建 dist 的时间由你定 | 无 |

按用户 12-07 的决定（“改完了再统一发”），格式 11 和 020–040 的修复不单独发布，等本计划全部改完后一起发布。

每步都跑全部测试（现有 964 个），同步改技能参考和 `docs/configuration.md`，已冻结的 fixture 不动。评审按 AGENTS.md 第 5 条：复用现有的 codex 评审窗口，先 `/new` 清上下文，用 gpt-6.2-astra high，按 `design/review_prompt.md` 评审；每个评审点最多三轮，三轮后仍有中级以上问题就停下告诉你。

llm-opt 固定在 `30623f5f…` 上，只有你在那里运行 `rl upgrade --use-this` 才会切换，而且只切换这一次。格式 10 → 11 的切换是单向的：先备份再迁移，切换之后新写的记录不能带回格式 10（`docs/configuration.md` 的“回退”一条）。用户 12-07 定：不准备回退构建，出了问题往前修（“不用考虑补救,只需前进”）。

上线后用现有记录衡量效果：notice 事件的摘要带有类型，可以按天统计各类型的条数、每个会话被 Stop 拦的次数、一次批准之后协调者多跑的回合数，以及各角色 pack 的长度，再与 12-03 窗口比较。因为一起发布，比较结果同时包含 020–040 修复的影响，不能全部算在本计划头上。token 节省按提案的做法，在同一类任务样本上比较缓存读取、其余输入和输出，不预报全项目的百分比。

## 10. 回放清单

| 审查条目 / 提案检查 | 覆盖位置 |
| --- | --- |
| 1 接收者忙时的真实交接 | 3.6 第 1、2 条 |
| 2 批准送达、接手、可派是三件事 | 3.6 第 3 条，加上 020–040 已有的 receive 测试 |
| 3 主父受挑战而后续另有授权 | 2.7 第 2 条（新树里是路线内部的事）、第 6 条（旧树只作说明，不记旗标） |
| 4 评审判定对应的版本 | 第 5 节验收；现有的 `test_reviews_v6`、`test_review_fixes` |
| 5 授权与处置的范围 | 第 6 节验收（只改文字，测试检查卡上已无强制问答，且写明“只覆盖点名的文件”） |
| 6 pack 达到上限 | 4.3 压力测试 |
| 7 同一代码下的不同原因 | 第 7 节验收 |
| 033 一次 44 条逐节点建议 | 2.7 第 1 条、3.6 第 1 条 |
| 038 旧任务卡 | 3.6 第 4 条（排队不刷新）；投递路径保持 020–040 的修复 |

## 11. 决定记录

用户 12-07 全部定下，没有待定事项：

1. **路线和阶段**（第 2 节），按建议。阶段节点用假设记录的 `kind` 区分；阶段的结论不强制评审，进入更贵的阶段之前评审，路线的最终裁决照旧评审；新路径分两种；路线预算的追加，在项目总预算以内由协调者批，否则由用户批；共同准备照旧作根。原来的“父门的作用”一项随之定了：上级只作说明，放行不再记旗标。
2. **排程建议**整类去掉，改成排程表（3.2），一行一条路线，按建议。
3. **卡的目标长度和低频功能只留指向**，按 4.1，按建议。项目级的 phase 不再上卡。
4. **发布**：不分开发。格式 11、020–040 的修复和本计划全部改完后一起发布（“改完了再统一发”）。第 9 节已照此改写。不准备回退构建，出了问题往前修（“不用考虑补救,只需前进”）。llm-opt 什么时候切换由用户决定。

## 12. 实施记录

**第 0 步（12-07）。** 固定场景写在 `tests/measure_handoffs.py`（`uv run python tests/measure_handoffs.py`，输出 JSON），在 `7dc6642` 上测得：

| 指标 | 基线 |
| --- | ---: |
| 记下 12 条可排假设后，协调者结束回合时 Stop 拦的次数 | 4 |
| 这 4 次一共递出的条目 | 14 |
| `rl tree receive` 之后再拦 | 0 |
| 研究员在派发后被拦 | 1 |
| 研究员自己提交排队作业后再被拦 | 1 |
| 研究员记下开跑后再被拦 | 0 |
| 协调者 pack 字符数 | 13,634 |
| 科学家 pack 字符数 | 12,130 |
| 研究员 pack 字符数 | 9,793 |
| 评审 pack 字符数（两轮带发现的复查之后） | 8,408 |

全部测试：962 个通过，2 个失败。失败的是 `test_llm_opt_020_040.py::test_queued_attempt_uses_its_actual_state_and_leaves_an_independent_arm` 的两种参数：测试写死了 2026-12-03 的观测时间，现在早于测试里新记下的“排队”观测，于是“开跑”不再生效。这是测试本身的问题，第 1 步顺带改成相对时间。

**第 1 步起，代码由 Sonnet 5.5（xhigh）子代理实现，我检查、提交并组织评审（用户 12-07 的安排）。**

**第 1 步（12-07，改动一、二）。** 我逐个文件核对了子代理的改动。全部测试 1002 个通过；新增 `tests/test_routes.py`（2.7 各项）和 `tests/test_delivery.py`（DELIVERY 表的覆盖测试、3.6 各项），断言旧待办类型的测试改为断言排程表、receive 输出、pack，以及旗标不再出现。时间炸弹测试改用相对时间。测量结果：

| 指标 | 基线 | 第 1 步后 |
| --- | ---: | ---: |
| 记下 12 条可排假设后，协调者被 Stop 拦的次数 | 4 | 1 |
| 一共递出的条目 | 14 | 1 |
| `rl tree receive` 之后再拦 | 0 | 0 |
| 研究员在派发后被拦 | 1 | 1 |
| 研究员自己提交排队作业后再被拦 | 1 | 0 |
| 研究员记下开跑后再被拦 | 0 | 0 |
| 协调者 pack 字符数 | 13,634 | 12,561 |
| 科学家 pack 字符数 | 12,130 | 12,483 |
| 研究员 pack 字符数 | 9,793 | 9,793 |
| 评审 pack 字符数 | 8,408 | 8,408 |

科学家 pack 变长，是因为卡片第 4 条的新写法比旧的长，第 2 步缩卡时一并处理。

实现与计划不同的地方：

1. 用户自己的待办归入交接（3.1 已补）；阶段的 parent 只查“必须有”（2.5 第 2 条已改）。路线可以挂在阶段下面：从阶段的结论提出新判断，就是这样记的。
2. 协调者 pack 的“Schedule: hypothesis tasks”并入排程的两段：“现在可排”一段不裁；“其余路线和假设任务”一段可裁，已在路线行里出现的任务不再单列。
3. `rl compute repo` 的提醒改为 receive 输出和协调者 pack 里的一行，条件沿用旧 tree-repository 项（还没有建过假设任务）。
4. 科学家 pack 的全树一段把所有阶段折叠成“+N stages”，自己路线的阶段另起一段。`rl tree` 和 `brief` 给阶段加 stage 标记，研究页的草稿面板把阶段缩进在路线下面。
5. 不带 `--approval` 记下的树没有 tree-approval，协调者也不再收到逐个假设的 tree-unapproved：`tree record` 的 next 指向 pack 的排程，路线行写明“未被批准覆盖”，`unapproved` 旗标照记。还没观察到这种情形造成损失，先不加按 D 的交接。
6. `tasks.cancel`、`tasks._after_accept`、`revise_hypothesis`、`defer --clear` 仍会唤醒协调者，但已没有对应的待办，唤醒时不打字。留到后面的步骤顺手删掉。

**评审点 1 第一轮（12-07，`a61000f`，报告 `reports/DOING/code_review/gpt-6.2-astra_a61000f_261207-0858.md`）。** 9 条发现（4 高、4 中、1 低）全部修。修法如下，由另一个子代理在主工作区实现：

1. 同一任务下，几个阶段的结论评审被当成同一项工作，前一轮的答复会从科学家的收件箱里消失。改为按草案判定的假设判断取代关系，不再按任务。
2. 阶段 `assumes` 的上游失效时，没人收到 upstream-changed。改为经 `route_of` 找到路线任务的持有人，并在待办里点明是哪个阶段、哪个上游决定。
3. 排程行丢了科学前提（D-0081 里的 B）。每一行都附上没有 supported 的上级和 `assumes` 目标及其状态，再附上覆盖当前修订的路线决定。
4. 设计评审显示的门槛可能已经不是实验所测的那个修订：修订号不同时写明。前一阶段的状态和决定 ID 改为取自同一个最后定稿的裁决。
5. receive 的回执改为按批准的 H@修订逐个列出现在的去向。排程表里“修订未获批准”排在“候选”之前。
6. pack 里的 `rl compute repo` 提醒恢复旧条件：要有用户批准过的树。
7. 只判定阶段的草案，next 改为直接定稿，并说明更贵的阶段之前要请评审。
8. 阶段上的疑问从“问题”降为警告，照原文记在阶段上，不再挡住整棵树的登记。
9. 草稿里 key 重复时 `outline` 无限递归，改为每个条目只画一次。

另外停止写入已经没人读的 `hypothesis.gate_opened` 事件。

第 2 步同时由原来的子代理在单独的 worktree（`../smooth-research-step2`，分支 `step2-1207`）里实现。改动六（`rl status` 合并旗标）也一并做，不再单列第 3 步。

## 附录：卡片草稿（英文，与现有卡同语言）

公共段，约 1,270 字符：

```text
Rules for every role:
- Records are the truth: what you decide or find goes into a record through `rl`, never only into chat.
- `rl inbox` lists what waits on you; `rl inbox --item N` shows one item and its next command. Work handed to you
  is announced to you. When nothing waits on you, you may end your turn or go on with independent work.
- "could not notify X" after a command: your record is kept and X finds it in its inbox.
- The CLI refuses only what it cannot record truthfully. A step outside the process is done and flagged; flags
  stop nothing. When you leave the process, say why in the note.
- Notes are at most 300 characters; longer reasoning goes into a document you register (--doc/--brief).
- `rl show ID` reads any record; `rl <command> --help` gives every flag.
- Only the coordinator talks with the user (and the tree builder, about the tree draft). Others put questions
  into records and do not wait in their pane.
- A plugin problem (an rl error or traceback, a wrong refusal or output, hooks, notices, sessions): write
  NNN-<slug>.md in the directory the pack head names (the main checkout; `set -C`, never overwrite): who and when,
  the symptom without secrets, the trigger, record ids, the build, the effect, your workaround. Then go on.
```

协调者卡，约 2,650 字符，加上公共段约 3,920：

```text
# Role: coordinator
You run the project with the user: you schedule routes, answer decision requests and explain the records. A route
is one hypothesis of the tree with its budget; its scientist owns all of it, its stages included, from design to
verdict. Keep code, logs and diffs out of your context: ask the scientist (`rl question --to NAME --on RECORD
--text ..`) or a read-only subagent.

What reaches you (`rl inbox --item N` prints the commands):
- build-tree: `rl tree open [--from <doc>] [--note "<the user's words>"]` opens the tree builder in its own tab;
  tell the user to talk to it there. You do not draft the tree.
- tree-approval: `rl tree receive D-x` in this turn. Its output lists the approved routes: which can start now,
  which wait on a parent's verdict, which need a tier or a user decision first, and whether `rl compute repo` is
  due (a warning from it is the user's to handle; the research does not wait for it).
- hypothesis-conclusion: `rl task check T-x`, then `rl task accept T-x` or `rl task return T-x --reason ..`. The
  accept output lists what can be scheduled next and how to clean up the worktree.
- decision-request: `rl request answer RQ-x --by coordinator --text ..`; when it is the user's to decide (scope,
  budget, a decision rule): `rl request forward RQ-x`, ask them, `rl request answer RQ-x --by user --text ..`.
- session-needs-decision: `rl agent dialog NAME`, then the answer command it prints.
- Anything else: the item says what it asks.

Scheduling: `rl task create --kind hypothesis --targets H-x --priority 1 --reason "<why now>"`, then
`rl task release T-x`; its scientist is told. Schedule routes only: stages (kind stage) are their scientist's.
Usually one route at a time: parallel work comes from its scientist. A tier the user has not given, or a doubt
they have not decided (`rl hypothesis keep|drop H-x --answer "<their words>"`): ask them first.
Budget: a route's tier ceiling is its task's envelope. More for a running route, or a new route a scientist
proposed: within the total in docs/constraints.md it is yours (answer the request, then `rl task set T-x
--envelope "<new>"`); past the total, or with no total, ask the user. Budgets are shown, never enforced. Your
pack's schedule lists every route and why it waits.

The user: speak briefly and concretely: what is tested, why, what came out. Answer what the records say yourself
(`rl status`, `rl show`, `rl tree`); a judgement about a test is its scientist's. Explanations they ask for go into
docs/explanations/<topic>.md, terms into docs/glossary.md. A new document or a change of direction:
`rl tree open --from <doc>`.
```

科学家卡第 4 条，约 1,070 字符，取代现在的第 4 条（`--kind stage` 是改动一新加的参数）：

```text
4. Your hypothesis is a route, and its stages are yours. The tree may hold its first stages already (kind
   stage, each statement a gate); add one when you go on, under the route or under the stage you continue from:
   `rl hypothesis add --kind stage --parent H-x --title .. --statement "<what passes, what fails>" --purpose ..
   --cost "<estimate>"`. Its experiments test it (`--hypotheses H-y`), and its result is a verdict on it; a
   review is yours to ask for, and due before a costlier stage. A stage that fails: go on from an earlier one,
   start another way under the route, or stop; retire the stages you will not run (`rl decide --kind stop
   --targets H-y --status retired --based-on D-x --rationale ..`, then `rl decide --final D-z`). A different
   claim is not a stage: `rl hypothesis add --parent H-x ..` proposes it, and the coordinator schedules it as a
   route of its own. The envelope on your task is the route's budget: within it you decide; before going past
   it, `rl request --stuck "<what more it needs, why>" --options .. --recommend ..`.
```
