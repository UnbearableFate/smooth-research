# Smooth Research 启动流程

2026-11-28 · 已实现（`487e2ab` 及之后，插件 0.4.x）；实现时定下的和试跑结果见第 9 章

本文改写 `design/smooth-research-redesign-2026-11-27.md`（下称“11-27 设计”）里项目怎样开始的部分：3.3 的 `rl resume`、7.2 的建树，以及 8.4 中 skill 的 “Starting a project”。其余沿用 11-27 设计。`rl start --prompt` 和建树者会话见 `design/smooth-research-tree-builder-2026-11-29.md`。按 AGENTS.md 第 4 条，本文是事前的参考，实现时按实际情况调整，再回写本文。

## 1. 为什么改

用户 11-28 问：在某个 agent 会话里说“在当前目录初始化 smooth_research 项目”，实际会发生什么。按现在的 skill 和代码走一遍（没有在真实项目上跑），问题有这些：

1. **发起的会话成了旁观者。** 它执行 `rl init`、提交、`rl resume`，协调者开在一个不抢焦点的新标签页里。用户得自己找到那个标签页；在原会话里说过的话，协调者看不到。原会话没有 `SMOOTH_RESEARCH_SESSION`，用户接着在里面说“树可以了”，它要么只能让用户换标签页，要么加 `--as coordinator` 去记录，结果是两个会话都以协调者身份写记录。
2. **约束和配置没经过用户。** skill 只说“填 `docs/constraints.md`”，没说由谁填、要不要问用户。发起的会话可能留空，也可能照计划自己编一份。`smooth-research.yaml` 里每个角色用什么模型，用户没看过，协调者就按默认配置开起来了。
3. **没给计划时怎么办，skill 没有规定。**
4. **什么时候提交，取决于发起的会话怎么理解。** 如果先 resume、后提交，或者提交后又改了 constraints，任务分支就从缺文件的主线开出来。
5. **不在 herdr 里时**，`rl resume` 只报告“没开会话”，再打印手动启动的命令。

用户的想法（11-28 原话）：“初始化只是uv init . ; 新建默认配置文件. 在我确认好配置后, 启动协调者和监视者,让协调者的subagent读任何指定内容……生成假说树草稿和 constraints.md . 所以初始化这一步和启动监视者这一步也许可以不依靠agent,用注册到~/.local/bin的可执行文件?” 后来又定了四点：仍然从单个 Markdown 文件开始；`rl start` 把工作区全部提交；constraints 和树一起批准；不在 herdr 里时直接 exec 协调者。

按原则第 5 条：这次改动防的是上面第 1、2 点，即启动时出现两个协调者、约束没经过用户。用户自己在终端执行两条确定的命令，比一段要 agent 理解的 skill 更短，也更确定。

## 2. 流程

```
$ cd myproj
$ rl init                          # uv init . 和 rl 的依赖，写默认的 smooth-research.yaml
$ $EDITOR smooth-research.yaml     # 用户确认模型、compute、agents
$ rl start --plan plan.md          # 建记录，封存计划，提交，开协调者和观察者
```

1. `rl init` 只准备环境和配置，不建记录，也不碰计划。
2. 用户看配置、改配置。插件不检查用户看没看过。
3. `rl start` 建记录，把计划封存成 `docs/plan.md`，把工作区全部提交，然后打开协调者和观察者。在 herdr 里，协调者开在新标签页，并切到那个标签页；不在 herdr 里，就在当前终端 exec 协调者（3.3）。
4. 协调者的第一条待办仍是建树（11-27 设计 7.2）。子代理读 `docs/plan.md`，一次写出两份草稿：假设树和 constraints（第 4 章）。用户在研究页上一起看、一起改，一次批准。

用户不在 agent 会话里启动，就不会有第 1 章第 1 点那个旁观的会话。

## 3. 命令

### 3.1 `rl init [--python X.Y] [--dir D]`

