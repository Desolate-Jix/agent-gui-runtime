# 功能记忆：不同数据共用一条 Excel 图表流程

日期：2026-11-12。分支：`codex/function-memory-capabilities`。验收源码：`e7d19b9`，基于接口提交 `7a4bbd4`。

## 本轮结论

同一记忆修订已在三种选区上完成“插入 → 折线图菜单 → 标准二维折线图”，修复后的三次运行共 **9/9 步完成**。Runtime 读取本地截图模板并核验菜单状态；主 Agent 在功能结束后核对实际图表。数据准备、图表内容与模板分开，未按每张工作表重新录制。

这是同一台电脑、同一 Excel 窗口布局下的有限验证，不是通用成功率，也不代表完整学习工作台已发布。

## 场景、结果与耗时

测试工作簿 `FunctionMemory_ChartCases.xlsx` 只有合成数据。图表均由项目正式截图/动作接口点击创建，没有用 COM、宏、快捷键或预先生成的图表代替固定菜单操作。

| 数据与选区（含标题） | 模式 | 固定三步耗时 | 业务核对 |
| --- | --- | ---: | --- |
| Regions，`D3:F7`，4 个分类、2 个数值系列 | trial | 7.979 秒 | North/South/East/West；Actual 和 Target 两条折线，数值正确 |
| Weekly，`B5:C13`，8 个分类、1 个系列 | reuse | 7.574 秒 | W1–W8，Tickets = 32、41、29、48、39、55、46、62 |
| Monthly，`A1:B6`，5 个分类、1 个系列 | reuse | 8.184 秒 | Jan–May，Sales = 120、190、150、230、210 |

三次使用同一修订 `52605eb283f92f0b9392f7c22589612a95fe8ec2be6e12cdbcf4c064cbd95e23`；变化的只有 `prepared_context.selection_summary`。Regions 试运行完成后通过原 `validation_run_id` 启用，再执行两次 reuse。运行 ID 的历史前缀仍为 `trial-`，实际模式以冻结绑定中的 `mode` 为准。

计时使用调用方 `perf_counter`，从提交固定功能到轮询读到 `completed`，包含提交和轮询开销，不含编译、Agent 准备、人工/Agent 阅读后图及保存。

Weekly 和 Monthly 的准备分别实测 **20.018 秒、19.510 秒**，各包含选工作表、在名称框选择范围、切回 Home 三条普通执行命令。准备加固定功能的已测小计分别为 27.592 秒和 27.694 秒，仍不含两段之间的主 Agent 核对及后续保存。未记录的 caller 空档、Agent 思考及业务核验耗时标为未知，不归因于模型推理。

固定片段中，真实鼠标按下时间戳之间的间隔如下，包含上一动作收尾和下一动作准备：

| 轮次 | 点击 1 → 2 | 点击 2 → 3 |
| --- | ---: | ---: |
| Regions | 2.082 秒 | 2.681 秒 |
| Weekly | 2.200 秒 | 2.633 秒 |
| Monthly | 2.327 秒 | 2.837 秒 |

6 段间隔平均 **2.460 秒**，观察到的最大值 **2.837 秒**。9 步本地执行调用平均 1.328 秒；前图截图平均 289.437 毫秒，规划阶段 135.097 毫秒，点击阶段 350.261 毫秒，后图观察 501.104 毫秒。后图观察中截图平均 216.634 毫秒、图像结果匹配 132.702 毫秒；点击阶段中包含 278.392 毫秒的派发现场检查。以上为嵌套计时，不可把父阶段与子阶段重复相加，规划阶段也不等于纯模板匹配时间。

Runtime 内相邻步骤交接平均 600.449 毫秒；worker 收到命令到本地执行开始平均 468.071 毫秒，均为各自日志边界下的测量，不能直接与点击间隔相加。后续可据这些记录查调度空档。

9 步原执行路径全部记录 `memory_grounding_used:true`、`vision_model_used:false`、`local_model_used:false`，没有 API request、识别调用或 Decision/assessment 调用记录。**零额外模型 API 仅指固定片段**；准备阶段明确记录了外部 Luna 调用，整个任务调用量未作账单审计。

## 结果证据

