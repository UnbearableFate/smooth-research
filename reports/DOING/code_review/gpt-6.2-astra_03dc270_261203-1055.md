# 独立代码审查：llm-opt 020–040 修复

**结论：请求修改。** HEAD `03dc270` 的未提交工作树仍可误关已接手新请求的建树者，或在同一轮 watcher 中向同一面板重复输入。批准、会话通知及外部关 tab 是三个不同的事实，复现时分别核对了决定事件、Session 状态和 Fake Herdr 的实际调用次数。

## 发现

### 1. 高 · 过期的关闭命令仍能关掉已复用的建树者面板

位置：`/home/yu/workspace/smooth-research/src/smooth_research/sessions.py:1093`，`_close_tree`。

取得 90 秒关闭期限后，执行者在调用 Herdr 前只复查旧 pane 的宿主状态和 tab ID。数据库里的关闭归属在关 tab **之后**才再次比较。重放中暂停旧执行者，推进时钟 100 秒，再打开请求 2。请求 2 的提示已实际投给同一个 S；旧执行者恢复后仍调用了 `tab close`，该 S 变为 `ended`。另一次在关闭请求获准后执行真实的 UserPromptSubmit hook，用户交流时间已经落库，旧命令也关闭了这个处于静默期的 S。随后另开实例无法保住用户正在使用的原面板。

建议将实例退役与后续分配互斥，使超时恢复不会让仍可关 tab 的旧执行者和领取新工作的 S 同时有效。执行外部关闭前复核当前操作归属、请求和最新用户交流。用暂停旧执行者和提交用户输入两个同步点断言旧 tab 的关闭次数为零。

### 2. 高 · 任意角色都能消掉协调者的批准收件项并关闭建树者

位置：`/home/yu/workspace/smooth-research/src/smooth_research/tree.py:736`，`receive`。角色辅助函数在 `/home/yu/workspace/smooth-research/src/smooth_research/roles.py:70`。

`need(actor, "coordinator")` 只要求存在具名 actor。以 `researcher-T-0001` 执行 `rl tree receive D-0001` 后，`tree.received` 的 actor 确实是该研究员，但协调者的批准项消失，空闲建树者被关闭，输出还称协调者已接手。协调者完全可以没有看过这份批准。

建议保留实际操作者的记录，仅让协调者的显式接收结清其待办并触发关闭。测试应同时断言其他角色操作后的批准项、接收事件归属及关闭次数。

### 3. 中 · 配额恢复提醒和普通投递在同一轮向同一项输入两次

位置：`/home/yu/workspace/smooth-research/src/smooth_research/sessions.py:679`，`type_items.reserve`；入口为 `/home/yu/workspace/smooth-research/src/smooth_research/observe.py:163` 的 `_remind`。

会话受限期间出现未告知的问题。恢复后的同一轮 beat 先发一条含该问题的配额提醒，宿主未确认；随后普通投递再次输入了完整的同一问题。两次输入间隔小于宽限期。原因是提醒预留 `reminder:<key>`，普通路径只检查裸 key。两种通知各自的到期和完成语义需要保留，同一项的在途输入必须互斥。

建议两种发送方式共享实例和 item key 的在途预留，并分别记录提醒原因及时间。对于此前从未告知的项，收到提醒正文也应计入其实际交接。回归测试应在一次 beat 内直接统计该 pane 的两种正文。

### 4. 中 · 补投覆盖旧 token，随后到达的真实回执不能结清该项

位置：`/home/yu/workspace/smooth-research/src/smooth_research/sessions.py:762`，`type_items.reserve` 和 `_confirm_prompt`。

第一次输入未确认，宽限期后第二次输入替换了该项的 token。此时把**第一条原文**交给同一 S 的 UserPromptSubmit，hook 成功返回，但该项仍未写入 `told`。再次到期后发生了第三次输入。与发送前崩溃不同，此处已经有来自正确实例、正确版本的实际接收证据。

建议在有限尝试次数内保留仍可能到达的 token 与实际展示键的关联。任一尝试的有效回执都应结清对应项；同一批的其他项以及后来的 revision 应独立处理。

