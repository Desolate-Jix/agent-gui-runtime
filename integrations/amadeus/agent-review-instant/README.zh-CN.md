# Amadeus Windows 桌面操作扩展 · 0.0.10

[English](README.md) · [下载连接器](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/amadeus-extension-v0.0.10) · [安装 Runtime 0.1.14](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.14)

**让 Pi 帮你操作 Windows 软件。** 例如搜索网页、编辑笔记或浏览文件夹。Runtime 负责识别控件、点击、输入并截图，Pi 检查操作结果。无法确认时，先停下来。

**在日常任务中学会重复操作。** 在学习工作台勾选一次自动学习，下一次打开 Work 时照常描述需求即可。Pi 可以查找匹配的功能，使用当前数据并检查结果。例如，在另一张工作表中复用打开图表菜单的步骤，数据仍由 Agent 根据本次任务选择。开启学习不等于授权未来任务，也不保证每次示范都能生成可复用的功能。

## 需要安装什么

1. 在 Windows x64 上单独安装 [GUI Runtime 0.1.14](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.14/AgentGUIRuntimeExecution-Setup.exe)，参阅 [Runtime 安装指南](https://github.com/Desolate-Jix/agent-gui-runtime/blob/instant-v0.1.14/FRIEND_SETUP.md#中文)。更新、停止和卸载由你管理。
2. 使用支持 Pi、原生 Streamable HTTP MCP 与 Skill 的 Amadeus。扩展提供连接声明和操作说明，不能代装或启动 Runtime。沿用相同地址和令牌时，0.0.8 和 0.0.9 用户无需迁移连接设置。
3. 下列两种 Runtime 服务**任选其一**。只授权本次任务。需要看图判断时，请使用能查看返回图片的 Pi 模型。截图和任务信息可能发送给你选择的模型服务，服务可能收费。无需本地 GPU。

[安装包](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/amadeus-extension-v0.0.10/amadeus_agent_gui_runtime-0.0.10-py3-none-any.whl) · [源代码](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/amadeus-extension-v0.0.10/extension-source-0.0.10.zip) · [预检结果](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/amadeus-extension-v0.0.10/preflight.json) · [验证范围](https://github.com/Desolate-Jix/agent-gui-runtime/blob/amadeus-extension-v0.0.10/docs/releases/AMADEUS_CONNECTOR_0010.md)

## A. 让 Pi 与学习工作台共用服务

在 Runtime 安装目录打开 PowerShell，首次运行以下三行。下次启动只需运行最后两行。使用私下保存的 32–256 字符 URL 安全随机本机令牌，例如 `secrets.token_urlsafe(32)` 生成的值。不要写入聊天、网址或日志。

```powershell
.\scripts\setup_function_learning.ps1 -NoLaunch
$env:AGENT_GUI_MCP_TOKEN = [System.Net.NetworkCredential]::new('', (Read-Host 'Local MCP token' -AsSecureString)).Password
.\scripts\start_function_learning.ps1 -Mode agent -Port 17665
```

- 确认要执行桌面任务时，在启动命令末尾加上 `-AllowLocalInput`。默认禁止输入，打开该选项也会关闭自动风险拦截。它不授予提交表单、付款或执行无关操作的权限。
- 打开控制台显示的 **Learning Studio** 地址，勾选「自动学习并复用已完成的固定操作」，保持服务运行。以后使用同一数据目录。若自定义功能库，请在配置和启动时都传入相同的 `-DataRoot`。同一桌面只保留一个输入执行者。
- 按下方说明连接 Pi。可以先在测试窗口里说「打开查看菜单，放大一级，保持正文不变」，再换一份文档说「这份笔记再调大一档」。Pi 根据当前应用、原始截图和回执核对结果。匹配到草稿后，需要先试运行并核验结果。遇到多个候选、控件变化或证据不完整时，可能需要重新定位或停止。实际保存内容可在工作台查看。
- 此路线使用 `agent_current`。Pi 需要能查看实际图片，并按原图回传绑定的定位结果。无需单独配置 Runtime 视觉密钥。**GPT Live 为可选辅助，默认关闭**，需另行授权观察器。连接器不提供观察器、录制服务或 Live 凭据。

## B. 沿用外部视觉 API

如果原来使用独立的视觉和 Decision 服务，可以继续使用以下方式和原连接字段。单独启动此服务不会打开共享工作台。不要在同一端口同时启动两个示例。

先安装 Runtime；若 setup 提示需要 `uv`，先安装它。将 `configs/vision-api-openai-luna.example.json` 和 `configs/decision-profile.visual-execution.example.json` 复制为私有 profile，按 Runtime 指南配置 endpoint、模型和任务条件，明确保留 Decision 阈值及普通复核策略。识别／审核使用的截图和任务信息会发送给选定的模型服务；服务可能按调用收费，本 wheel 不含模型服务或 API 额度。各 profile 的 `api_key_env` 只设置在 Runtime 进程环境中；示例使用 `OPENAI_API_KEY`，不能放入连接器设置。

生成并私下保存 32–256 字符、强随机且 URL-safe 的**本机连接密钥**，例如在可信 Python 环境中使用 `secrets.token_urlsafe(32)`。它与所有模型服务 API Key 不同。用不回显的提示输入密钥，再在独立控制台启动服务：

```powershell
$RuntimeRoot = 'C:\Path\To\Runtime'
$RuntimeData = 'C:\Path\To\GuiRuntimeData'
$VisionProfile = 'C:\Path\To\Config\vision-api.json'
$DecisionProfile = 'C:\Path\To\Config\decision.json'
$env:OPENAI_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'Provider API key' -AsSecureString)).Password
$env:AGENT_GUI_MCP_TOKEN = [System.Net.NetworkCredential]::new('', (Read-Host 'Local MCP connection token' -AsSecureString)).Password
Set-Location -LiteralPath $RuntimeRoot
& '.\scripts\setup_instant.ps1' -RecognitionSource external_api -ApiProfile $VisionProfile -DataDirectory $RuntimeData
& '.\.venv-agent\Scripts\python.exe' -I -B -X utf8 scripts/start_instant_mcp_http.py `
  --data-dir $RuntimeData --port 17665 --recognition-source external_api `
  --api-profile $VisionProfile --decision-profile $DecisionProfile
```

setup 运行一次即可，可能下载锁定依赖；它生成的独立 stdio MCP 配置不需要再导入本连接器。省略 `-PythonVersion` 可沿用既有受支持的 API 环境；明确选择其他小版本时，需另建环境，不能原地覆盖。Amadeus 使用服务期间，保持该控制台运行。

输入默认禁用。仅在明确授权桌面任务后，在最后的启动命令加入原有 `--allow-local-input` 参数。**这个选项也会关闭自动风险拦截。** 连接密钥用于认证，不代表允许任意点击、提交、付款或修改无关文件。服务仅绑定 `127.0.0.1`，在处理 MCP 前验证 Host 并拒绝浏览器 Origin 请求头。不要通过公网绑定、隧道或反向代理暴露服务。

## 安装与连接

1. 使用支持原生 Streamable HTTP MCP 和 Skill 的 Amadeus 构建，将实际安装版本与上方验收记录中的版本核对。
2. 下载并在 Settings → Extensions 安装 **0.0.10 wheel**，检查身份和披露；安装后初始禁用。
3. 将 `runtime_url` 填为 `http://127.0.0.1:17665/mcp` 或所选端口，只使用可信的本机 Runtime。secret `connection_token` 填入启动 Runtime 控制台使用的同一本机密钥，不能填模型 API Key。
4. MCP 和 Skill 均绑定 Pi，明确启用并应用 backend restart，再开新 Work。保存配置不证明它已加载。
5. 查看 MCP 初始化报告的版本和实际发现的工具，再在申请输入前读取 `instant_status`。必要工具为 `instant_start`、`instant_status`、`instant_run`、`instant_result`、`instant_image`、`instant_stop`；其 schema 须支持随包 Skill 描述的 task-plan、原命令状态及审核／继续操作。实际进入审核状态时核对服务返回的真实 recipe。这是人工核对，不是自动兼容认证。

连接器不能启动、安装、升级或重新配置外部 Runtime，也不接收模型服务 API Key。`network: ["*"]` 披露可配置 HTTP 访问，不是 OS 沙箱或桌面操作授权。

输入前请检查实际运行版本、鉴权、原图传递及审核与继续能力。Runtime 0.1.6 只是 HTTP MCP 协议起点，后续版本需逐一核对。学习还需要 `instant_memory` 和功能发现能力。缺少必要能力时停止。Amadeus 使用 Python 3.12，Runtime 使用单独的 Python 3.11 或 3.12 环境。如需交给用户接手，请在任务开始前自行打开目标应用。

## 一个最小可复现任务

使用合成临时目录，不打开个人文件。请自行安装 7-Zip。连接 Pi 前，手动在新的临时根目录下准备两个空目录，例如：

```powershell
$FixtureRoot = Join-Path $env:TEMP ('amadeus-gui-demo-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path (Join-Path $FixtureRoot 'Documents\Reports'), (Join-Path $FixtureRoot 'Documents\Receipts')
$FixtureRoot
```

手动打开一个新的 7-Zip File Manager 窗口，定位到这个确切根目录，记下实际路径，再让 Pi 选择已观察到的该窗口。预备窗口属于操作员；选择窗口不会使它变成本任务自有窗口。明确启用本机输入后，仅授权以下任务：

> 在已准备好、位于 `<实际 FixtureRoot>` 的 7-Zip 窗口内，仅做目录导航：打开 Documents，打开 Reports，向上一次，再打开 Receipts。核对显示路径为 `<实际 FixtureRoot>\Documents\Receipts`。不得创建、改名、删除、编辑、压缩、解压、输入凭证、打开其他位置或关闭操作员预备的窗口。输入状态不明或审核没有有效票据时，停止并报告。任务后结算原回执，并核实 Runtime 宿主清理。

验收要求为原四步导航全部成功、绑定图像证明最终路径、目录树未变及宿主清理通过。报告任何 Main 审核或人工协助。启动确认、待定回执或未查看的截图均不算成功。本任务不授权写入外部数据，测试目录由操作员事先手动建立；示例只覆盖目录导航，不覆盖压缩／解压，也不是性能基准。

## 任务、审核与收尾

使用随包 [Skill](https://github.com/Desolate-Jix/agent-gui-runtime/blob/amadeus-extension-v0.0.10/integrations/amadeus/agent-review-instant/src/amadeus_agent_gui/skills/gui-execution/SKILL.md) 和[参考](https://github.com/Desolate-Jix/agent-gui-runtime/blob/amadeus-extension-v0.0.10/integrations/amadeus/agent-review-instant/src/amadeus_agent_gui/skills/gui-execution/references/runtime.md)。完整 Work 保持同一个 MCP 连接及一个输入所有者。待定、未知或中断的输入保留原 request／run／command ID，不能为了延长等待而换 ID 重放。

遇到真实 `pre_action_review_packet.v1` 时，用新的状态请求读取原 job，查看该状态请求绑定的 **before 图像**，复制返回的 review recipe，再使用单独返回的 continue recipe。审核本身不点击；继续保留原 job／候选，派发一次前仍须通过新截图的目标区域核对及现有输入门禁。遇到 `field_review_packet.v1` 时，查看已输入文字的绑定 **after 图像**，继续不会重输。文字审核不批准输入前候选，也不证明后续提交成功。没有真实可续票据或证据已过期时，停止并报告原状态。

历史 Pi 证据使用原生缩放后的完整绑定帧，不能声称收到原 PNG 的相同字节。受控、带协助的 0.0.4／0.1.6 实测只证明所述恢复范围，不证明无人准确率、速度或新组合验收。

仅按返回的窗口身份关闭本任务启动的窗口，并核对 `window_closed`；上例操作员预备的窗口应保留。随后调用 `instant_stop` 并查询至 `host_alive=false`、`pending_ids=[]`、`cleanup_verified=true`。之后才能释放 HTTP MCP 所有者，使其他 Work 连接。断线不等于取消或清理。禁用／移除连接器改变 Host 侧连接配置，后端变更遵循 Host 的重启要求；不会停止或卸载外部 Runtime，也不删除它的数据。先完成清理再禁用／移除；如需停用独立服务，再明确关闭它。

## 错误排查与恢复

| 症状 | 核对与处理 |
| --- | --- |
| 拒绝连接、超时或没有工具 | 确认 Runtime 控制台仍在运行、setup 成功，`runtime_url` 使用实际本机端口及 `/mcp`。从未启动服务时，按上方命令启动；其他所有者／输入未结算时，不另起第二份服务。 |
| HTTP 401／`authentication_required` | 两处本机密钥必须相同。secret `connection_token` 填本机密钥，不能填模型 API Key；不要把密钥粘进日志。必须更换 daemon 密钥时，先结算旧任务并完成清理，再明确重启并连接。 |
| HTTP 404、421 或 403 | 通过 Amadeus 原生 MCP 客户端直连 `http://127.0.0.1:<port>/mcp`，核对 endpoint／端口，移除代理或浏览器路线；服务拒绝无效 Host 或浏览器 Origin 请求头。 |
| 缺少 HTTP、工具、schema 或审核／继续 recipe | 人工核对安装版本、MCP 报告的 Runtime 版本及实际 schema。0.1.5 无法提供本连接器服务。合同不受支持时，在新输入前停止；结算旧所有者后，单独安装／配置推荐 Runtime 并重新核对。不伪造票据，不默认后续版本兼容。 |
| 输入禁用或模型／profile 错误 | 在 Runtime 控制台核对私有 API／Decision profile 及其环境变量名。仅为授权任务启用 `--allow-local-input`，并记住它会关闭自动风险拦截。不改阈值／提示词以强行通过；更改启动配置前先结算当前任务。 |
| 输入期间取消请求、超时或断线 | 保留原 ID，检查原状态／结果；取消必须确认到终态才算完成。原活动连接仍可用时，按真实 cancel／status recipe 等待结算，再清理。连接已丢失时，保留诊断并停止，交操作员恢复；新 Work 不是旧 MCP 所有者。未知输入绝不重放。 |
| `input_owner_conflict`、`runtime_cleanup_required` 或旧 owner 未释放 | 回到原活动 Work，结算待定回执、关闭其自有窗口、调用 `instant_stop`、核实全部清理条件后释放原生会话。读取 `cleanup_pending` 诊断，解除具体阻塞后仅重试清理。原 owner 已不可用时，保留证据并请求 Runtime 维护帮助；不得抢占所有权、删除队列／锁／会话记录或反复重连／重启绕过门禁。 |

Pi 断线或报告 owner 冲突后，`instant_recovery_preview` 和 `instant_recover_session` 两个工具仍**仅限操作员使用**；Pi 不得调用它们接管旧会话或续跑工作流。这不移除原活动会话中 Main 对绑定图像审核／继续的路径：该路径保留原 job 及现有输入门禁。结算诊断及 Runtime 0.1.8 迁移详见 [Runtime 结算恢复指南](https://github.com/Desolate-Jix/agent-gui-runtime/blob/instant-v0.1.14/docs/RUNTIME_018_SETTLEMENT_RECOVERY.md)。Runtime 0.1.11 修复了从未尝试启动 Runtime 的已初始化 HTTP 所有者无法释放的问题。仅当服务端生命周期证据证明从未尝试 start、未附着资源且无 pending 时，DELETE 才允许 `cleanup_verified=false`；仅有初始 phase 或 `host_alive=false` 不足以放行。已尝试／失败的启动、活动或未知工作、未核验清理仍走原门禁，`cleanup_verified=true` 路线不变。这只释放未使用的传输所有者，不结算任务或恢复工作流；不要仅为释放未使用 owner 而启动／停止宿主或调用恢复。

Runtime 0.1.10 将 `task_plan` 输入结算验证扩展到证据完整的拒绝控制请求和成功的 `observe` 请求。拒绝须有原始持久化的派发前证明，错误字符串本身不能证明零输入；成功观察须绑定原截图及账本证据。`recover`、`resume_pre_dispatch` 的结算仍未具备资格，本版不声称支持。按指南通过正式维护的结算入口核对保留证据。保留原证据；未知结算不能证明没有执行输入。

## 版本变化与安装用途

**0.0.10** 在商店的中英文简介中补全安装前提，新增 Pi 在 Runtime 0.1.14 中发现、试用和复用已学习操作的说明。连接字段和权限不变。

### 历史版本

**0.0.9** 更新商店名称、简介及中英文介绍，先说明 Runtime 能帮你完成什么桌面任务、为什么安装，以及使用前需要准备什么。连接字段、权限、HTTP 接口和执行／审核行为与 0.0.8 相同，已有 0.0.8 配置无需迁移。Runtime 仍需单独安装，当时推荐 0.1.11。本次仅更新文案与元数据，不新增 GUI 性能或兼容性结论。

上一版记录：

0.0.8 更新包元数据及双语安装／恢复说明，并为未启动 owner 释放修复推荐 Runtime 0.1.11；确切检查及未完成资格见 [Runtime 发行验证记录](https://github.com/Desolate-Jix/agent-gui-runtime/blob/instant-v0.1.11/docs/releases/EXECUTION_0111_20261028.md)。Runtime 修复单独交付，本 wheel 不改变连接配置、权限或输入执行。既有 0.0.3／0.0.4／0.0.5／0.0.6／0.0.7 的 `runtime_url`、`connection_token` 无需迁移。历史 0.0.2 stdio 启动器及早期版本产物保持原样。从 0.0.2 迁移时，Runtime 路径、profile、模型密钥与本机输入选项改在独立服务配置，并明确填写两个连接器配置；不能把旧模型密钥当作连接密钥。

作者发布、wheel／预检、协议检查、安装态 GUI 执行、独立商店批准分别记录。请按链接结果的确切范围及版本阅读；安装本连接器不能证明特定 Runtime／Amadeus 组合已通过验收。

连接器代码采用 ISC；Runtime 与第三方许可证分别保留。wheel 不含用户数据、真实 profile、密钥、模型权重或 Runtime 载荷。