- `bin/rl` 照旧：`uv init . --no-workspace`（不在 git 仓库里时，uv 会顺手 `git init`）；`uv add` rl 的依赖，生成 `.venv` 和 `uv.lock`。rl 跑在项目自己的 `.venv` 上，所以这一步留在 init 里。
- 写默认的 `smooth-research.yaml`（已有就不动）。
- **不再做：** 建目录、建数据库、写 `docs/constraints.md` 模板、封存计划。这些移到 `rl start`。`--plan` 和 `--title` 从 init 移到 start。
- 输出的下一步：看一遍 `smooth-research.yaml`，列出各角色的模型、建树子代理的模型（`models.tree`）和 compute；然后 `rl start --plan <plan.md>`。
- 再执行一次不改任何东西，只报告环境。

### 3.2 `rl start --plan <plan.md> [--title T]`

按顺序：

1. **找项目。** 没有 `smooth-research.yaml` 时拒绝，提示先 `rl init`（没有配置就不知道开什么模型，属于“记不下来”）。
2. **建记录。** 新项目必须带 `--plan`，没带就拒绝（定义记录的参数缺失）。计划要是一个存在的、能按 UTF-8 读的文件，否则拒绝；后缀不是 `.md` 只提醒。随后照现在 `init_project` 的做法：建目录和 `.gitignore`，建数据库，把计划复制成 `docs/plan.md` 并封存（`plan_ref`）。不再写 `docs/constraints.md` 模板（第 4 章）。
3. **提交。** 不是 git 仓库就 `git init`。然后 `git add -A`，有改动就提交（说明里写 “Start the research project from <计划文件名>”）。`.gitignore` 照常生效（`.venv`、`research/state/` 不进提交），除此之外工作区里的所有文件都会提交。大数据文件要放到项目外，或者先写进 `.gitignore`；init 的输出里提一句。提交失败（例如没配 git 用户名、pre-commit hook 失败）时，报告原因和补救办法，后面的步骤照做（原则第 3 条）。
4. **打开协调者和观察者**（3.3）。
5. **已经开始过的项目**再执行 `rl start`，等于 `rl resume`。带的 `--plan` 和已封存的计划不同时，照现有规则拒绝，提示新方向用 `rl tree prompt --from <文档>`。

`rl resume` 不变，用来恢复。它和 `rl start` 共用第 4 步。

### 3.3 打开协调者

| 情况 | 做法 |
|---|---|
| 在 herdr 里（`HERDR_ENV=1`） | 照现在的 `open_session`：新标签页，回答文件夹信任问题，打入第一行提示。然后 `herdr tab focus` 切到它。观察者在自己的标签页里启动 |
| 不在 herdr 里，标准输入是终端 | 先打印做了什么，以及观察者没启动（没有 herdr 时它只能重画研究页；要的话在另一个终端执行 `rl watch run`）。然后建协调者的会话记录，在当前终端 exec 协调者 |
| 不在 herdr 里，标准输入不是终端（例如 agent 的命令工具里执行） | 不 exec，只打印手动启动的命令（`rl session open coordinator --print` 那一行）。在 agent 的命令工具里 exec 一个交互式 agent，那个工具会卡住 |

**exec 的做法：**

- 命令行和 `print_command` 相同：工作目录是项目根目录；环境变量 `SMOOTH_RESEARCH_PROJECT`、`SMOOTH_RESEARCH_SESSION=coordinator`、`SMOOTH_RESEARCH_RL`；参数按 `models.coordinator` 的第一个可用条目（模型、effort、会话 id、名字、状态栏设置、`agents.args`）。身份和 hook 都和 rl 开的会话一样。
- 文件夹信任问题由用户自己回答，用户就在这个终端前。
- 第一条提示：Claude Code 和 pi 把 “You are coordinator. Run `rl pack` …” 作为命令行里的初始提示传进去；Codex 也一样，只要它的命令行接受初始提示（第 7 章）。
- **会话记录：** `herdr_pane` 为空；新增可选字段 `terminal`，记下主机名、进程号和进程开始时间。exec 不换进程号，所以 rl 在 exec 之前就能记下来。Claude 和 pi 的 `host_session_id` 是 rl 生成后传进去的；Codex 的由 SessionStart hook 补上（第 7 章）。

