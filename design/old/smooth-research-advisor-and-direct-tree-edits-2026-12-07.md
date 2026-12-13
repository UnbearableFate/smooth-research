# 顾问的证据综合，以及用户和科学家直接对话时的假说树修改

2026-12-07 · 设计提案。第二版加入了第 5 节（科学家自主扩展路线）和第 6 节（角色卡的结构）。第三版：用户定了第 9 节的三件事，并说明第 6 节的“skill”指卡上的条件指引，不是宿主的 skill。第四版：6.1 估计各角色的卡还能缩短多少；按用户的提议，指引改用命令 `rl guide` 查询，不再读说明文件。第五版（实现后）：第 8 节的各项都已实现，实现中和设计不同的地方、实际的卡长和 pack 大小见第 10 节。

**结论。** 两种工作流都不给顾问写树的权限。它们只把“谁提出”和“谁记录”之间的交接写明确。

- **顾问。** 读用户指定的几条（或全部）主假说的正反证据，解释为什么有的实验成功、有的失败，提出新的 stage 和新的主假说，写进咨询答复，但不改假说树。
  - 在测路线的 stage 建议，直接交给那条路线的科学家。
  - 新的主假说，连同尚未开测路线的 stage，交给建树者。用户在建树者那里批准后记录，协调者照常排程。
- **科学家。** 用户在科学家窗格里谈出来的东西，科学家可以直接记：自己路线的 stage（现在就可以），以及凭用户原话修改自己路线尚未判定的陈述和档位。新的主假说不由科学家记成已批准：用户要测就交给建树者，只是想法就记成候选。
- **科学家自主扩展路线。** 路线下的 stage 都做完、证据又判定不了路线时，科学家自己复盘：读本路线的证据，查文献，解释哪里成功、为什么失败，再提出新的 stage。这些 stage 先经评审确认必要才加上。评审认为没有显著必要时，科学家停下来，经协调者把选择交给用户。
- **角色卡的结构。** 上面这些做法先不加进角色卡。角色卡改成一个简短的主卡，最后加一段条件指引：“遇到某种情况，运行 `rl …`；遇到某种情况，去读某份说明”。细则用 `rl guide <主题>` 查，用到时才打印；能从记录看出的情况，由命令输出或 pack 直接给出该查哪份。按这个做法，所有角色的卡还能缩短约两成到四成（6.1）。

## 1. 现在的做法

| 环节 | 现在的行为 | 位置 |
| --- | --- | --- |
| 顾问 | 一次只答一个咨询。`rl advise ask` 只收一个问题；材料是提问者任务的目标和决定，没有证据清单。卡的上限是 2,000 字，正文预算 6,000 字。答复后，提问者收到一条 advice 条目，直到它记下基于该咨询的决定 | `src/smooth_research/reviews.py:871`、`src/smooth_research/pack.py:1197`、`src/smooth_research/inbox.py:820`、`src/smooth_research/cards.py:185` |
| 建树者 | 从文档和用户原话起草 `research/tree-draft/tree.yaml`，用 `rl tree check` 检查。用户批准后，`rl tree record --approval` 一次记下假说、一个路线决定和用户的批准；协调者收到 tree-approval 交接后排程。草稿条目的 `parent` 可以是已记录的假说，所以增补几个节点只需写增补的条目 | `src/smooth_research/tree.py:30`、`src/smooth_research/tree.py:1008` |
| 打开建树者 | `rl tree open --from <文档> --note "<用户原话>"` 任何会话都能运行。它记下是谁转达的原话，并入当前打开的请求 | `src/smooth_research/tree.py:177` |
| 科学家改树 | `rl hypothesis add --kind stage` 立即生效，由路线预算覆盖。不带 stage 的 add 记成候选，进协调者的排程表。`rl hypothesis revise` 只改尚未判定的陈述，改了科学内容会告诉协调者 | `src/smooth_research/research.py:234`、`src/smooth_research/research.py:299`、`src/smooth_research/tree.py:684` |
| 和用户对话 | 公共卡写的是：只有协调者和用户对话，建树者只和用户谈树稿；其他角色把问题写进记录，不在窗格里等 | `src/smooth_research/cards.py:18` |

## 2. 谁决定树上的哪一部分

| 节点 | 谁决定 | 谁写进记录 |
| --- | --- | --- |
| 主假说（路线）的范围和档位 | 用户 | 建树者在用户批准后用 `rl tree record` 记；科学家和协调者可以记成候选 |
| 在测路线（假说任务还开着）的 stage | 该路线的科学家 | 该科学家 |
| 尚未开测路线的 stage | 用户，随主假说一起批准 | 建树者 |
| 顾问的建议 | 没人需要决定，它只是建议 | 顾问写进咨询答复 |

顾问不直接改树，理由有四条：

