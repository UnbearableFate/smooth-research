# llm-opt 现场问题 013–019 修改设计

2026-12-02，设计稿。依据为 llm-opt 的 docs/bug-report 全部八份问题报告（两份 014 为同一次事故）及 smooth-research 提交 `97e546b`。报告描述的是现场运行情况，以下定位基于当前源码。示例命令中标为新增的接口需实现后使用。

## 013　让派发可以明确等一件事

T-0043 等 RQ-0004 的用户决定，T-0053 等 T-0052 的产出才能处理 RV-0061 的发现。这两种情况下，科学家都还持有设计。当前 `inbox.Rules.reviews` 对 active 任务生成 verdict，普通 `tasks.block` 则把任务改成 blocked，由 `task_results` 把问题交给科学家，因而可能回到本人。当前 Stop hook 会记录已通知的条目；从报告可以确认责任归错，无法断定同一条目键每次都突破了去重。

**接口。** 给 `rl task block` 增加一种显式用法，例如 `rl task block T-0043 --waits-on RQ-0004 --note "等用户决定共享前缀"`。目标也可以是 T-0052。这个模式和普通 `--reason` 二选一。继续沿用任务 holder；在 active 任务记录可选字段 `dispatch_wait_on`，复用备注，递增 revision 并记事件。目标必须存在，任务不能等自身；任务目标复用已有 depends_on 关系及其环检查，缺边时在同一事务补上。显式记录等待很重要：有依赖的任务仍可能有可做的设计工作。允许持有人把已经 self-block 的任务用同一命令改为 active 并记录外部等待，保留原 block 历史。允许重设目标，新目标替代旧等待；真实工程依赖仍留在图上。

**恢复。** RQ 为 open/forwarded，或目标任务尚未 accepted/cancelled 时，在任务详情和 pack 写明“等谁、等什么、为什么”。RQ answered/closed 或任务 accepted/cancelled 后，重新展示当前 review 要求（含原 finding）或下一步，取消依赖要提示检查替代方案。由人决定如何处理答复或缺失的产出。提供 `rl task block T-x --clear-wait` 提前撤销；直接派发、交付、取消、转交或改回普通 block 时，在原事务中清除标记。等待本身不封存、不裁决 finding，也不作为执行命令的前置检查。

**单一派生规则。** inbox 的 verdict、持有者任务卡、父假设的 `scientist_waits` 和 doctor 使用同一等待判定。只收起该设计的行动提示，照常投递其他可做的子任务、新消息、RQ 本身及评审者的待审项。等待解除时，把此次等待的 revision 与目标结束事件纳入恢复项的实例键，避免旧的 told 记录吞掉通知。RQ 答复、前置任务接受或取消的 handoff，把相关等待任务的持有人加入现有 wake 集合，正常去重。即使通知失败，下次 inbox 也从数据库得到相同结果。Stop 与 observer 沿用这套收件箱和通知去重。

**升级和验收。** Task 增加可选字段，随 schema 9 → 10 添加迁移及快照恢复覆盖；旧任务默认为无显式等待，不从自由文本猜 RQ。分别重放以上两例，覆盖旧 self-block 转换、等待期间另一个可行动子任务、答复/取消后仅通知一次、主动提前派发。等待前后比较 RV-0061 的 finding 和封存提交，确认只有真正执行相应命令才会改变它们。

## 014　发起方关闭会话，watcher 提醒漏关

现场有七个闲置会话占用共享 SSH 通道。当前 `cli.handoff` 在任务结束时调用 `sessions.close_for_task`。这会错过先于父任务结束的评审，也会留下当时仍忙的会话。把关闭放到发起方处理委托结果的步骤中。代开 pane 的 Herdr 或 observer 不改变委托归属。

