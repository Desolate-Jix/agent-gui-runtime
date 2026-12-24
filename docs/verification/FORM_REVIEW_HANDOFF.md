# 批量填写与保留草稿交回 / Form batches and human review

**适用于 Runtime 0.1.14。** 先查当前连接的能力。已安装的 0.1.13 不会因源码更新而改变行为。

**Runtime 0.1.14** Check the live contract first. An installed 0.1.13 client keeps its original behavior.

## 普通命令的默认行为 / Defaults for ordinary commands

| 环节 / Stage | 0.1.14 默认行为 / Default in 0.1.14 |
| --- | --- |
| 连续文字 / Adjacent text | 在同一个 `form_fill` 内按顺序处理。完整标签、控件和布局证据允许尝试 Tab。实际焦点必须与预检一致，输入后逐项回读。 / Within one form request, Runtime checks the current labels, controls and layout before trying Tab. Actual focus must match the preview. Every value is read back. |
| 选项 / Toggles | 单击命中同一复选框或单选框且状态已切换，画面局部变化并稳定后可提前返回。显式 `loading`、无障碍信息不足、画面冲突、跳转和未知动作保留完整等待。 / A single click can return early after the same checkbox or radio changes state and the local image settles. Explicit loading, missing accessibility data, conflicting changes, navigation and unknown effects retain the full wait. |
| 子窗口 / Dialogs | 先选择父窗口，再选择它独占的标准 Windows 模态框。Enter、Escape 或已有权限的关闭操作后，只有确认原对话框消失、同一父窗回到前台且新截图有效，才交回原窗口。 / Select the parent and then its unique standard Windows modal dialog. After Enter, Escape or an already authorized close, Runtime checks the dialog is gone, the original owner is foreground and its fresh capture is valid before returning. |
| 回执 / Receipts | 对仍在运行的任务，服务端会在预算内合并状态等待，最多 4 秒。状态文件只用于唤醒，结论取自正式回执。 / For a running worker the server coalesces status waits within the caller's budget, up to four seconds. Snapshots are wake-up hints. Only the official receipt supplies the result. |

同一批次中的下拉、日期、单选和复选都会结束文本连续段。不要为合批猜测后续任务、复用坐标或跳过确认。不同请求不会被静默拼接。主 Agent 仍提供当次目标和必要的图像判断。批次中途暂停时，`command_id` 用于定位原任务，当前 `request_id` 用于取该次截图。纯文本批次的 `text_batch_progress` 仅表示回读进度。

Dropdowns, dates, radio buttons and checkboxes end a text run. Separate requests stay separate. Never guess future values, reuse stale coordinates or omit confirmation to enlarge a batch. The Agent still supplies the task and required visual decisions. At a pause use `command_id` for the original worker and the current receipt's `request_id` for that exact frame. `text_batch_progress` describes readback only for text batches.

`result.window_return.status=parent_restored` 时，使用同次回执的 `observation` 或 `instant_image(after)` 核实父窗业务结果。原始子窗观察仍在 `result.observation`。若证据不全，先查原 ID 并重新确认窗口，禁止重复回车。无自动提交、登录或授权。

For `result.window_return.status=parent_restored`, check the business outcome in `observation` or `instant_image(after)` on that receipt. `result.observation` preserves the original dialog observation. For incomplete evidence, inspect the original ID and recheck window ownership. Do not repeat Enter. This mechanism cannot submit, sign in or grant permission on its own.

`server_timing` 分列等待工作线程、命令入队、等待回执及准备证据的用时。客户端 `client_timing.server_totals` 仅累计收到的服务端计时，列出有无计时的请求数。服务端时间包含在客户端往返内，不能重复相加。未统计的跨调用时间不能归类为模型推理或用户等待。

`server_timing` measures worker wait, admission, receipt wait and evidence preparation. The client's `client_timing.server_totals` sums available measurements and counts measured and unmeasured calls. These intervals overlap client round trips. Do not add them together or assign unexplained caller gaps to inference or user wait.

## 结束自动化，保留页面 / End automation and keep the page

1. Windows 同一安装目录下的非管理员 `scripts/execution_client.py` 客户端会在 `ready` 中报告 `before_disconnect.window_lifetime=independent_of_mcp`。它通过 SDK 内存流连接同一个 MCP 服务，桌面执行器仍为独立进程。MCP 连接不再把新启动的应用放入 SDK 在断开时清理的进程组。外层宿主策略、网站超时和应用自行退出仍可能影响页面。
2. 完成最后一项核验后停止输入。保留审核页、标签页、登录和草稿，不提交、不关闭。需中止时，按原 ID 取消活动命令或计划，核对原回执。取消本身不能撤销已发出的输入。当前 Agent 适配器的 `agent_complete` 只标记本地任务完成。
3. 在原 JSONL 连接单独发送 `{"action":"handoff"}`，等待 `event=finished`。检查 `cleanup_verified=true`、`input_settlement_verified=true`、`unresolved_request_ids=[]` 和 `handoff_verified=true`。它们分别说明宿主清理、原始输入和资源证据、未决请求以及受支持的交回流程。用户仍需确认页面内容。普通结束用 `{"action":"finish"}`。EOF 也触发清理，但断线可能丢失最终事件。
4. 如果 `receipt_review_required=true`，检查 `late_receipts` 和原始记录。晚到的失败或部分执行回执也可能已完成结算。`handoff_scope=automation_shutdown_only` 仅证明自动化已释放，不能证明页面填写成功。遇到 `result_unknown` 或 `not_found` 时停止输入，保留外层 ID 和原命令 ID。
5. 管理员、跨安装或外部传输报告 `external_transport` 时，客户端会拒绝 `handoff` 并维持连接。Windows stdio 客户端可能在断开时结束其启动的子进程。需要保留页面时，事先独立打开应用，核对并选择现有窗口。只对获准清理的测试窗口使用 `close_launched_window`。
6. 直接调用 MCP 时使用 `instant_stop`，在原连接轮询 `instant_status` 至清理确认。HTTP 断线不会取消输入。收到 `stop_requested=false` 时读取原请求与取消回执，待结算后再请求停止。遇到 `cleanup_pending` 先检查阻塞原因，排除后仅重试清理。未知输入、未决回执和未确认清理都要保留原记录，禁止重放。

