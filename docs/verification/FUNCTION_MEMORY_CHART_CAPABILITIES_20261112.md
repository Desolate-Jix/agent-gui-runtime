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

模板仍要求相同窗口尺寸、DPI 和功能区布局；本次明确以 Home 激活、Insert 可见但未选中作为入口。首次准备约 20 秒，仍比固定片段慢。按后续用户决定先优化固定步骤内部，再消除不依赖业务数据的重复准备（例如为了入口一致而额外调用模型切 Home），补充真实入口状态变体，再测完整任务。

跨独立模态窗口的创建表格流程、模板编辑 UI、自动录制和复杂分支尚未完成。继续复用旧模板编辑逻辑与执行队列；不为一个图表 demo 恢复整个历史学习工作台，也不把本地实验标成正式版本。

## 后续后台优化：2026-11-12 离线阶段记录

2026-11-15 已补充[同布局新旧源码实机对照](FUNCTION_MEMORY_SPEED_LIVE_20261115.md)：三步平均 6.656 → 5.229 秒，点击间隔平均 2.150 → 1.521 秒。下文保留当时离线阶段的原始范围与失败记录；不将 11 月 12 日不同分辨率的实机数据当成本轮提速归因基线。

2026-11-12，用户正在用电脑。本轮仅修改源码、使用模拟窗口/输入边界测试，并读取以上既有截图；没有采集当前桌面、操作 Excel、启动测试宿主或调用真实 API。以上 2.460 秒点击间隔和三步耗时属于修改前基线，不能当成新源码的验收结果。

已实现：合法前台所属菜单无需激活时取消无效 500ms 等待；纯模板点击在同一步内单次复用最多 1 秒前的准备截图，减少一次采图/PNG 写盘，过期则重新截图；匹配像素按实际内容使用有界缓存；原动作完成后用内存提示提前触发原运行器结算，省去可能剩余的 200ms 调度节流。点击前新的现场截图、目标匹配、窗口身份、取消和原 ID 结算保持；匹配阈值不变。方案详见[开发计划](../development/FUNCTION_MEMORY_CAPABILITIES_PLAN_20261112.md)。

### 首次优化的离线验证范围

- 功能记忆全套、窗口采图、原执行路径、同一步截图复用与调度集成：**469 passed / 30.06 秒**。包含目标在派发前变化时禁止点击、复用过期/跨线程/身份及文件变化、取消不进入下一步。
- 图像缓存及匹配专项：**84 passed**；涵盖同路径同大小同修改时间但内容更换、暖缓存下的尺寸/阈值/纹理核验、并发单次解码、LRU 容量及匹配后文件变化。
- 扩大的运行器/命令回归：**161 passed、8 failed**。其中 `tests/test_workflow_runtime_report.py` 的 7 项引用已退休脚本中不存在的 `record_workflow_control` / `record_workflow_snapshot`；该脚本本轮未修改。另一个为 `tests/test_agent_command_dispatch_attempts.py::test_failed_return_write_leaves_durable_started_not_no_input[vision]`：断言要求 `started`，实际是 `unknown`。重新加载修改前 `HEAD:app/vision/agent_command_jobs.py` 执行同一场景也得到 `status=failed, action_executed=None, attempt_status=unknown`，确认不是本轮引入。保留为既有测试问题，本轮未修改这些断言或记为通过。

这些集合有重叠，不相加为独立用例总数。没有运行完整安装包或真实桌面验收。

### 同图前后微基准

使用同一个 Python 3.11.9 解释器，对比提交 `b310c014b53ecd6b2354bd1364589284fb2dd3a8` 的原实现与本轮源码。使用此前三组成功后图及三组定位前图，每种状态重复 20 次；冷缓存逐次清空，暖缓存先准备再计时。文件读取、摘要核验和匹配计入；图像结果检查的参考 bytes 在两版计时前读取。逐次比对输出，除耗时字段外结果一致。

下表为三组结果核验的中位数，单位毫秒：

| 状态 | 样本 1 | 样本 2 | 样本 3 |
| --- | ---: | ---: | ---: |
| 原实现 | 36.203 | 37.458 | 38.453 |
| 新实现：参考图已缓存、当前图首次解码 | 16.690 | 17.323 | 18.580 |
| 新实现：两图都首次解码 | 35.823 | 36.590 | 37.470 |
| 新实现：同一帧的两图均缓存 | 0.311 | 0.313 | 0.399 |

另测三组真实定位模板的匹配封装：原实现中位 15.68–16.41ms，新实现全冷 14.77–15.60ms，同一图像再次匹配 1.29–1.40ms。后一种状态对应重复处理同一内容，不能当成每张新截图的首次识别时间。

收益主要来自省去重复解码和转换，首次解码本身没有显著改变。该微基准不包含桌面截图、输入、渲染等待或步骤交接；3 个成功样本也不能证明任意界面的准确率。原始数据保留于本地 `runtime-output/function-capabilities-20261112/pixel-cache-benchmark.json`，不替代后续实机速度与准确性验收。


### 后续修复与独立复审（同日、仅后台）

- 原 7 项退休报告接口失败：测试迁至当前 `task_plan` 报告路径，主循环与测试共同使用 `record_task_plan_control` / `record_task_plan_snapshot`。原 admission、控制回执、失败时保留旧报告与错误的行为仍受验证。相邻历史接管和 JSON 文件锁测试也改用当前读取路径或归档证据 fixture，未恢复旧学习入口。
- 原 vision 回执写失败：区分原生调用抛错与原生已返回后的发布失败。原动作回执、输入事实和边界关闭同一快照发布；首次发布失败后，失败终态可保留同一原件，不重新输入。持续发布失败则保留未结算占用，新的直接命令不能进入；已发生的前一步输入不会因后一回执错误被抹掉。
- 复审发现准备截图后的前台变化此前未参与复用判断：已补当前活动窗口/合法 owned popup 检查，失焦回到先聚焦再截图；派发前新图检查保持。
- 复审发现错误尺寸/格式的图片会先解码并进入 LRU，再被拒绝：已改为冷缓存先校验文件头，暖缓存逐次核对本次元数据约束。反例确认不做无用整图转换、不挤出正常热缓存。

图像修复后再次对照修改前实现：108 组合成图冷/暖判定一致；另对原三组历史图各重放 20 次，原实现中位 35.389–36.196ms，新实现“参考图缓存、当前图首次处理”17.316–18.074ms，同一帧立即复核 0.547–0.617ms，全部判断输出一致。复审后微基准记录为本地 `runtime-output/function-capabilities-20261112/pixel-cache-after-review.json`；仍不代表真实点击间隔。

最终合并回归：**847 passed / 120.25 秒，0 failed、0 error、0 skipped**。覆盖功能记忆、截图复用、窗口/菜单、图像匹配、原命令回执、调度、取消、Main 审核续行、报告和文件锁读取。原 8 项失败均已处理；迁移后的测试验证现用合同，未跳过或恢复退休入口。JUnit 保留在本地 `runtime-output/function-capabilities-20261112/repair-review-tests.xml`。这些是离线结果，未运行实机、真实 API 或安装包验收，未推送或发布。
