# Runtime session and receipt contract / 会话与回执合同

## Prerequisites / 使用前提

Connector 0.0.10 targets Runtime 0.1.14. The operator separately installs and starts the authenticated loopback HTTP MCP service. The connector supplies no shell, Python launcher or provider credentials. Keep the local connection token separate from model keys. Input requires explicit task authorization and Runtime opt-in. `--allow-local-input` also disables automatic risk interception. Never change profiles, thresholds or prompts to bypass refusal.

连接器 0.0.10 面向 Runtime 0.1.14。用户独立安装并启动带鉴权的本机 HTTP MCP 服务。连接器不提供 shell、Python 启动器或模型密钥。本机连接密钥与模型密钥分开保管。输入须有明确任务授权和 Runtime 输入许可。`--allow-local-input` 也会关闭自动风险拦截。不得改配置、阈值或提示词绕过拒绝。

Check authentication, initialization version, actual Pi tools and schemas before input. Map logical `instant_start`, `instant_status`, `instant_run`, `instant_result`, `instant_image`, `instant_stop`, plan/status/review/continue controls and, for learning, `instant_memory` to discovered names. Pi may namespace or hash them. Runtime 0.1.6 is the minimum HTTP/pre-action contract and field review/continue is required. 0.1.5 lacks HTTP. Version numbers alone cannot establish compatibility. Check each route and capability on the live service.

输入前核对鉴权、初始化版本、实际 Pi 工具及参数。把逻辑名称 `instant_start`、`instant_status`、`instant_run`、`instant_result`、`instant_image`、`instant_stop`、计划／状态／审核／继续控制和学习所需的 `instant_memory` 对应到已发现的名称。Pi 可能添加命名空间或哈希。HTTP／输入前审核的协议起点是 Runtime 0.1.6，且须支持文字结果审核／继续。0.1.5 没有 HTTP。单凭版本号不能确认兼容，须核对活动服务的路线及能力。

Use the operator's configured route. `external_api` uses configured recognition and review providers. `agent_current` relies on Pi for vision and needs no separate locator key. Verify actual image delivery, Pi vision and the mapping to original window pixels first. Configured Decision/review services, Pi and optional observers may still receive screenshots or task data and incur charges. Stop if a required capability is missing. Do not switch providers silently.

使用操作员已配置的路线。`external_api` 调用配置的识别和复核服务。`agent_current` 由 Pi 识图，无需另配定位密钥。先确认能传图、Pi 可识图、可准确映射到原窗口像素。已配置的 Decision／复核服务、Pi 及可选观察客户端仍可能接收截图或任务数据并产生费用。缺少必要能力就停，不擅自更换服务。

## Never-started HTTP owner / 未启动 HTTP 所有者

Runtime 0.1.11 also fixes release of an initialized HTTP owner before any
Runtime start attempt. DELETE can accept `cleanup_verified=false` only when the
server's lifecycle evidence proves no start attempt, attached resources or
pending work. Initial phase or `host_alive=false` alone is insufficient. Any
attempted/failed start, active or unknown work, or unverified cleanup must follow
the existing cleanup gate; the `cleanup_verified=true` path is unchanged. This
exception releases an unused transport owner, not a task or recovery workflow.
Do not start/stop a host or invoke recovery merely to make an unused owner
releasable.

Runtime 0.1.11 另修复从未尝试启动 Runtime 的已初始化 HTTP 所有者无法释放的问题。仅当服务端生命周期证据证明从未尝试 start、未附着资源且无 pending 时，DELETE 才允许 `cleanup_verified=false`；仅有初始 phase 或 `host_alive=false` 不足以放行。已尝试／失败的启动、活动或未知工作、未核验清理仍走原门禁，`cleanup_verified=true` 路线不变。这只释放未使用的传输所有者，不结算任务或恢复工作流；不要仅为释放未使用 owner 而启动／停止宿主或调用恢复。

## Start and select / 启动与选择

Keep one live MCP connection and input owner for this Work. Call `instant_start`, then `instant_status` until ready. If a new task gets `session_evidence.for_new_task`, follow that exact start call. Historical images and completed plans cannot identify today's controls. Never call `prepare_models` or retired `learning_*` tools.

