# 1106 建树者关闭竞态复核

在 HEAD `03dc270` 的当前未提交工作树上重跑指定两项测试，结果为 `2 passed in 4.81s`。1106 报告中实测的交错已拦住。

- `test_tree_close_checks_live_activity_after_reading_user_quiet_state` 在最后一个静默状态读事务退出后，对同一建树者实例执行真实的 `UserPromptSubmit` 钩子，再将 Fake Herdr 面板置为 `working`。关闭路径随后重查面板活动，返回 `no longer idle`。测试确认实例仍开着、`last_user_at` 已写入、`tab.close` 调用为零。
- `test_an_old_approval_cannot_close_a_builder_reused_by_a_new_request` 确认新请求复用了同一实例。研究员查看旧批准后，数据库有一条 `tree.approval_seen`，actor 为 `researcher-T-0001`，协调者的批准待办仍在，且尚无 `tree.received`。随后协调者接收旧批准，关闭调用仍为零，建树者保有新请求的 `tree-build` 待办。

**宿主边界。** 本机 Herdr 客户端和运行中的服务端均为 0.9.5（协议 22）。`herdr api schema --json` 显示 `tab.close` 的参数类型为 `TabTarget`，唯一定义且必填的字段是 `tab_id`。最后一次面板检查与关闭是两个独立请求。若用户在检查后、宿主执行关闭前开始活动，宿主没有按预期实例和空闲状态原子关闭的接口保证。本次在 Fake Herdr 上重放竞态，仅对真实宿主查询版本和接口，未关闭真实标签页。
