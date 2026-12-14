# Reuse a fixed function from an ordinary request / 按日常说法复用固定功能

## Product behavior / 用户体验

Enable automatic learning once for the local library. The user can then ask for work in ordinary language. When the next task needs a learned function, the connected agent can read the current application's function cards, choose an equivalent function, supply this task's values, and check the result. The user need not name a revision or keep the workbench open.

为本机功能库勾选一次自动学习，之后照常给 Agent 下任务。下次任务需要已学功能时，Agent 可以读取当前应用的功能卡，判断哪项功能符合本次目的，传入本次数据并核验结果。用户无需提供修订号或一直打开工作台。

Use the workbench and MCP endpoint from the same Agent-mode service. If you set custom data paths, point the workbench's `-DataRoot` and the client's `-DataDirectory` at the same data directory. The preference belongs to that library. The operator still controls desktop input separately.

建议使用同一个 Agent 模式服务提供的工作台和 MCP 地址。若分别启动并自定义了路径，工作台的 `-DataRoot` 和客户端的 `-DataDirectory` 应指向同一数据目录。开关保存在对应功能库中，桌面输入权限仍单独管理。

For a new setup with Function Learning, the default library lives under `%LOCALAPPDATA%\AgentGUIRuntime\data`. The workbench keeps an existing preview library if there is no current library. Older execution directories, custom configurations and the installed execution shortcut can point elsewhere. If saved actions are missing, compare the agent's `--data-dir` with the workbench path before recording again. Setup does not merge libraries.

新装带学习功能的版本时，默认数据目录为 `%LOCALAPPDATA%\AgentGUIRuntime\data`。只有旧预览库时，工作台会沿用它。旧执行目录、自定义配置和已安装的执行快捷方式可能指向其他位置。如果找不到已学的操作，先核对 Agent 的 `--data-dir` 和工作台路径。安装脚本不会合并功能库。

For a new chat, selecting the window returns a discovery call scoped to that application. A card describes the fixed control or sequence and whether it is ready for a trial or enabled reuse. If separate cards cover consecutive menu actions, the agent checks the current screen before choosing each one. After a successful trial the Runtime supplies the exact enable call alongside the original evidence and the current task checks. The agent verifies those checks before enabling the revision.

新聊天选中窗口后，会收到只查询该应用的调用参数。功能卡说明它能操作哪个控件、包含哪些步骤，以及本次该试运行还是直接复用。如果两级菜单分别存成了两张卡，Agent 根据当前画面逐项选择。试运行成功后，Runtime 一起返回原始证据、本次任务的核验条件和启用该修订的调用参数。Agent 核对结果后才启用。

A click can complete even when its screenshots provide too little evidence for future reuse. For instance, a menu can disappear over an empty area after the click. In that case the original receipt reports `needs_review`; the agent can finish the current task and use ordinary execution again next time. For an ordinary v2 plan, learning uses steps verified by the original agent. When only a contiguous part can be saved, the result lists the covered and omitted steps.

一次点击可能成功，但截图提供的信息还不足以供下次复用。例如关闭菜单后，其原位置可能只剩空白。这时原回执会标记 `needs_review`，Agent 可以完成当前任务，下次再按普通方式操作。对于普通 v2 计划，学习依赖原 Agent 对步骤结果的核验；如果只能保存一段连续操作，回执会列出已保存及未覆盖的步骤。

## Offline fixes in the development build / 开发版离线修复

The plan owns its clicks until the original checks finish. A failed or cancelled plan cannot teach individual clicks through the standalone path. Previously saved standalone cards traced to plan tickets stay visible for inspection and are excluded from automatic use. A shared Windows host must identify the same packaged app at capture and reuse.

计划中的点击由原计划核验。失败或取消的计划不会通过独立单步入口教出新功能。历史单步卡若来自计划票据，仍可查看，但不能自动复用。多个应用共用同一宿主进程时，录制和复用都要核对实际应用身份。

The agent supplies the current data. Only referenced inputs become function parameters. For a v2 plan the Runtime selects the longest contiguous set of verified clicks that ends with an observable result. It reports omitted steps and leaves their execution to the agent. A completed trial can only enable a revision with the original task and evidence intact. An older trial cannot replace a newer enabled revision.

