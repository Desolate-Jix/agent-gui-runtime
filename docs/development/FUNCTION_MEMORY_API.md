# 实验功能记忆 API

本文描述当前源码接口，不代表已发布版本或完整学习模式验收。原格式操作范围见 [Excel 实机实验报告](../verification/FUNCTION_MEMORY_EXCEL_LIVE_20261112.md)；v2 的三种选区图表验证见 [跨数据图表报告](../verification/FUNCTION_MEMORY_CHART_CAPABILITIES_20261112.md)，最新速度见 [同布局实机对照](../verification/FUNCTION_MEMORY_SPEED_LIVE_20261115.md)。旧学习工作台入口仍封存；功能记忆复用现有执行队列、窗口身份、输入授权、取消及原 Main 审核门禁。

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

`v2` 编译得到 `function_memory_binding.v2`，包含本次 `prepared_context`；宿主按冻结的同一上下文重编译。`v1` 仍用原绑定且不接受新准备字段。试运行启用认证的是固定 UI 功能的原回执和完成条件，不保证未来任意数据的业务结果正确。

## 支持范围

- 一条记忆编译为同一目标窗口内的显式线性 `task_plan.v3`。运行绑定窗口句柄、进程及其出生身份；点击支持管理器确认属于该窗口的前台弹出菜单，仍核对当前点位和遮挡。没有自动跨窗口、独立模态窗口迁移或分支编排；键盘和输入序列不因此放宽前台要求。
- 模板面向相同显示比例与受支持布局。结果图检查要求与参考图相同像素尺寸及窗口几何尺寸；不提供任意窗口大小、DPI 或缩放泛化。移动窗口不等于允许改变布局。
- `target_memory` 点击使用当前截图中的模板和上下文锚点，不重放旧屏幕坐标。带 `target_memory` 的 `input_sequence` 仍走 **legacy 输入流程**，保留 UIA 焦点／字段值核对等既有要求；字段不可读或只完成部分输入时不能据图像相似直接宣称成功。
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

目标和锚点来自原前图；`after_bbox` 来自原后图。应选择能区分当前界面的稳定上下文锚点，避免将动态参数文字当成模板。`application` 可选，提供时必须与原绑定应用一致。原操作仅支持受支持的点击或已完成 `input_sequence`；原截图及回执缺失、篡改、窗口绑定不一致或纹理不足会拒绝生成候选。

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

## 三种校验与异常续行

| 校验 | 声明位置 | 证明什么 |
| --- | --- | --- |
| 输入前目标校验 | `step.action.target_memory` | 新鲜前图的应用、上下文锚点和目标唯一匹配，当前点击点在有效几何范围内。不能证明输入已经执行或任务已经完成。 |
| 本步图像结果校验 | `step.verification.image_check` | 已认证原输入完成后，直接读取**原命令后图**，用 `workflow_image_check.v1` 检查指定结果区域；结算时重算原像素。不能替代动态字段的精确值核对。 |
| 整体完成校验 | `plan.completion` | 最后一步对应的计划完成条件已有证明；v2 仅代表固定 UI 流程完成，不证明本次数据的业务结果。与最后一步规则相同时可复用该步证明；独立图像条件在原后图上另行匹配并重新认证，须与本步结果同时通过。其余未证明条件交原 Main，不能仅凭最后一次输入成功完成整个功能。 |

模板未命中、歧义或结果无法证明时，保留原票据及证据交回**原 Main**。输入前未派发与输入后结果不明分别按现有恢复规则处理，不以换请求 ID 重试、重复输入或默认调用普通模型来兜底。已确认完成的记忆点击可在原动作观察预算内有界采集后图，步结果与独立完成条件须在同一帧命中才能提前结束观察；结算只读返回的原后图，不另启动截图轮询或重发输入。此提前观察不适用于输入序列中的单独焦点点击。显式 `review_policy:"always_main"` 在本地图像命中时仍要求 Main 审核。

审核原证据后，使用现有 `task_plan.review` 所需的原 `run_id / step_id / execution_request_id / review_packet` 绑定结算，并以原 `wait_id` 显式 `continue`。`pending` 或等待超时只允许读取原请求；`unknown`／部分输入不能用人工成功标签跳过原输入事实。接口字段和原审核合同参见 [TASK_PLAN.md](TASK_PLAN.md)。
