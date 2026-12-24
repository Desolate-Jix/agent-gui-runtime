# 功能记忆 API

Runtime 0.1.13 支持从普通点击和任务计划学习固定操作，供 Agent 跨对话查找、试运行和复用。下文说明如何显式选择修订、编排固定步骤、检查原图和试运行。日常自动学习、安装方式和当前验证记录见[版本说明](../releases/FUNCTION_LEARNING_0113.md#中文)。历史 Excel 测试的布局和数据范围见 [Excel 实机实验报告](../verification/FUNCTION_MEMORY_EXCEL_LIVE_20261112.md)和[跨数据图表报告](../verification/FUNCTION_MEMORY_CHART_CAPABILITIES_20261112.md)。

## 功能边界：先准备，再复用，再核验

`function_memory.v2` 面向固定的软件功能。例如创建折线图时，主 Agent 先决定选哪些数据并选中本次范围；记忆只完成“插入 → 折线图菜单 → 标准二维折线图”。最后主 Agent 读取原后图，核对本次数据源、系列、分类和图表类型。

数据选区和业务判断不因录过一次就变成固定规则。模板应覆盖稳定的菜单/控件及必要上下文，不以训练表格的数据值或某张成品图表的像素作为目标身份。`v1` 原定义和已保存修订保持兼容，不自动被解释为这个新边界。

当前开发计划和真实验收进度见 [功能记忆计划](FUNCTION_MEMORY_CAPABILITIES_PLAN_20261112.md)。下例是接口用法，不包含具体模板资产；本地同一修订已在三种数据选区上验证，范围和限制见上述报告。

```python
# candidates 来自本会话实际成功操作的 propose_step 返回值。
# 这里只保留固定菜单动作，不包含 Agent 选择本次数据的操作。
definition = {
    "schema_version": "function_memory.v2",
    "memory_id": "excel-insert-line-chart-from-selection",
    "title": "从当前选区插入标准二维折线图",
    "application": candidates[0]["application"],
    "parameters": {},
    "function_contract": {
        "function_id": "excel.insert_line_chart_from_selection",
        "agent_prepares": ["根据任务选好本次数据及标题", "已决定使用标准二维折线图"],
        "preparation": {"selection_summary": {"type": "string", "required": True}},
        "completion_scope": "fixed_ui_sequence",
        "return_to_agent": {
            "verification_required": True,
            "checklist": ["数据源范围与标题", "系列和分类", "图表种类符合本次任务"]
        }
    },
    "plan": {
        "schema_version": "task_plan.v3",
        "title": "插入标准二维折线图",
        "goal": "固定图表插入操作完成，图表界面的完成条件成立。",
        "steps": [candidate["step"] for candidate in candidates],
        "completion": {
            "step_id": candidates[-1]["step"]["step_id"],
            "verification": candidates[-1]["step"]["verification"]
        }
    }
}

# 先 save / review；revision 为返回的真实修订。
compiled = instant_memory(request={
    "action": "compile", "memory_id": definition["memory_id"],
    "revision_sha256": revision, "inputs": {}, "mode": "trial",
    "prepared_context": {"selection_summary": "已选本次工作表的产品与月销售额，包含标题"}
})
instant_run(request_id="chart-trial-001", command=compiled["start_command"])
```

`function_contract` 是定义的一部分，编辑会产生新修订；`prepared_context` 是本次调用信息，改变数据不需重录固定菜单，也不需改记忆修订。每次依然先准备当前数据，再编译和运行；准备说明只记录 Agent 声明，不能证明选区正确。`inputs` 继续只绑定固定流程需要的动作参数，两者不混用。

编译返回 `invocation_contract`，其 `preparation_verified:false` 表明准备说明没有被 Runtime 核验。实际运行中的 `function_outcome` 单独报告固定流程状态；只有真实完成才可标为 `fixed_ui_sequence_completed`，业务核验仍为 `business_verification.required:true`、`status:"not_performed_by_runtime"`，责任方为 Agent。失败、取消、待审核及原输入未知不能因此转成成功。Agent 读取同次运行的原回执/后图完成业务核验，再决定下一个功能。

`prepare` 和 `compile` 遵循相同规则。`v1` 使用原绑定，省略 `prepared_context`。`v2` 按 `preparation` 的类型提供本次必填字段。没有必填字段时可省略 `prepared_context` 或传 `{}`，两者都在 `function_memory_binding.v2` 中冻结为空对象。校验拒绝时查看 `error.code`、`error.field` 和 `error.missing_fields`，本次调用未派发输入。

执行 `prepare` 的结果时将 `start_call` 原样提交。请求里的 `function_invocation_sha256` 将本次应用、业务目标和检查项绑定到冻结计划。若记录缺失或与原绑定不符，可继续查看原输入事实，不能据此启用修订。已启用较新的修订时，旧的试运行回执不能将其回退。试运行启用认证的是固定 UI 功能的原回执和完成条件，不保证未来任意数据的业务结果正确。

## 支持范围

- 一条记忆编译为同一目标窗口内的显式线性 `task_plan.v3`。运行绑定窗口句柄、进程及其出生身份；点击支持管理器确认属于该窗口的前台弹出菜单，仍核对当前点位和遮挡。没有自动跨窗口、独立模态窗口迁移或分支编排；键盘和输入序列不因此放宽前台要求。
- 模板面向相同显示比例与受支持布局。窗口大小可以改变：固定按钮及其参照需要在当前截图中唯一命中。核验局部结果时，当前整窗截图须与当前窗口尺寸一致；若和示范时尺寸不同，搜索区每轴最多扩展一个模板宽或高。重复匹配、控件折叠或 DPI 改变导致无可靠命中时，交回 Agent 查看。
- `target_memory` 点击使用当前截图中的模板和上下文锚点，不重放旧屏幕坐标。带 `target_memory` 的 `input_sequence` 仍走 **legacy 输入流程**，保留 UIA 焦点／字段值核对等既有要求；字段不可读或只完成部分输入时不能据图像相似直接宣称成功。
- 最终完整字段读回只对 CRLF／LF 换行编码做等价比较；空格、空行、末尾换行、孤立 CR 和实际文字不能忽略。`input_check.comparison` 记录比较策略、原期望／实际摘要与换行编码位置，原 `field_reads` 的值摘要、长度和选择偏移保持不变。插入选区先按原偏移拼出完整期望值，再做末次比较；旧的摘要证明和历史失败不会因此被追溯重判。
- 目前不能宣称完整 Excel `create_table` 功能可自动完成：同一功能中的独立创建表格模态窗口迁移尚未实现。对话框关闭、颜色变化或筛选箭头本身也不能证明指定区域已正确建表。

## 准备阶段与原 Main 审核续行

固定功能之前的数据选择仍由 Agent 决定。在 Excel 支持的现场，可向名称框输入 `Monthly!A1:B6` 一次完成切换工作表和选择范围；完成后检查实际选区与功能区入口，不默认假设 Home 已激活。此动作不是永久记忆中的数据内容。

若准备输入需要支持“字段值被拒绝后，原 Main 看图审核，再只续 Enter”，应从开始放入真实的 `task_plan.v3`。例如当前 Agent 路线：

```json
{
  "kind": "task_plan",
  "request": {
    "action": "start",
    "vision_capabilities": {
      "image_transport": "supported",
      "current_vision": "supported"
    },
    "plan": {
      "schema_version": "task_plan.v3",
      "title": "Prepare Excel range",
      "goal": "Select Monthly!A1:B6 for the current task.",
      "inputs": {},
      "steps": [{
        "step_id": "select-range",
        "action": {
          "kind": "input_sequence",
          "field_goal": "Excel Name Box at the left of the formula bar.",
          "text": "Monthly!A1:B6",
          "clear_existing": true,
          "submit_search": true
        },
        "verification": {
          "kind": "agent_judgment",
          "decision_condition": "The Monthly sheet is active and cells A1:B6 are visibly selected."
        }
      }],
      "completion": {
        "step_id": "select-range",
        "verification": {
          "kind": "agent_judgment",
          "decision_condition": "The Monthly sheet is active and cells A1:B6 are visibly selected."
        }
      }
    }
  }
}
```

定位时按原 `pending_grounding` 识图、回传并续接。同一计划若返回 `field_review_packet.v1`，使用实际返回的 `caller_controls.review.request`，依据绑定的原图填写审核结论与理由，再使用返回的 `caller_controls.continue.request`；不自行拼接旧票据，不重输已完成文字。准备计划真正结束、Agent 确认选区后，才编译和运行功能记忆。

公开默认入口已经会为独立 `input_sequence` 选择 visual 路线；只加 `field_evidence_mode:"visual"` 不会创建活跃计划。独立命令的声明性上下文不足以进入原任务字段审核等待；已经失败的命令不能事后补领续行票据。若原图因字段横向滚动只显示部分文字，应保留证据不足，不凭预期内容或“粘贴已派发”审核成功。

上例结构和字段续行边界已离线验证；本轮实机速度表只统计固定图表步骤，不能把此准备计划示例写成已完成整套实机验收。

## 状态和存储

对 `instant_memory.prepare` 返回的绑定调用，`instant_run` 的启动和继续可在同一个等待预算内提供 `plan_review`。仅当 `status="review"`、`image_delivery` 的执行 ID 与 `review_packet.execution_request_id` 相同、图片摘要与 `review_packet.after.sha256` 相符时才可据此审核。使用 `plan_review.caller_controls.review.request` 加上本次 `verdict` 和 `reason`。审核成功后取 `result.caller_controls.continue.request`，为该控制生成新的请求 ID。原始控制回执、当前步骤结果和业务完成是三个独立状态。

`memory_handoff` 仅提供未执行步骤的建议。在原连接核对当前窗口和原始回执后，可按 `cancel_request` 结算原运行。确认两项状态均为 `cancelled`、无 pending、未执行步骤记录明确后，把结算后返回的 `prefix_sha256`、新的 `successor_request_id` 和 `reason` 加到 `successor_fields`。以 `action="start"`、`plan=remaining_plan`、`successor` 和当前所需的 `vision_capabilities` 提交后继计划。不要提前构造摘要，也不要在原步骤上点击一次再恢复执行。

当开关已启用，成功选窗或启动应用的回执可以带有 `function_discovery`。Runtime 会核对原始进程和当前应用。多个应用共用同一 Windows 宿主时，原回执缺少包身份或当前包已变化，返回 `application_unavailable`。需要重新观察窗口，不要用旧回执推断当前应用。

MCP 的 `instant_start`、`instant_status`、`instant_stop` 默认返回精简状态。调用方计划的精简视图省去 `prepare_requests`、`verification_requests`、`verification_results` 三个索引，仍保留步骤历史、当前审核和续行参数。用 `detail="full"` 获取完整状态。核对历史请求时使用原 ID 的 `instant_result`，默认返回完整回执。两种读取方式都不会重新执行操作。

管理工具是 `instant_memory(request={...})`。目录由宿主固定为 `<data_root>/memory-library/function-memory`，图像和模板保存在该宿主的共享记忆库；请求不能指定库路径、会话路径或外部证据文件。

| 状态／模式 | 用途 |
| --- | --- |
| `draft` | `save` 新建不可变修订；编辑已有记忆须提供当前 `parent_revision_sha256`。新修订不会自动继承审核或启用。 |
| `reviewed` + `mode:"trial"` | 明确审核后可编译试运行。MCP `review` 固定记为 `agent / runtime-client`，不能伪写为人工审核。 |
| `enabled` + `mode:"reuse"` | `enable` 认证完成的试运行后，才可编译该启用修订的复用计划。编译自身不执行输入。 |
| `disabled` | 阻止该修订后续编译及新的输入准入，原记录仍可查询；不撤销已经通过准入、已持有执行能力或正在进行的动作。停止这些动作须走原 `task_plan.cancel`／`agent_command_cancel` 并核对真实终态。 |

`enable` 只接受**当前宿主会话**中的真实 `completed` 试运行 ID：全部历史步骤成功、原输入已完成、最终目标有证明，且原命令、回执、截图等会话内证据仍能按哈希核验。运行的冻结计划及参数还必须与该记忆修订的 `trial` 编译结果一致。不能传 `success:true`、自定义审核者或调用方提供的证明代替它。

## 最小调用流程

以下使用 MCP 工具参数记法；变量表示前一次真实返回值。示例框仅说明 `[x,y,width,height]` 结构，必须换成**原尺寸截图**中实际审核过的区域。

```python
# 只读查询；get 可省略 revision_sha256，读取最新修订。
instant_memory(request={"action": "list", "application": "Records.exe"})

# 从当前会话已完成的原操作生成草稿，不执行或重放该操作。
C = instant_memory(request={
    "action": "propose_step", "execution_request_id": "original-click-001",
    "target_bbox": [100, 80, 60, 24],
    "anchor_bbox": [20, 20, 100, 30],
    "after_bbox": [200, 100, 80, 40]
})
```

目标和锚点来自原前图；`after_bbox` 来自原后图。应选择能区分当前界面的稳定上下文锚点，避免将动态参数文字当成模板。目标框和锚点框完全相同时，在该候选落盘前拒绝；部分重叠但不同的框不因此被拒绝，实际组合仍需验证。`application` 可选，提供时必须与原绑定应用一致。原操作仅支持受支持的点击或已完成 `input_sequence`；原截图及回执缺失、篡改、窗口绑定不一致或纹理不足会拒绝生成候选。

创建点击草稿时，可以省略 `anchor_bbox`。Runtime 会对比这次点击的前后原图，从目标附近选择独立、可区分且保持稳定的参照，并把实际像素框返回在 `source.automatic_anchor_bbox`。同样适用于 `propose_demonstration_step`、`propose_sequence` 和 `remember_sequence` 的点击步骤。参照随草稿修订固定，试运行和复用始终核对这处参照与目标的相对位置。如果返回 `function_memory_no_stable_anchor_supply_anchor_bbox`，可以从同一组原图手动指定参照再建草稿。已明确传入的参照继续使用原框。`input_sequence` 和编辑已有修订仍需显式提供参照框。

`C` 返回 `step`、`application`、`parameters` 和原图／模板来源，状态为草稿。省略 `after_bbox` 时返回的 `unresolved_items` 包含 `completion_condition_required`；必须补上适当的结果及最终完成条件，不能把候选生成当成任务成功。

可编辑定义结构如下。保留候选中的真实模板引用及图像摘要；不要填造 ID 或 SHA。

```python
definition = {
    "schema_version": "function_memory.v1",
    "memory_id": "open-record-panel",
    "title": "打开记录面板",
    "application": C["application"],
    "parameters": C["parameters"],
    "plan": {
        "schema_version": "task_plan.v3",
        "title": "打开记录面板",
        "goal": "指定记录面板已显示。",
        "steps": [C["step"]],
        "completion": {
            "step_id": C["step"]["step_id"],
            "verification": C["step"]["verification"]
        }
    }
}

saved = instant_memory(request={"action": "save", "definition": definition})
revision = saved["memory"]["revision_sha256"]
instant_memory(request={"action": "review", "memory_id": "open-record-panel",
    "revision_sha256": revision, "reason": "已审核动作、稳定锚点及最终可观察结果。"})

compiled = instant_memory(request={"action": "compile", "memory_id": "open-record-panel",
    "revision_sha256": revision, "inputs": {}, "mode": "trial"})
# 单独提交返回的完整命令，仍需既有输入授权与当前窗口绑定。
instant_run(request_id="memory-trial-001", command=compiled["start_command"])

# 原 trial 完成及目标得到证明后，使用其真实 run_id。
instant_memory(request={"action": "enable", "memory_id": "open-record-panel",
    "revision_sha256": revision, "validation_run_id": trial_run_id})
reused = instant_memory(request={"action": "compile", "memory_id": "open-record-panel",
    "revision_sha256": revision, "inputs": {}, "mode": "reuse"})
instant_memory(request={"action": "disable", "memory_id": "open-record-panel",
    "revision_sha256": revision})
```

上述 `inputs:{}` 对应无参数点击候选。输入候选通常声明必填 `text`，动作使用 `{"source":"input","name":"text"}`；每次 `compile` 应传本次实际值。每个参数必须声明 `type`（`string`、`boolean` 或 `integer`）与 `required`，可选 `default`。组合多个候选时需整理参数名和唯一 `step_id`，并让 `completion.step_id` 指向最后一步。引用的目标规则绑定动作语义；改变点击意图、点击种类或提交语义后，旧规则可能不再适用，须重新生成和审核。

上述 v1 示例的编译结果自动携带 `function_memory_binding.v1` 的记忆 ID、修订摘要与模式；直接使用完整 `start_command`。普通调用方 `task_plan.v3` 仍不接受裸 `target_memory` 或 `image_check`，自行加绑定字段也不能代替宿主目录的重新编译认证。

## 从一次示范中提取固定菜单

**默认只在本机学习。** 在工作台开启自动学习，选中已获授权的窗口，开始示范。完成多个操作后停止。工作台等输入和录制钩子全部释放，再尝试拆分本次新建且未经编辑的示范。成功时打开首个功能，其余功能按示范顺序列在已保存列表顶部。修改过标题、步骤或选框的草稿继续保留。如有歧义，可回到原时间线编辑。

在同一会话中使用 `instant_memory` 时，先选对应的本地入口。

| 操作 | 参数 | 作用 |
| --- | --- | --- |
| `learn_recording` | `recording_id` | 读取已停止的 `click_kind=auto` 录制，按原始回执顺序检查整段，不接受外部删减或转写。 |
| `learn_actions` | `execution_request_ids` | 按实际顺序提供 Agent 一次完整示范的全部独立单击原请求 ID，包括选数据、误点和返回。逐条检查同会话指令、执行回执、点击和前后截图。 |
| `learn_live` | `events` 及原 `recording_id` 或原 `execution_request_ids`，两个来源互斥 | 单独开启 GPT Live 辅助后，导入已授权观察客户端的完整事件。只对照原图解析分组，不接收外部坐标，不执行输入。 |

### 一次示范如何拆分

目前支持同一窗口、同一排带独立标题的按钮。首步选数据会改变下方数据区。每个功能至少包括一次菜单导航和一次产生结果的点击。相邻截图必须首尾一致，保留的每一步都需要可辨的按钮文字、独立的标题变化和原图验证。仅当误入子菜单后完整回到原图、期间未改变数据区，才排除这段往返。首个 Ctrl+Alt+Tab 和点击窗口顶端返回可单独隔离，需窗口身份、尺寸、物理输入与原画面均吻合。缺帧、换窗、未完成菜单或证据冲突会阻止自动保存。

例如一次示范为选三月、排序、筛选、分析、误进图表、返回、按地区汇总。共十次点击，保存三项可独立调用的功能。

| 功能 | 原点击序号 | 复用菜单 |
| --- | --- | --- |
| 降序排列 | 2、3 | Sort → High first |
| 筛选未结订单 | 4、5 | Filter → Open only |
| 按地区汇总 | 6、9、10 | Analyze → Group totals → By region |

成功返回 `functions[]`，每项含 `status`、`memory_id`、`revision_sha256`、`labels` 和 `step_source_ids`。顶层同名字段只描述第一项。整段另有 `preparation_ids`（例中第 1 步）、`correction_ids`（第 7、8 步）及 `excluded_focus_ids`。原录制、截图和回执仍保留。Agent 示范只把已核对的控件名称写入按钮目标，原任务指令中的月份等信息不会随指令复制到功能卡。新功能返回 `saved_for_trial`，目录状态为 `reviewed`。发生目录冲突或写入异常时，撤回本次新写的目录条目，保留已有修订。

**整段示范优先于自动单击。** `learn_actions` 和同源的 `learn_live` 成功后，Runtime 对照原会话的学习来源和事件 ID，将整段涉及的未启用自动单步归档，包括选数据及已证实撤销的误点。`list`、`discover` 和工作台只展示保留的功能。此后再查原执行 ID，`automatic_learning.status` 可为 `excluded`，原因 `function_memory_menu_member`，表示这一步已由整段示范处理。原始输入回执不变。没有成功导入整段时，不能据此推断单击属于误点。

- 同一程序再次选择数据时，若标题、相邻控件、相对布局与已证实的选区相符，且下方数据区发生变化，就不再另存单步，原因是 `function_memory_variable_preparation`。允许整排平移、值文本变化和圆角抗锯齿差异。这项判断只影响保存，不提供点击坐标，也不授予输入权限。
- 重复导入时，仅有来源 ID 变化、原图与目标框、参照框、结果检查都一致的菜单沿用原修订。仅凭同名不能合并。其他来源、人工修改、已验证或已启用的独立功能不会被清理。已有库不会按标题批量删除旧卡片。
- 首次定位时，相同尺寸且 RGB 像素逐字节一致的小图可以在进程内共用原始 OCR 结果，最多保留 16 块。标题、目标、重复文字、位置和动作后结果仍单独检查。缓存不会写进功能库。

每次用 `discover` 选择符合当前界面的功能。由主 Agent 准备本次数据，按精确修订试运行并独立核对业务结果，通过后才启用。以后可按任务改变调用顺序。图像验证明确时无需逐步确认，结果不确定时查原回执，不重复执行。

### 可选的 GPT Live 辅助

工作台的 GPT Live 辅助开关默认关闭，旧设置不会自动开启。关掉自动学习时也撤销这项选择。两个开关都不会开始录制、启动麦克风或发送画面。外部客户端需要独立授权，发送图片可能产生费用。0.1.14 提供本地导入与校验，未内置云端音视频连接。

当两个完整功能之间疑似又选了一次数据，且与首次选择的控件位置、标题和周围按钮一致时，已勾选的调用方可收到 `live_assistance_required`。返回原来源、编号与前后图摘要 `frames`、给观察端的 `observer_instructions`，不会自动提交截图或保存部分功能。未授权、没有客户端或回答不确定时，保留示范供编辑。即使外部客户端认为可以省略，也不能跳过旁边按钮或更换了工具栏的动作。

已获授权的观察端按原顺序标记每次点击的前后图。保留本轮 `session.started`、逐次 `pointer`／`result`（同一 `step` 和各自原图 `sha`）、提问 `speak`／`spoke`、回答 `session.output_transcript.delta` 及 `session.closed`。提问和回答对应 `current=extract`。用原来源和完整 `events` 调用 `learn_live`，不要根据预期分组自行构造事件。已发生委派、取消、缺帧或摘要不一致均不导入。

示例回答 `Function 2 then 3. Function 5 then 6. Skip 1. Prepare 4.` 表示第 4 步是重新选数据。每个编号仅出现一次。只接受与本机原图证据一致的分组。使用编号的观察结果和本地分组使用相同的修订格式，重复导入同一来源不会新增相同修订。

## 从多条原回执生成草稿

2026-11-16 新增的 `propose_sequence` 仅整理本会话已有的成功操作，不启动录制器、不派发输入、不保存或启用目录修订。调用方选择固定功能的步骤及顺序；准备数据、修正误点等动作应排除在该列表外。每个来源仍经过 `propose_step` 的原图、原回执和输入事实检查。

普通 Agent 在完成任务后，可直接使用 `remember_sequence` 把已核对的固定动作保存为草稿，无需本地脚本、手工拼接定义或启动录制。先用现有 `instant_image(request_id=original_id, view="before")`／`view="after"` 读取这些操作的原尺寸图片，准备框与稳定功能说明；随后调用下例。该入口与 `propose_sequence` 使用同一生成器，再调用现有 `save`，不重放原操作，也不代替审核、试运行、启用和当前业务结果核验。

```python
saved = instant_memory(request={
    "action": "remember_sequence",
    "memory_id": "excel-enable-filters-on-selection",
    "title": "为当前选区启用筛选",
    "goal": "为 Agent 已准备的选区启用筛选。",
    "function_contract": function_contract,  # 使用上文 v2 合同
    "steps": [{
        "execution_request_id": original_id,
        "step_id": "enable-filters",
        "label": "启用筛选",
        "target_bbox": target_box,
        "anchor_bbox": anchor_box,
        "after_bbox": after_box,
        "result_instruction": "检查本次选区的表头是否显示筛选箭头，表头位置由当前任务数据决定。"
    }]
})
binding = {"memory_id": saved["memory"]["memory_id"],
           "revision_sha256": saved["memory"]["revision_sha256"]}
# 可按精确修订读取；即使原会话结束，已归档的图像仍支持工作台查看和编辑。
instant_memory(request={"action": "get", **binding})
```

返回的 `status` 为 `saved`，`memory` 是目录真实保存项，包含精确修订与状态；同时保留 `definition`、`sources`、`graph`、`candidates`、`unresolved_items`。首次保存为 `draft`，`input_executed:false`，`task_effect_verified:null`。相同内容重试复用同一修订，不重置既有审核／启用状态、不把旧修订重新指向最新；`review_required` 反映返回修订是否尚无审核。修改已有内容必须提供当前 `parent_revision_sha256`，否则拒绝覆盖。全部原来源、框边界、参数绑定及应用／窗口一致性先经过校验，失败不会发布部分目录定义；所有文件仍由宿主选择和核验，请求不能传入来源路径、成功标志或审核身份。

`sources[].execution_timing` 在原 `local_direct_step_v1` 确实记载有效带时区时间戳时返回 `scope:"original_local_invocation"` 及原始 `started_at`／`finished_at`；二者都有且时间顺序成立时计算 `elapsed_seconds`。异步操作读取原终态中的同一调用记录。没有可靠记录的字段保持缺失，不用文件修改时间、候选生成耗时或调用方等待补造。该区间仅表示原本地调用，不能当作整项任务总耗时、模型推理、调用方空档或有记录的用户等待。

每行可选 `label` 只修改展示名称，不改变原动作目标。结果随选区、表格布局或业务数据移动时，提供 `result_instruction` 明确要求原 Agent 检查本次截图的结果；该字段仅接受带 `after_bbox` 原证据的点击步骤。示范后图保存至 `presentation.step_evidence` 供查看和编辑，该步执行条件变为 `agent_judgment` + `review_policy:"always_main"`；末步的整体完成条件使用同一语义条件。示范区域不能代替本次审核，即使本次图片恰好与示范完全相同也不自动判定完成。该规则与工作台保存使用同一实现，调用方无需手工修补定义。

```python
draft = instant_memory(request={
    "action": "propose_sequence",
    "memory_id": "excel-insert-line-chart-from-selection",
    "title": "从当前选区插入标准二维折线图",
    "goal": "固定菜单操作完成，图表界面完成条件成立。",
    "function_contract": function_contract,  # 使用上文 v2 合同
    "steps": [
        {"execution_request_id": original_id,
         "step_id": step_id,
         "target_bbox": target_box, "anchor_bbox": anchor_box,
         "after_bbox": after_box}
        for original_id, step_id, target_box, anchor_box, after_box in reviewed_sources
    ]
})
saved = instant_memory(request={"action": "save", "definition": draft["definition"]})
```

两种入口的 `reviewed_sources` ID 和框都必须来自本会话真实原操作；这里没有给出可直接运行的示例资产。所有来源的应用元数据须与现有后端要求一样精确一致，窗口句柄、PID 和进程出生时间也须一致；跨应用、跨窗口或同 HWND 的不同进程不能组合。重复原 ID、重复 `step_id` 拒绝。省略 `step_id` 时按列表顺序生成 `step-1`、`step-2` 等，没有新增固定步数上限，现有请求大小限制仍适用。每行都支持上述可选 `label`、`result_instruction`；`propose_sequence` 仍只生成未保存候选。

输入动作可在该行指定 `parameter_name`，默认使用 `text_1`、`text_2` 等行序号名称，避免多个字段意外共用一份文字；重名拒绝。示范的实际文字留在原回执，不复制到草稿参数默认值。后续 `compile.inputs` 必须提供每个字段的本次值，`prepared_context` 不替代这些动作参数。Studio 的动作字符串参数支持多行输入，提交时保留 `\n` 和空行，不按行拆成多个参数。

返回 `definition`、逐步 `sources`、原候选 `candidates`、`unresolved_items` 和线性 `graph`。图中的边仅表示调用方选择的步骤顺序，不证明它们在当前界面上可连续完成。缺少某步 `after_bbox` 会保留缺口；末步缺少图像条件时，整体完成条件使用调用方明确给出的 `goal` 交主 Agent 审核，不自动推导图像成功条件。保存之后仍须审核、真实试运行和启用。

## 编辑已保存的图像步骤

新 `read_step_edit`／`propose_step_edit` 使用当前目录中指定修订的 `target_recipe.v1` 图像资产，补齐旧 UIA 目标编辑服务不能处理该类型的缺口。原会话已结束或原会话图片不可用时，完整的库内归档仍可用于编辑。

```python
binding = {"memory_id": saved["memory"]["memory_id"],
           "revision_sha256": saved["memory"]["revision_sha256"],
           "step_id": step_id}
context = instant_memory(request={"action": "read_step_edit", **binding})
proposal = instant_memory(request={
    "action": "propose_step_edit", **binding,
    "target_bbox": revised_target_box, "anchor_bbox": revised_anchor_box,
    "after_bbox": revised_after_box
})
edited = instant_memory(request={
    "action": "save", "definition": proposal["definition"],
    "parent_revision_sha256": proposal["base_memory"]["revision_sha256"]
})
```

- `read_step_edit` 只读原存档上下文；修订摘要必须明确提供，不能用空值表示“最新”。框坐标仍是原图像素，不是裁剪预览中的坐标。
- `propose_step_edit` 修改前图框时持久化派生的界面内容修订、模板和目标引用，必要时推进该界面的内容 head，但不写功能目录、不审核或启用。只改后图时沿用原目标引用与前图模板，`assets_persisted:false`，不推进 head。旧原图、固定内容版本、目标引用、功能修订及运行记录保留。调用 `save` 时仍核对目录父修订；发生并发编辑不能覆盖较新的修订。
- 修改后的 `preview` 只来自原存档图，`live_trial:false`、`can_authorize_input:false`。除各模板结果外，`target_resolution` 使用原归档身份运行正式组合定位，报告目标与锚点组合是否命中、歧义或无效；缺少原截图身份时明确返回 `unavailable`。`archived_context_verified` 只指原图，`context_verified` 保持 `false`，不能用于当前输入。新定义是否能执行由重新审核和真实试运行确认。
- `target_bbox` 和 `anchor_bbox` 必填；省略 `after_bbox` 保留原结果规则。显式空值拒绝。仅当原步骤已有图像核验时才可重框后图；末步核验与整体完成条件原本相同才同步更新，独立完成条件保留。
- 未修改侧的模板保留原图像、裁剪及偏移；修改侧保留阈值、搜索半径和原记录可恢复的周边图像宽度。旧模板未保存请求的 padding 数值，因此临边裁掉的额外宽度不猜补；只恢复能重现原裁剪的最小值。目标框与锚点框完全相同时在编辑落盘前拒绝。不接受通过该入口降低阈值；动作语义、应用、原图或证据不符会拒绝，不改动作种类或伪补 UIA。没有实际变化的提案拒绝，不把已有启用修订重新标为草稿。

服务和 MCP 接口提供离线预览数据；当前开发分支的截图框选、导入和录制界面见 [功能学习界面](FUNCTION_LEARNING_STUDIO.md)。`app/function_memory/recording.py` 是可注入截图／派发回调的内部录制调度器，用于验证前图→一次派发→后图的时序；鼠标钩子由独立适配层管理，调度器本身不处理物理按下／抬起或输入法。其快照是录制元数据，不能导入本节入口冒充原成功执行回执或试运行证明。

工作台和录制快捷键启动混合示范时发送 `function_recording.start` 的 `click_kind:"auto"`。宿主观察所选窗口的真实输入，将结算后的每项动作保存为 `function_memory_observed_input.v1`。每项保存真实先后顺序、窗口、动作、可用截图和缺口。其 `dispatch_attempted:false`、`action_executed:null` 表示 Runtime 仅观察。输入文字与粘贴只记录参数位置。只有证据充足且经过整理的点击可以转为固定控件候选，暂不能重用的动作仍留在时间线。

若宿主的录制状态包含 `display_language_supported: true`，工作台可在 `start` 或 `resume` 时传入 `ui_language`（`zh-CN` 或 `en`），用于本轮桌面录制提示。录制者在工作台切换语言时，同源的 `POST /api/preferences` 可更新现有提示条的文字。这是显示设置，不提交录制操作。连接较早的宿主时省略该字段。

直接调用旧 API 时，省略 `click_kind` 仍为 `single`。`single`、`double` 和单步重示范沿用原有物理配对与实际派发凭据；`resume` 省略该字段会沿用当前录制方式。

人工双击原件需有两次完整物理按下／抬起事实、系统双击范围与实际 controller 两次点击及有效派发间隔证明；不足时拒绝采用，不降级或补发单击。历史 Runtime 双击缺原实际时序或完整点击序列时，`function_memory_original_double_click_unverified` 表示不能自动导入，应重新示范；单击及旧已保存记忆不借此重写。双击物理链的实机录制→保存→复用仍待验收，离线测试不能替代该事实。

录制回调成功返回后先保留原图引用、派发三态和结果稳定声明，再记录时间。取时失败单独记录 `timing_errors` 并暂停结算，不把已知结果改成未知、也不继续下一回调或自动补发。需要明确恢复后提交新意图；重复事件仍只读取原记录。

## 三种校验与异常续行

| 校验 | 声明位置 | 证明什么 |
| --- | --- | --- |
| 输入前目标校验 | `step.action.target_memory` | 新鲜前图的应用、上下文锚点和目标唯一匹配，当前点击点在有效几何范围内。不能证明输入已经执行或任务已经完成。 |
| 本步图像结果校验 | `step.verification.image_check` | 已认证原输入完成后，直接读取**原命令后图**，用 `workflow_image_check.v1` 检查指定结果区域；结算时重算原像素。不能替代动态字段的精确值核对。 |
| 整体完成校验 | `plan.completion` | 最后一步对应的计划完成条件已有证明；v2 仅代表固定 UI 流程完成，不证明本次数据的业务结果。与最后一步规则相同时可复用该步证明；独立图像条件在原后图上另行匹配并重新认证，须与本步结果同时通过。其余未证明条件交原 Main，不能仅凭最后一次输入成功完成整个功能。 |

目标模板保留不同的局部匹配峰，不再按固定 12px 邻域或目标框重叠比例删除第二个目标。同一目标跨匹配方法／缩放产生的最多 2px 中心偏差可合并；同一匹配响应的独立峰仍视为不同候选，歧义交回 Main。

图像结果检查同时比较空间纹理和 RGB 各通道的均值、标准差，取较低分数与原配置阈值比较。这样不会仅因纹理相同，就把明显不同的颜色或亮度状态认作同一结果；轻微文字渲染偏移仍按结构相似度处理。结果区域应覆盖实际状态差异，避免用大片无关背景稀释变化。这仍是局部图像条件，不替代业务语义核验，也不保证任意主题、布局或缩放通用。改变算法后，旧试运行证明若不能通过当前像素重算，需要重新试运行；原历史记录不改写。

模板未命中、歧义或结果无法证明时，保留原票据及证据交回**原 Main**。输入前未派发与输入后结果不明分别按现有恢复规则处理，不以换请求 ID 重试、重复输入或默认调用普通模型来兜底。已确认完成的记忆点击可在原动作观察预算内有界采集后图，步结果与独立完成条件须在同一帧命中才能提前结束观察；结算只读返回的原后图，不另启动截图轮询或重发输入。此提前观察不适用于输入序列中的单独焦点点击。显式 `review_policy:"always_main"` 在本地图像命中时仍要求 Main 审核。

审核原证据后，使用现有 `task_plan.review` 所需的原 `run_id / step_id / execution_request_id / review_packet` 绑定结算，并以原 `wait_id` 显式 `continue`。`pending` 或等待超时只允许读取原请求；`unknown`／部分输入不能用人工成功标签跳过原输入事实。接口字段和原审核合同参见 [TASK_PLAN.md](TASK_PLAN.md)。

## 固定功能之间的 Agent 交接

`instant_memory` 新增 `handoff_create`、`handoff_get`、`handoff_decide`。它们记录原 Agent 在两个固定功能之间的判断，不执行输入，也不代替原任务审核。源运行须具有原 `function_memory.v2` 调用合同与 `function_outcome`；记录绑定当前会话内的原 `source_run_id`，不能从新会话认领旧运行。

创建时传入 `task_id`、`source_run_id` 和非空 `allowed_next`。每个候选固定 `choice_id`、`memory_id`、`revision_sha256` 及 `mapping`；该修订须已启用，不自动升级到最新草稿。示例映射如下，字段必须按下一功能的实际合同填写：

```json
{
  "choice_id": "insert-chart",
  "memory_id": "excel-insert-line-chart",
  "revision_sha256": "<已启用修订的 SHA-256>",
  "mapping": {
    "inputs": {},
    "prepared_context": {
      "selection_summary": {"from": "agent_values", "key": "next_selection"}
    }
  }
}
```

`inputs` 只能从 `source_inputs` 或 `agent_values` 取值，`prepared_context` 只能从 `source_prepared_context` 或 `agent_values` 取值。`key` 是明确字段名；不求值表达式、不从截图自动提取参数，也不把准备说明变成打字内容。源值取自原冻结计划；Agent 新值在决定 `next` 时传入。下一功能自己的参数默认值仍按原编译语义处理。

`handoff_get` 用 `handoff_id` 或 `source_run_id` 二选一读取，不创建记录。返回原 `source_outcome`、`runner_state`、原 `caller_controls`、候选可用状态、`basis_sha256`、`allowed_decisions` 及历史决定。没有交接记录时返回 `function_memory_handoff_not_found`。图像和回执按原 outcome 中的读取指引取得，查看存档结果不代表应用当前画面。

```python
snapshot = instant_memory(request={"action": "handoff_get", "source_run_id": original_run_id})
decision = instant_memory(request={
    "action": "handoff_decide", "handoff_id": snapshot["handoff_id"],
    "decision_id": "task-chart-decision-001", "basis_sha256": snapshot["basis_sha256"],
    "decision": "next", "choice_id": "insert-chart",
    "agent_values": {"next_selection": "本次已选定的实际数据范围"},
    "reason": "已检查原结果，并按当前任务准备下一功能的选区。"
})
# 只有 next_ready 才返回命令；该调用本身没有执行下一功能。
instant_run(request_id=decision["next_request_id"], command=decision["start_command"])
```

创建与决定分别按原运行、`decision_id` 幂等：重复相同请求读取原结果，重复 ID 携带不同内容被拒绝。`basis_sha256` 防止按旧运行快照决定；源状态、证据或选择资格变化时须重新读取并核对，不能盲目换 ID 重试。

只有原固定功能完成、证据重新校验通过、原 runner 已完成且无票据／等待时才允许 `next`。它调用既有 `compile(mode="reuse")`，返回 `next_ready`、完整 `start_command` 和持久化的 `next_request_id`。原 Agent 使用同一会话通过正式执行入口提交；原窗口和输入准入不变。原返回中的业务核验仍为 `not_performed_by_runtime`，判断理由不会把它改写成 Runtime 已证明业务成功。

`wait` 保留交接，`stop` 关闭本次选择；二者都不取消或结算源运行。运行失败、输入未知、审核后尚未继续等状态不能选择下一功能。原 Agent 应读取 `instant_status`／原 `instant_result` 中的 `caller_controls`，只有原控制明确提供审核或 `continue` 时才使用对应原请求；缺少票据或续行资格时不能强行继续。普通下一功能不使用失败恢复专用 `start_successor`。页面共享入口及独立会话区别见 [功能学习界面](FUNCTION_LEARNING_STUDIO.md#与原-agent-共用运行会话)。