1. **归属。** stage 归路线的科学家，主假说的范围和预算归用户批准。顾问写进树里，就替他们做了决定。
2. **建议和采纳分开记。** 顾问的价值在于独立判断。采纳由负责人记录：AD-x → 基于它的决定 D-y → `motivated_by D-y` 的新假说。一个假说为什么存在，可以一路查回证据。
3. **顾问不跟进。** 它答完一次咨询就收尾，之后不负责它写进去的节点。
4. **建树者有整树检查。** 建树者检查格式和挂接位置，用文献检索判断新颖性，对照约束里的档位。用户的批准以标准形式记下，协调者随后收到交接去排程。

## 3. 工作流一：顾问的证据综合

### 3.1 提问

- 命令：`rl advise ask --question "<用户原话>" --routes H-0001,H-0003`，或 `--routes all`。
  - 用户在协调者窗格里提出，由协调者运行。
  - 科学家不带 `--routes` 时，范围默认是它自己的路线。
- 咨询记录（Ticket）加一个可选字段 `routes`，存主假说编号的列表。记录格式升到 12，迁移不补值：旧咨询没有范围，照旧处理。

### 3.2 顾问拿到的材料

pack 按范围内的每条路线列出：

- 路线行：标签、陈述、档位、当前判定和理由摘要；
- 各 stage 的门槛和判定，以及已退役的 stage 和停止理由；
- 证据：EV 编号、级别、支持或挑战哪个节点、摘要、来源结果的编号；
- 实验的问题和封存修订（E-x@rev）。

路线行和判定行必留。证据行可以折叠，裁剪说明列出编号，用 `rl show` 取回。

顾问的正文预算从 6,000 字提到 12,000 字，和科学家、建树者相同。顾问会话只为一次咨询打开，加大的预算只影响这一个会话。

### 3.3 顾问卡（新文本）

```
# Role: advisor
You answer one consultation. You advise: you record no hypothesis, decision or task and edit no code.
- A consultation on routes (your pack lists their evidence): explain from the records why tests passed or failed,
  each claim with its ids (EV-x, RES-x, D-x), and keep what the evidence shows apart from what you infer. Then
  propose stages under these routes (statement = the gate, purpose, cost, the evidence behind it, what it decides);
  main hypotheses on the same basis from another angle, after naming the choices the evidence rules out (parent:
  the shared basis); and the stages or candidates the evidence retires.
- Write each proposal with the fields of a tree draft entry (key, kind, title, statement, purpose, parent, cost,
  tier) and its basis ids: the tree builder and the scientists take them from there.
- Any other consultation: assess the state and the evidence, name the bottleneck, propose at most three
  mechanism-distinct routes; you may challenge the asker's reading.
- The user may talk to you in your pane; answer there. When they want main hypotheses taken forward: `rl tree open
  --from <your answer> --note "<their words>"`.
- Write your answer to a file (research/work/advice-AD-x.md), then `rl advise answer AD-x --doc <file>`.
```

上面第一条（带范围的咨询）只在咨询带 `routes` 时由 pack 放进顾问卡（6.1 的第三类），其余顾问看不到它，所以卡的上限 2,000 字不变。答复记下后用户还有新问题，就开一次新咨询。

### 3.4 谁接手

- **在测路线的 stage 建议：交给该路线的科学家。**
  - 答复记下后，范围内每条假说任务还开着的路线，其科学家收到一条 advice 交接。这是新增的；现在只有提问者收到。
  - 科学家记一个基于 AD-x 的路线决定：`rl decide --kind route --targets H-x --based-on AD-x ..`，写明采纳哪些、不采纳哪些、为什么。
  - 采纳的 stage 用 `rl hypothesis add --kind stage .. --motivated-by D-y` 加上。
  - 这条交接在科学家记下基于 AD-x 的决定后消失，和提问者现在的规则相同。
- **科学家的会话已经关了，路线还在测：** 照现有的交接办法送到，不加新机制。
  - `rl advise answer` 记下答复后去叫醒收件人。会话关着，就重新打开它；模型和目录没变时，接着上次的对话。它从 pack 里看到这条 advice。
  - 打不开时（比如 herdr 不可用），答复照样记下，输出写明“could not notify”和补救命令。条目留在收件箱，之后观察者或 `rl resume` 会打开这个会话。顾问不用等。
  - 用户手动关掉（`rl session close`）的会话，这次交接也会打开它；观察者不会去开。这和其他交接相同。
- **路线已经结束（假说任务已关）：** 它的科学家不收条目。路线已有判定，这些 stage 建议交给用户（见下一条）；要接着测，由建树者起草成一条新路线。
- **新的主假说、尚未开测或已经结束的路线的 stage、退役某条路线的建议：由用户决定。**
  - 协调者收到 advice 条目后向用户说明。用户要推进的部分，协调者运行 `rl tree open --from <答复文档> --note "<用户原话>"`。
  - 用户在顾问窗格里说要推进时，顾问自己运行这条命令。
  - 建树者只起草用户要的条目，挂在已记录的节点下。用户批准后记录，协调者照常收到 tree-approval 去排程。