本次数据由 Agent 准备，只有步骤或核验实际引用的输入才会成为功能参数。对于 v2 计划，Runtime 从核验通过的点击中选择有可观察结果的最长连续片段，列出未包含的步骤，交由 Agent 另行处理。启用试运行通过的修订前要核对原任务和证据。旧的试运行不能覆盖已启用的新修订。

If `instant_stop` reports `stop_requested=false`, wait for the original owner to settle the task. Read the cancellation receipt using `task_plan_cancel_request_id` when present, then retry stop. Never repeat an action to obtain a receipt. An unknown input outcome still blocks a new session.

如果 `instant_stop` 返回 `stop_requested=false`，需等待原宿主完成结算。返回 `task_plan_cancel_request_id` 时用该 ID 读取取消回执，再请求停止。不得为了获取回执重发操作。输入结果未知时仍会拦截新会话。

The Windows API/Agent setup now installs CPU OCR for learned button labels. Existing installations need dependency setup again. In offline replay, the original Notepad screenshot from the r3 test matched View with OCR. With the engine unavailable the same frame produced `local_ocr_failed` and no click candidate. Clean guest installation and the complete three-click trial still need live validation.

Windows API/Agent 安装流程已加入用于核对按钮文字的 CPU OCR。已有安装需要重新配置依赖。离线复测使用 r3 测试 中的记事本原图。启用 OCR 后唯一命中 View，模拟引擎不可用时返回 `local_ocr_failed` 且不给出点击目标。全新来宾安装和完整三步试运行仍需实机验证。

## Design review / 方案审核

| Decision / 决策 | Reason / 依据 |
| --- | --- |
| Let the connected agent choose using cards. 由当前 Agent 阅读功能卡并选择。 | A request for a line chart and one for a bar chart can use very similar words. The agent can compare the requested result, controls and effects. 同一句话换个说法可以表达同一功能，词语接近也可能要求完全不同的图表；需要比较实际效果。 |
| Store the fixed steps separately from the outer task. 固定步骤与本次任务分别处理。 | The agent chooses today's data range and evaluates today's chart. The saved revision supplies only a compatible UI operation. Agent 决定本次选区和图表要求，修订用于已核对的界面操作。 |
| Pin the revision and check the actual application before input. 锁定修订，派发前核对实际应用。 | A card may be disabled or the foreground target may change after discovery. 发现卡后，修订状态或当前窗口仍可能改变。 |
| Identify the app displayed by a shared Windows host. 确认 Windows 共享宿主内的实际应用。 | Two apps may use the same frame executable and window class. A new recording captures the content app's Windows identity. A shared-host card without that evidence remains available for inspection. 两个应用可能共用同一宿主进程和窗口类。新录制从当前窗口记录实际应用身份。旧卡缺少这项证据时可供查阅，需要重新学习才可自动复用。 |
| Let the agent abstain. 允许不选。 | No suitable card means ordinary execution. If choices would produce different outcomes and the task leaves that decision open, use the current context or ask for the missing detail. 没有合适卡时照常执行；若不同选择会改变任务结果且上下文也无法判断，才向用户澄清。 |

## MCP calls / 调用顺序

A stopped session's `session_evidence` describes earlier work. For a new task, use `for_new_task` when offered, wait for the new host to become ready and observe the current window. For a receipt review, stay with the original session. Even the same window and the same request need fresh evidence for a new action.

已停止会话的 `session_evidence` 标记的是历史证据。处理新任务时，如果返回了 `for_new_task`，按它启动新会话，等宿主就绪后重新观察窗口。若只需查旧回执，留在原会话。即使窗口和措辞完全相同，再做一次也要取得新的执行证据。

1. Read `automation_enabled` from `instant_start` or `instant_status`. When enabled, call `instant_memory` with `action=discover` and the observed application identity. If the flag is unavailable, check whether the server advertises discovery before calling it. Read eligibility, parameter names, fixed steps and expected results. A mixed plan can inform planning.
2. For one equivalent function, call `action=prepare` using its exact memory ID, revision and application, a fresh `memory-intent-…` start request ID, its current inputs, the outer task's goal and business checks, and any required prepared context. Use trial mode for a reviewed revision and reuse mode for the enabled revision. Discovery and preparation issue no desktop input.
3. Submit the returned `start_call` once using its request ID. Poll that original ID when pending. Confirm the actual application result with the original evidence. Enable a reviewed revision only after a successful trial and the checks for this task. Maintain the outer goal throughout.