**`sessions.py` 对终端会话的处理：**

- `live()`：有 `terminal` 的会话，不再按 herdr pane 判断它在不在。在同一台主机上，这个进程号还在、开始时间也对得上，就算还活着；不在了，记录就结束（“its agent is gone”）。在别的主机上查不了，就当它还开着，`rl status` 里写明。
- `wake()`：不能往终端里打字。照 11-27 设计 3.2 的第 5、6 种情况，新事项由 Stop 和 UserPromptSubmit 两个 hook 交给它；命令输出写“协调者在 herdr 外的终端里运行：事项由它的 hook 送达，或者看 `rl inbox`”。
- `ensure_coordinator()`：终端里的协调者还活着时，不另开一个。
- 以后在 herdr 里 `rl resume`，终端里的协调者已经退出时，照旧开一个新的，用 `--resume` 接着原来的对话（工作目录相同，Claude 找得到那段对话）。

对旧记录：缺 `terminal` 字段就是空的，旧记录本来就符合，所以按 `schema.py` 的规则，这个改动不用升 schema 版本。

### 3.4 `~/.local/bin/rl`

插件装在宿主的插件缓存里，路径带版本号（Claude 的在 `~/.claude/plugins/cache/smooth-research/smooth-research/<版本>/`，由 `~/.claude/plugins/installed_plugins.json` 里的 `installPath` 指出；Codex 的在 `~/.codex/plugins/cache/smooth-research/`）。

- 新增 `rl setup --link`：往 `~/.local/bin/rl` 写一个只有几行的 shell 脚本，不用符号链接。每次执行时，它找到当前装着的插件的 `bin/rl` 再 `exec` 过去，所以插件升级后不用重写。
- `~/.local/bin/rl` 已经存在、又不是这个脚本写的时，不覆盖，只报告。`~/.local/bin` 不在 PATH 上时，报告一句。
- 怎样第一次执行：用户在任何 agent 会话里让 agent 执行，或者自己执行 `! <插件路径>/bin/rl setup --link`（SessionStart hook 已经给出这个路径）。SessionStart hook 只在脚本不存在时提一句，不自己往用户目录写文件。
- 会话里调用的 `rl_command()` 照旧，优先用 `SMOOTH_RESEARCH_RL`。

## 4. 建树子代理一并起草 constraints

11-27 设计 7.2 的建树步骤照旧，只多一份草稿：

- **`rl tree prompt`** 的说明里加一节：从计划起草 `research/tree-draft/constraints.md`，内容是只有用户能改的东西，分四项，同原来的模板：目标和范围内的主张；可以用的数据和计算资源，各用于什么；资源上限（总量及单位）；先要用户决定的行动。计划里没写的，在草稿里写“待用户定”，同时列进 `tree.yaml` 的 `questions`。已经有 `docs/constraints.md` 时（例如以后 `--from` 新文档换方向），以它为底，只改新文档要求的和用户说的，其余不动。
- **`rl tree check`**：`docs/constraints.md` 和草稿都没有时，报告为问题；照旧只报告，不记录。
- **`rl view`**：把 constraints 草稿和树草稿画在一起，标明都是草稿。
- **`rl tree record --approval "<用户原话>"`**：一次批准覆盖两份草稿。constraints 草稿写到 `docs/constraints.md`，和树草稿一起封存进那条路线决定的文档。删草稿目录前两份都已封存，不丢东西。没有 constraints 草稿时照旧记树，只提醒一句。
- `docs/constraints.md` 不由 `tree record` 提交。各角色的启动包读的是主检出里的这个文件（`pack.py` 用的是项目根目录下的路径），封存的副本就是记录。之后用户要改，照旧直接编辑这个文件。
- 协调者卡和 `rl tree prompt` 里，“`docs/constraints.md` 里的预算”改成：建树之前看草稿，之后看 `docs/constraints.md`。

## 5. 改动清单