- **证据已排除的在测路线 stage：** 仍由该路线的科学家决定是否退役（现有的 `rl decide --kind stop`）。

## 4. 工作流二：用户直接和科学家对话

### 4.1 公共卡

把“Only the coordinator talks with the user, and the tree builder about the tree draft. Others put questions into records and do not wait in their pane.”换成：

```
- The user may talk to you in your pane: answer there, and record what they decide with their words ("the user:
  .."). Questions you have for them go into records (the coordinator asks them); do not wait in your pane.
```

这一行是替换，公共段不变长。下面 4.2 的细则不写进科学家卡，写成指引 `tree-edits`（第 6 节）；主卡的条件指引只多一行：“the user changes the tree in your pane: rl guide tree-edits”。

### 4.2 科学家可以直接记的

| 用户在对话中定下的 | 科学家怎么记 | 现有还是新增 |
| --- | --- | --- |
| 自己路线的 stage：新增、修改未判定的、退役 | `rl hypothesis add --kind stage ..`、`rl hypothesis revise ..`、`rl decide --kind stop ..`，原话写进 `--reason` 或理由 | 现有权限；指引里写明原话怎么记 |
| 自己路线尚未判定的陈述或范围 | `rl hypothesis revise H-x --statement .. --reason "the user: .."`，协调者会被告知 | 现有行为 |
| 自己路线的档位 | `rl hypothesis revise H-x --tier .. --reason "the user: .."` | 现有做法 |
| 新的主假说，用户要测 | 写一页说明（陈述、目的、挂在哪个已记录节点下、成本、依据），运行 `rl tree open --from <说明> --note "<用户原话>"`，请用户到建树者的标签页批准 | 写进指引 |
| 新的主假说，只是想法 | `rl hypothesis add --parent H-x ..`，记成候选，进协调者的排程表 | 现有 |
| 其他路线的 stage | 转给那条路线的科学家：`rl question --to scientist-Hy --on H-y --text "the user: .."` | 写进指引 |

已判定的假说不改陈述（现有规则）；要换说法，就提一个新的假说。

### 4.3 建树者

- 建树者的说明里加一条：在测路线的 stage 归它的科学家，不写进树稿。用户在建树者窗格里提出这类 stage 时，建树者用 `rl question --to ..` 把原话转给那位科学家。
- `rl tree check` 遇到挂在在测路线下的 stage 时给出提醒，指名该科学家。只提醒，不拒绝。现在 `rl tree record` 不会告诉路线的科学家有新 stage 挂到它名下，这条提醒防止 stage 记下了却没人知道。

## 5. 科学家自主扩展路线

### 5.1 什么时候开始

路线下没有未判定的 stage，也没有进行中的任务，路线本身还没有最终判定。不能开始的 stage（比如前一个 stage 失败了）照现有规则退役，所以“没有未判定的 stage”就是“没有可做的节点”。

这个时刻从记录就能看出来：科学家记下最后一个 stage 的判定或停止时，命令输出的下一步写明“没有可做的 stage”，并给出 `rl guide extend-route`（第 6 节）。科学家的 pack 也写出这一句。

### 5.2 怎么做

1. **证据已能判定路线**（支持或否定）：照现有做法下路线判定、请评审、交付。交付本身就是向协调者汇报。
2. **证据判定不了路线：科学家自己复盘。**
   - 读本路线的证据：新命令 `rl hypothesis evidence H-x`，按 stage 列出判定、证据和结果编号，与顾问的材料（3.2）用同一个函数。这比逐条 `rl show` 省 token。
   - 查相关文献：`rl paper search`，用到的论文记成 P-x。
   - 解释哪里成功、为什么失败，每条论断都引用记录编号，写进 `research/work/T-x/` 下的分析文档。
   - 提出新的 stage：用树稿条目的字段，加上依据，以及它的结果能改变什么决定。
3. **新 stage 先评审，再加进树。**
   - 起草一个路线决定：`rl decide --kind route --draft --targets H-x --rationale-file <分析文档> --based-on EV-..,P-..`，再 `rl review request D-x`。
   - **评审通过：** `rl decide --final D-x`，再用 `rl hypothesis add --kind stage .. --motivated-by D-x` 加上这些 stage，接着测。
   - **评审认为没有显著必要：** 不加这些 stage。这时路线下仍然没有可做的节点，科学家就停下来汇报：`rl request --stuck .. --options .. --recommend ..`。协调者照现有做法用 `rl request forward` 转给用户，用户的答复回到科学家。选项通常有三种：按现有证据下判定（多半是 inconclusive）；仍按某个 stage 做下去，写明成本；改走别的路线。
4. **评审看什么**（新的 `plan` 评审；这一段只在评审种类为 plan 时由 pack 放进评审员卡，见 6.1 的第三类）：
   - 分析里的每条论断都能在记录里找到；
   - 每个新 stage 的结果能改变路线的判定或下一步决定；
   - 它仍属于这条路线的主张，否则应当是新的主假说（第 4 节）；
   - 没有更便宜的测试能回答同一个问题；
   - 成本在路线预算之内。

   缺一条就是 medium 或 high 的发现。