1. 从 `instant_start` 或 `instant_status` 读取 `automation_enabled`。开启后调用 `instant_memory` 的 `discover`，传入观察到的应用身份。若旧服务缺少开关字段，先看它是否提供发现功能。按适用范围、参数、步骤和预期效果选卡，混合计划可供参考。
2. 确认匹配后调用 `prepare`，传入卡片修订、本次输入、任务目标、业务核验项和所需准备信息，并给本轮一个新的 `memory-intent-…` 请求 ID。已审核的修订先试运行，已启用的直接复用。查卡和准备均不会派发桌面输入。
3. 原样执行返回的 `start_call`。等待时使用原请求 ID 查结果。用实际应用证据核验本次业务目标；试运行和业务核验均通过后再启用相应修订。

### Reviewing a sequence / 连续审核

For a prepared trial or reuse, keep the default `images="after"` on `instant_run` for start and each explicit continue. A positive `wait_ms` covers the control receipt and the wait for the current step. The original receipt remains in `result`. A separate `plan_review.status="review"` includes the current review packet, its controls and the matching after image. Check that image against the requested effect, then submit your verdict and reason. If the review returns a continue control, send it explicitly, including on the last step. No extra status or image request is needed for a complete inline review.

试运行和复用时，在 `instant_run` 启动和每次明确继续时保留默认的 `images="after"`。正数 `wait_ms` 是取得控制回执与等待本步结果的总预算。`result` 保留原控制回执。如果另外收到 `plan_review.status="review"`，同一回包已经带上当前审核材料、控制参数和对应的操作后原图。对照预期效果看图，提交判断和理由。审核返回继续参数时显式继续，最后一步也要完成收尾。这种情况下可以省去另查状态和取图的操作。

If the control is still pending, read its original ID. When the control has returned but no matching review is attached, inspect `instant_status` and the original evidence. A timeout never cancels or resubmits a click. Choosing `images="none"` disables inline review. For eligible remembered single clicks requiring Main review, the Runtime can capture an earlier frame after a visible change stabilizes. An unchanged or continuously changing screen retains the full two-second observation budget. Stability alone cannot approve the result.

如果控制请求还在等待，用原 ID 读取。控制请求已返回但没有对应审核图时，查 `instant_status` 与原始证据。超时不会取消或重发点击。`images="none"` 关闭随附审核。对于符合条件且必须交主 Agent 复核的记忆单击，界面明显变化并稳定后可提前采图。未变化或一直变化时仍保留完整的两秒观察预算。画面稳定不能代替结果核验。

### Continuing after a missed control / 未命中按钮后接续

If `task_plan_run.memory_handoff` is present, the current click was blocked before input. The agent must inspect the original receipt and the current window. If the remaining goal is clear, use the supplied cancel request and wait until both the plan and runner are cancelled with no pending input. Use the **final** history digest, a new successor ID and current vision capabilities to start only `remaining_plan` under the original parent. Keep all original checks and the current task's business checks. A successful fallback cannot enable the failed revision.

如果出现 `task_plan_run.memory_handoff`，当前点击已在输入前停止。主 Agent 先检查原回执与当前窗口。剩余目标清楚时，使用给出的取消请求，等计划和运行器都变成 `cancelled` 且无待处理输入。使用**结算后**的历史摘要、新后继 ID 和当前识图能力，关联原计划，仅启动 `remaining_plan`。保留原核验条件和本次业务核验。普通执行完成后也不能据此启用原失败修订。

The proposal is limited to a first, proven miss with an intact prefix and compatible single-click steps. Missing evidence, an ambiguous control, a repeated obstruction or a required memory-only image check calls for inspection. No input or cancellation is issued by this proposal.