| 会话 | 发起方 | 首次关闭时点 |
| --- | --- | --- |
| Reviewer | 本轮评审的发起者，复用 `reviews.round_author` | 发起方收到最终答复时，交接提示带上关闭命令。复用 `reviews.round_ended` 判断：提前通过或用完规定次数都可结束，首审后仍待复审则保留。父任务取消也结束本轮。 |
| Researcher | 派发该任务的 agent，通常为 scientist，取对应 task.dispatched 事件的 actor；直接 release 的公共 prep 取 task.released 的发起方 | 发起方执行 accept 或 cancel 时，在记录提交后的 handoff 中顺手尝试关闭。delivered 仍可能被退回。自动验收或第三方取消时，把关闭命令随结果交回原发起方。 |

**关闭。** 收窄 `ending_task/close_for_task` 的批量关闭范围，使发起方只回收自己委托的会话。执行前核对目标 Session 实例及其实际待办，包括后续任务、待处理作业和消息，再复用 `sessions.close` 的实时身份和空闲状态检查。关闭命令携带预期实例 ID，防止旧提示关闭同名新会话。目标仍忙、状态未知或 Herdr 暂不可用时保留会话，评审答复和任务验收照常生效。

**漏关后的投递。** 从已结束的委托和仍开放的目标 Session 派生收尾提示，列入原发起方的 inbox/pack。目标还有后续工作时暂缓。watcher 在读事务外核对目标已经 idle/done，再向已打开且空闲的发起方 pane 投递；任一方忙或状态未知就等后续 beat。沿用 told/reminded，条目键包含目标 Session 实例。交接或 watcher 已成功告知后，达到现有提醒时限且仍符合条件时补提醒一次。关闭成功即消项。watcher 只提示发起方执行关闭。

**与现有投递规则衔接。** 当前 `watch.beat`、Stop hook 和自动开会话共用普通工作项过滤。将收尾提示作为报告保留在 inbox/pack，仅在 `watch.beat` 给已开会话准备投递列表时纳入这种报告；自动开会话的候选仍取普通工作项。这样收尾提示可以送达，又不会阻挡 Stop 或单独重开发起方。发起方离线时资源可能继续占用，提示保留到其回来；终端会话可在 inbox/pack 查看。旧记录无法确定发起方时沿用 session list 手动处理。

**验收。** 用模拟 Herdr 验证以下可观察行为：

1. 首审后要复审，reviewer 保留；提前通过或用完次数，发起方 A 收到关闭指引。关闭成功后经过提醒时限，watcher 也不再投递。
2. Researcher 交付、退回、再交付期间会话保留。Scientist S 验收时目标空闲则当场关闭；若仍在写收尾笔记，验收成功，等目标转闲后 watcher 只提醒 S。另测自动验收、第三方取消与 researcher 已接后续工作。
3. 发起方忙时延后，恢复空闲后送达；已告知且漏关时到期只补提醒一次。验证投递期间 watcher 不调用关闭操作，发起方离线期间不因清理被重开，单有收尾提示时 Stop 可正常结束。重放旧提示时同名新实例保留。

## 015–018　修正判定和命令输出