### 5.3 哪些 stage 要经过这次评审

只限科学家根据证据自己想出的 stage，同一批只评审一次。计划文档里写到的 stage、用户要的 stage 不用评审：它们已经过了用户（用户 12-07 同意）。

### 5.4 记录

- 路线决定现在一记下就是最终的。要支持先起草、评审、再定稿：`rl decide --kind route --draft`。
- `rl review request` 现在只收代码和判定、停止的草稿。要加一种评审 `plan`：review_kind 加一个值，随格式 12。评审员的 pack 给出分析文档、拟加的 stage 和本路线的证据。
- 分析文档是这个决定的理由文件，`based_on` 引用证据和文献，新 stage 的 `motivated_by` 指向该决定。从新 stage 可以一路查回评审、证据和文献。

## 6. 角色卡的结构：主卡 + 条件指引

用户 12-07 说明：这里说的 skill 不是宿主的 skill，而是卡上的条件指引，形如“如果遇到某情况，执行 `rl …`；如果遇到某情况，去读 …”。用户随后提议给所有角色一个查询指引的命令（“类似 rl --character "..." --help”），让角色自己查要做什么、去哪里找指引。

**现状。**
- pack 开头是整张角色卡：每次启动和压缩之后都要读，每次回复都在上下文里。
- 卡上已经有几处这样的指引，比如“skill workflow.md, 'The experiment manifest'”和“the skill's references/team.md”。但卡上没给路径，要靠模型自己找到这些文件。
- 参考文件放在 `plugin/skills/smooth-research/references/`，构建时按宿主填占位符。`team.md` 约 10,000 字，`workflow.md` 约 28,000 字。

**建议。**
- **主卡**只留：身份；负责什么、什么交给别人；每种交接怎么接；少数防过实际损失的规则；最后一段条件指引。
- **指引**每份只讲一种情况，用 `rl guide` 查：
  - `rl guide`：列出调用者这个角色的指引，每行一条，“情况：rl guide <主题>”。角色从会话（SMOOTH_RESEARCH_SESSION）得知，不用自己写。`--role R` 列出别的角色的，给用户和协调者看；没有会话时列出全部。
  - `rl guide <主题>`：打印这份指引。和宿主有关的几行按调用者会话的宿主（Claude 或 Codex）选，只打印用得上的。主题不存在时打印列表，不报错。
  - 只读，不写记录。
  - 做成子命令，不放进 `--help`：`rl <命令> --help` 仍然只讲命令的语法。`rl guide` 和 `rl pack`、`rl inbox` 并列：pack 给卡和材料，inbox 给现在等着做的事，guide 讲某种情况怎么做。
- **指引的文字**放在 Python 包里，和 `cards.py` 一样随代码版本走。每份写明适用的角色、什么情况下查、正文。不用找路径，构建产物和源码检出里都一样，pack 头部也不用写目录。
- **条件指引由同一份清单生成。** 卡的最后一段就是 `rl guide` 的列表，两处不会对不上。科学家卡的例子：

  ```
  When:
  - the user changes the tree in your pane: rl guide tree-edits
  - no stage of your route is undecided and it has no verdict: rl guide extend-route
  ```
- **第一批两份：** `tree-edits`（第 4 节）、`extend-route`（第 5 节）。之后按 6.1 把主卡里少见的段落陆续移过去。卡上现有几处指向参考文件却没给路径的说法（“skill workflow.md, 'The experiment manifest'”“the skill's references/team.md”），在这些段落移过去时改成 `rl guide <主题>`。
- **触发要确定，不能只靠模型自己想起来。**
  - 能从记录看出的情况（stage 都做完了、收到顾问的建议）：命令输出的下一步、pack 或收件箱条目直接写出 `rl guide <主题>`，或者条目本身就说了怎么做。
  - 只有对话里才知道的情况（用户谈到树）：靠主卡上的那一行。
- **代价。** 主卡每种情况多一行，约 80 字。指引只在用到时打印，不进其他会话的上下文。

### 6.1 各角色的卡还能缩短多少

用户 12-07 问：按条件指引的做法，所有角色的卡能不能进一步缩短。能。卡上的内容分四类，前三类可以离开主卡：

1. **命令输出在当时已经说了的：直接删。** 不用再查什么。
   - 协调者卡上“What reaches you”一段，列了每种交接的命令；`rl inbox --item N` 本来就打印这些命令。卡上只留每种交接要做的判断。
   - 公共段的“could not notify X”：命令输出已经写明补救办法，给它们都补上“记录已保存，对方会在收件箱看到”，这一行就能删。
   - 公共段的“注释最多 300 字”：超长时 CLI 当场标出 long-note，并说明怎么办。