The managed non-admin Windows JSONL client running from its own installation uses the SDK's in-memory MCP streams with a separate desktop runner. Check `ready.before_disconnect.window_lifetime=independent_of_mcp` before relying on a launched window. This removes the SDK's process-tree cleanup from the app's lifetime. A supervising process, an expiring login or the app itself can still close the page.

Inspect the final original receipt. Cancel an active worker or plan by its original identity when aborting and inspect settlement. Input already sent cannot be undone. Leave the page open for the person's decision. Send `{"action":"handoff"}` on the same JSONL connection. Wait for `finished` with all three verification flags above true and no unresolved request IDs. These checks cover automation shutdown. They do not validate the page or authorize submission. `agent_complete` alone leaves the host running. Ordinary `finish` and EOF also start cleanup.

When `receipt_review_required=true`, inspect `late_receipts` and the original records. A late failure or partial action can be settled. The scope is `automation_shutdown_only`. Stop input on `result_unknown` or `not_found` and preserve both the outer ID and the original command ID.

For `external_transport`, handoff is rejected while connected. Use a separately opened window for review from the outset. Only close disposable test windows with permission. Direct MCP callers stop the original owner with `instant_stop` and poll status. A lost HTTP connection does not cancel input. Read outstanding receipts and the original cancellation before retrying a deferred stop. Resolve cleanup blockers before explicitly retrying cleanup. Keep uncertain evidence and avoid replay.

## 批量执行 / Batching

在支持 `form_fill` 的原生 MCP 或常规执行客户端中使用以下示例。它只含虚构数据。`--current-agent` 是较窄的点击与拖动适配器，不能直接接收这个批次。使用常规 `--recognition-source agent_current` 时，仍需按宿主要求声明图像能力、提供当前截图的定位结果并继续原命令。

This fictional command is for MCP or the general execution client with `form_fill` support. The narrower `--current-agent` adapter does not accept a form batch. With the general `agent_current` source, declare visual capabilities and resolve each required grounding against its fresh image before continuing the original worker.

```json
{
  "kind": "form_fill",
  "vision_capabilities": {"image_transport":"supported","current_vision":"supported"},
  "request": {
    "fields": [
      {"kind":"text","field_goal":"First name","label":"First name","text":"Sample"},
      {"kind":"text","field_goal":"Last name","label":"Last name","text":"Example"},
      {"kind":"text","field_goal":"Contact","label":"Contact","text":"sample@example.invalid"},
      {"kind":"dropdown","label":"Region","option":"Example North"},
      {"kind":"radio","label":"Email updates"}
    ]
  }
}
```

仅当客户端确实能传图且当前 Agent 能看图时，才能按示例声明两项能力。常规 JSONL 客户端可在 `command` 同级加 `"images":"after"` 或 `"images":"both"`，随原回执取图。默认不带图，短计划仍按步骤查原回执。

Declare both capabilities only when the client can deliver images and the current Agent can see them. In the general JSONL client add `"images":"after"` or `"images":"both"` alongside `command` to get images with the original receipt. The default omits images. For plans read the original step receipts.

省略 `text_navigation` 时默认 `auto`。只有在已知顺序时才使用显式 `tab_groups` 或 `tab_sequence`。使用 `recognize_each` 可关闭自动分组。每组首项定位一次，后续先核对焦点，再输入并逐项回读。完整替换后若仍读到原值，只有输入派发、同一焦点和原观察证据完整时才在 2 秒内继续只读检查，最多额外读取 12 次。错误值、选项归属不清、遮挡或窗口变化均中断。`remaining_fields` 含可能已写入的中断项，`unattempted_fields` 只列尚未进入的字段。两者都不授权重试。

Omit `text_navigation` for automatic grouping. Reserve `tab_groups` and `tab_sequence` for known Tab order. Select `recognize_each` to disable grouping. Ground the first field, check each new focus and read back every value. If a fully dispatched replacement still reads as the original value, the worker can take up to 12 more read-only samples within 2 seconds while focus and dispatch evidence match. A wrong value, ambiguous option, obstruction or changed window stops the batch. The interrupted field may have received input. Only `unattempted_fields` excludes it. Neither list authorizes retry.

同窗口的短计划只串联具有独立完成条件的步骤。文件框单独处理，先查原回执，再用 `discover` 核对窗口与进程，显式 `select` 并看新图。返回页面后再次核对。禁止固定坐标、猜测弹窗或自动提交。

Keep short plans within one verified window and check each step. Treat a file dialog as a window boundary. Inspect the original receipt, discover the correct window and process, explicitly select it and check the new image. Repeat on return to the page. Never guess a popup or submit the form.

`instant_result` 支持时可对原外层 ID 指定 `wait_ms`（0–120000，默认 0）。等待超时不会取消输入。内层 `agent_command.v1` 尚在运行时，以新的外层请求 ID 查询同一 `command_id`。Windows 可在原回执文件发布时唤醒读取。目录通知不可用时，退回有界轮询。

Where supported, `instant_result` waits on the original outer ID with `wait_ms` from 0 to 120000, default 0. Expiry never cancels input. For a running inner worker, use a new status request with the original `command_id`. Windows can wake the reader when the original receipt appears. Bounded polling remains available when directory notifications fail.

### Local Python caller

以下示例使用本机新版 `ExecutionClient` 的 `agent_current` 会话。先在当前画面确认字段相邻、标签唯一且 Tab 顺序可靠。只把已知的普通文本放进同一组，遇到联想框、下拉、弹窗、切页就分组。旧安装包需按实际协议调用。

Use the 0.1.14 client with the general `agent_current` source. Check adjacency, unique labels and Tab order on the current page. Group only ordinary text fields with known values. End the group before an autocomplete, dropdown, popup or navigation. Check the installed contract on older releases.

```python
from uuid import uuid4
from scripts.form_batch_client import build_text_batch, summarize_text_batch
from scripts.form_workflow_client import run_grounded

async def fill_identity(client, locate, checkpoint):
    command = build_text_batch([
        {"label": "First name", "text": "Alice"},
        {"label": "Last name", "text": "Example"},
        {"label": "City", "text": "Northport"},
    ], vision_capabilities={"image_transport": "supported", "current_vision": "supported"})
    receipt = await run_grounded(client.execute, command, locate,
        request_id="identity-" + uuid4().hex, checkpoint=checkpoint)
    return summarize_text_batch(receipt), receipt
```