- `plugin/bin/rl`：`init` 分支不再把 `--plan` 和 `--title` 传给 Python 这一侧的 init；新增 `setup --link`。
- `research.py`：`init_project` 拆成两半：只写配置的 `init_config`，和建目录、建数据库、封存计划的 `start_project`。去掉 constraints 模板的写入（模板的四项移到 `rl tree prompt` 的说明里）。
- `cli.py`：`rl init` 去掉 `--plan` 和 `--title`；新增 `rl start`，第 4 步和 `cmd_resume` 共用。
- `sessions.py`、`launch.py`：exec 协调者；`terminal` 字段；`live`、`wake`、`ensure_coordinator` 对终端会话的处理（3.3）；在 herdr 里开好协调者后切到它的标签页。
- `schema.py`：Session 新增可选字段 `terminal`（json）。
- `tree.py`、`page.py`：constraints 草稿（第 4 章）。
- `hooks.py`：SessionStart 在 shim 不存在时提一句（3.4）；为 Codex 补 `host_session_id`（第 7 章）。
- 角色卡和 skill：
  - smooth-research 的 “Starting a project” 改成第 2 章的三步，由用户在终端执行。agent 被要求初始化项目时，执行 `rl init`（rl 不在 PATH 上时先 `rl setup --link`），给用户看配置要点，再请用户在终端执行 `rl start --plan <计划>`。agent 自己不执行 `rl start`，原因是第 1 章第 1 点。
  - 协调者卡：建树一步写明子代理同时起草 constraints，用户一并批准。
- README、`docs/configuration.md`。
- 测试：现有测试里调用 `init_project(root, plan)` 的，改成 init 加 start 两步，或用一个测试辅助函数包起来；新增 exec 时会话记录的测试（不真的 exec）、终端会话 `live` 的判断、constraints 草稿的 check 和 record、shim 能解析插件路径。

## 6. 决定记录

| 日期 | 决定 | 取代的旧规则 |
|---|---|---|
| 11-28 | 启动分两条命令：`rl init` 只建 uv 环境、写默认配置；用户确认配置后，`rl start` 建记录、封存计划、提交，再打开协调者和观察者。两条都由用户在终端执行，不靠 agent（用户提出） | `rl init --plan` 一步建好全部；skill 让 agent 执行 init、填 constraints、resume |
| 11-28 | 仍然从单个 Markdown 计划开始（用户定） | 上一轮提议的“`--from` 可以是文件或文件夹” |
| 11-28 | `rl start` 用 `git add -A` 提交工作区全部内容（用户定） | 由 agent 自己提交 |
| 11-28 | `docs/constraints.md` 由建树子代理和树一起起草，用户一次批准，`rl tree record` 写入并封存（用户定） | init 写模板，由用户或 agent 手填 |
| 11-28 | 不在 herdr 里时，`rl start` 在当前终端 exec 协调者（用户定）；在 herdr 里，开新标签页并切过去 | 只打印手动启动的命令 |
| 11-28 | `rl` 通过 `~/.local/bin/rl` 这个小脚本在终端里直接可用，由 `rl setup --link` 写入（用户提出） | 只有插件目录里的 `bin/rl` |

## 7. 实现时再定

- Codex 命令行带初始提示的写法，在终端 exec 时还没有真的试过（第 9 章）。
- macOS 上核对终端会话进程的开始时间（现在只读 Linux 的 `/proc`，读不到就只看进程号）。
- 在 herdr 里也 exec 到当前 pane，再由 SessionStart hook 把 pane、agent 名和标签页名绑定到协调者的记录上：这样“当前 pane 就是协调者”，不用切标签页。要先确认 herdr 在 hook 运行时已经认出这个 agent，再决定要不要做。
- 建树子代理的模型已经由 `models.tree` 配置（11-27 设计 7.2，`project.tree_entry`）：按协调者所在的宿主取同家族的那一条，没有就取第一条。限制是子代理只能用协调者宿主的模型，例如 Claude Code 的协调者开不了 Codex 的子代理；而且 Claude Code 开子代理时只认 `fable`、`opus` 这样的别名。如果用户要跨家族建树（例如协调者用 Claude、建树用 gpt-6.2-astra），就不能用子代理了，要改成 rl 起一个一次性的进程（`claude -p` 或 `codex exec`），待用户定。