- 每步原输入均完成，三次运行的 9 个结果判断均为 `judged_by:function_memory`、`function_memory_image_matched`。
- 功能回执返回 `fixed_ui_sequence_completed`，同时保留 `business_verification.required:true`、`status:not_performed_by_runtime`。它没有把菜单匹配宣称为数据内容正确。
- 主 Agent 逐次查看原后图，核对分类、系列和形状；保存后只读解析工作簿内的 chart XML，确认四张图均为 `lineChart` / `grouping:standard`，公式引用与全部缓存值一致。Monthly 两张分别是教学图和复用图；Regions、Weekly 各一张。
- 测试宿主最终 `phase:stopped`、`host_alive:false`、`cleanup_verified:true`，外层连接进程退出；保留已保存的测试工作簿，未关闭其他用户工作簿。

原始资料保存在本地 `runtime-output/function-capabilities-20261112/`：

| 文件 | 内容 |
| --- | --- |
| `definition.json`、`binding.json`、`candidates.json` | 原成功教学回执生成的三个候选及共同定义/修订 |
| `trial-regions-fixed.json`、`reuse-weekly.json`、`reuse-monthly.json` | 完整编译、开始、终态和调用方计时 |
| `prepare-weekly.json`、`prepare-monthly-reuse.json` | 准备命令及包络计时 |
| `metrics.json`、`extract_measurements.py` | 按原日志边界提取的点击间隔、阶段耗时与调用路径；未知时间保留为空 |
| `saved-chart-check.json`、`FunctionMemory_ChartCases.xlsx` | 保存后的实际图表引用与数据 |
| `data/session-b116b1eb0d954028afbb757fb3d00efe/` | 修复后原命令、动作回执、匹配证明与截图 |
| `cap-out/c064-finish-status-*.json` | 正常停止及清理终态 |

原始截图和含本机路径的会话数据未上传；本文件记录可审查结论，不代替原证据。

## 失败与修复没有从记录中排除

1. 教学时 Luna 首次误点柱形图菜单；后续目标不存在，未继续点击。重新定位后才提取正确候选。这不属于成功记忆复用。
2. 普通点击正确折线图图标时，Excel 菜单自己的 ownerless 透明阴影与目标框交叠 2 像素，被区域遮挡检查拒绝。修复只接受同进程/线程、合法前台所属弹窗、禁用透明样式及边带几何共同确认的 Office 阴影，不采用全局类名白名单。
3. 暂停后出现的真实 tooltip 仍曾造成区域遮挡。正常关闭并重开菜单后教学成功；没有把所有提示框放行。
4. 第一轮 Regions 自动 trial 的前两步成功，第三步以 `memory_execution_target_focus_unverified` 停止且未输入。记忆路径保留所属菜单后仍要求主窗口前台。修复为仅点击接受既有管理器确认的 owned popup；输入序列、键盘、点位/区域及派发前检查保持原边界。失败轮保存在 `trial-regions.json` 和旧 session `814c99e8852f438c96d16f092597340d`。
5. 验收保存阶段，调用方提交不受支持的 `Ctrl+S` 被参数校验拒绝、没有排队；随后 Luna 把小型保存图标误定位到触摸模式菜单。通过 File → Save 正常保存并核对文件。这些是固定图表流程以外的失败，不计入 9/9，也说明普通定位仍有局限。

## 离线验证

- v2 合同与公共调用路径：全部 `tests/test_function_memory_*.py` 加 `tests/test_task_plan_queued_cancel.py`，**286 passed / 20.02 秒**。含新合同 27 项及公共运行集成 16 项。
- 菜单修复后的相关回归：`test_memory_grounding_execution`、`test_function_memory_grounding`、`test_function_memory_observation`、`test_function_memory_settled_observation`、`test_native_menu_ownership`、`test_capture_window_ownership`、`test_owned_popup_foreground`、`test_generic_owned_popup_visibility`、`test_capture_overlay_allowlist`、`test_office_popup_shadow_visibility`，**196 passed / 2.78 秒**，无跳过。这组与上一组有重叠，不相加为独立测试总量。
- `git diff --check` 使用仓库实际 CRLF 对应的 `cr-at-eol` 设置通过。未构建安装器，未进行整个仓库全量测试或其他应用泛化验收。

## 当前限制与下一步

模板仍要求相同窗口尺寸、DPI 和功能区布局；本次明确以 Home 激活、Insert 可见但未选中作为入口。首次准备约 20 秒，仍比固定片段慢。后续优先消除不依赖业务数据的重复准备（例如为了入口一致而额外调用模型切 Home），补充真实入口状态变体，再测完整任务。

跨独立模态窗口的创建表格流程、模板编辑 UI、自动录制和复杂分支尚未完成。继续复用旧模板编辑逻辑与执行队列；不为一个图表 demo 恢复整个历史学习工作台，也不把本地实验标成正式版本。