2. **少见的情况：移进指引（`rl guide <主题>`），卡上留一行 “When: …”。**
   - 协调者：预算和档位。
   - 科学家：子代理细则、退役 stage 和另提新路线的写法、改树（`tree-edits.md`）、扩展路线（`extend-route.md`）。
   - 研究员：远程运行的细节、多次派发后的产物处理、依赖和阻塞。
   - 建树者：原位修改后的补记。
   - 所有角色：插件出问题时怎么写报告。
   - 科学家和研究员共用的评审往来（AUTHOR 段）：只留请求评审和“一轮什么时候结束”，反驳和讨论移出去。
3. **取决于这次工作种类的段落：pack 只放相关的那一段。** 这是插件替角色做了“如果”，不用查指引。
   - 评审员：代码评审、结论评审、plan 评审的标准，各自只在对应的评审里出现。
   - 顾问：带范围的证据咨询那一段，只在咨询带 `routes` 时出现。
4. **留在主卡：** 身份；负责什么、什么交给别人；交接时要做的判断；少数防过实际损失的规则；这个角色每个会话都会走的核心流程，比如研究员执行任务的五步、科学家设计实验的步骤。核心流程移出去省不了什么：指引一旦打印过，内容就留在上下文里，之后每次回复照样重读，还多一次工具调用。

估计（按段落实测长度推算，起草时再核对）：

| 角色 | 现在 | 估计 | 实际 | 主要变化 |
| --- | ---: | ---: | ---: | --- |
| 公共段（各卡都有） | 1,239 | 约 900 | 823 | 删去命令输出已说的两行；插件问题改成一行指引；用户对话一行替换 |
| 协调者 | 4,192 | 约 2,400 | 3,084 | 交接命令删去，只留判断；预算移出 |
| 科学家 | 5,952 | 约 4,600 | 5,000 | 子代理、退役、改树、扩展路线、评审往来移出；新规则只占几行指引 |
| 研究员 | 4,387 | 约 3,400 | 3,540 | 远程运行、产物细节、阻塞、评审往来移出 |
| 评审员 | 3,768 | 约 2,900 | 3,120（设计或代码评审）；结论 2,849；plan 3,227 | 只放本次评审种类的标准；回答格式的例子交给 `--help` |
| 建树者 | 2,599 | 约 1,900 | 2,394 | 补记细节移出；新加一条：在测路线的 stage 归它的科学家 |
| 顾问 | 1,694 | 约 1,300 | 1,446（一般咨询）；1,993（带范围的咨询） | 公共段变短；证据咨询那一段按需放入 |

“现在”是改动前的卡（卡文本加公共段）；“实际”是改动后 `cards.card(role)` 的长度，含公共段和条件指引。实际的卡比估计长：协调者卡仍写着排程的命令（pack 的排程表不打印 `rl task create`，卡上不写它，协调者就没处查）；科学家和研究员的核心流程按 4 保留；建树者多了新规则。卡的长度测试（`tests/test_cards.py`）按实际的长度留一点余量设上限：协调者 3,100，科学家 5,100，研究员 3,600，评审员 3,300（三种评审里最长的），建树者 2,450，顾问 2,000，公共段 900。

英文大约 4 个字符一个 token。按此估计，协调者每次回复少读约 450 个 token，科学家约 350 个。单次不多，但每个会话的每次回复都要读；在 llm-opt 的审计里，缓存读取占全部输入的 98%。

**风险。** 该查指引的时候没去查。能从记录看出的情况，由命令输出、pack 或收件箱条目直接写出 `rl guide <主题>`；只有对话里才知道的情况，靠主卡上的那一行。

**另外两处小改动。** “could not notify”的各种输出统一补上“记录已保存”；pack 要能按评审种类和咨询种类选段落。

## 7. 考虑过、不建议的做法

- **让顾问直接 `rl hypothesis add`。** 不建议，理由见第 2 节。
- **让科学家凭用户原话直接记一个已批准的主假说**，例如给 `rl hypothesis add` 加 `--approval`，在内部写路线决定和批准。这样少一次跳转，但会出现第二条记录已批准路线的路径，也绕过了建树者的整树检查和新颖性检索。用户在建树者那里批准的是确切的文本。
- **把咨询范围放进现有的 `target_id` 字段，避免升格式。** 同一个字段在两种咨询里含义不同，读者得先看咨询种类。按 AGENTS.md 规则 3 升格式更清楚。

## 8. 改动清单