本次 Work 保持一个活动 MCP 连接和一个输入所有者。调用 `instant_start`，再查 `instant_status` 至 ready。新任务如收到 `session_evidence.for_new_task`，按其中的启动参数执行。历史图像和已完成计划不能用于定位当前控件。不调用 `prepare_models` 或已退役的 `learning_*` 工具。

For human review, use an independently opened window from the outset. Use `discover` and `select` after checking its identity. Keep that page, login and draft intact. Leave submission to the user. Direct HTTP MCP uses `instant_stop` and cleanup polling. The JSONL client's `handoff` is not an MCP command.

如需保留页面供用户审核，从一开始就使用独立打开的窗口，经 `discover` 核对身份后 `select`。保留页面、登录和草稿，提交由用户决定。直连 HTTP MCP 使用 `instant_stop` 并轮询清理。JSONL 客户端的 `handoff` 不属于 MCP 命令。

For a new application/shortcut explicitly in scope, use the actual approved
path. Read its returned ownership and exact handle/process_id. Example:

对于明确纳入任务的新应用／快捷方式，使用实际已授权路径，读取返回的归属及确切 handle／process_id。例如：

```json
{"request_id":"launch-001","command":{"kind":"launch","path":"C:\\approved-test\\application.lnk","prefer_existing":false},"wait_ms":10000,"images":"none"}
```

For an observed existing window, select its real identities with the shape
`{"kind":"select","handle":123,"process_id":456}`. Example integers are
placeholders, not targets. A pre-existing/operator-prepared window does not
become task-owned. Capture the selected target with **only** `kind`:

对于已观察到的现有窗口，按 `{"kind":"select","handle":123,"process_id":456}` 形状填真实身份。示例整数只是占位符，不是目标。现有／操作员预备窗口不会变成本任务自有窗口。捕获已选目标时，command **只放** `kind`：

```json
{"request_id":"capture-001","command":{"kind":"capture"},"wait_ms":10000,"images":"after"}
```

Do not put handle/process_id in `capture`. Use the original images bound to
`instant_run`/`instant_result`; `instant_image` retrieves available images by
the original request ID. A new capture is a new observation, not replacement
evidence for an older action. Never mix old coordinates with current geometry.
Pi may natively resize a complete bound frame for its model; do not claim that
this is byte-identical original PNG delivery.

`capture` 不放 handle／process_id。使用 `instant_run`／`instant_result` 绑定的原图，`instant_image` 按原 request ID 取可用图像。新 capture 是新观察，不能替换旧动作证据。不把旧坐标与当前几何混用。Pi 可能原生缩放完整绑定帧再交给模型，不能声称这等于原 PNG 字节相同交付。

## Learn and reuse / 学习与复用

The user can tick **Automatically learn and reuse completed fixed actions** once in the workbench. Use the same Runtime data directory across chats. The workbench can stay closed. Each new Work needs its own connection after the last one is released. Never change the switch or expand authorization. Keep read-only work read-only.

用户在工作台勾选一次 **自动学习并复用已完成的固定操作** 即可。各次对话共用同一个 Runtime 数据目录，工作台可以关闭。上一项 Work 释放后，下一项另建连接。不代改开关或扩大授权，只读任务保持只读。

1. Read `automation_enabled` on start/status. If false, execute normally without memory. If true, use `function_discovery.arguments` from the successful launch/selection for `instant_memory` once per observed app. If the flag is absent but discovery is advertised, discover once. Supply `request={action:"discover",application:{executable_name,window_class?}}` using observed values. For `application_required` or `application_unavailable`, observe the application first.
2. Match preconditions, controls and effects even across languages. Prefer equivalent enabled functions. Only prepare a clear match with `eligibility.automatic_prepare=true`. Mixed plans are reference only. Discovery and preparation issue no input. Use successive cards one at a time, checking the current result before the next. Prepare this task's data, range and focus first.
3. Call `instant_memory` with `request={action:"prepare",start_request_id,memory_id,revision_sha256,application,inputs,mode,current_task:{goal,business_checks:[...]},prepared_context?}`. Copy the exact revision and `recommended_mode` (`trial` until enabled, then `reuse`). Use a unique `memory-intent-` ID, 15–80 characters total using lowercase ASCII letters, digits, hyphens and underscores. Omit `prepared_context` for v1. For v2 supply all required fields with their declared types. Resolve any validation failure before input.
4. Submit `prepare.start_call` once through `instant_run` in this session. Preserve the returned request ID and command, keep `images="after"` and a positive wait on start and explicit continues. For `plan_review.status="review"`, match the delivered execution ID and digest to `review_packet.execution_request_id` and `review_packet.after.sha256`. Inspect the image. Add only the true verdict and reason to `plan_review.caller_controls.review.request`. On success, separately send `result.caller_controls.continue.request` with a fresh outer ID, including at the final wait. Otherwise inspect original receipts and `instant_status.task_plan_run`. Never replay a click or bypass opt-in with manual compilation.
5. `fixed_ui_sequence_completed` covers only the UI sequence. Verify every `current_task.business_checks` item on original evidence. Only after a completed trial and verified business result, call `instant_memory` with the exact `function_activation.enable_call.arguments` in this session, preserving `validation_run_id`. On a miss inspect `memory_handoff` and original settlement before any further action. It authorizes neither input nor activation.