## 8. 实现顺序

1. `rl init` 和 `rl start` 拆开（3.1、3.2），先只做在 herdr 里的情况；现有测试改过来。
2. 建树子代理起草 constraints（第 4 章）。
3. 在终端 exec 协调者，以及终端会话的处理（3.3）。
4. `rl setup --link` 和 shim（3.4）。
5. skill、角色卡、README、`docs/configuration.md`。
6. 由 codex 审一轮（AGENTS.md 第 5 条）。
7. 重建插件，在一个空目录里从 `rl init` 走到建树草稿，herdr 里和 herdr 外各走一次。

## 9. 实现时定下的和试跑（11-28）

**实现时定下的：**

- `rl tree check`：既没有 constraints 草稿、项目也没有 `docs/constraints.md` 时，算作问题，子代理会改到没有问题为止；`rl tree record` 碰到这种情况只提醒。constraints 草稿解码不了 UTF-8 时，check 和 record 都报出来，什么也不记。
- `rl start` 只有在标准输入和标准输出都是终端时才 exec；`--no-exec` 改为只打印命令。计划要能按 UTF-8 读；已经开始过的项目再 `rl start`，等于 `rl resume`。
- Codex 会话的 `host_session_id`：rl 打开的会话记录里缺这个字段时，SessionStart hook 用事件里的 `session_id` 补上。所有宿主都这样做，不只是终端里的协调者。
- 终端会话还活着没有：Linux 上用 `/proc/<pid>/stat` 里的开始时间核对；在别的主机上看不到，就当它还开着。
- `~/.local/bin/rl`：先找 Claude Code 装的插件（`installed_plugins.json`），再找最新的 Codex 插件，最后用写这个文件的那个 `bin/rl`。开发检出不优先。Claude Code 只在它自己的 Bash 里把插件的 `bin/` 加到 PATH 上，所以 `which rl` 判断不了，SessionStart hook 只看 `~/.local/bin/rl` 存不存在，不存在才提示。
- `rl init` 不再接受 `--plan`，参数解析直接报错；init 的输出写明下一步是 `rl start --plan`。init 里 uv 那一步不再说“提交 pyproject.toml 和 uv.lock”，因为 `rl start` 会提交它们。
- Session 新增的 `terminal` 字段是可选的，旧记录不缺它，所以 schema 不升版本。

**试跑**（插件 0.4.0，在 herdr 的新 pane 里，用最便宜的模型：Claude Haiku 5.5 low，Codex gpt-6-luna low；计划是一份关于平均降低误差的小计划）：

- 在 agent 会话里说“在当前目录初始化smooth_research项目”：两个宿主都执行了 `rl setup --link` 和 `rl init`，列出配置，请用户在终端里执行 `rl start --plan plan.md`，自己没有执行 `rl start`。
- 在新 pane 里执行 `rl start --plan plan.md`（通过 `~/.local/bin/rl`）：封存计划，提交工作树，在新 tab 里打开协调者并切到前面，再启动观察者。
- 两个宿主上，协调者都开了子代理，一次写出 `tree.yaml` 和 `constraints.md`，研究页上画出两份草稿。计划没写的项标成“待用户定”，并提出问题。Codex 的 Stop hook 把新出现的 `tree-draft` 事项交给了协调者。
- Claude 上批准后，`rl tree record` 写入 `docs/constraints.md`，删掉草稿。协调者随即放行了假设任务，按默认配置用 Opus @high 开了科学家。这是设计里的行为（批准树就是批准检验），但超出了这次试跑，所以手动关掉了。
- 发现并改掉的：init 的提示要用户提交 `.venv` 和 `uv.lock`（见上）。
- 记下、没改的：用户通过 `~/.local/bin/rl` 执行 `rl start` 时，`SMOOTH_RESEARCH_RL` 指向 Claude Code 装的插件，所以 Codex 协调者一开始调用的是 Claude 那份构建里的 rl。两份构建来自同一棵源码树（`upgrade.same_source`），没有影响。
- 没试的：herdr 外在终端里 exec 协调者，只有单元测试（`tests/test_start.py`）覆盖。