### 5. 中 · 留存的上一份草案阻止下一次原位结清

位置：`/home/yu/workspace/smooth-research/src/smooth_research/tree.py:697`，`complete`。

请求 1 通过 `complete` 绑定 D-0002 并留下草案。随后打开请求 2，原位修订同一个 H，产生新路线 D-0003 和新用户批准，并提供有效的约束版本。尝试结清请求 2 得到 `the current draft was already completed by D-0002`，请求仍为 open。两份路线、批准和请求编号都不同；冲突只来自按要求留存的旧文件。实际效果是执行者必须挪动历史草案才能登记下一次原位工作。

建议将已知属于旧请求的文件视为本次没有新草案，继续验证当前显式绑定。保留旧摘要的原始归属，继续拦截普通 recorder 将旧稿登记为新 H。

### 6. 中 · 批准已被接收，watcher 仍会为无关待办启动协调者

位置：`/home/yu/workspace/smooth-research/src/smooth_research/watch.py:377`，`_reopen_one`；实际开会话的写事务在 `/home/yu/workspace/smooth-research/src/smooth_research/sessions.py:936`。

离线协调者有一条批准和一条普通调度项。watcher 初查批准后、打开会话前，从 CLI 接收该 D。此时批准项已经消失，但写事务只复核是否还有任意 `undelivered` 工作，于是仍创建协调者并投递普通 `tree-recorded`。定向恢复因此启动了一个没有待收批准的宿主会话。

建议将触发此次恢复的批准键带到创建 Session 的事务中。仅当其中仍有待收批准才执行该次定向唤醒；保留普通恢复路径原有判据。

### 7. 中 · 数字名称的 arm 同时被列为排队中和可继续执行

位置：`/home/yu/workspace/smooth-research/src/smooth_research/inbox.py:287`，`queued_work`。

manifest 允许整数 arm 名，Run 登记时将其规范为字符串。用合法的 `name: 1`、`seeds: [0]` 登记并将尝试置为 queued，同一任务卡先要求观察 `arm 1, seed 0`，接着又给出 `continue independent work on 1 seed 0, mean3 seed 0`。执行者照此可能再次提交已经排队的组合。

建议比较时对 arm 名与 seed 使用登记时的同一规范化方式，保留没有 seed 的语义。回归断言应同时包含一个被占用的整数名称 arm 和一个真正可做的 arm。

## 架构与验证

以带 revision 的 `decides` 边推导调度，以 D 保存项目级接收，再从记录派生 inbox，批准收件项因此不再依赖是否存在可派发的节点。三项独立对照重放通过：

- 两个进程同时唤醒同一项，第一个在外部输入处暂停，第二个没有输入；Fake Herdr 边界只发生一次提交。
- 普通 recorder 已读完旧稿时，另一执行者原位结清、打开新请求并换入新稿。恢复旧 recorder 只返回原位路线，H 集合、已发布约束、新请求及新稿均正确保留。

- 审查早期曾复现旧 S 的 Stop 把批准写入新 S 的 told。工作树随后补上实例校验；同一交错下，旧 Stop 现在返回空，新 S 的 Stop 实际拿到了批准。此项已关闭。

优先简化普通通知、配额提醒与到期提醒的在途登记。它们可以用不同的到期原因，共用同一个实例和待办版本的接收证据。优先补齐关闭期限过后旧进程恢复、第二次输入后第一条回执才到、以及连续两次原位结清的验收；仅断言命令退出成功无法发现这些故障。

独立临时探针共 11 项，其中 8 个交错或输入场景复现上述 7 项问题，3 项用于对照。最终工作树上的 020–040 专项和双宿主打包测试共 27 项通过。Ruff 的 E9、F63、F7、F82 检查通过。未操作真实研究项目、运行中的 agent 或集群作业。

审查期间工作树有并行修改。全量结果取自 10:51:25 UTC 固定副本，执行 `uv run --frozen pytest -q -n 10 tests`，937 通过、17 失败。失败包括仍期待单一 `tree-recorded` 项的旧测试、启动绑定写入失败场景以及升级断言。后续定向重放和专项测试使用更新后的工作树；最终版本的全量结果尚未验证。
