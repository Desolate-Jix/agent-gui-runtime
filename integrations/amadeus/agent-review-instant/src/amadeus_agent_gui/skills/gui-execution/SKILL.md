---
name: gui-execution
description: Carry out authorized Windows desktop tasks with Amadeus Pi and the connected Runtime. Learn and reuse fixed controls when enabled, check the current result and release the session safely.
---

## English

Read `references/runtime.md` before input. Connector 0.0.10 targets an independently started, authenticated loopback Runtime 0.1.14. Discover the actual Pi names and schemas for the logical tools below. Never guess names, run shell commands, expose tokens, change profiles or grant input. Confirm the authorized scope and Runtime input permission. `--allow-local-input` also turns automatic risk interception off. Screenshots and task data may reach configured models and incur charges.

1. **Connect once.** Keep one MCP connection and input owner for the Work. Use `instant_start` and `instant_status`. For a new task follow any returned `session_evidence.for_new_task` instructions. Select the verified live window. Use only the configured route. `agent_current` requires working image delivery and Pi vision. GPT Live is optional and off by default.
2. **Look for reusable controls.** With `automation_enabled=true`, use the observed application's `function_discovery.arguments` for `instant_memory` discovery. Match intent, controls and visible effects across wording changes. Prepare current data and selection. For one clear eligible match, use `prepare` and submit its exact `start_call` via `instant_run`. Inspect each required review yourself. Enable a trial via its returned `enable_call` only after verifying the original run and all current business checks. Never ask the user to name a revision or approve each routine step.
3. **Execute and learn.** If off or no card fits, execute normally. Group independent visible fields with `form_fill`. Keep changing data outside fixed menu steps. Inspect `automatic_learning` and actual coverage. For a multi-function demonstration of standalone clicks, use `learn_actions` as documented. Report only confirmed saves, trials or reuses. Resolve ambiguous intent before input.
4. **Verify.** Read pending `instant_result` receipts promptly under their original IDs. Never replay uncertain input. For `pre_action_review_packet.v1` or `field_review_packet.v1`, query `agent_command_status` with `command_id=packet.execution_request_id` under a fresh outer ID. Use `instant_image` on that status receipt for the bound before or after image respectively. Submit a reasoned review and separately use the returned continuation after approval. Stop on missing evidence. Verify the user's actual result even after a successful plan.
5. **Finish before replying.** Settle input and cancellation. Preserve user windows and drafts. Verify any authorized task-window closures separately. On the original connection call `instant_stop` and poll `instant_status` for `host_alive=false`, `pending_ids=[]`, `cleanup_verified=true` and no unresolved errors, even for read-only work. On disconnect or owner conflict, `instant_recovery_preview` and `instant_recover_session` are operator-only. Preserve receipts and stop. Report task, learning and cleanup outcomes separately.

## 简体中文

输入前阅读 `references/runtime.md`。连接器 0.0.10 面向用户独立启动、带鉴权的本机 Runtime 0.1.14。下文使用逻辑工具名，须先发现 Pi 实际工具名及参数。不得猜测名称、执行 shell、暴露密钥、更改模型配置或自行授权输入。核对用户授权范围及 Runtime 输入权限。`--allow-local-input` 也会关闭自动风险拦截。截图和任务数据可能发给已配置的模型并产生费用。

1. **连接一次。** 同一 Work 保持一个 MCP 连接和一个输入所有者。使用 `instant_start` 和 `instant_status`。新任务若收到 `session_evidence.for_new_task`，按返回指引启动。核对并选择当前窗口。沿用已配置路线。`agent_current` 要求图片传递和 Pi 识图均可用。GPT Live 可选，默认关闭。
2. **查找可复用操作。** `automation_enabled=true` 时，用当前应用返回的 `function_discovery.arguments` 调用 `instant_memory` 查找功能。综合意图、控件与可见效果识别同义任务。本轮重新准备数据和选区。每次只对一个明确匹配且符合条件的功能调用 `prepare`，将原样返回的 `start_call` 交给 `instant_run`。由 Pi 检查需要审核的步骤。仅在原试运行和本轮全部业务核验通过后，按返回的 `enable_call` 启用。无需用户指定修订或逐步批准常规操作。
3. **执行并学习。** 关闭学习或无合适功能时正常执行。用 `form_fill` 合并当前可见的独立字段。变化数据留在固定菜单操作之外。核对 `automatic_learning` 及实际覆盖步骤。由独立点击组成的多功能示范按说明使用 `learn_actions`。仅报告有证据的保存、试运行或复用。意图有歧义先澄清再输入。
4. **核验。** 待定时及时用原 ID 取 `instant_result`，不重放不确定输入。收到 `pre_action_review_packet.v1` 或 `field_review_packet.v1` 时，用新外层 ID 和 `command_id=packet.execution_request_id` 查 `agent_command_status`。用该状态回执的 ID 调用 `instant_image`，分别核对绑定的前图或后图。提交有依据的审核，批准后再单独按返回参数继续。证据不足就停。计划完成后仍须核对用户的实际目标。
5. **回复前收尾。** 等待输入与取消结算，保留用户窗口及草稿。对获准关闭的任务窗口单独核验。只读任务也在原连接调用 `instant_stop` 并轮询 `instant_status`，确认 `host_alive=false`、`pending_ids=[]`、`cleanup_verified=true` 且无未解决错误。断线或所有者冲突后，`instant_recovery_preview` 和 `instant_recover_session` 均仅限操作员。保留回执并停止。任务、学习与清理结果分别报告。