| 改动 | 位置 | 验收 |
| --- | --- | --- |
| 记录格式 12（迁移不补值；冻结一份 schema-12 场景）：Ticket 加 `routes`；review_kind 加 `plan` | `schema.py`、`upgrade.py`、`tests/fixtures/projects/` | 格式 11 的项目升级后，旧咨询和旧评审照旧 |
| `rl advise ask --routes` | `cli.py`、`reviews.consult` | 新咨询带范围；科学家不带时默认自己的路线 |
| 顾问 pack 的证据材料；正文预算 12,000 | `pack._advisor`、`pack.BUDGETS` | 范围内每条路线的判定行都在；证据行折叠时，裁剪说明列出编号 |
| `rl hypothesis evidence H-x`，与顾问材料共用一个函数 | `research.py`、`cli.py` | 按 stage 列出判定、证据和结果编号；太长时折叠，并给出取回命令 |
| 顾问卡：带范围的咨询那一段由 pack 按咨询种类放入；上限 2,000 不变 | `cards.ADVISOR`、`pack.build` | 卡长测试；没有范围的咨询看不到那一段 |
| 答复后，给范围内在测路线的科学家各一条 advice 交接 | `inbox.Rules.advice` | 假说任务还开着的路线各一条，记下基于 AD-x 的决定后消失；没有打开任务的路线不给；科学家的会话关着时，答复命令打开它 |
| `rl decide --kind route --draft`；`rl review request` 接受路线决定草稿，评审种类为 `plan`；评审员的 pack 给出分析文档、拟加的 stage 和本路线证据 | `research.decide`、`reviews.request`、`pack._reviewer` | 草稿能请求评审；通过后定稿；评审员的 pack 里有这些材料 |
| 最后一个 stage 判定或停止后的下一步提示；科学家 pack 写明“没有可做的 stage” | `research.decide`（定稿输出）、`pack._scientist` | 没有可做的 stage 时，输出给出 `rl guide extend-route` |
| `rl guide [主题] [--role R]`；指引文字在包里，第一批 `tree-edits`、`extend-route`；卡的条件指引由同一份清单生成 | `guides.py`（新）、`cli.py`、`cards.py` | 每个角色卡的条件指引和 `rl guide` 的列表一致；每份指引在两个宿主下都能打印，宿主相关的行只出现在对应宿主；主题不存在时打印列表；不写记录 |
| 公共卡换一行；科学家卡加条件指引；建树者说明加在测路线 stage 的规则 | `cards.COMMON`、`cards.SCIENTIST`、`tree.RULES` | 卡长测试：公共段上限 1,300，科学家卡上限 6,000 不变 |
| 所有角色的卡按 6.1 缩短：删去命令输出已说的；少见情况移进指引；评审员和顾问的段落由 pack 按种类选；“could not notify”的输出补上“记录已保存” | `cards.py`、`guides.py`、`pack.build`、`sessions.py`、`cli.py` | 卡长测试改用新的上限；`tests/measure_handoffs.py` 报告新的 pack 大小；Stop 次数不变 |
| `rl tree check` 对在测路线下的 stage 给出提醒 | `tree.check` | 提醒指名科学家；不拒绝，不影响记录 |
| 说明文档 | `docs/configuration.md` | 升级说明写明格式 12 |

回归检查：全部测试通过；`tests/measure_handoffs.py` 的 Stop 次数不变；报告各角色 pack 的大小。

**按 AGENTS.md 规则 4，每项新增防的是什么：**

- `routes` 字段和给科学家的交接：在测路线的 stage 建议如果要靠协调者转达，就可能送不到。023、028 都是这一类：批准没有送到下一个负责人手里。
- `rl tree check` 的提醒：用户批准的 stage 挂到在测路线下，而那位科学家从没被告知。用确定性的检查代替说明文字，成本很低。
- plan 评审和路线决定草稿：用户要求科学家自己加的节点经过评审；没有它们，评审就没有对象，也没有“没有显著必要就停下汇报”的依据。
- `rl hypothesis evidence`：复盘和顾问都要读整条路线的证据。用一个确定性的命令列出来，比模型逐条 `rl show` 省 token。
- 条件指引和 `rl guide`：把少见的做法移出主卡。主卡每次回复都在上下文里，变短就省 token；指引只在用到时打印，也不会出现在其他角色的上下文里。用命令而不用文件：不用在 pack 里写目录，构建产物和源码检出没有差别，宿主相关的部分按会话选，卡上的条件指引和列表出自同一份清单。这是规则 4 说的确定性的工具。
- 其余改动只改说明文字，没有新命令。

## 9. 用户的决定（12-07）

1. **工作流二的规则不加进角色卡。** 用户：“这件事可以慢一点加入角色卡”。角色卡改成主卡加条件指引，用户说明“skill”指“如果什么什么情况，执行 rl …；如果什么什么情况，去读 …”，见第 6 节。科学家卡上限保持 6,000。
2. **顾问的 stage 建议立即送到科学家。** 用户：“立即”。见 3.4。
3. **plan 评审只限科学家根据证据自己想出的 stage。** 用户：“按建议”。计划文档里写到的和用户要的不评审，见 5.3。
4. **指引用命令查。** 用户提议：“给所有角色一个类似 rl --character "..." --help 的命令，让角色们可以查询要做什么事去哪里寻找指引”。设计里叫 `rl guide`，见第 6 节；名字和形式用户可以再改。

## 10. 实现记录（12-07）