仅在首次未命中、证据能确认没有派发输入、已完成步骤完整且剩余单击可按原条件核验时提供方案。证据不足、目标有歧义、重复受阻或必须使用记忆专属图像核验时，停下检查。方案本身不会取消任务或发出输入。

## Acceptance cases / 验收场景

### Three-step menu / 三步菜单

The recorded Chinese reuse request in [the Windows guest test](../verification/FUNCTION_MEMORY_ORDINARY_CHAT_20261215.md) used 15 calls between plan start and the final continue, including five status checks and three image reads. In an offline MCP test with synthetic desktop receipts, the same menu pattern took seven plan calls for a trial and seven for enabled reuse. Each run included one start, three reviews and three explicit continues. These counts exclude startup, discovery, preparation, activation and shutdown. They do not measure live speed.

[Windows 来宾记录](../verification/FUNCTION_MEMORY_ORDINARY_CHAT_20261215.md)中，中文自然表达的复用任务从计划启动到最终继续共 15 次调用，含 5 次查状态和 3 次取图。在使用模拟桌面回执的离线 MCP 测试中，同类菜单首次试运行、启用后复用各需 7 次计划调用，包含一次启动、三次审核和三次明确继续。统计不含宿主启动、发现、准备、启用和退出，也未测量实机提速。

### Offline replay of plan responses / 离线复查计划回包

Replaying 222 JSON text blocks from [nine recorded chats](../verification/FUNCTION_MEMORY_ORDINARY_CHAT_20261215.md) with the same serialization reduced the total from 5,718,529 to 2,297,772 UTF-8 bytes (59.8%). Of these blocks, 128 changed. Only the three preparation and verification indexes were omitted from compact plans. The current review, controls and step history were unchanged. This comparison excludes images and does not measure elapsed time or model tokens.

用[九次聊天记录](../verification/FUNCTION_MEMORY_ORDINARY_CHAT_20261215.md)中的 222 段 JSON 文本做离线对比，同样的序列化方式下，UTF-8 总字节数从 5,718,529 降至 2,297,772，减少 59.8%。其中 128 段发生变化。精简计划只省去三个准备和核验索引，当前审核、续行参数和步骤历史均保持一致。统计不含图像，未测量实际用时或模型 token。

### Function selection / 功能选择

- Two different ways of asking for the same function select the same revision. 两种表述选择同一修订。
- A change in the current data is handled by the agent or explicit input parameters. 变更后的数据由 Agent 准备或通过本次参数传入。
- An incompatible task and an ambiguous task produce no memory-based input. 不匹配和歧义负例不会因查卡而产生点击。
- A disabled preference, a mismatched application or a changed revision stops a prepared invocation. 关闭学习、应用身份不符或修订不再可用时，已准备的调用会停止。
- If two packaged Windows apps use the same frame host and the same plan, ordinary automatic reuse keeps each app’s revision separate. A legacy revision remains eligible when its original record identifies the same app. 两个 Windows 应用即使共用窗口宿主、执行相同的计划，普通自动复用也按实际应用区分修订。旧修订的原始记录能确认同一应用时，仍可沿用。

## Windows guest observations / Windows 来宾实测

[December 15, 2026 — three-click reuse across English and Chinese requests, with two similar functions](../verification/FUNCTION_MEMORY_ORDINARY_CHAT_20261215.md) · [2026 年 12 月 15 日中英文跨会话实测与相似功能区分](../verification/FUNCTION_MEMORY_ORDINARY_CHAT_20261215.md)

In Windows Calculator, entering `100` in Standard mode and then switching to Scientific reset the display to `0`. The two learned menu clicks completed and the original screenshot showed the π and log controls. The main agent rejected the request to preserve `100` and left the revision unenabled in that trial. This distinguishes completing the saved function from satisfying the current request.

在 Windows 计算器的标准模式输入 `100`，再切科学模式，显示值变成了 `0`。原始截图中能看到 π 和 log，两次菜单点击均已完成。主 Agent 按“保留 100”的要求判定失败，那次试运行没有启用该修订。这项负例验证了业务核验能发现固定动作完成后的数据变化。