- `locate(pending)` 是调用方的异步识图函数，只根据当前 `pending["capture"]` 的原图返回绑定本次 ID 和原图尺寸的 `grounding.v1`，证据不足返回 `None`。不要另发 `grounding_prepare`，也不要复用旧图的坐标。每个字段仍须核对焦点和回读。`read_back` 后还要核验页面。
- The caller supplies an async visual locator. Return a `grounding.v1` answer bound to the pending request, original capture and image dimensions, or `None` to stop. Do not issue another prepare or reuse coordinates. Each field still needs focus checks and readback. Verify the page even after `read_back`.
- 用 `checkpoint` 保存精简的 ID、状态和计时，界面只展示必要的结果。会话恢复时按原外层 ID 查询 `instant_result`，若内层仍在运行则按原 `command_id` 查询状态。遇到未确认输入、审核或异常时核对原回执，不能重跑整组。计时使用 `client_timing.elapsed_ms`，MCP、轮询和末次动作时间可能嵌套，不累加。
- Use the checkpoint callback to retain IDs, state and timings without field values. After a context change, fetch the original outer receipt with `instant_result` and query the original worker ID if still running. Inspect uncertain input, reviews or errors before doing anything else. Never replay a group. Use `client_timing.elapsed_ms` for the round trip. MCP, polling and last-action timings can overlap.
- 文件框出现前，核对前台父窗后构造 `FileDialogReturn(client.execute, parent=identity, expected_filename="trial.txt")`（来自 `scripts.file_dialog_return`）。`await ticket.bind_picker()` 后核对文件名框和路径。用 `ticket.confirmation_id` 作为唯一 Enter 命令的外层 ID，传完整回执给 `await ticket.verify_return(receipt, verify_attachment=check)`。回调 `check(fresh_capture, expected_filename)` 必须核实原页面、目标附件栏、文件名与成功状态。控件消失或文件名相同均不足以证明上传成功。
- Before opening a picker, bind the verified foreground parent with `FileDialogReturn`. Inspect the picker returned by `bind_picker` and verify the path. Use the ticket's confirmation ID for one Enter only. Pass the full receipt to `verify_return`. The caller must check the page, attachment slot, name and success state on the new parent image. A closed dialog or matching basename alone is insufficient.

## 什么时候继续操作 / When to advance

| 操作 / Action | 继续条件 / Evidence |
| --- | --- |
| 启动软件 / Launch | 现有启动流程最多等 60 秒寻找身份相符的新窗口。选中窗口后仍需检查内容。 / The existing launcher can wait up to 60 seconds for a matching new window. Inspect its contents after binding. |
| 文本输入 / Text | 核对焦点和完整值。旧值只读等待，错误值或部分派发立即停止。 / Check focus and the full value. Wait on an unchanged old value only. Stop on a different value or partial dispatch. |
| 表单选项 / Form controls | 禁用的控件或选项只读等待，最多 2 秒。菜单展开且选项唯一可用时，再核对点击目标。当前宿主确认派发并退出输入范围后，单选、复选和下拉选择结果要连续读到三次，间隔约 100 ms。下拉菜单还要收起。 / Wait up to 2 seconds without input if the control or option is disabled. Verify the unique enabled option in the open menu before clicking it. After confirmed dispatch and input release, require three matching reads around 100 ms apart for radio, checkbox and dropdown values. The dropdown must close. |
| 页面跳转、文件加载、未知点击 / Navigation, loading and unknown clicks | 独立 `grounding_execute` 默认保留完整 2 秒，再由主 Agent 看图。仍在加载时只观察，不重复点击。 / A standalone click defaults to the full 2 seconds before main Agent review. If loading continues, observe without repeating input. |
| 已知的局部菜单 / Known local menu | 仅对确定不会跳页的独立点击指定 `"observation_mode":"local_transition"`。显著变化后至少采样三次且稳定约 200 ms，最早约 400 ms 返回后图。无变化或持续变化仍等到 2 秒。 / Use this option only for known local changes. A substantial change followed by three stable samples spanning 200 ms can return an image after at least 400 ms. No change or continuing motion keeps the 2-second budget. |
| 明确的页面结果 / Explicit page condition | 仅可靠的新完成文字（`Text`）可提前返回。按钮、链接和文档等满观察期，三次确认可用且身份一致，最后一次在截图后。 / Only a reliable new completion message (`Text`) can return early. For buttons, links and documents, wait the full interval and confirm the same enabled control three times, including once after capture. |

如果点击声明了完成条件，自动学习会核对条件和本次操作的最终截图。超时、缺少检查记录或截图不对应时，保留原回执交给主 Agent 复核，不生成可复用的步骤。

For a click with a declared result, automatic learning checks the condition against the final image from that action. A timeout, missing check or mismatched image leaves the original receipt for main Agent review and prevents learning the step.

Windows 命令文件短暂占用时，只重读原文件，每次间隔约 10 毫秒，最多等 500 毫秒。持续占用时保留失败回执，不会重新提交输入。最后的控件复核时限见[条件等待](EXECUTION_CONDITIONAL_WAIT.md)。

When Windows temporarily locks a command file, the runner only rereads the original file, roughly every 10 ms for up to 500 ms. A persistent lock produces a failed receipt without resubmission. See [conditional observation](EXECUTION_CONDITIONAL_WAIT.md) for the final control check deadline.

带条件的独立点击示例。将示例 ID 换成本次已定位且可执行的原始 ID。控件名取应用提供的精确可访问名称。不要把“加载中”、原本就存在的导航栏或通用按钮当作完成条件。

Example standalone click with a declared result. Supply the original resolved grounding ID and the exact accessible name. Avoid loading indicators, existing navigation items and generic buttons.

```json
{
  "kind": "grounding_execute",
  "request": {"grounding_request_id":"example-ready-target"},
  "observation_condition": {"control_type":"Button","text":"Review details"}
}
```

`observation_condition` 和 `observation_mode` 只选一个。可用类型为 `Text`、`Button`、`Hyperlink`、`Document`。独立点击查看 `agent_review.after.result_condition`，当前 Agent 适配器查看 `current_agent.result_condition`。后者在点击的 `agent_prepare.command` 中支持相同条件，仍需按原截图执行 `agent_verify`。没有声明条件的轻量菜单只提前取图，不能自行认定成功。