第 8 节的每一项都已实现。记录格式 12，冻结场景 `tests/fixtures/projects/schema-12`（`make_schema_12.py` 做出：把格式 11 的冻结项目升级，再写入一条指名路线的咨询 AD-0001 和一轮通过的 plan 评审 RV-0002）。下面是和设计不同、或设计没有写清的地方。

1. **证据视图是一个新模块 `evidence_view.py`。** `rl hypothesis evidence [H-x…|all]`（只读；科学家不带参数时是自己的路线）、顾问的 pack 和 plan 评审员的 pack 都用它。每条路线分三部分：核心（路线行、陈述、判定行、各 stage 的行、门槛和判定）、证据行、实验行。`rl hypothesis evidence` 最多打印 40 行证据，其余折叠成编号和 `rl show EV-x`。
   - 证据行包括还没有最终判定依靠它的证据（研究员写了证据，科学家还没定稿判定：这正是最该问顾问的时候）：它们靠 `about` 指向的实验归到被测的节点，行里写“no final verdict on it yet”。（第一次审查发现：原来只沿判定的 supports 和 challenges 边找，交付后、定稿前读不到任何证据。）
   - 第二次审查补的：最终的 verdict 或 stop 用 `--based-on` 引用、但没有写方向边的证据（结论不明的判定，或别的路线跑的基线）也在这条路线的视图里，行里写 `cited by D-x on H-y`（同一节点上有几个最终判定引用它时，写最后定稿的那个），不再误写“no final verdict”；还没有最终判定依靠它的证据，行里写“no final verdict of H1 rests on it yet”，指明是哪条路线（别的路线可能已经引用了它）；证据行带着还没结清的旗标代码（试跑的观察写 `flags not-evidence`）和直接引用的 attempt（`attempts ATT-..`）；已跑过的设计行里的 `tests` 取自实验自己的 tests 边，不是这条路线读它的方式。
   - 第二次审查提了没有采纳的两条：(a) 结果已导入、证据还没写时实验被改了一版，旧版设计不在视图里（窗口是研究员写证据之前，视图列的是证据，那时还没有证据可列；要列就得为每个实验扫它的运行）；(b) 很老的运行没存问题时，不去快照里找它，写“cannot be confirmed: rl show T-x”（只有该字段出现之前的运行是这样，低严重度）。
   - 实验部分先列已经跑过的设计，按运行时存下的样子：实验、修订、设计提交和封存时的问题（运行没存问题时，取任务封存的设计或同一修订的实验），再列现在的实验（另一个修订，或还没跑出证据）。实验修订之后，证据仍对得上当时检验的问题。
2. **pack 在预算不够时的顺序。** 先裁证据行和实验行（每处裁剪写明编号和取回命令 `rl hypothesis evidence H-x`），再把核心缩成每个节点的“头行”：路线行、stage 行和各自的判定行，每行最多 96 字符，陈述和门槛行先走；最后才折叠。判定行不会因为证据多而丢（`tests/test_advisor_routes.py` 用两档预算验证）。
3. **plan 评审。** `rl review request D-x` 对路线决定的草稿推断评审种类为 `plan`；定稿 `rl decide --final D-x` 不改任何假说的状态。没有通过的 plan 评审就定稿，照样记，打 `unreviewed` 旗标；评审留着未结的发现时打 `open-findings`。不拒绝：评审只是引导，记录如实说明发生了什么。科学家的待办（`review-verdict`）：通过后写 `rl decide --final D-x` 再加 stage；没通过且还能再审时，改草稿再请求复审，或不加 stage 并用 `rl request --stuck ..` 汇报；轮次用完仍没通过时，汇报，或带着旗标照样定稿。科学家已经按待办汇报后，这条待办不再出现：汇报是答复之后、在它自己的任务上、文字里写明这轮评审或草稿编号的请求（待办给的命令是 `rl request --stuck "RV-x: .." ..`；编号按整个编号算，AD-0004 不是 D-0004）；别的请求（第二次审查：问另一件事）不算。评审员的 pack 里有前几轮留下的未结发现（和结论评审一样，卡要求它们关掉），有很长的分析和很多依据时，分析的最后几行和依据行先让出位置，路线的判定行留着（上限 `CAPS['reviewer']`）。
4. **advice 交接给路线科学家。** `evidence_view.route_scientists` 找出范围内“假说任务（路线或它的 stage 上的）在 open、active 或 blocked”的路线，每位科学家一条 advice 待办；提问者本人已有一条，不再给第二条。待办在科学家记下基于该答复（`--based-on AD-x`）的决定后消失。
   - 带范围的咨询，提问的科学家也按这条规则结清：只有基于该答复的决定才算（原来提问者按“后来写过任意决定”结清，一条无关的决定就会让待办消失）。没有范围的旧咨询照旧。
   - 第二、三次审查补的两处结清条件：“基于该答复的决定”只数答复之后才立住的决定（路线决定当时就是最终的，看它的 `final_at`；写在等答复期间的“等这次咨询”不算；同一秒里，按日志里 `decision` 事件和 `advice.answered` 事件的先后）；协调者那条的“已交给建树者”只数咨询发起之后对该文件开过的树（建树请求的 `opened_seq` 晚于咨询的 `advice.requested` 事件）：同一份文件早先的用途不算，旧请求在咨询期间才记录完也不算；证据不足时待办留着。
   - 待办按现在的任务现算：答复之后才开始测的路线，它的科学家也会看到这条建议（答复时没有人可叫醒；建议里写给它的路线的 stage 本来就归它）。第一次审查认为这算换了负责人；没有采纳：路线开测之后它的 stage 归这位科学家，`rl tree check` 也会提醒别人不要往它下面挂 stage。
   - 设计只写了科学家那一条。实现里补了协调者那一条的结清条件：答复文档已出现在某个建树请求的文档里（协调者运行了 `rl tree open --from <答复>`），用户已经把它交给建树者，协调者的条目就不再挂着。防的是：用户明确要推进后，协调者收件箱里的同一条建议还在。