The Windows guest passed all 666 selected regression cases on the final development source. These cover opt-in, card discovery, invocation, original receipts, current task recovery, shared-host application identity, queue contention and legacy calls. The GUI exercises used an isolated local Decision test service. The connected agent chose the function and reviewed the original output images.

最终开发源码在 Windows 来宾上通过了全部 666 项相关回归，覆盖学习开关、功能发现与调用、原始回执、任务恢复、共享宿主应用身份、队列争用和旧调用兼容。桌面验收使用本机 Decision 测试服务；功能选择和最终业务核验由当前 Agent 根据功能卡和原始截图完成。

On a controlled Win32 test window in the guest, one opt-in and one ordinary two-click demonstration produced a reusable revision. The agent selected that same revision for two differently worded requests. The trial and enabled reuse ended with the requested values `100` and `1000`. Their two-click executions took 7.906 s and 7.828 s respectively, measured by the caller. These figures cover the fixed menu action only. The input log recorded no new commands for an unsupported mode, an ambiguous mode change, or a request to list learned functions.

在来宾的 Win32 测试窗口里，勾选一次开关、正常操作两次菜单后，系统生成了可复用修订。面对两种不同的说法，Agent 选中了同一修订。首次试运行和启用后复用分别得到本次要求的 `100` 和 `1000`。调用方测得两次固定菜单操作分别耗时 7.906 秒和 7.828 秒，计时只覆盖两步菜单操作。对于未学过的模式、未指明目标的模式切换和仅查看功能库三种请求，输入日志均无新增命令。

### Windows Calculator / 系统自带的 Windows 计算器

One opt-in produced the two-click revision `d7bc1b7c6d5d999bb8ade84708a43237e5cfd767f792ac994ae325fdf9c1d6fe`. The agent selected it for two differently worded tasks. Each screenshot showed Scientific mode, its π and log controls, and the requested number. The caller timed the fixed menu steps separately from entering the current value and reviewing the final screenshot.

勾选一次后，普通操作生成了上述两步修订。面对两种不同说法，Agent 选中了同一修订。两张原始截图分别显示科学模式、π、log 和本次要求的数值。表中计时只覆盖菜单两步，输入数字和最终看图核验另计。

| Stage / 阶段 | Task wording / 任务说法 | Verified display / 已核验读数 | Two menu clicks / 两步菜单用时 |
| --- | --- | --- | ---: |
| First trial / 首次试运行 | Switch to the mode with logarithm and pi buttons, then enter 100 / 打开有对数和圆周率按钮的计算模式，然后输入 100 | `100` | 12.844 s |
| Enabled reuse / 启用后复用 | Use the scientific interface with log and π, then enter 1000 / 使用带 log 和 π 的科学计算界面，切好后输入 1000 | `1,000` | 14.000 s |

An earlier reuse attempt opened the navigation menu once. Its original receipt and screenshot confirmed the click. A busy queue during verification paused the task and the run was cancelled. The runner now waits and reads the same execution and verification IDs again. The successful retest used a new session with an isolated copy of the enabled library, the identical revision and the same second request. The tester left the original run intact. The three negative requests also passed in Windows Calculator with zero new input commands. The test restored the window used for the successful run to its initial Scientific mode and display of `0`.

较早的一次复用已打开导航菜单，原始回执和截图均确认只点了一次。核验时队列正忙，任务意外暂停，那次运行随后取消。修复后，Runtime 会等待读取同一条执行和核验记录。复测新开会话，隔离复制已启用的功能库，沿用原修订和第二次的原话，没有重新教学或覆盖旧记录。上述三种反例在系统计算器也全部通过，输入日志均无新增命令。成功测试的窗口已恢复到开始时的科学模式，显示 `0`。

During preparation, Windows occasionally displayed the Calculator frame while exposing only the shell in its control tree. Automatic reuse required the live Calculator content identity to attach again. These timings cover one trial and one successful reuse in this app. They do not measure application startup, time to reattach, or reliability across apps.

准备阶段还观察到一种 Windows 状态：窗口能显示计算器画面，但控件树中只有系统外框。自动复用要等到能确认实时计算器内容后才可执行。本表记录一次试运行和一次成功复用；应用启动、重新取得窗口内容所需时间，以及跨应用可靠性均未计入。