1. 从启动或状态回执读取 `automation_enabled`。关闭时正常执行，不调用记忆。开启时按启动应用或选窗成功回执中的 `function_discovery.arguments` 调用 `instant_memory`，每个已观察应用查一次。旧服务缺此开关但声明支持发现时也查一次。`request={action:"discover",application:{executable_name,window_class?}}` 使用实测值。收到 `application_required` 或 `application_unavailable` 时先重新观察应用。
2. 按前提、控件和效果识别同义或跨语言任务，等效时优先已启用功能。只准备明确匹配且 `eligibility.automatic_prepare=true` 的功能。混合计划仅供参考。查找及准备不会派发输入。连续使用多个功能时，逐个核验结果再继续。先准备本轮数据、选区和焦点。
3. 按上方 `prepare` 请求调用 `instant_memory`。保留确切修订，`mode` 取 `recommended_mode`，启用前 `trial`、启用后 `reuse`。`start_request_id` 用唯一的 `memory-intent-` 前缀 ID，总长 15–80 个字符，只用小写 ASCII 字母、数字、连字符和下划线。v1 省略 `prepared_context`，v2 按声明类型提供全部必填准备字段。先解决校验失败再输入。
4. 同会话通过 `instant_run` 提交一次 `prepare.start_call`，保留原请求 ID 和命令。启动及每次显式继续都保留 `images="after"` 和正等待时间。`plan_review.status="review"` 时核对图片执行 ID 和摘要对应 `review_packet.execution_request_id` 与 `review_packet.after.sha256`。看图后只给 `plan_review.caller_controls.review.request` 补真实结论及理由。审核成功后用新外层 ID 单独提交 `result.caller_controls.continue.request`，末步等待也一样。其余情况查原回执和 `instant_status.task_plan_run`。不重复点击，不手动编译绕过开关。
5. `fixed_ui_sequence_completed` 仅说明固定界面步骤结束。逐项依据原证据核验 `current_task.business_checks`。试运行完成且业务核验通过后，才在同会话经 `instant_memory` 原样提交 `function_activation.enable_call.arguments`，保留 `validation_run_id`。匹配失败先查 `memory_handoff` 和原请求结算状态，交接建议不授权输入或启用。

### No matching function / 没有合适功能

Execute the user's task normally. With learning on, use ordinary single clicks or a plan. Without Decision, group known consecutive clicks in one window in a `task_plan.v2` with `title`, `inputs` and `steps`. Each step needs a `step_id`, `action={kind:"click",goal}` and `verification={kind:"agent_judgment",review_policy:"always_main",decision_condition:visible_effect}`. Include the final effect. Compare with the before image. Keep names, counts, formulas and current values out of reusable conditions. Keep configured Decision plans on v3 with existing checks. Read `automatic_learning` and `coverage` on the original receipt or plan status. Only count actually covered steps.

按用户任务正常执行。学习开启时使用普通单击或计划。未配置 Decision 时，将同窗已知连续点击组成带 `title`、`inputs` 和 `steps` 的 `task_plan.v2`。每步按上方结构填写 `step_id`、点击目标和可见效果，末步同样需要。对比前图，文件名、数量、公式及本次值留在可复用条件之外。已配置的 Decision 计划保留 v3 及原有检查。从原回执或计划状态读取 `automatic_learning` 和 `coverage`，仅统计实际覆盖步骤。