| 编号 | 修改位置与行为 | 验收 |
| --- | --- | --- |
| 015 | 在 `manifest.check_run` 单独处理显式空列表：无 seed 时匹配，有 seed 时记录偏离。当前省略 seeds 和显式 `[null]` 共用允许任意 seed 的兼容行为；保留该规则。继续比较 config、split 和 allowed。保持封存 manifest 原文、摘要和既有 run 的历史判断。 | 用封存空列表的 arm 注册无 seed、有 seed、改 split 的三次尝试；再验证非空数字列表的合法值、漏传及非法值。去掉误报只表明符合 arm，结果导入和证据引用继续使用既有规则。 |
| 016 | `cli.cmd_request` 在进入写操作前按 action 校验。省略 action 仍表示 new；new 只接收创建选项，forward 只接收 RQ ID，answer 接收 ID、by、text 和适用的审批选择。帮助分别展示三种调用。把 kind 的 decision 默认值延至 new 分支，使显式传错位置的参数可识别。approval 仍按 `tasks.ask` 的规则给用户；提示本地排队问题可走 task question blocker。 | 重放 RQ-0009 的调用，应明确指出 --by 只用于 answer，且 Ask、事件、通知均无新增。覆盖合法的隐式创建、显式 new、forward、answer，及 forward 混入创建参数、普通 decision 的 answer 带审批选择。 |
| 017 | `runs.handled` 已在事务内读到各 ATT 的 execution_state，用这个值逐项输出，如“ATT-0370-1 queued，预计结束 08:20 UTC”。分别保留 ended 的处置、无时长提示和 prepared 的未提交提示。 | 同一批混合 queued、running、unknown、prepared、ended，输出与数据库逐项一致。检查提醒时间和 disposed_of 与原行为一致。 |
| 018 | `verify.task_lines` 的计数终点单独取值：有 delivered_commit 时固定在交付提交，否则解析该任务记录的分支 ref 到具体提交。把计数与后续仅适用于交付的测试、保护路径检查分开。成功的 rev-list --count 才可显示整数；当前 `gitops.commits_after` 会把空输出变为零，展示侧应使用可返回未知的严格查询，遵循已有 Git probe/预热约定。 | 在相同仓库构造 0 和 1 个新增提交，对比 task check 与 inbox 展开；交付后推进分支，计数仍固定。缺 ref、缺 base 对象或仅有记录快照时显示“无法计算”及可用的设计提交号。 |

## 019　已记录调度提交后收起旧评审提示

`inbox.Rules.went_on` 已按 Event.seq 比较最后一次 review.answered/settled 和同任务、非测试用途的 run.register。保留这条路径。对预先注册的 ATT，额外识别**本轮答复后首次记录的调度作业绑定**。这表示记录中出现了实际作业号；queued 已足够，拿到资源开始运行是后续事件。

现有 `runs.record` 把绑定来源的 Observation ID 写入 bound_to 边，并在同一事务写 run.record 事件。以 ATT 的当前 hpc_job 绑定查来源 Observation，核对 attempt_id、已应用的 queued/running 状态和对应 run.record 的 seq（现有 summary 首项是 record_id，精确匹配完整 ID）。与最后答复比较。只计首次绑定；更正旧作业号的 run.rebound 不算新提交。缺少来源的旧边保持原注册规则。按读事务复用索引，避免每条 verdict 全库扫描。该判定只影响提示，不推断 PBS 实际提交时刻、覆盖哪份代码或是否通过评审。

验收复现“先注册 → review pass → 记录 queued 和 PBS ID”，包括同秒内的逆序对照。仅预先绑定后轮询、更新预计时间、重复观察、其他任务、review 测试作业均不能清除提示。检查 inbox、Stop 的未通知项与 observer 的到期提醒一致，作业完成后的 job-ended 仍到达提交者。

## 实施顺序

015–018 可独立提交。019 先用现有数据结构验证现场事件形状，再与 013 共用 inbox 通路做回归。013 独立提交迁移，同时更新 CLI 帮助、角色操作示例和快照测试。014 先接入发起方处理评审和任务结果的关闭路径，再验收 watcher 的漏关提醒、Stop 和自动开会话三条路径。各改动先运行对应的 CLI、inbox、handoff、会话或升级测试，再以 `uv run pytest` 做整体验收。上述用例是实施验收条件。

实现中，`dispatch_wait_on` 保存目标、说明与本次等待的修订号。`rl upgrade --use-this` 复用可恢复的启动器切换流程，使 schema 10 提交与启动器更新之间的中断可恢复。关闭提醒使用 `rl session close NAME --expect S-x`，并核对 Codex 屏幕上的对话框状态。新建的作业绑定保存首次 Observation 和 `run.record` 事件的 ID，更正作业号时沿用。旧绑定从事件核对可确认的顺序。