Use either `observation_condition` or `observation_mode`. Supported control types are `Text`, `Button`, `Hyperlink` and `Document`. Inspect `agent_review.after.result_condition` for standalone clicks. The current Agent adapter also accepts the condition in the click's `agent_prepare.command`. Check `current_agent.result_condition` and verify the original image with `agent_verify`. An early menu image alone never confirms success.

`condition_met` 仅证明指定标记出现。超时、读值回退、窗口变化、遮挡或结果不确定时，停在当前步骤并检查原回执。2 秒限制新的采样，进行中的系统读取与截图可能增加总耗时。表单的 `result_checks` 保留检查次数、状态和耗时，步骤内的即时截图可能早于状态确认。若需当前画面，使用新的只读 `capture`。

`condition_met` confirms the declared marker only. Stop on timeout, a reverted value, a window change, obstruction or uncertainty. Inspect the original receipt. The 2-second budget limits sampling. System reads and captures in progress can take longer. Form `result_checks` record sample counts, status and elapsed time. An immediate click image can predate confirmation. Request a fresh read-only `capture` when needed.

## 隔离复测 / Isolated measurements

Windows、Python 3.11、MCP 2.1.1。使用合成界面、虚构表单、替身输入及隔离进程。未连接真实招聘网站，未调用模型，未上传文件。各组独立计时，不相加，也不能据此推断真实网申耗时。

Windows, Python 3.11 and MCP 2.1.1. Synthetic images, fictional values, simulated input and isolated processes only. No live site, model or file transfer. Each experiment has its own timing boundary. Do not sum the rows or extrapolate to a live application.

| 范围 / Measurement | 原路径 / Before | 本地开发版 / After |
| --- | ---: | ---: |
| 三文本框，预热后五次中位，含仿真定位交接 / Three fields, median of five warm runs with simulated grounding | 145.33 ms | 110.84 ms |
| 同一批次命令快照写入 / Worker snapshot writes in that batch | 58 | 43 |
| 合成下拉，固定等待与显式 `local_transition`，三次中位 / Synthetic dropdown, fixed vs explicit local mode, median of three, execute handler only | 2310 ms | 799 ms |
| 上一行内的后观察 / Observation within that handler | 2016 ms | 503 ms |
| 12 次短命令，stdio 总计 / 12 short calls over stdio | 1881.680 ms | 454.845 ms |
| 上一行内的模拟执行 / Simulated execution within those calls | 150.541 ms | 147.871 ms |
| 调用内其他时间 / Other time inside calls | 1730.713 ms | 306.562 ms |
| 调用间隔 / Between calls | 0.425 ms | 0.412 ms |
| 明确用户等待 / Timed user wait | 0 ms | 0 ms |
| 5 条待决回执，立即查询与有界等待 / Five pending receipts, polling vs bounded reads | 25 calls | 10 calls |

在 104 条虚拟历史记录后测量 12 次约 12 ms 的模拟命令。另一组为 5 次约 230 ms 的模拟动作，比较每 100 ms 查询和原 ID 有界等待。调用间隔可能与后台执行重叠，脚本单列重叠。计时不含启动。第二字段延迟发布原值是可复现的故障之一，真实页面原因仍未证实。

The receipt benchmark starts with 104 synthetic history entries. It measures twelve simulated 12 ms requests, then compares polling every 100 ms with bounded reads for five simulated 230 ms requests. It excludes startup and reports execution overlapping caller gaps separately. A stale second-field value reproduces one failure mode. The original site's cause remains unconfirmed.

### 第二轮对照 / Follow-up measurements

下面各组的起点为上一轮本地开发版，不能与上表相加。表单用相同的已确认文本框，保留每个派发断点，预热一次后取五轮中位数。回执组为内存 MCP 连接，三轮独立进程，各列分别取中位数。

Each group below starts from the previous development build. Do not add these results to the earlier table. The text batches preserve every dispatch checkpoint and report the median of five warm runs. The in-memory MCP measurements use per-column medians from three independent processes.

| 范围 / Measurement | 上一轮 / Previous | 本轮 / Current |
| --- | ---: | ---: |
| 6 个文本框，79 次快照 / 6 fields, 79 snapshots | 226 ms | 114 ms |
| 12 个文本框，151 次快照 / 12 fields, 151 snapshots | 654 ms | 258 ms |
| 上一行累计写入 / Bytes written for the 12 fields | 14.32 MB | 7.55 MB |
| 120 次模拟短命令 / 120 synthetic short calls | 3823 ms | 2325 ms |
| 其中模拟执行 / Simulated execution | 1504 ms | 1500 ms |
| 调用内其他时间 / Other time within calls | 2311 ms | 822 ms |
| 调用间隔 / Caller gaps | 3.52 ms | 3.31 ms |
| 明确用户等待 / Explicit user wait | 0 ms | 0 ms |
| 5 次待决请求，完成到取回中位 / 5 pending requests, median time from completion to retrieval | 62 ms | 3 ms |
| 5 次待决请求，完整回执读取 / Full receipt reads | 35 | 15 |

120 次短命令的进程 CPU 周期约增加 2%。未证明普遍降低 CPU 消耗。仿真过渡标记只维持 150 ms 时，原短计划在 100 ms 就排入下一步，本轮会停下。真正目标在 750 ms 出现的独立样本在 1000 ms 才推进一次。

The process used about 2% more CPU cycles across the 120 short calls. These results do not establish general CPU savings. A simulated marker visible for 150 ms previously advanced the plan at 100 ms. It now stops. In a separate case a final marker appearing at 750 ms advanced the plan once at 1000 ms.

从源码根目录、在项目 Python 环境中运行。真实时钟对照先预热一对，取后三对中位数。

Run from the source root in the project Python environment. For the real-clock comparison discard the first warm-up pair and take the median of the other three.

```powershell
python -B -m pytest -p no:cacheprovider -q -s tests/test_execution_review_handoff.py tests/test_form_batch_readback.py tests/test_application_form_scenario.py tests/test_instant_receipt_wait.py
python -B scripts/benchmark_instant_receipts.py
python -B scripts/benchmark_instant_receipts.py --memory --short-count 120
python -B -m pytest -p no:cacheprovider -q -s tests/test_form_batch_throughput.py tests/test_form_result_wait.py tests/test_form_enablement.py tests/test_grounding_result_condition.py tests/test_task_plan_transition_timing.py tests/test_execution_command_snapshot.py
$t = 'tests/test_grounding_execution_observation.py'
$env:AGENT_GUI_GROUNDING_REAL_CLOCK = '1'
python -B -m pytest -p no:cacheprovider -s -q $t $t $t $t -k test_grounding_wait_comparison
python -B -m pytest -p no:cacheprovider -q tests/test_form_batch_client.py tests/test_form_workflow_client.py tests/test_file_dialog_return.py tests/test_execution_client_timing.py tests/test_agent_click_observation_mode.py
```