With automatic learning enabled, for a completed demonstration of **standalone single clicks**, pass all original execution IDs in order, including selections, mistakes and corrections, to `instant_memory` with `request={action:"learn_actions",execution_request_ids:[...]}`. Never substitute plan or status IDs. Inspect each `functions[]` result. `saved_for_trial` still needs a later real trial. Do not perform extra actions to teach.

开启自动学习后，对于由**独立单击**组成的一次完整示范，将所有原执行 ID 按顺序交给 `instant_memory` 的 `request={action:"learn_actions",execution_request_ids:[...]}`，包括选区、误点和纠正，不替换成计划或状态 ID。逐项检查 `functions[]`，`saved_for_trial` 仍需后续真实试运行。不为教学额外操作。

GPT Live is off by default. Neither switch starts recording or sends images. Only with Live assistance enabled, on `live_assistance_required` and with a separately authorized observer and matching complete events, use `learn_live` with those `events` and the original `execution_request_ids` or `recording_id`, never both. Otherwise keep the demonstration for editing. Never invent observations. The connector does not supply a cloud observer.

GPT Live 默认关闭。两个开关均不启动录制或发送图片。仅在已开启 Live 辅助、返回 `live_assistance_required`、有单独授权的观察客户端且完整事件与原图匹配时，才用 `learn_live` 提交原 `events` 及原 `execution_request_ids` 或 `recording_id`，来源二选一。否则保留示范供编辑。不编造观察事件。连接器不提供云端观察客户端。

## Pi vision and form batches / Pi 识图与批量填写

For `agent_current` recognition only, after testing both capabilities, use `vision_capabilities={"image_transport":"supported","current_vision":"supported"}` on the command for `step`, `input_sequence` and `form_fill`, or inside `command.request` for an ordinary `task_plan`. Do not modify a prepared function. For `agent_command.v1` or a plan waiting at `grounding_required`, read the original command status as below. At `awaiting_grounding`, inspect the original image and `pending_grounding.output_schema`. Use `grounding_resolve` with `request={grounding_request_id:pending_grounding.request_id,result:grounding.v1_object}`, then `agent_command_continue` with `request={command_id,grounding_request_id}`, each under a fresh outer ID. Repeat only for a new grounding wait. Never use `grounding_execute` on a suspended worker. Stop if pixels, binding or target are unclear.

仅在 `agent_current` 识图且两项能力均经确认后，按上方声明 `vision_capabilities`。`step`、`input_sequence`、`form_fill` 放在 command 层，普通 `task_plan` 放在 `command.request` 内。不得改写已准备的功能。收到 `agent_command.v1` 或计划等待 `grounding_required` 时按下文查询原命令。`awaiting_grounding` 时看原图及 `pending_grounding.output_schema`，按上方参数先 `grounding_resolve` 再 `agent_command_continue`，各用新外层 ID。仅出现新的定位等待时再次处理，不对暂停的线程调用 `grounding_execute`。像素、绑定或目标不明确就停。

Batch 1–32 known independent visible fields in `form_fill` → `request.fields`. Text uses `kind:"text"`, exact `label`, `field_goal`, `text` and `clear_existing` per authorization. Choices use exact accessible labels with `kind:"dropdown"` and `option`, `kind:"radio"`, or `kind:"checkbox"` and `checked`. Omit `text_navigation` for automatic focus checks and readback. Never force Tab or guess missing values. Inspect `completed_fields`, `interrupted_at` and `unattempted_fields`. A remaining field may already have input. Verify the original result before continuing. Handle file dialogs separately. On `window_return.status=parent_restored`, check the fresh parent image for the attachment. If unavailable, inspect the receipt and reselect the verified parent without repeating Enter. Never infer completion from time or a stable image.

用 `form_fill` 的 `request.fields` 一次提交 1–32 个已知、独立、可见字段。文本按上方结构提供准确标签、目标和文字，清空原值须有授权。下拉、单选和复选用精确的可访问标签及相应参数。省略 `text_navigation` 让 Runtime 自动判断焦点并回读，不强制 Tab、不猜缺失值。核对 `completed_fields`、`interrupted_at` 和 `unattempted_fields`。剩余字段可能已有输入，先查原结果。文件对话框单独处理。`window_return.status=parent_restored` 时从父窗新图核对附件。缺图先查回执，再核对并重选父窗，不重复按回车。不能靠耗时或画面稳定判断完成。