5. **“没有可做的 stage”不产生待办。** 只有两处写出：定稿输出的下一步，和科学家 pack 的“Stages of your route”一段，都指向 `rl guide extend-route`。理由：这个时刻科学家刚记下判定，输出就在它眼前，会话重开时 pack 又写一次；再加一条待办，只是把同一句话说第三遍（AGENTS.md 规则 4：要防的损失已经由这两处防住）。“没有可做的 stage”的判断（`research.route_idle`）里，判定和停止的草稿都算正在做的事；路线决定的草稿，只有同一位作者后来又把一份路线决定当草稿提出来（`research.began_as_draft`），才算被取代（改稿通过、定稿之后旧稿留在记录里，不再压住这个提示）；别的会话的路线决定（协调者的排程说明），和当场就是最终的选择（按顾问建议记下“不要新增损失函数”之类）都不取代科学家正在评审、或评审通过后等着定稿的计划。收件箱里评审待办的“被新稿取代”也按这条判断（`inbox.Rules.reviews`，plan 评审）。
6. **`rl guide` 的清单。** `plugin-problem`（所有角色）、`budget`（协调者）、`ask-advisor`（协调者、科学家）、`subagents`、`stages`、`tree-edits`、`extend-route`（科学家）、`review-talk`（科学家、研究员）、`remote-runs`、`artifacts`、`blockers`（研究员）、`tree-inplace`（建树者）。卡末尾的 “When:” 行出自同一份清单（`guides.when_lines`）。`subagents` 按调用者会话的宿主给 Claude 或 Codex 的几行。
7. **卡由 pack 按种类拼。** `cards.card(role, kind)` = 主卡 + 种类段落 + 公共段 + When 行。评审员的种类是评审的 `review_kind`（设计或代码、结论、plan），顾问的是 `routes`（咨询带范围）或 `other`；`pack.card_kind` 从会话的单子读出。
8. **“could not notify” 和 “could not open”** 的输出都带 `sessions.SAVED`：“your record is saved, and X finds the item in rl inbox”。
9. **`tests/measure_commands.py`。** 协调者卡不再列 `rl tree receive`、`rl tree open` 这些命令，因为收件箱条目本身写了它们（`cmd`）。这个脚本的“卡上说过的命令”现在也算条目的 `cmd`；数字和改动前相同（5 / 13 / 4）。
10. **发布状态：** 实现完成时没有升版本号，没有重建 dist，没有对 llm-opt 做任何升级（它仍固定在旧构建上）。2026-12-08 用户要求之后：dist 重建为构建 `2a0cc260b81831a8`（版本号没有升，仍是 0.9.0；同版本的两个 zip 被新构建覆盖），Claude Code 和 Codex 各重新安装一次（装好的目录与构建逐文件相同），llm-opt 的记录从格式 10 升到 12（`rl upgrade --use-this`，备份 `research/state/backups/schema-10-20261208T034232Z-1175949`，固定到新构建）；格式 11、12 的迁移不改记录，只改格式号。格式 12 的升级说明写进了 `docs/configuration.md` 第 6 节，版本号随发布定。
11. **回归检查。** `tests/measure_handoffs.py`（固定场景）：Stop 拦截次数、交给协调者的条目数都和改动前相同（树记录后协调者 1 次，接手后 0；研究员派发时 1 次，自己的排队、运行中各 0）。pack 大小（字符）：

    | 角色 | 改动前 | 改动后 |
    | --- | ---: | ---: |
    | 协调者 | 6,854 | 5,763 |
    | 科学家 | 7,929 | 6,994 |
    | 研究员 | 6,154 | 5,324 |
    | 评审员（设计评审） | 5,576 | 4,945 |

    顺带修了一处：命令打印的 pack 末尾有换行，上限（卡上限加正文预算）按它算进去；卡很贴近上限时，压力场景里的 pack 恰好等于上限，原来会多出这一个字符。