## Windows 来宾模拟网申 / Windows guest application form · 2026-12-24

同一 Windows 11 来宾、QEMU 软件模拟、无外部网络。每组均使用全新的 Edge 资料目录和本机模拟页。每次只有一个 `agent_current` 输入会话，测试调用方从 Runtime 原图按已知色块定位，不调用在线模型。三项文字均逐项核对，另测延迟启用的自定义下拉框、单选和系统文件选择框。只读取虚构文件名，没有上传或提交。页面事件独立计分。

The same Windows 11 guest ran under QEMU software emulation with no external network. Each run used a fresh Edge profile, a loopback fixture and one `agent_current` session. The test caller located known colors in original Runtime screenshots. No online model was involved. The page independently scored three text fields, a delayed custom dropdown, a radio option and a file chosen through the Windows picker. The fixture only read the synthetic filename. It could neither upload nor submit.

| 同为三字段批量回读 / Same three-field batch with readback | 0.1.13 · `b8ab4a2` | 开发版 / Development |
| --- | ---: | ---: |
| 选窗到附件核验 / Window selection through attachment check | 119.423 s | 116.583 s |
| 其中客户端往返 / Within client calls | 113.933 s | 109.433 s |
| 其余调用方时间 / Other caller time | 5.490 s | 7.150 s |
| 文字组往返 / Text group round trips | 57.048 s | 53.242 s |
| 外层命令 / ExecutionClient commands | 25 | 25 |
| 内部 MCP 调用，含状态查询 / MCP calls including status | 155 | 57 |
| 下拉实际加载时间 / Observed dropdown loading | 2.708 s | 2.724 s |
| 提前点击 / Premature clicks | 0 | 0 |
| 页面核验 / Correct page outcomes | 6/6 | 6/6 |
| 另计客户端启动 / Separate client startup | 43.689 s | 38.179 s |
| 另计 Edge 启动 / Separate Edge startup | 14.012 s | 13.472 s |
| 另计客户端退出 / Separate client shutdown | 9.962 s | 16.411 s |

0.1.13 使用原标签源码，调用方显式核实返回的父窗。开发版使用 `run_grounded`、`FileDialogReturn`，仅选择已加载的选项和单选时使用 `local_transition`。两版在系统选择框关闭后均收到 `unavailable`，均只派发一次 Enter，并在原窗口新图上验证附件。无人工等待。每组仅一轮，缓存、模拟负载、启动顺序均可影响用时。该样本不衡量自由视觉识别准确率、对话压缩、真人思考或真实网站速度。

The release used the original tag with explicit caller-side parent verification. Development used `run_grounded` and `FileDialogReturn`, opting into `local_transition` only for the loaded option and radio. Both reported `unavailable` after the picker closed. Each sent Enter once and confirmed the attachment on a fresh parent image. No human pause was introduced. With one run per path, cache state, emulation load and order can affect times. These figures do not measure general visual accuracy, context compaction, human deliberation or live-site speed.

### 逐项输入对照 / Individual text entry

逐项路径用最新原图定位每个可见文本框，通过页面的逐项标记核实填入结果。它和 Tab 分组回读的执行路径不同。相同版本之间只比较同一路径。以下计时仅列完成的运行。

Each individual entry used a current original screenshot to locate a visible text box and checked the page indicator for the expected value. Tab grouping also performs focus and value checks inside the Runtime. Compare releases within the same path. The timings below are for completed runs.

| 逐项输入 / Individual entry | 0.1.13 · `b8ab4a2` | 开发版 / Development |
| --- | ---: | ---: |
| 完成轮数 / Completed attempts | 1/2 | 1/1 |
| 选窗到附件核验 / Selection through verification | 102.667 s | 69.167 s |
| 其中客户端往返 / Within client calls | 95.282 s | 61.138 s |
| 其余调用方时间 / Other caller time | 7.385 s | 8.029 s |
| 外层命令 / ExecutionClient commands | 27 | 26 |
| 内部 MCP 调用 / MCP calls | 89 | 44 |
| 加载时长，提前点击 / Load duration, premature clicks | 2.753 s, 0 | 2.718 s, 0 |
| 完成轮页面核验 / Outcomes in completed run | 6/6 | 6/6 |
| 另计客户端启动、Edge 启动、客户端退出 / Separate client startup, Edge startup, client shutdown | 62.402 / 16.766 / 16.550 s | 43.112 / 12.612 / 16.077 s |

0.1.13 逐项首轮在 28.916 秒停下（7 条外层命令、7 次 MCP 调用）。首字段收到点击，未见输入事件，四次只读补图未确认目标值。其余字段没有尝试。换全新表单复测后完成，原因未确认。两轮正式对照前的脚本调试分别因文件框边界和文字回执层级错误中断，均未列入上表。

The first individual 0.1.13 run stopped at 28.916 s after seven commands and seven MCP calls. The first box received a click but the fixture did not record an input event. Four additional read-only captures did not confirm the expected value. The other fields were unattempted. A fresh fixture passed on retest. The cause remains unconfirmed. Two earlier harness checks stopped on a picker geometry mismatch and an incorrect text receipt path. Both are excluded from the tables.

逐项完成轮节省 33.500 秒，其中选窗与首次截图相差 8.107 秒，打开下拉和等待选项相差 10.367 秒。这两项受冷启动、缓存和虚拟机负载影响。批量完成轮只相差 2.840 秒。这里能直接观察到的是重复查询减少，不能把这些时间差全部归给等待策略，也未测真实会话中的模型和用户间隔。

The individual runs differed by 33.500 s. Window selection and initial capture accounted for 8.107 s of the difference, and opening the menu and waiting for options accounted for 10.367 s. Cold starts, caching and VM load can affect both stages. The batch runs differed by only 2.840 s. Repeated queries decreased, but the timing differences cannot be attributed solely to the wait policy or used to estimate real conversation gaps.

## 2026-12-24 默认策略实测 / Automatic routing in the Windows guest