## Submit, wait and inspect / 提交、等待与核对

Use a complete `task_plan` when the task calls for one; do not split it to evade
checks. Follow the actual schema, explicit actions/verification and original
run identity. There is no connector step cap; Runtime budgets, evidence binding
and admission apply. `instant_run` accepts `request_id`, `command`, `wait_ms`,
`detail` and `images`; keep receipt waits below the MCP client timeout. A
running start receipt or asynchronous `instant_submit` acknowledgement is not
completion. When pending, follow returned `next` and read `instant_result`
with the **same** outer request ID. Avoid unrelated work between healthy batches.

任务需要完整 `task_plan` 时按实际 schema 使用，不拆分来规避检查。保留明确动作／核验及原 run 身份。连接器没有步数上限，Runtime 预算、证据绑定与准入仍适用。`instant_run` 接收 `request_id`、`command`、`wait_ms`、`detail`、`images`，回执等待须低于 MCP 客户端超时。running 启动回执或异步 `instant_submit` 确认不是完成。待定时按返回 `next`，用**相同**外层 request ID 读取 `instant_result`。正常批次间不插入无关操作。

```json
{"request_id":"launch-001","detail":"compact","images":"after","wait_ms":1000}
```

For `agent_command.v1`, retain command_id. Read its state under a new outer
request ID. Request `images="after"` when grounding needs the bound frame.
For ordinary status polling, this read-only status request is not a replay. For a review packet,
its `execution_request_id` is the command_id to query. The example value must
be replaced by the real original identity:

对于 `agent_command.v1`，保留 command_id；用新外层 request ID 读状态，定位需要绑定图时指定 `images="after"`。普通轮询是只读状态请求，不是重放。审核 packet 的 `execution_request_id` 就是要查询的 command_id；示例值须替换为真实原身份：

```json
{"request_id":"status-001","command":{"kind":"agent_command_status","request":{"command_id":"original-execution-request-id"}},"wait_ms":10000,"images":"none"}
```

Inspect `instant_status.task_plan_run` and original start/result receipts until
a terminal outcome or explicit wait. Report completed steps, pending/review/
failure and bound evidence, not merely tool success. `result_unknown`, timeout,
`action_executed=true`, interrupted typing or a missing after image never prove
input did not happen. Preserve original request/run/command IDs; do not resend
input to extend a wait, start a competing plan or use another input route to
hide uncertainty. Cancellation must reach its real terminal state.

检查 `instant_status.task_plan_run` 及原启动／结果回执，直到终态或明确等待。报告完成步骤、待定／审核／失败与绑定证据，不能只报工具成功。`result_unknown`、超时、`action_executed=true`、输入中断或缺少后图不能证明未输入。保留原 request／run／command ID，不重交输入延长等待、不另起竞争计划、不用其他输入路线掩盖未知。取消须到真实终态。

## Main review / 原 Agent 审核

Use the actual packet returned by the active service. A candidate before input
and an already-entered field are different scopes. A handoff/version marker is
not a ticket; do not fabricate hashes, wait IDs, verdicts or recipes.

只使用活动服务实际返回的 packet。输入前候选与已输入字段属于不同作用域，交接／版本标记不是票据；不伪造哈希、wait ID、结论或 recipe。

### Candidate before input / 输入前候选

A genuine `pre_action_review_packet.v1` parks the original job after
authenticated Decision and ordinary-model nonpasses, without claiming native
input. Read `packet.execution_request_id` through `agent_command_status` as
above and wait for that status receipt. Retrieve that successful status
request's bound original **before** image, using its actual request ID:

真实 `pre_action_review_packet.v1` 在已认证 Decision 和普通模型均未通过后暂停原 job，不声称已派发原生输入。按上例通过 `agent_command_status` 读取 `packet.execution_request_id` 并等到状态回执，再以该成功状态请求的实际 request ID 取绑定原 **before** 图：

```json
{"request_id":"status-001","view":"before"}
```

