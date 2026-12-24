## Runtime 0.1.14 · Form filling and Function Learning

Runtime checks adjacent fields before using Tab, verifies each written value, and can return the parent window after a file dialog closes. Function Learning can separate a demonstration into reusable menu actions. Live assistance is optional and off by default. [Release and installation](docs/releases/FUNCTION_LEARNING_0114.md#english)

Runtime 在使用 Tab 前检查相邻字段，逐项回读写入的值，并可在文件对话框关闭后返回原窗口。学习模式可将一次示范拆成可复用的菜单操作。Live 辅助为可选功能，默认关闭。[版本与安装说明](docs/releases/FUNCTION_LEARNING_0114.md#中文)

## Runtime 0.1.13 · Function Learning

Enable Function Learning once in the bilingual workbench. Across chats, your agent can discover and try saved menu actions, reuse them with new data and check the current result. For upgrades from 0.1.12, use the installer and refresh the managed environment for local OCR. [Release and installation](docs/releases/FUNCTION_LEARNING_0113.md#english)

在双语工作台勾选一次自动学习，Agent 就能跨对话查找、试用并在新数据上复用保存的菜单操作，再核验本次结果。从 0.1.12 升级请用安装包并更新托管环境，补齐本地文字识别依赖。[版本与安装说明](docs/releases/FUNCTION_LEARNING_0113.md#中文)

## 2026-10-28 执行 0.1.11 / Execution 0.1.11

修复从未尝试启动 Runtime 的初始 HTTP 所有者在 `cleanup_verified=false` 时无法 DELETE 的问题。仅凭明确生命周期证明，确认从未尝试 start、未附着资源且无 pending 时才允许释放；原 `cleanup_verified=true` 路线保留，已启动、未知或未清理状态仍拒绝。连接器 0.0.8 仅更新包内推荐及说明，配置、权限、最低协议 0.1.6 和操作员恢复边界不变。具体验证结果见 [0.1.11 发布记录](docs/releases/EXECUTION_0111_20261028.md)，未完成结果不记为通过。 / Fix DELETE of an initial HTTP owner with `cleanup_verified=false` only when explicit lifecycle evidence proves no start attempt, attached resources or pending work. Retain the `cleanup_verified=true` path and block started, unknown or unclean sessions. Connector 0.0.8 updates the packaged recommendation and guidance without changing settings, permissions, the 0.1.6 protocol floor or operator-only recovery. Exact validation is recorded separately; incomplete checks are not passes.

## 2026-10-27 执行 0.1.10 / Execution 0.1.10

修复具有原始派发前证明的拒绝控制请求及成功只读 observe 的维护结算。未知／中断／篡改证据仍拒；旧拒绝记录不补造证明，高级 recover／resume_pre_dispatch 仍未认证。连接器 0.0.7 更新推荐组合，设置／权限和恢复边界不变。见 [0.1.10 发布记录](docs/releases/EXECUTION_0110_20261027.md)。 / Fix maintenance settlement for proven pre-dispatch control rejections and bound read-only observations. Unknown/interrupted/altered evidence stays blocked; old refusals are not backfilled and advanced recover/resume_pre_dispatch settlement stays unqualified. Connector 0.0.7 updates the recommended combination without changing settings, permissions or recovery policy.

## 2026-10-27 执行 0.1.9 / Execution 0.1.9

修复原任务计划和 API 派发的输入终态结算。活动／未知输入和证据不完整仍阻止维护；受影响的 0.1.8 用户通过新版独立维护入口验证原证据后正常升级。连接器 0.0.6 更新推荐版本，配置／权限及恢复策略不变；商店最终批准仍由维护者处理。不改模型阈值、不恢复学习开发。见 [0.1.9 发布记录](docs/releases/EXECUTION_019_20261027.md)及[0.1.8 恢复流程](docs/RUNTIME_018_SETTLEMENT_RECOVERY.md)。 / Fix original task-plan and API-dispatch input settlement. Active/unknown input and incomplete evidence still block maintenance. Affected 0.1.8 installations use the new release's external verifier before the normal update. Connector 0.0.6 changes the recommended version, retaining settings, permissions and recovery policy; maintainers still own final store approval. Model thresholds and paused learning scope remain unchanged.

## 2026-10-24 执行 0.1.8 / Execution 0.1.8

本次交付执行 Runtime 更新检查、确切目标确认、任务维护锁及恢复；0.1.7 及更早版本先手动安装。Amadeus Host 更新为独立上游 PR，扩展 wheel 保持 0.0.4；不恢复学习开发。确切包验收与限制见 [0.1.8 发布记录](docs/releases/EXECUTION_018_20261024.md)。下方为历史范围。 / This release delivers Runtime update checks, exact-target confirmation, task maintenance locks and recovery. Versions 0.1.7 and earlier require manual installation. Amadeus Host updates are a separate upstream PR; the extension wheel stays at 0.0.4 and learning remains paused. See the [0.1.8 release record](docs/releases/EXECUTION_018_20261024.md) for package acceptance and limits. Entries below are historical.

## 2026-10-18 本地维护范围 / Local maintenance scope

当前只维护执行模式，基于已发布执行 0.1.5 源码；学习工作台、录制与控制入口封存移除。以下学习预览版内容仅为历史，原始说明可从 `8d692847` 历史提交恢复。本轮未构建安装器、未发布、未改已安装程序。详见 [封存说明](docs/LEARNING_PAUSED.md)。

This checkout maintains execution only. Learning preview entries below are historical; their original documentation remains in Git history. No installer or public release was produced by this cleanup.

# Execution 0.1.2 / 执行 0.1.2

本次只发布执行正式版，学习0.1.0-preview.3安装器不变。Choice直接判断本步，默认视觉执行；目标审核采用概览＋细节标注图，输入核验完整裁剪加外沿刻度，单问题比较规定文字。组合点击、全选替换和点击后Enter减少动作之间的焦点漂移；不恢复空框或焦点外观检查。支持外部视觉API、兼容Agent及本地模型，本地权重不是必需品。 / Execution-only stable release: current-step Choice, visual execution, focused marked images, complete field crops with margin ticks, and bound click/replace/Enter actions. Local weights remain optional; learning is unchanged.

全新NumPy文档流程的Main源码、Main安装及Sol同安装候选独立验收全部首次通过：各两轮、认证零输入取消和正常收尾，无自动重试，浏览器缓存保留。最终执行版范围回归 4046 项通过。安装版Main两轮20次Decision、22,930输入tokens；字段HTTP中位153毫秒（142–184），不是整任务速度或通用准确率。历史失败与限度见[发布记录](docs/verification/EXECUTION_STABLE_012_20261012.md)。 / Fresh NumPy acceptance passed first attempt at source, Main installed and independent installed stages, each with two rounds, cancellation and cleanup. 4046 release-scope checks passed. Request-only measurements and all historical failures remain in the release record.

# 2026-10-09 preview.3 有界连续执行 / Bounded continuous execution preview.3

执行 `0.1.2-preview.3`、可选学习 `0.1.0-preview.3` 使用独立安装器，发行标签 `learning-v0.1.0-preview.3`：[发行页与下载](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/learning-v0.1.0-preview.3)。源码限定验收及 Main 新安装版执行/学习流程通过；安装独立验收与发布核对的最终状态见[本轮发布记录](docs/verification/CONTINUOUS_EXECUTION_RELEASE_20261009.md)。preview.2/preview.1 与稳定 `instant-v0.1.1` 保持历史发布。 / Scoped source and Main installed acceptance passed; the release record tracks final installed-independent/publication status. Earlier releases remain separate.

- 一次提交 1–8 个线性步骤，通过声明结果核验后自动推进；保留原队列、输入 owner、窗口/目标 freshness 与动作门禁。 / Submit a 1–8-step linear plan once and advance verified outcomes through the existing queue and safety gates.
- 修复现场原生目标身份、浏览器字段归属/焦点读回及审核等待取消结算；异常保留原票据，review 后原 wait 显式继续，不重放未知输入。弹窗恢复经取消、明确选窗、关闭和新计划验证，不保证原计划自动跨窗。 / Repair current native identity, browser field binding/read-back and waiting cancellation; retain original evidence and explicit continuation. Dialog recovery uses deliberate reselection and a fresh plan.
- 源码最终 10 对预热两步 fixture：20/20 runs、40/40 效果正确，B/C 中位 6.502/2.070 秒（68.17% 降幅），C 20 步免视觉推理、零 API/回调；两次约 8.16 秒准备另计，不包含冷启动、清理或 Main 推理，不证明通用准确率/性能。 / Ten matched source-level warm fixture pairs passed; preparation and Main reasoning are separate from the scoped native-target gains.
- 普通 Luna 12 案识图评估结束且未执行返回点；本轮本地识图为个人选择，用户仍可选既有 API/Agent 视觉路线，仅 local 需权重。Decision 独立可选，不替代定位/授权。 / The bounded Luna image evaluation ended; optional API/Agent grounding and separate outcome Decisions remain available.
- 学习包纳入修改后的共用运行器/读取依赖；首次无语言偏好仍默认 English，可切换中文并保存。少量历史来源状态标签在 English 界面仍为中文。 / The rebuilt learning payload includes changed shared runtime dependencies. English-first and saved preferences remain; a few legacy origin badges still display Chinese.

- 修复执行安装器漏纳入 PowerShell 启动 worker：首次实机启动以零输入失败，39 项相关检查通过后仅重建执行包，Main 复验业务通过；初次 adapter 进程路径检查的零输入失败另存。学习包未变，原失败不改记为首次成功。 / Include the omitted PowerShell launch worker in execution packaging; retain the zero-input packaging and adapter failures separately from the successful rerun. Learning bytes are unchanged.

# 2026-10-08 preview.2 历史测试版范围 / Historical preview.2 scope

学习 `0.1.0-preview.2`、兼容执行 `0.1.2-preview.2` 使用两个独立测试版安装器：[preview.2 下载](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/learning-v0.1.0-preview.2)。本轮实测与安装验证范围详见[本轮验收报告](docs/verification/DECISION_API_RELEASE_ACCEPTANCE_20261008.md)。学习可选，执行可单独使用；学习离线编辑无需宿主或模型，教学/运行明确连接兼容执行安装与已有同数据根会话。 / The preview.2 pair uses separate installers. See the current report for measured and installed validation scope. Execution works alone; optional learning edits libraries offline and explicitly attaches to compatible execution for teaching/trials.

新增共用的可选 Decision API：未配置正常使用，本地图像匹配成功零 Decision 请求，本地模型可选；判断不替代定位模型或生成动态读取值。配置默认 `shadow`，仅显式 `auto`、明确条件完全列入 `auto_conditions` 且原证据、执行绑定和回执有效时采用；学习步骤的 `decision_condition` 必须审核。缺失、损坏、过期或错窗证据不借判断绕过门禁，不重放未知输入。 / Optional shared Decisions leave ordinary unconfigured use intact and local image success sends zero Decision requests. Auto requires an exact allowlisted condition and valid original evidence/bindings/receipt; learned conditions require review. Decisions neither replace grounding/dynamic reading nor bypass invalid evidence or replay input.

独立执行包包含 [配置样例](configs/decision-profile.example.json) 与 [使用说明](docs/development/DECISION_API.md)；通过 Python 配置命令的 `--decision-profile <绝对 JSON 路径>` 显式启用，Key 仅通过宿主可见的命名环境变量提供。两个安装器分别安装、升级和卸载，用户库、模型权重、Key 与本机配置不作为载荷。 / Execution includes the example and guide. Enable it explicitly through the Python configurator's absolute profile path and host-visible key environment variable. Components have separate lifecycles and omit user libraries, model weights, keys and machine configuration.

[上一版 preview.1 下载](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/learning-v0.1.0-preview.1)与下方哈希、验收属于历史，不是 preview.2 的安装器或验收。稳定 `instant-v0.1.1` 保持原发布。 / The previous download, hashes and results below are historical, not preview.2 artifacts or acceptance. Stable execution remains unchanged.

# 2026-10-07 preview.1 历史冻结与验收 / Historical preview.1 freeze and acceptance

第三批source14/GUI12已完成匹配冻结与实装限定验收，状态为release-ready。Main与独立Sol各记录2个教学事件、6个预期连续场景（5个正例完成，负例一次点击后判失败，无重复输入）；GUI Save原job为completed并返回captured状态的动作后截图，关闭重开后图像关闭选项保持，最终cleanup完成。第一批终态JSON读取失败及第二批空标题清除绑定失败原记录保留；旧便携candidate02未知退出未宣称修复，stablev0.1.1保持原发布。网络发布与下载核对单独记录在对应发行页。 / The matched third source14/GUI12 pair is release-ready after bounded installed acceptance. Main and independent Sol each recorded two teaching events and six expected continuous cases: five positive completions and one negative failure after a single click without replay. The original GUI Save job completed with captured post-action evidence; image disablement persisted across close/reopen and cleanup completed. Both earlier failures and the unexplained excluded portable exit remain historical. Stablev0.1.1 is unchanged; publication and download verification are recorded separately on the release page.

当前安装包含默认图像规则提议、人工区域编辑及可关闭图像核验；不确定保留原请求交Agent审核，不重放输入。流程图引用图钉固定的界面版本，附加成员不自动创建跳转。GUI页签为“结果与读取”。本地模型权重可选；本轮没有新增真实API供应商测试，不宣称通用准确率、速度或模型用量收益。 / Current installers include default image proposals, editable regions and persistent disablement. Uncertain evidence retains the original request for Agent review without replay. Graphs pin interface versions and membership does not create transitions. The GUI tab is Results and readback. Local weights are optional; no new real API-provider tests or general accuracy, speed or usage claims.

| 组件 / Component | 版本 / Version | 冻结批次 / Frozen pair | Setup SHA256 |
|---|---|---|---|
| 执行 / Execution | `0.1.2-preview.1` | source14 / installers-execution-13 | `fc8e343549d84d3deceb3d116451bc739729402fdefc2b5a1ba5a097e96ea5e7` |
| 可选学习 / Optional learning | `0.1.0-preview.1` | GUI12 / installers-learning-12 | `d67443fdb9c77d60db4063a66b501e1be1ae45baf9c2af2b2a8cbecad86728b9` |

[最终限定验收 / Final bounded acceptance](docs/verification/LEARNING_PREVIEW_RELEASE_ACCEPTANCE_20261007.md)。下方原段落为原冻结时点历史记录；版本与限制以本节及最终验收为准，不覆盖首次失败。 / Original sections below describe historical freezes; use this section and final acceptance for current scope while preserving first failures.

---

# preview.1 发布前候选范围 / Historical preview.1 pre-release scope

学习0.1.0-preview.1与兼容执行0.1.2-preview.1分别安装、升级和卸载；学习是可选组件。离线编辑库不需宿主或模型，采集及试运行按需连接已有兼容执行会话。API/当前Agent/明确视觉委派不强制本地模型。 / Components have separate lifecycles; learning is optional and its offline library needs no host or model. Explicit attachment enables teaching/trials, with local weights optional for API/Agent routes.

已有source11/Setup10与GUI09/Setup09的新内容限定实装验收作为旧冻结基线保留；当前图像规则、编辑及等待修复尚未进入这两个安装器，最终候选需重新冻结并验收。本次只交付新的独立安装器，旧candidate02不交付，未知退出记录保留，不宣称根因修复。 / Retain the installed source11/Setup10 and GUI09/Setup09 acceptance as a prior baseline. Current image and wait changes require a new frozen pair and installed acceptance. Deliver independent installers only; exclude candidate02 and preserve its unexplained exit without claiming a fix.

最终文档可与冻结包不同；非文档生产实现和资源必须匹配验收冻结清单。公开源码/资产排除用户库、截图、模型、凭据及本地构建证据。 / Final documentation may differ from the freeze, but production code/resources must match. Exclude user data, models, secrets and local evidence from public assets.

见[使用说明](docs/LEARNING_PREVIEW_QUICKSTART.md)与[实装验收](docs/verification/LEARNING_PREVIEW_NATIVE_ACCEPTANCE.md)。以下正式v0.1.1范围保留，不代表学习候选已发布。 / The stable v0.1.1 scope below remains separate.

---

# v0.1.1 执行模式正式补丁范围 / Execution-mode patch release scope

源码及隔离包各 2086 项、STDIO 七工具检查通过；294 个包内项目模块、739 项冻结清单核验通过。本方及独立 Agent 在同一冻结运行时完成全新原生单项、连续使用、429 恢复和最终清理，原始回执／PNG／trace 审计通过。首次 identity 拒绝原因未定；Note fixture 修复经 19 项离线检查、长中英前缀本方回归与独立复测通过，未修改冻结运行时。见 [v0.1.1 验收](docs/verification/V011_RELEASE_ACCEPTANCE.md)；[v0.1.0 验收](docs/verification/V010_RELEASE_ACCEPTANCE.md) 保留为历史证据。 / Source and isolated bundle each passed 2086 checks, plus seven-tool STDIO, 294 bundle-local module and 739 manifest checks. Main-agent and independent fresh native single/continuous/429-recovery/cleanup journeys and original-evidence audit passed on the same frozen runtime. The initial identity-rejection cause remains unresolved; Note fixture correction passed 19 offline checks, long Chinese/English-prefix main regression and independent retesting without changing the frozen runtime. v0.1.0 evidence remains historical.

本版只发布执行模式，不包含学习模式。真实输入需有人看护；危险提交操作不在支持范围。 / This release contains execution mode only; learning is excluded. Supervise real input. High-consequence submissions are outside the supported scope.

**验收范围 / Acceptance scope:** 本补丁聚焦执行模块归属、同对象兼容别名、未接线的判断／用量合同及发布依赖。真实操作使用 STDIO、回环 HTTP 与全新原生窗口；回环 fixture 不证明真实供应商连通、识别准确率或费用。local／当前 Agent／委派 Agent 保留且由回归覆盖，历史模型实机结果不冒充本轮重测。 / This patch covers execution ownership, same-object aliases, unwired judgment/usage contracts and delivery dependencies. Real operations use STDIO, loopback HTTP and fresh native windows; loopback fixtures do not certify live-provider connectivity, accuracy or cost. Existing local/current/delegate routes remain regression-covered; historical model-driven runs are not new live acceptance.

本版包含 `agent_current`、`agent_delegate`、外部 `external_api` 定位路由和可恢复 Agent 组合命令。Agent 路线不需本地 VISTA/OCR 权重；`read_text` 返回原图供 Agent 阅读。外部 API 将当前截图发送给配置端点，并把定位结果交给公共执行器；它不自动判断任务完成，错误不重试、不回退。供应商必须支持已定义的图像及 JSON 协议，但本版不保证任意服务兼容或识别准确率。学习启动入口不发布。详见 [API 接入](docs/development/EXTERNAL_VISION_API.md)、[Agent 组合协议](docs/development/AGENT_BATCH_PROTOCOL.md) 与 [Agent 视觉设计](docs/development/AGENT_VISION_BACKENDS_DESIGN.md)。

This release includes `agent_current`, `agent_delegate`, external `external_api` grounding and resumable Agent commands. Agent routes need no local VISTA/OCR weights; `read_text` returns the original image to the Agent. The API route sends the current screenshot to its configured endpoint and passes grounding to the shared executor; it neither judges task completion nor retries or falls back on errors. Providers must support the documented image/JSON protocol, but compatibility and accuracy are not guaranteed for every provider. Learning startup entrypoints are excluded. See the [API guide](docs/development/EXTERNAL_VISION_API.md), [Agent batch protocol](docs/development/AGENT_BATCH_PROTOCOL.md) and [Agent vision design](docs/development/AGENT_VISION_BACKENDS_DESIGN.md).

## Included / 包含

- 八个执行模块迁入 `app.execution`，旧路径为同对象别名，保留类身份及 monkeypatch 传播；原 owner 与公共动作 API 不变。 / Eight execution modules move to `app.execution` with same-object legacy aliases, preserving class identity, patch propagation, owner and public action API. See [模块边界 / Boundaries](docs/EXECUTION_MODULE_BOUNDARIES.md).
- `OptionalJudgment`／`ModelUsage` 仅为未接线合同，不新增公开判断工具或生产模型调用；默认关闭，不采集判断证据、不联网、不授权输入，未知用量保持 null。 / Optional judgment/usage remain unwired contracts without public judgment tools or production model calls; inactive judgment creates no evidence or transport and grants no input authority. Unknown usage stays null. See [合同 / Contract](docs/OPTIONAL_JUDGMENT_AND_MODEL_USAGE.md).

- MCP stdio runtime with seven tools, including `instant_run` and bounded `input_sequence`.
- Fresh visible-image OCR, compact original-image receipts, 23 editing keys, window/session lifecycle and explicit cleanup verification.
- Conditional observation for a known UIA text/control marker; default waits and confirmation boundaries are unchanged.
- Bilingual setup and agent guidance, plus verification reports under `docs/verification/`.
- Installed desktop app discovery and launch by name/ID/path; automatic desktop target resolution. / 安装应用发现与名称/ID/路径启动，桌面目标自动解析。
- Structured model startup/cleanup diagnostics, retained-owner cleanup retry and unresolved-session start rejection. / 模型诊断、保留原 owner 的清理重试与结构化启动拒绝。
- `form_fill` through existing tools: 1–32 text/date/dropdown/checkbox/radio fields with partial receipts and remaining indexes. Optional `tab_sequence` verifies each named writable text field after Tab; default `recognize_each` supports mixed fields. Unique current UIA text geometry may precede visual inference. / 通过既有工具组合填写 1–32 项，返回完成与剩余索引；可选 Tab 续填逐项核对标签，默认逐项识别支持混合字段，唯一当前文本框几何可先于视觉定位。See / 参见 [form-fill contract / 表单契约](docs/verification/EXECUTION_FORM_FILL.md).
- Shared label, popup, date and native-file-dialog fixes; JSON-quoted labels preserve embedded quotes and backslashes rather than selecting a truncated name. No new MCP tool, spreadsheet editing, automatic final submission or replay. / 通用标签、弹窗、日期及原生文件选择修复；转义标签不再截断为另一字段名。不新增 MCP 工具、电子表格编辑、自动提交或重放。
- Learning GUI/STDIO startup entrypoints are excluded. Shared historically named runtime dependencies remain; no new lightweight-learning code or tools are included. / 排除学习 GUI/STDIO 启动入口，保留共用依赖；不带入新轻量学习代码和工具。

## Evidence and limits / 证据与边界

- Source live evidence includes repeated mixed eight-field forms, named-text Tab batches, invalid-option interruption/recovery and native synthetic-file selection/cancel/reopen. See [batch acceptance](docs/verification/BATCH_FORM_LIVE_ACCEPTANCE.md). These source results are not frozen-candidate or independent acceptance. / 源码实测包括混合八项连续填写、具名 Tab 组合、非法选项中断恢复、虚构附件选择及取消重开；不能代替冻结包与独立验收。
- Historical test.7 results, counts and retained failures are in the [test.7 acceptance record](docs/verification/TEST7_CANDIDATE_ACCEPTANCE.md); they are not v0.1.0 evidence. / test.7 的历史结果、数量和首次失败见其验收记录，不计作 v0.1.0 证据。
- Visual multi-select, custom date widgets, automatic option scrolling and arbitrary websites are not universally supported. Model localization may refuse a target; partial completion must be inspected rather than automatically replayed. / 视觉多选、自定义日期控件、自动滚动选项和任意网站尚非通用支持；定位可拒绝，需检查部分结果而非自动重放。
- Final documentation may differ from the frozen candidate; all non-document runtime/configuration/test files must match its manifest before archiving. / 最终文档可更新，归档前所有非文档运行时／配置／测试文件必须与冻结验收包摘要一致。
- This does not claim cross-site accuracy, whole-page completion, unattended automation, arbitrary-provider compatibility or accuracy, universal hardware support, or support for payment, sending, deletion or final submission.
- Models, dependencies and user data are not shipped. Use [FRIEND_SETUP.md](FRIEND_SETUP.md), then run no-input smoke before explicitly authorizing supervised low-risk input.

The package builder is `scripts/build_instant_bundle.py`. The bundle is expected to contain maintained source, `README.md`, `AGENT_GUIDE.md`, `FRIEND_SETUP.md`, `RELEASE_SCOPE.md`, `CHANGELOG.md`, `docs/verification/` and scripts. Run package validation and the acceptance plan before publication.