本轮使用同一台 Windows 11 虚拟机，先跑 `instant-v0.1.13`（`b8ab4a2e`），再跑开发源码。每版各开一个 `agent_current` 会话，四个本地网页分别使用新 Edge 资料目录。所有输入均由 Runtime 执行。两版请求均省略等待模式、文本导航方式和分组。测试程序用合成页面颜色或已核实的原生控件位置回答原图定位请求，用独立页面事件和实际控件状态核验。没有真实申请、文件上传到外网、模型调用或用户等待。

The same Windows 11 VM ran `instant-v0.1.13` (`b8ab4a2e`) first, then the development source. Each build used one `agent_current` session and a fresh Edge profile for each of four local pages. Runtime dispatched all input. Neither build received timing, navigation or grouping hints. The harness answered grounding requests from original frames using fixture colours or checked native control geometry. Page events and application state provided independent checks. No real applications for employment, external uploads, model calls or user waits were involved.

| 场景 / Scenario | 0.1.13 (s) | Dev (s) | 外层调用 / Commands | MCP 请求 / Requests | 核验 / Checks |
| --- | ---: | ---: | ---: | ---: | --- |
| 模拟申请 / Form | 183.411 | 139.388 | 29 → 22 | 188 → 45 | 两版 7/7，未提交 / Both 7/7, no submit |
| 复选框 / Checkbox | 15.352 | 14.942 | 5 → 5 | 14 → 8 | 仅切换一次 / One toggle |
| 延迟加载 / Delayed result | 41.670 | 29.060 | 9 → 8 | 26 → 14 | 可用后才点 / Click after ready |
| 选项闪现 / Transient option | 15.519 | 16.431 | 6 → 6 | 15 → 9 | 消失后未点 / No click after disappearance |
| 记事本文件菜单 / Notepad File menu | 14.371 | 12.285 | 4 → 4 | 13 → 7 | 菜单项可见 / Menu items visible |
| 资源管理器 / File Explorer | 14.639 | 11.241 | 4 → 4 | 14 → 7 | 选中指定文件夹 / Correct folder selected |
| 计算器 / Calculator | 12.050 | 12.008 | 4 → 4 | 15 → 7 | 导航选项可见 / Navigation items visible |
| **合计 / Total** | **297.012** | **235.355** | **61 → 53** | **285 → 97** | **7/7 → 7/7** |

从调用选窗到运行最后一项核验计时，包含调用方读图、等待和实际核验。外层命令往返共 280.615 → 219.823 秒，命令之外共 16.397 → 15.532 秒。单列的会话启动为 71.874 → 29.942 秒，打开应用和准备测试窗口合计 151.709 → 128.212 秒，会话退出为 9.947 → 13.957 秒。未把这些时间计入表中。执行环境为 QEMU TCG 软件模拟，缓存状态、虚拟机和宿主负载不恒定。首轮每种组合只有一次。首轮闪现页的脚本会专门补图检查消失，不能单凭这项断言系统会自主拒绝所有闪现按钮。

Timing starts at window selection and ends at the final check, including observation, waits and verification. Outer command round trips took 280.615 → 219.823 s, with 16.397 → 15.532 s outside those calls. The table excludes session startup (71.874 → 29.942 s), app and fixture preparation (151.709 → 128.212 s) and session shutdown (9.947 → 13.957 s). QEMU TCG software emulation, cache state and host load affect these single runs. In this first pass the transient case explicitly checked that the control disappeared. It cannot establish automatic rejection of every transient control.

表单三项文本均逐项回读通过。视觉定位 3 → 1 次，文本阶段命令往返 108.176 → 78.729 秒。第一字段内部用时从 44.729 增至 51.183 秒，后两项由 26.821、30.084 降到 13.258、12.585 秒，其中相邻控件预检占 7.637 和 6.891 秒。两版打开文件后都报告子窗口观察不可用。新版在原回执中返回了原父窗的新截图，并用这张截图检查了 `trial.txt`。附件阶段 8 → 5 条命令。首轮复选框没有记到提前返回，不能把该页的微小差异归给自动观察。

All three text values passed individual readback. Visual localizations fell from three to one and text command time from 108.176 to 78.729 s. The first field rose from 44.729 to 51.183 s. Fields two and three fell from 26.821 and 30.084 to 13.258 and 12.585 s, including 7.637 and 6.891 s of adjacency checks. Both builds lost the dialog observation on file open. The development build returned a fresh parent image on that same receipt for verification of `trial.txt`, reducing the attachment phase from eight commands to five. The initial checkbox run recorded no early return, so its small difference cannot be attributed to adaptive timing.

**复测范围。** 反向顺序补测在来宾关闭时中断。该轮不计入上表。来宾重启后提示测试账户已锁定，未继续尝试登录。标准 Windows 复选框提前返回和暂时禁用后再启用的同策略比较没有完成。自动切换分支已有离线正反用例，本轮实机只能确认保守回退。完整七项测完后额外修正了诊断计时精度和窄版客户端丢失只读状态 ID 时的取消处理，七项使用的是常规客户端。

**Retest scope.** The guest shut down during the reverse-order comparison. That run is excluded from the table. Windows reported a locked test account on restart, so login attempts stopped. The standard Windows checkbox and the comparison involving a temporarily disabled option remain unverified in the VM. Offline tests cover the early toggle path and its rejection cases. The VM confirmed the conservative fallback. After the seven scenarios, follow-up changes improved timing precision and cancellation on a missing read-only status ID in the narrow adapter. The seven scenarios used the general client.

## 2026-12-24 首次 UIA 查询与控件树 / First UIA query and control traversal

本轮分别对照正式版 0.1.13、改动前的开发源码和本次优化后源码。三版使用同一台断网的 Windows 11 来宾、同一套虚构表单数据和同一套调用规则。软件模拟 CPU，绝对时间不代表物理 Windows 电脑。每版单接入点，调用端按当次原图和测试控件几何回答定位，核对独立页面事件或控件状态。没有真实申请、提交、模型请求或人工等待。网页检查要求连续两帧出现相同可用目标后再走原图定位。这是调用方检查，不能据此宣称 Runtime 自己能判定任意页面已加载完毕。