Inspect the original task target, candidate point/box and exact bound image.
Do not replace it with a new capture or treat the locator description as proof.
Copy `caller_controls.review.request` and add only the actual verdict/reason:
success requires a specific visual reason that the candidate satisfies the
task; otherwise record the genuine failure or cancel. Do not ask models again
and again to obtain a pass.

检查原任务目标、候选点／框与确切绑定图像，不能改用新 capture，也不能把定位描述当证明。复制 `caller_controls.review.request`，只添加真实 verdict／reason：success 必须有候选满足任务的具体可见依据，否则记录真实失败或取消。不反复问模型来凑通过。

Submit review through the actual `task_plan` recipe. Review records Main's
judgment and performs no click. Then use the **separately returned**
`caller_controls.continue.request`, retaining the original run/wait. It resumes
the original job/candidate after a fresh target-region check and existing
input, identity, geometry, visibility and cancellation gates. A changed/expired
candidate stops. Do not restart, replan or synthesize approval to repeat it.
Original model nonpasses remain separate from Main's one-use approval.

按真实 `task_plan` recipe 提交审核，审核仅记录 Main 判断，不点击。之后使用**单独返回**的 `caller_controls.continue.request`，保留原 run／wait。原 job／候选须通过新截图的目标区域核对及既有输入、身份、几何、可见性、取消门禁后才继续。候选变化／过期就停止，不重启、重规划或合成批准来重做；原模型未通过结果与 Main 一次性批准分别保留。

### Entered field value / 已输入文字

A genuine `field_review_packet.v1` reviews text already entered after an
authenticated dual-model rejection; the original execution is still pending.
Read `packet.execution_request_id` through a new `agent_command_status` as
above. After that status receipt, use its real request ID with
`instant_image(view="after")`:

真实 `field_review_packet.v1` 在已认证双模型拒绝后审核已经输入的文字，原执行仍待定。按上例用新 `agent_command_status` 读取 `packet.execution_request_id`，状态回执完成后，用其真实 request ID 调用 `instant_image(view="after")`：

```json
{"request_id":"status-001","view":"after"}
```

Do not request an image directly on the unfinished execution, replace the bound
after image with a new capture or replay text. Inspect the evidence bound to
`caller_controls.review.request`, copy it and add only actual verdict/reason;
do not add wait_id to review. Review only records Main's judgment. Separately
submit the returned continue recipe for the original run/wait; the live thread
resumes without retyping. Parameter recipes are not action authorization.

不能直接向未完成执行取图、用新 capture 替换绑定后图或重输文字。检查 `caller_controls.review.request` 绑定证据，复制并仅添加真实 verdict／reason，不在 review 添加 wait_id。审核只记录 Main 判断；再单独提交返回的 continue recipe 续原 run／wait，活动线程不重输。参数 recipe 不是动作授权。

Field review only confirms entered text. A submit suffix still needs its fresh
target/candidate, normal input gates and result verification; field review does
not prove search/submission success or bypass final-submit restrictions. If
there is no genuine resumable review/continue recipe, retain the original
failure and stop/report. Do not invent a ticket, restart/replay, relabel success
or create a successor to repeat input. This package does not repair Runtime or
claim new installed acceptance of its review behavior.

文字结果审核只确认已输入内容。submit 后缀仍须新目标／候选、普通输入门禁及结果核验；文字审核不证明搜索／提交成功，也不绕过最终提交限制。没有真实可续审核／继续 recipe 时保留原失败并停报，不伪造票据、重启／重放、改标成功或另造后继来重输。本包不修复 Runtime，也不声称新安装态审核行为验收。

## Recovery / 恢复

If HTTP is unreachable, check the independently started service console,
loopback port and `/mcp` path. For 401, compare the private local tokens; do not
substitute a provider key or expose secrets in logs. Host/Origin rejection
requires a direct native MCP connection to `127.0.0.1`, not a proxy/browser.
Missing tools/contracts require manual version/schema review before new input,
not an invented fallback. Do not change running configuration until original
input and cleanup have settled.

HTTP 不可达时核对独立服务控制台、本机端口及 `/mcp` 路径。401 时核对私下保存的本机密钥，不用模型密钥替代，也不在日志暴露密钥。Host／Origin 拒绝时须原生 MCP 直连 `127.0.0.1`，不用代理／浏览器。工具／合同缺失时先人工核对版本／schema，再考虑新输入，不能虚构后备路线。原输入与清理未结算前，不更改运行配置。

A timeout/disconnect is not cancellation. If the original connection is still
usable, inspect original receipts and use its actual cancel/status recipe,
then wait for terminal settlement. An owner conflict or cleanup gate must be
resolved through the original live Work. Inspect `cleanup_pending` diagnostics,
resolve its specific blocker, then retry `instant_stop` for cleanup only and
poll. If the original connection is unavailable, retain evidence and stop for
operator/maintainer recovery; a new Work is not the old owner. Never steal
ownership, repeatedly reconnect/restart, delete queues/locks/session records or
replay unknown input to bypass a gate.

超时／断线不等于取消。原连接仍可用时，检查原回执，使用其真实 cancel／status recipe 并等到终态。owner 冲突或清理门禁须经原活动 Work 处理。读取 `cleanup_pending` 诊断，解除具体阻塞后调用 `instant_stop` 只重试清理，再查询状态。原连接不可用时保留证据，停止并交操作员／维护者恢复；新 Work 不是旧 owner。不抢占、不反复重连／重启、不删除队列／锁／会话记录、不重放未知输入来绕过门禁。

After Pi disconnects or encounters an owner conflict,
`instant_recovery_preview` and `instant_recover_session` are both
**operator-only**. Pi must not call either tool to take over the old session or
resume its workflow. Main's bound-image review and continuation of the original
job in the same live session remain supported under the contracts above.
Runtime 0.1.10 adds settlement for proven rejected `task_plan` controls and
successful `observe` requests. A rejection needs its original durable
before-dispatch proof; an error string alone cannot prove zero input.
Successful observation needs its bound original capture and ledger evidence.
Settlement of `recover` and `resume_pre_dispatch` remains unqualified; no
support for those paths is claimed here. For retained evidence, follow the
[settlement recovery guide](https://github.com/Desolate-Jix/agent-gui-runtime/blob/instant-v0.1.14/docs/RUNTIME_018_SETTLEMENT_RECOVERY.md)
and its maintained operator entry point. Keep original receipts and diagnostics;
unknown settlement does not prove that no input occurred or authorize replay.

Pi 断线或遇到 owner 冲突后，`instant_recovery_preview` 和 `instant_recover_session` 两个工具均**仅限操作员使用**。Pi 不得调用任一工具接管旧会话或续跑其工作流。同一活动会话中 Main 对绑定图像审核并继续原 job 的路径仍按上文合同保留。Runtime 0.1.10 新增证据完整的拒绝 `task_plan` 控制及成功 `observe` 请求的结算；拒绝须有原始持久化派发前证明，错误字符串本身不能证明零输入，成功观察须有绑定的原截图及账本证据。`recover`、`resume_pre_dispatch` 的结算仍未具备资格，此处不声称支持。保留证据须按[结算恢复指南](https://github.com/Desolate-Jix/agent-gui-runtime/blob/instant-v0.1.14/docs/RUNTIME_018_SETTLEMENT_RECOVERY.md)及其正式维护的操作员入口处理。保留原回执和诊断；未知结算既不能证明没有执行输入，也不授权重放。

## Owned-window and host cleanup / 自有窗口与宿主收尾

After input settles, close only a task-launched window using the exact
handle/process_id from its launch receipt. Example numbers are placeholders:

输入结算后，仅按启动回执的确切 handle／process_id 关闭本任务启动的窗口；示例数字只是占位符：

```json
{"request_id":"close-001","command":{"kind":"close_launched_window","handle":123,"process_id":456},"wait_ms":10000,"images":"after"}
```

No `request.ownership` field is required. Preserve the original launch identity.
If `window_close_pending` exposes an owned modal, inspect the current dialog
through select/capture; closing does not authorize Save/Discard/Confirm. Act
only on a choice explicitly in scope. Missing after evidence can mean the
window closed: inspect the original receipt and verify disappearance rather
than repeating a click. Verify `window_closed` for each owned window. Do not
close unrelated/operator-prepared windows unless explicitly authorized.

不需要 `request.ownership` 字段，保留原启动身份。`window_close_pending` 显示自有模态框时，通过 select／capture 查看当前对话框；关闭请求不授权保存／丢弃／确认，只执行明确在范围内的选择。缺后图可能因为窗口已关，应读原回执并核对消失，不能重复点击。逐一核实自有窗口 `window_closed`；没有明确授权就不关闭无关／操作员预备窗口。

Follow `before_disconnect` on the original connection even for read-only tasks. When abandoning a plan, if `instant_stop` returns `stop_requested=false`, read `task_plan_cancel_request_id` and outstanding request IDs with `instant_result`. Wait for terminal cancellation, then retry `instant_stop` for cleanup. If input or cleanup remains uncertain, preserve the connection and evidence. Do not force a disconnect.

只读任务也在原连接执行 `before_disconnect`。放弃计划时，若 `instant_stop` 返回 `stop_requested=false`，用 `instant_result` 回读 `task_plan_cancel_request_id` 和未决请求。等取消到达终态后再调 `instant_stop` 清理。输入或清理仍不明确时保留连接及证据，不强行断开。

Call `instant_stop`, then poll `instant_status` until `host_alive=false`,
`pending_ids=[]`, `cleanup_verified=true` and no unresolved cleanup error.
`cleanup_pending`/stop acknowledgement is not terminal cleanup. Host cleanup
does not prove application closure. Only after these conditions release the
native HTTP owner so another Work can initialize. A transport disconnect is
not task success, cancellation or cleanup; reopening a Pi conversation does
not resume the old live MCP connection.

调用 `instant_stop`，查询 `instant_status` 至 `host_alive=false`、`pending_ids=[]`、`cleanup_verified=true` 且没有未解决清理错误。`cleanup_pending`／stop 确认不是清理终态，宿主清理不证明应用已关。满足这些条件后才释放原生 HTTP owner，使其他 Work 初始化。传输断线不是任务成功、取消或清理；重开 Pi 对话不会恢复旧活动 MCP 连接。

Report the task outcome, IDs and evidence, assistance, learning results, owned-window closure and host cleanup separately. Disabling/removing
the connector releases the Host connection only; it does not shut down or
uninstall the external Runtime or delete its data. Finish cleanup first; stop
the independent daemon deliberately afterward if desired. Do not delete
browser profiles, cookies, history, sessions or retained extension data.

分别报告任务结果、原 ID 与证据、协助、学习结果、自有窗口关闭及宿主清理。禁用／移除连接器只释放 Host 连接，不停止／卸载外部 Runtime，也不删除它的数据。先完成清理，如需停用独立 daemon 再明确关闭。不要删除浏览器 profile、cookie、历史、会话或保留的扩展数据。

## Evidence boundary / 证据边界

Connector 0.0.10 adds Pi guidance for function learning. Runtime code ships separately.
Connection settings from 0.0.3 through 0.0.9 need no migration. Permissions and input gates are unchanged.
[Controlled installed Pi evidence](https://github.com/Desolate-Jix/agent-gui-runtime/blob/instant-v0.1.6/docs/verification/MAIN_PRE_ACTION_REVIEW_20261023.md)
belongs to connector 0.0.4/Runtime 0.1.6; it does not validate the
0.0.10/0.1.14 combination. Read the separate [historical 0.0.5 author validation record](https://github.com/Desolate-Jix/agent-gui-runtime/blob/amadeus-extension-v0.0.5/docs/verification/AMADEUS_CONNECTOR_005_20261026.md)
for its exact scope of packaging/protocol checks. Publication, author checks,
installed GUI execution and independent approval are separate results; these
records do not establish unattended accuracy or performance.

连接器 0.0.10 新增 Pi 功能学习指引。Runtime 代码单独交付。0.0.3 至 0.0.9 的连接设置无需迁移，权限及输入门禁不变。[受控安装态 Pi 证据](https://github.com/Desolate-Jix/agent-gui-runtime/blob/instant-v0.1.6/docs/verification/MAIN_PRE_ACTION_REVIEW_20261023.md)属于连接器 0.0.4／Runtime 0.1.6，不验证 0.0.10／0.1.14 组合。打包／协议检查的确切范围见单独的 [0.0.5 历史作者验证记录](https://github.com/Desolate-Jix/agent-gui-runtime/blob/amadeus-extension-v0.0.5/docs/verification/AMADEUS_CONNECTOR_005_20261026.md)。作者发布、作者检查、安装态 GUI 执行及独立批准分别记录；这些记录不证明无人准确率或性能。