The comparison uses release 0.1.13, the development snapshot immediately before this change, and the updated source. All three ran in the same disconnected Windows 11 VM with software CPU emulation, synthetic data and identical caller rules. Times are specific to that guest. Each build used one active session. The caller answered visual requests from the current original frame using fixture colours or checked control geometry. Independent page events or application state determined correctness. There were no real applications, submissions, model requests or user waits. The web harness required the same enabled target in two observations before fresh grounding. Those checks do not establish automatic page readiness for arbitrary sites.

### 模拟表单分解 / Form breakdown

| 秒 / Seconds | 0.1.13 | 优化前 / Before | 优化后 / After |
|---|---:|---:|---:|
| 选窗与首图 / Bind and initial capture | 6.493 | 8.602 | 9.185 |
| 三字段命令往返 / Text commands | 96.788 | 65.007 | 44.839 |
| ↳ 首字段内部 / First field | 39.778 | 40.424 | 20.935 |
| ↳ 第二字段内部 / Second field | 23.938 | 10.624 | 11.357 |
| ↳ 第三字段内部 / Third field | 26.935 | 11.960 | 10.343 |
| 展开地区、选择与单选 / Region menu, choice and radio | 26.184 | 21.384 | 25.105 |
| 文件按钮与附件核验 / File button and attachment | 24.959 | 21.333 | 27.364 |
| 命令往返合计 / Command round trips | 154.424 | 116.326 | 106.493 |
| 调用间隔 / Between calls | 3.505 | 3.034 | 9.046 |
| 其他边界时间 / Remaining boundary time | 0.592 | 0.722 | 2.306 |
| 全流程 / End to end | 158.521 | 120.082 | 117.845 |

三版均通过 7/7。字段耗时内含在文本阶段中。新版首次命中点查询用时 0.286 秒，定位窗口根节点 0.136 秒，扫描 38 个控件核对标签 3.086 秒。两次相邻字段预检合计从 11.700 秒降至 7.756 秒。首次点击前后仍重新检查窗口身份、可写性和控件身份，跨帧不保存可点击对象。名称、类型、可见性或原生句柄无法读取时，不允许据此证明唯一命中。

Each build passed seven form checks. Field durations are nested within the text phase. The updated first field spent 0.286 s on the point hit, 0.136 s locating the window root, and 3.086 s scanning 38 nodes for the label. Two adjacent-field preflights fell from 11.700 to 7.756 s combined. Window, writability and identity checks remain live. No clickable objects are reused across frames. Missing provider evidence for the name, type, visibility or native handle cannot establish a unique match.

### 隔离 UIA 只读对照 / Isolated UIA comparison

保持同一个 Edge 窗口和页面不动。优化前、新版、0.1.13 依次在独立进程调用各自的生产扫描函数，使用相同标签归一化和别名检查。以下仅计 `_scan_controls`，不含模块加载、取得窗口根节点、点击或回读。每次都完整遍历 39 个节点。首次是该进程第一次扫描，页面和操作系统可能已有缓存。每版四次结果均为 1、1、1、0，页面只报告了一次初始化事件。

One fixed Edge window was queried in separate processes in the order previous, updated, 0.1.13. Each called its production scanner with identical label normalization and alias checks. Timings cover only `_scan_controls`, excluding imports, root lookup, clicks and readback. Each traversal covered all 39 nodes. The first scan was process-local. OS and page caches could be warm. Each build returned 1, 1, 1 and 0 matches. The page reported one initialization event.

| 扫描秒数 / Scan seconds | 0.1.13 | 优化前 / Before | 优化后 / After |
|---|---:|---:|---:|
| First name | 5.552 | 5.112 | 1.493 |
| Last name | 5.316 | 4.846 | 1.558 |
| City | 5.464 | 4.064 | 1.711 |
| 不存在的字段 / Absent field | 5.301 | 3.702 | 1.524 |
| **合计 / Total** | **21.633** | **17.724** | **6.286** |

另在 174 个后代的合成控件树上，父节点查询从 1,924 次降到 206 次，子数组读取仍为 175 次。每条复用的虚拟父边仍检查进程、原生根、运行时 ID 和元素身份，退出子树时再次核对祖先。仅延迟创建具体控件包装器，不缓存可写状态。

On a separate synthetic tree with 174 descendants, parent lookups fell from 1,924 to 206. Child-array reads remained at 175. Reused virtual edges still require process, native root, runtime ID and element checks. Ancestors are revalidated on subtree exit. Control-specific wrappers are created lazily and writable state is read live.

### 首轮跨应用结果 / Cross-application run

按新版、优化前、0.1.13 的顺序运行。每个场景每版一次，单位为秒，选窗到最后检查，含调用端间隔，应用启动和会话准备另计。命令和 MCP 次数按表头从左到右列出。三版在这八项均通过，原生复选框单列。新版首轮同时有宿主机离线回归在运行，启动、截图、进程调度和缓存状态可能影响比较。

Execution order was updated, previous, then 0.1.13. Timings cover window selection through the last task check, including caller gaps. Session startup and app launch are separate. Counts follow the table columns. Each build passed these eight scenarios once. Native checkbox results are reported separately. Concurrent host regression tests during the initial updated run, process scheduling, screenshots and cache state may influence timings.

| 场景 / Scenario | 0.1.13 | 优化前 / Before | 优化后 / After | 命令 / Commands | MCP |
|---|---:|---:|---:|---|---|
| 模拟申请 / Synthetic application | 158.521 | 120.082 | 117.845 | 29 → 23 → 23 | 188 → 44 → 43 |
| 网页复选框 / Web checkbox | 13.448 | 11.823 | 12.340 | 5 → 5 → 5 | 14 → 8 → 8 |
| 选项闪现 / Transient option | 24.146 | 19.760 | 21.827 | 10 → 10 → 10 | 20 → 13 → 13 |
| 慢加载 / Delayed result | 30.049 | 23.760 | 36.722 | 10 → 9 → 10 | 28 → 15 → 16 |
| 临时禁用 / Temporarily disabled | 30.262 | 25.450 | 27.199 | 9 → 9 → 9 | 28 → 15 → 15 |
| 记事本 / Notepad | 13.634 | 10.862 | 10.255 | 4 → 4 → 4 | 13 → 7 → 7 |
| 资源管理器 / File Explorer | 12.857 | 11.241 | 12.766 | 4 → 4 → 4 | 13 → 7 → 7 |
| 计算器 / Calculator | 13.335 | 11.187 | 11.684 | 4 → 4 → 4 | 13 → 7 → 7 |
| **合计 / Total** | **296.252** | **234.165** | **250.638** | **75 → 68 → 69** | **317 → 116 → 116** |
| 命令往返 / Round trips | 282.522 | 221.324 | 228.278 | | |
| 调用间隔 / Between calls | 6.444 | 5.814 | 12.768 | | |
| 其他边界时间 / Other boundary time | 7.286 | 7.027 | 9.592 | | |
| 另计会话就绪 / Session startup, excluded | 53.199 | 44.040 | 43.202 | | |
| 另计应用启动 / App launches, excluded | 134.503 | 137.536 | 156.162 | | |

各命令自报的 `command_wall_ms` 累加分别为 29.271、27.729、38.579 秒。它包含在调用往返里，异步任务跨多次命令，不能作为完整执行器耗时。其他边界时间是扣除往返和可观测间隔后的余额，未归因到模型或用户。两版开发源码的延迟页交换顺序复测为 20.364 → 19.701 秒，仍分别用 9 和 10 条命令。两轮均为页面就绪后才点击。首轮慢了 12.962 秒的差异未重复出现，现有样本不足以断言总体提速。网页复选框只切换了一次，新版点击前探测超时，保留了完整等待。

Summed `command_wall_ms` values were 29.271, 27.729 and 38.579 s. These are nested in round trips. Asynchronous work spans multiple commands, so those sums do not measure the entire executor. Remaining boundary time is unclassified. With build order reversed on the delayed page, the previous and updated builds took 20.364 and 19.701 s, using nine and ten commands respectively. Both rounds clicked only after readiness. The first round's 12.962 s slowdown did not recur. These samples do not establish a general speedup. The web checkbox changed once. The updated probe timed out and retained the full wait.

### 原生复选框与总计 / Native checkbox and combined results

原生测试使用临时 Win32 标准复选框，每版新开一个 Runtime 会话，先后操作两个不同的空白窗口。首次用时包含该会话第一次选窗、定位、点击和状态回读。第二次复用同一会话，不复用窗口。三版各两次均有一次 `BN_CLICKED` 通知，`BM_GETCHECK` 从 0 变为 1。新版两次点击前 UIA 工作线程的结果都未在 120 毫秒预算内返回，实际等待约 139 和 137 毫秒，两次均保留完整两秒观察。事后独立读取能识别复选框，不代表实际点击时已触发提前返回。

Each build used a fresh Runtime session with two different Win32 checkbox windows. The first measurement included the session's first window binding, grounding, click and readback. Each of six trials emitted exactly one `BN_CLICKED` notification and changed `BM_GETCHECK` from zero to one. The updated probes missed their 120 ms budget both times. Actual waits were about 139 and 137 ms and both clicks retained the full two-second observation. Subsequent independent reads recognized the controls but do not demonstrate early return.

| 秒 / Seconds | 0.1.13 | 优化前 / Before | 优化后 / After | 命令 / Commands | MCP |
|---|---:|---:|---:|---|---|
| 原生首次 / Native first | 37.556 | 35.034 | 27.723 | 4 → 4 → 4 | 51 → 9 → 8 |
| 原生第二次 / Native second | 8.011 | 7.217 | 7.841 | 4 → 4 → 4 | 14 → 6 → 7 |
| **十项相加 / Sum of ten scenarios** | **341.819** | **276.416** | **286.202** | **83 → 76 → 77** | **382 → 131 → 131** |
| 命令往返 / Round trips | 324.592 | 260.319 | 260.651 | | |
| 调用间隔 / Between calls | 9.334 | 8.532 | 15.395 | | |
| 其他边界时间 / Other boundary time | 7.893 | 7.565 | 10.156 | | |

十项为首轮八项加独立补测两项，不含换序复测。新版比正式版快 16.3%，比本轮改动前慢 3.5%。后者增加 9.786 秒，其中命令往返多 0.332 秒，调用间隔多 6.863 秒，边界余额多 2.591 秒。三版均为十项场景检查通过，不据此推断通用准确率。十项的 `command_wall_ms` 合计依次为 34.147、31.598 和 43.091 秒。调用端与虚拟机的负载差异未隔离。

The total combines eight initial cases and two separate native trials, excluding the reversed-order repeat. The updated source took 16.3% less time than the release and 3.5% more than the preceding snapshot. Of the 9.786 s increase, 0.332 s came from round trips, 6.863 s from caller gaps and 2.591 s from residual boundary time. All ten scenario checks passed per build. This small set cannot establish general accuracy. Summed `command_wall_ms` was 34.147, 31.598 and 43.091 s respectively. Caller and guest load were not isolated.

**失败记录与限制 / Failed attempts and limits**

- `c1f69cdf` 首轮每版两次原生测试均在命令前失败。虚拟环境的启动器 PID 与实际建窗进程不同。改为验证启动器与子进程关系、脚本和唯一窗口身份。
- `b11fd257` 五次原生操作未改变状态，另一次未取得前台。测试程序用整窗原点替代客户区原点，候选点 (65, 124) 落在控件矩形 (48, 72)–(298, 114) 外。修正后按 Runtime 截图面重新计算并验证 (56, 93) 落在该按钮内。未改执行代码或重放原动作。此轮的只读对照和换序慢加载结果单独保留。
- `ec3c8cbc` 新版两项通过。优化前开发版在边界检查后中断，无最终回执，原因未证实。虚拟机重启后，`e8b7842e` 用独立新窗口补测本轮优化前的开发版与 0.1.13。两轮仅运行清单不同。首次用时有跨启动差异。
- 离线回归 1,995 项通过，另一次复审后相关检查 775 项通过，两组有重叠。两条警告来自 websockets 的弃用接口。

The initial six native launches failed before dispatch because the virtual environment launcher and the window process had different PIDs. The next attempt had five unverified actions and one foreground setup failure. The harness had used the outer window origin instead of the client surface. The old target (65, 124) missed the control. The updated target (56, 93) was checked against the actual button before dispatch. The Runtime sources were unchanged and the original actions were not replayed. The updated build completed both native trials in `ec3c8cbc`. The previous build's next trial was interrupted with no final receipt. The cause remains unconfirmed. The other two builds were retested in fresh windows after a guest restart in `e8b7842e`. Only the run list changed. Startup conditions may differ. Offline results were 1,995 regression passes and 775 overlapping post-review passes with two websockets deprecation warnings in the larger run.
