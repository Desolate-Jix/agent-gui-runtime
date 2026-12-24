# Agent GUI Runtime 0.1.14 · Function Learning / 功能学习

[English](#english) · [中文](#中文) · [Release notes / 发布说明](docs/releases/FUNCTION_LEARNING_0114.md)

## English

**Turn on learning once, then ask your agent to do ordinary work.** For example, learn the clicks for zooming in on a note. On another note, the agent can recognize the same request in different words and check the new zoom level.

### 1. Install or upgrade on Windows x64

- **New installation.** Install [uv](https://docs.astral.sh/uv/getting-started/installation/), open a new PowerShell window and check `uv --version`. Run the [Windows installer](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.14/AgentGUIRuntimeExecution-Setup.exe). It installs for your Windows account. The folder name still ends in `Preview` for compatibility. The first setup needs internet access to prepare Python and dependencies, including CPU text recognition for learned buttons.
- **Upgrade from 0.1.13.** Dependencies are unchanged. Finish active tasks, resolve pending receipts, stop Runtime and close the workbench. Back up your data folder and local client configuration outside the installation. Run the new EXE over the managed installation, then run the setup below. Keep the existing environment, settings and library. The installer refuses conflicting modified files, active sessions and unfinished updates. [Resolve update or cleanup failures](docs/RUNTIME_UPDATES.md) before retrying.
- **From 0.1.12.** The CPU text recognition dependencies changed in 0.1.13. If the updater reports `manual_install_required_dependencies_changed`, use the EXE as described above and run the setup commands below.
- **Portable ZIP.** Extract `AgentGUIRuntime-0.1.14.zip` from the [release and checksums](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.14) into a fresh, short, writable local path. In the first command below, use your extracted folder containing `scripts`, for example `D:\R14\AgentGUIRuntime`. Keep the old folder until you have checked the new one. Update any client launch paths and reuse the original data directory.

Run in PowerShell. Setup uses uv to prepare Python 3.12 on a new installation. It can reuse an existing Python 3.11 or 3.12 `.venv-agent` environment and install missing OCR dependencies without rewriting client configuration. The last command checks imports and prints paths without starting a desktop session.

```powershell
Set-Location -LiteralPath (Join-Path $env:LOCALAPPDATA 'Programs\AgentGUIRuntimeExecutionPreview')
.\scripts\setup_function_learning.ps1 -NoLaunch
.\scripts\start_function_learning.ps1 -Check
```

### 2. Connect the agent and workbench

Choose **one** route. Keep one agent in control of desktop input at a time.

**New connection, shared service.** Use an image-capable agent with local Streamable HTTP MCP support. Create a dedicated random connection token in a password manager, for example 48 random letters and digits. Store it in your client's bearer token field. In the same PowerShell window, enter the same token at the hidden prompt. Skip the first line if `AGENT_GUI_MCP_TOKEN` is already set. Keep this terminal open.

```powershell
$env:AGENT_GUI_MCP_TOKEN = [System.Net.NetworkCredential]::new('', (Read-Host 'Local MCP token' -AsSecureString)).Password
.\scripts\start_function_learning.ps1 -Mode agent -AllowLocalInput
```

- Connect the client to `http://127.0.0.1:17675/mcp` using that bearer token. Open the **Learning Studio** link printed by the service in a browser. Keep the token out of the URL and chat. It authenticates this local connection only.
- `-AllowLocalInput` permits real mouse and keyboard actions for this session. Omit it for inspection only. The learning preference does not grant input access. The current agent can inspect screenshots without a separate vision provider or GPU. Its own service fees and data policy still apply.

**Existing agent connection, separate workbench.** Keep your existing client and open **Agent GUI Runtime Function Learning** from Start. Open the local address it prints. This shortcut starts the workbench alone. To use a custom library, run `.\scripts\setup_function_learning.ps1 -DataRoot 'D:\MyRuntimeData'` instead, substituting the connected agent's actual `--data-dir`. With the shared service, pass the same `-DataRoot` to `start_function_learning.ps1`.

The data root is the **parent** of `memory-library`. The default is `%LOCALAPPDATA%\AgentGUIRuntime\data`. If only the preview library exists, the workbench reuses `%LOCALAPPDATA%\AgentGuiRuntime\FunctionLearningPreview\data`. Libraries are never merged. If the workbench looks empty, compare its printed path with the agent's actual data directory before teaching again.

### 3. Try it with two notes

1. In the workbench, check **Automatically learn and reuse completed fixed actions**. Refresh to confirm it stayed on. This preference belongs to the local library. You can close the browser tab while the service runs.
2. Open a sample note in Notepad. Ask “Use Notepad's menus to zoom in one level. Keep the text unchanged and tell me the zoom before and after.” The agent checks the result. Runtime keeps eligible fixed clicks with screenshots, which can include visible document content.
3. Open another sample note in a new chat with the same library. Ask “Make this note one notch larger without editing it. Check the zoom.” A matching function gets a trial on the current screen. The agent checks the result before enabling that revision. Later matching tasks can reuse it. You can check the saved functions in the workbench.

The agent chooses the function by meaning and still handles changing data and final checks. Some successful actions lack enough evidence for reuse. If an action seems stuck, ask the agent to check its original receipt before any further input. [Learning and form handoff](docs/releases/FUNCTION_LEARNING_0114.md#english) · [Execution options](docs/EXECUTION_GUIDE.md)

### 4. Try a sample form

Use a test page with three labelled text boxes and fictional data. Ask “Enter Ada, Example and Wellington in First name, Last name and City. Verify every value. Leave the form open for my review without submitting.” A compatible agent can send the fields together. Runtime checks each target and value. If a check fails, inspect the original receipt before continuing. [Form checks and handoff](docs/verification/FORM_REVIEW_HANDOFF.md)

## 中文

**勾选一次自动学习，以后照常给 Agent 下任务。** 例如，让它学会在记事本里通过菜单放大显示比例。下次换一份笔记、换个说法，Agent 仍能选择相同功能，并核对这次的缩放比例。

### 1. 在 Windows x64 安装或升级

- **首次安装。** 安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，新开 PowerShell 窗口，运行 `uv --version`。打开 [Windows 安装器](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.14/AgentGUIRuntimeExecution-Setup.exe)，安装到当前 Windows 用户目录。为兼容旧安装，目录名仍以 `Preview` 结尾。首次配置需联网准备 Python 和依赖，包括用于核对已学按钮文字的 CPU 识别组件。
- **从 0.1.13 升级。** 本版依赖未变。先完成任务，核清待处理回执，正常停止 Runtime 并关闭工作台。将数据目录和本地客户端配置备份到安装目录外。运行新版 EXE 更新原安装，再执行下方环境配置命令。保留原环境、配置和功能库。若存在同名文件被修改、会话未结束或更新中断等情况，安装器会停止覆盖。请先[处理更新或清理问题](docs/RUNTIME_UPDATES.zh-CN.md)再重试。
- **从 0.1.12 升级。** 0.1.13 引入了 CPU 文字识别依赖。如果更新器提示 `manual_install_required_dependencies_changed`，请按上一条使用 EXE 安装，再执行下方环境配置命令。
- **便携 ZIP。** 在[发布页及校验清单](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.14)下载 `AgentGUIRuntime-0.1.14.zip`，解压到全新、可写的本地短路径。将下方第一条命令中的位置换成解压后包含 `scripts` 的目录，例如 `D:\R14\AgentGUIRuntime`。验证新版前保留旧目录。修改客户端启动路径，继续使用原数据目录。

在 PowerShell 中运行以下命令。新安装默认通过 uv 准备 Python 3.12。已有 Python 3.11 或 3.12 的 `.venv-agent` 环境可继续使用，配置脚本会补装缺失的 OCR 依赖并保留客户端配置。最后一条命令检查依赖、显示路径，不启动桌面会话。

```powershell
Set-Location -LiteralPath (Join-Path $env:LOCALAPPDATA 'Programs\AgentGUIRuntimeExecutionPreview')
.\scripts\setup_function_learning.ps1 -NoLaunch
.\scripts\start_function_learning.ps1 -Check
```

### 2. 连接 Agent 与工作台

以下方式**任选一种**。同一时间只让一个 Agent 操作桌面。

**新接入，Agent 与工作台共用一个服务。** 使用能看图且支持本机 Streamable HTTP MCP 的 Agent。用密码管理器新建独立的随机连接密钥，例如 48 位随机字母和数字，保存到客户端的 Bearer 密钥字段。在刚才的 PowerShell 窗口中运行以下命令，按隐藏输入提示填写同一密钥。如果已设置 `AGENT_GUI_MCP_TOKEN`，可跳过第一行。使用期间保持终端开启。

```powershell
$env:AGENT_GUI_MCP_TOKEN = [System.Net.NetworkCredential]::new('', (Read-Host 'Local MCP token' -AsSecureString)).Password
.\scripts\start_function_learning.ps1 -Mode agent -AllowLocalInput
```

- 客户端使用该 Bearer 密钥连接 `http://127.0.0.1:17675/mcp`。在浏览器中打开服务打印的 **Learning Studio** 地址。密钥仅用于本机连接，请勿填入网址或聊天消息。
- `-AllowLocalInput` 允许本次会话操作真实鼠标和键盘。仅查看时可去掉该参数。自动学习开关与输入授权相互独立。当前 Agent 可直接看图，无需额外视觉服务或显卡。Agent 自身的服务费用与数据规则仍适用。

**已有 Agent 连接，单独打开工作台。** 保留现有客户端，从开始菜单打开 **Agent GUI Runtime Function Learning**，访问它打印的本机地址。这个快捷方式单独启动工作台。如果使用自定义功能库，请改为运行 `.\scripts\setup_function_learning.ps1 -DataRoot 'D:\MyRuntimeData'`，将示例目录换成已连接 Agent 实际使用的 `--data-dir`。共用服务时，在 `start_function_learning.ps1` 后添加相同的 `-DataRoot`。

数据目录是 `memory-library` 的**上一级**。默认使用 `%LOCALAPPDATA%\AgentGUIRuntime\data`。如果只存在预览版功能库，工作台会沿用 `%LOCALAPPDATA%\AgentGuiRuntime\FunctionLearningPreview\data`。不同功能库不会自动合并。工作台看起来空白时，先比较它打印的路径与 Agent 实际使用的数据目录，再决定是否重新示范。

### 3. 用两份笔记试一下

1. 在工作台勾选 **自动学习并复用已完成的固定操作**，刷新确认仍已勾选。这个选择随本机功能库保存。保留服务运行即可关闭浏览器标签页。
2. 用记事本打开一份示例笔记，告诉 Agent “用记事本的菜单把显示放大一档，保留原文，告诉我操作前后的缩放比例。” Agent 核验结果后，Runtime 会保存证据充分的固定点击及截图。截图可能含有文档中可见的内容。
3. 打开另一份示例笔记，在共用同一功能库的新对话里说“这份笔记看着有点小，帮我调大一级，别改内容，检查缩放比例。” 匹配到功能后，Agent 在当前界面试运行，核验通过再启用该修订。以后遇到相同任务就可复用。可在工作台查看已保存的功能。

Agent 根据任务含义选择功能，继续处理变化的数据和最终结果核验。部分操作即使成功，也可能缺少复用所需的证据。如果操作卡住，请让 Agent 先检查原请求回执，再决定如何继续。[功能学习与表单交回](docs/releases/FUNCTION_LEARNING_0114.md#中文) · [执行模式配置](docs/EXECUTION_GUIDE.zh-CN.md)

### 4. 试填示例表单

选择带有三个文字标签和文本框的测试页面，使用虚构资料。可以对 Agent 说「请在 First name、Last name 和 City 中依次输入 Ada、Example 和 Wellington。逐项核对，保留页面供我审核，不要提交。」兼容的 Agent 可以一次发来这些字段。Runtime 逐项检查目标和输入值。若核验失败，需先查看原始回执再继续。[表单检查与交回审核](docs/verification/FORM_REVIEW_HANDOFF.md)

---

<details>
<summary>Older execution and source-package instructions / 历史执行版与源码包说明</summary>

For 0.1.14 Function Learning, use the instructions above. The older local-model setup below is optional.

使用 0.1.14 功能学习请按上方步骤操作。下方旧版的本地模型安装步骤可选。

> **执行 0.1.8 / Execution 0.1.8:** 当前安装和配置见[中文执行指南](docs/EXECUTION_GUIDE.zh-CN.md#安装与配置)或 [English guide](docs/EXECUTION_GUIDE.md#install-and-configure)。0.1.7 及更早版本须先手动安装本版，之后可使用[确认后更新](docs/RUNTIME_UPDATES.zh-CN.md)。后文保留早期执行源码包说明。默认视觉组合输入需要 Decision auto；无 Decision 时使用显式原生组合输入或基础单步。 / Follow the linked execution guide for current setup. Install 0.1.8 manually from 0.1.7 or earlier to enable [confirmed updates](docs/RUNTIME_UPDATES.md). The sections below retain earlier execution source-package instructions. Default visual sequences require Decision auto; explicit native sequences and basic actions remain available without it.

**Execution 0.1.6 / 执行版 0.1.6:** API/Agent setup recommends Python 3.12; local-model setup below remains Python 3.11. / API／Agent 路线推荐 Python 3.12，下方本地模型路线仍用 3.11。 [English execution setup](docs/EXECUTION_GUIDE.md#install-and-configure) · [中文执行安装](docs/EXECUTION_GUIDE.zh-CN.md#安装与配置) · [Amadeus HTTP MCP 0.0.4](integrations/amadeus/agent-review-instant/README.zh-CN.md). Runtime and Amadeus use separate environments. / Runtime 与 Amadeus 环境分开。

## 执行组件安装说明 / Execution component setup

执行 Setup 交付维护运行时源码，Agent/API 路线仍需按现有 setup/configure 配置用户环境，安装器不替代环境配置。本地源码 setup 使用 execution + vista 依赖组，不要求学习 Qt；本地模型可选。 / Execution Setup delivers maintained source; Agent/API routes require the existing setup/configure environment. Local setup uses execution + vista without learning Qt; local models are optional.

### 可选 Decision 配置 / Optional Decision configuration

未配置 API 可正常使用当前 Agent、明确视觉委派或本地路线；本地模型仅在选择 `local` 时需要。preview.2 的 Decision API 只判断明确结果条件，不替代定位模型。本地图像匹配成功的结果核验零 Decision 请求；没有 API 配置时沿用原审核。 / Ordinary use needs no Decision API configuration. Only local grounding requires model weights. Decisions judge explicit outcome conditions rather than ground targets; a successful local image outcome check sends zero Decision requests, and absent configuration preserves ordinary review.

将执行安装内的 `configs/decision-profile.example.json` 复制到自己的配置目录；默认 `mode=shadow` 提供建议并保留审核。在你已审核的 `scripts/configure_instant_mcp.py` 命令中追加 `--decision-profile <绝对 JSON 路径>`，保持原视觉来源和输入授权参数，再按现有流程重连。PowerShell setup/configure 封装暂不提供该参数。Key 只放在配置指定且实际宿主可见的环境变量中，不写入 JSON 或命令参数；管理员宿主环境也须可见。 / Copy the execution installation's profile example, defaulting to shadow advice with review retained. Add an absolute --decision-profile path to your reviewed Python configurator command while keeping existing vision/input settings, then reconnect. The PowerShell wrappers do not expose this option. Supply the key only through the named environment variable visible to the actual host, including elevation.

只有显式 `auto`、明确条件完全列入 `auto_conditions` 且原证据和回执有效时自动采用。未知、缺失或错窗证据仍保留原请求，不自动重发输入。详见 [Decision 配置及限制](docs/development/DECISION_API.md)。 / Automatic adoption requires explicit auto, an exact allowlisted condition and valid original evidence/receipt. Uncertain or invalid evidence retains the original ticket without input replay. See the configuration guide.

现有脚本有效 `-RecognitionSource` 值为 `agent_current|agent_delegate|external_api|local`。`agent_delegate` 另需 `-DelegateProfile`，`external_api` 另需 `-ApiProfile`；local另需 `-ModelDirectory`，setup按需才加 `-DownloadModel`，本地模型可选。已有API/委派/本地路由沿用，真实供应商连通与准确率未在本轮验收。 / Supported script routes are agent_current, agent_delegate, external_api and local, with their existing profile/model flags. Local models are optional;  No live-provider or accuracy validation is claimed.

> **2026-09-27 后续源码，未发布 / Unreleased source follow-up:** `external_api` 已接入现有执行链；配置完整 API 端点、视觉模型和密钥环境变量名后，可用原有单步与组合命令，API 自动定位，执行仍走公共检查。已发布 test.8 ZIP 仍仅预留 API 适配器，不能按本段当成已更新。 / External API grounding is now wired into the common execution path in source. The published test.8 ZIP remains adapter-only and has not been replaced.

# 朋友试用：安装、模型下载与 Agent 连接 / Friend trial setup

适用范围：Windows x64 即时模式源码预览包。它不是双击即用安装器；包内不含 Python 环境和模型。先完成下面的连接检查，再由人在场监督真实操作。本说明中的 `D:` 路径都只是示例，可换成你自己的磁盘；不要照搬别人电脑生成的 `mcp-config.local.json`。

This guide is for the Windows x64 instant-mode source preview, not a standalone installer. Install dependencies for the chosen route (weights only for local vision), verify the connection, then supervise real input. All `D:` paths are examples. Generate your own configuration instead of copying another machine's local MCP paths.

## Agent 安装与识图 / Agent setup and visual grounding

**以下适用于 test.8 或更新；test.7 不含这些新路由。** `agent_current` 将视觉任务交给当前确实支持图像的 Agent；`agent_delegate` 仅由客户端按显式 profile 选择视觉子 Agent（例如 Astra 主 Agent 显式委派给 Luna）。委派名只是客户端配置标识，不会让宿主继承 API/key、自动创建子 Agent 或切换模型。unknown/unsupported 会停止所选视觉路径，不会偷偷回退到本地 VISTA/OCR 或外部 API。Agent 路线 `read_text` 回传当前原图供 Agent 阅读，不加载本地 OCR。当前执行 0.1.2 的 external_api 已接入真实执行链；需配置服务端点、模型及密钥环境变量，详见[视觉 API 接入](docs/development/EXTERNAL_VISION_API.md)。仅历史 test.8 是预留接口。

**Requires test.8 or later; test.7 does not include these routes.** `agent_current` uses the current agent only when it actually supports images. `agent_delegate` asks the client to select a vision delegate by an explicit profile (for example, an Astra planner explicitly delegates to Luna). A profile is just client configuration: it grants no host API/key access and creates or switches no model automatically. Unknown/unsupported capability stops the selected route; there is no silent fallback to local VISTA/OCR or external API. Agent-route `read_text` returns the current original image for the Agent and does not load local OCR. Execution 0.1.2 supports live external_api grounding using a configured endpoint, model and key environment variable. The adapter-only limitation belongs to historical test.8. See [external API integration](docs/development/EXTERNAL_VISION_API.md).

```powershell
# 当前 Agent 读图。0.1.13 另装 CPU OCR 供已学按钮文字核验。
.\scripts\setup_instant.ps1 -RecognitionSource agent_current -DataDirectory "D:\AgentReviewInstantData"

# 或：客户端已配置视觉委派时使用（vision-luna 是示例配置名）。
.\scripts\setup_instant.ps1 -RecognitionSource agent_delegate -DelegateProfile "vision-luna" -DataDirectory "D:\AgentReviewInstantData"
```

首次安装需要联网。脚本使用独立的 `.venv-agent` 并按哈希锁安装 Windows 依赖，保留原有 `.venv`。Python 与缓存保存在程序目录。Agent 路线不需要 GPU、VISTA、`-ModelDirectory`、`-DownloadModel` 或下文的 `uv sync`。Agent 的运行成本和图像权限由客户端负责。

First setup requires internet access. The script installs hash-locked Windows dependencies into `.venv-agent`, preserves `.venv`, and keeps Python and its cache under the application directory. The Agent route needs no GPU, VISTA, `-ModelDirectory`, `-DownloadModel` or `uv sync`. The client manages the agent's compute costs and image permissions.

0.1.13 在 API/Agent 环境中加入了核对已学按钮文字的 CPU OCR。此前安装过开发版的用户，先结束任务并正常关闭 Runtime，再在新版目录用原识图参数重新运行 `setup_instant.ps1`，加上 `-SkipConfiguration` 保留配置。若定位诊断出现 `local_ocr_failed`，请检查依赖和引擎是否可用。

Runtime 0.1.13 adds CPU OCR to verify learned button labels in API/Agent environments. For an existing development installation, finish active tasks and stop the Runtime. Run `setup_instant.ps1` from the new directory with your original recognition options and `-SkipConfiguration` to preserve configuration. If the diagnostic reports `local_ocr_failed`, check the installed dependencies and OCR engine.

只重建配置 / Regenerate configuration only:

```powershell
.\scripts\configure_instant.ps1 -RecognitionSource agent_current -DataDirectory "D:\AgentReviewInstantData"
```

生成的默认快捷配置仍为管理员入口和真实输入，连接时需要用户处理 UAC；脚本不会自动修改已注册 MCP。先用普通权限做零输入连接自检（不是视觉或点击验收） / The quick config remains elevated real input, requiring UAC on connection, without changing registered MCP entries. First run the non-elevated, no-input connectivity check, which does not validate vision or clicks:

```powershell
.\.venv-agent\Scripts\python.exe scripts\smoke_instant_mcp.py --recognition-source agent_current --data-dir "D:\AgentReviewInstantSmoke" --report "D:\AgentReviewInstant\smoke-report.json"
```

委派检查加 `--recognition-source agent_delegate --delegate-profile vision-luna`，它只检查宿主协议，不会实际调用委派模型。Agent 组合命令会在 grounding 等待时暂停；客户端回传后继续原命令，保留已完成字段且不自动重放。test.8 源码和冻结候选均 2010 项全套测试通过；Codex 已完成两轮真实 Luna 委派混合填写与清理。首个 `CaptureVisibilityError` 保留，并通过明确的新截图和重新选择恢复；两轮耗时 139.013s / 126.147s，含 Agent 等待，不是性能基准；24 张原图摘要已核验。AionUi 同一冻结候选独立验收已派发，任务 `test8-independent-20260927-01`，待返回结果，因此不把 test.8 称作发布版或独立验收通过。**Agent 路线 `read_text` 返回原图给 Agent 阅读，不加载本地 OCR；桌面审核 UI 不包含在轻量依赖中**。见 [接入协议](https://github.com/Desolate-Jix/agent-gui-runtime/blob/main/docs/development/AGENT_BATCH_PROTOCOL.md) 和 [test.8 验收记录](https://github.com/Desolate-Jix/agent-gui-runtime/blob/main/docs/verification/TEST8_CANDIDATE_ACCEPTANCE.md)。

For delegate startup use its source/profile flags; this smoke does not invoke the delegate. Grounding waits suspend and resume the original Agent command, preserving completed fields without replay. Source and frozen candidate suites each pass 2010 checks; Codex completed two real Luna-delegated mixed-form runs and cleanup on the frozen candidate. The first `CaptureVisibilityError` is retained; recovery used explicit fresh capture and reselection. Per-run wall times (139.013s / 126.147s) include Agent waits and are not performance benchmarks; 24 original-image hashes were checked. AionUi acceptance of the same candidate has been dispatched (`test8-independent-20260927-01`), with result pending, so test.8 is not called released or independently accepted. **Agent read_text returns the original image without local OCR; the desktop review UI is excluded**. See the [batch protocol](https://github.com/Desolate-Jix/agent-gui-runtime/blob/main/docs/development/AGENT_BATCH_PROTOCOL.md) and [test.8 acceptance record](https://github.com/Desolate-Jix/agent-gui-runtime/blob/main/docs/verification/TEST8_CANDIDATE_ACCEPTANCE.md).

## 本次测试版快捷入口 / Quick setup for this test edition

本次要求的运行方式是 **管理员 MCP + 自动安全拦截关闭**。下列脚本按这个方式生成配置，不给整个 Agent 软件提权。操作必须有人监督。Windows 的 UAC 和窗口／坐标完整性检查不会删除。

This edition's quick script configures **administrator MCP with automatic safety interception disabled**. It does not elevate the entire Agent application. Supervise real operations; UAC and window/coordinate integrity checks remain.

先安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，进入解压后的程序目录。下面将安装较大依赖并下载约 9.1 GB 模型（全部磁盘空间规划见下一节）：

```powershell
.\scripts\setup_instant.ps1 -ModelDirectory "D:\AgentReviewModels\VISTA-4B" -DataDirectory "D:\AgentReviewInstantData" -DownloadModel
```

已有完整环境和模型，只生成配置：

```powershell
.\scripts\configure_instant.ps1 -ModelDirectory "D:\AgentReviewModels\VISTA-4B" -DataDirectory "D:\AgentReviewInstantData"
```

前者将 uv 缓存及管理的 Python 放在解压目录的 `.setup-cache`、`.python`，避免默认占用系统盘；不覆盖已有模型，不打包虚拟环境。任一步失败即停止。两个脚本都支持 `-WhatIf` 先查看将执行什么。如果系统阻止脚本，先审阅文件并按组织政策处理，不需要修改全局执行策略；也可按下文逐条命令操作。生成后按第 4 节合并同名 MCP 配置；UAC 弹出时由用户确认。

The setup script installs locked dependencies and optionally downloads official weights. The configuration-only script reuses your environment/model. Setup keeps uv cache/managed Python on the extracted program's drive and stops on failure. Use `-WhatIf` to preview. If PowerShell policy blocks scripts, review the files and follow your organization's policy or use the manual commands below; no global policy change is required. Merge the resulting MCP entry and confirm UAC when connecting.

下文保留逐步／普通权限配置作为排错参考；**本次管理员测试版用上面的快捷脚本**。连接等待设置建议至少 180 秒，但连接器不能替你自动确认或取消 UAC。

Manual/non-elevated configuration remains below for diagnostics; the quick scripts implement this administrator test edition. Allow at least 180 seconds in your MCP client, but the connector cannot approve or dismiss UAC for you.

## 1. 准备目录与设备 / Prepare folders and hardware

建议分开存放，更新程序时不会混入测试记录：

| 用途 / Purpose | 示例 / Example |
| --- | --- |
| 解压后的程序 / Extracted application | `D:\AgentReviewInstant` |
| VISTA 模型 / Model weights | `D:\AgentReviewModels\VISTA-4B` |
| 实测记录 / Trial data | `D:\AgentReviewInstantData` |
| 首次连接检查 / Initial smoke data | `D:\AgentReviewInstantSmoke` |

- 使用 Windows x64；锁定环境是 **Python 3.11**，不是 3.12 或更高版本。
- 当前依赖使用 CUDA 13.0 版 PyTorch；需要匹配的 NVIDIA GPU／驱动。CPU、AMD GPU、不同显卡容量及驱动组合尚未作为本预览包的兼容性承诺。
- 模型目录约 **9.1 GB**；其中官方 `model.safetensors` 页面标示 **9.08 GB**，约 **8.46 GiB**。这不是安装总空间：Python、PyTorch、下载缓存和截图记录还会占用额外空间。[官方模型文件](https://huggingface.co/inclusionAI/VISTA-4B/tree/main)
- 容量规划可先按 **32 GB 内存、16 GB 显存、目标磁盘 35–45 GB 空余空间**预留；这是保守的试用规划估算，**不是已验证最低配置，也不保证该配置必定可运行**。显存还受图片大小、并行程序与推理参数影响。

Use Windows x64 and Python 3.11. The lockfile selects CUDA 13.0 PyTorch; compatible NVIDIA hardware/drivers are required for that path. CPU/AMD and untested GPU configurations are not certified. Weights occupy about 9.1 GB, excluding runtime/cache/data. Planning for 32 GB RAM, 16 GB VRAM and 35–45 GB free disk is an estimate, not a tested minimum or a performance guarantee.

## 2. 安装环境 / Install the environment

先按 [uv 官方安装说明](https://docs.astral.sh/uv/getting-started/installation/) 安装 uv。Windows 已有 WinGet 时，可在 PowerShell 执行：

```powershell
winget install --id=astral-sh.uv -e
```

安装后重新打开 PowerShell，执行以下命令。`Set-Location` 指向包含 `pyproject.toml` 和 `uv.lock` 的解压目录，而不是它的父目录：

```powershell
Set-Location "D:\AgentReviewInstant"
uv --version
uv python install 3.11
uv sync --frozen --group desktop --group vista
.\.venv\Scripts\python.exe --version
```

最后应显示 Python 3.11.x。安装会联网下载依赖；不要在报错后删除锁文件、改用随意版本或复制别人的 `.venv`。检查错误原因后再继续。依赖装好不代表模型已经下载。

Install uv from its official instructions, reopen PowerShell, enter the extracted project root and run the commands above. Dependency installation needs network access and does not download VISTA weights. Keep the lockfile; do not bypass failures by replacing versions or copying someone else's virtual environment.

## 3. 下载官方模型 / Download official weights

当前即时识别使用 [inclusionAI/VISTA-4B](https://huggingface.co/inclusionAI/VISTA-4B)。按 Hugging Face 官方 [CLI 下载说明](https://huggingface.co/docs/huggingface_hub/guides/cli#download-to-a-local-folder)，在同一个程序目录执行：

```powershell
.\.venv\Scripts\hf.exe download inclusionAI/VISTA-4B --local-dir "D:\AgentReviewModels\VISTA-4B" --include "*.json" --include "*.safetensors" --include "*.jinja"
```

- 下载的是 Transformers 格式。保留配置、分词器、处理器和模板文件，不能只下载一个权重文件；不需要下载训练用的 `training_args.bin`。
- 每个筛选模式都要重复 `--include`；空格后直接追加模式会被当前锁定的 CLI 解析为明确文件名，并忽略筛选条件。
- 官方仓库目前使用单个 `model.safetensors`。本包也支持既有的合法分片目录（索引加全部分片），**不需要手工把官方权重拆分**。GGUF／量化模型不能直接替换此路径。
- 下载中断可以重复同一下载命令继续检查缺失文件；**这不等于允许重复发送 GUI 动作**。
- 为便于复现，保存下载时官方页面的提交版本；需要固定版本时可为下载命令增加 `--revision <完整提交SHA>`，替换成真实 SHA，不要原样复制占位符。
- 本路线不需要下载其他候选模型。OCR 运行依赖由锁定环境安装；真实模型准备能否成功仍要在你的设备上验证。

Download the official Transformers assets, not GGUF. Keep the configuration, tokenizer, processor and chat template alongside the weights. A single official `model.safetensors` and complete indexed shards are supported; no manual sharding is needed. Record the repository commit for reproducibility, or pin a real full commit with `--revision`. Other candidate models are unnecessary for this route.

Repeat `--include` for each pattern. With the locked CLI, additional bare patterns become explicit filenames and override the include filters.

## 4. 生成本机连接配置 / Generate local MCP configuration

先生成**未开启本地输入**的配置：

```powershell
.\.venv\Scripts\python.exe scripts\configure_instant_mcp.py --model-directory "D:\AgentReviewModels\VISTA-4B" --data-dir "D:\AgentReviewInstantData"
```

这只在程序目录生成 `mcp-config.local.json` 和 `mcp-config.local.toml`，不会自动修改 Agent 软件的全局设置。未启用输入的配置不用于真实操作；完成下一节检查并确认愿意授权后，再按第 6 节重新生成。

Generate local JSON/TOML snippets without input permission first. The generator does not modify any agent application's global settings. Real input requires the explicit opt-in in section 6.

### 如何加入 Agent / Add it to your agent

1. 找到 Agent 软件的 MCP／工具服务器设置，选择本地 **stdio** 服务器。
2. JSON 客户端：将 `mcpServers` 内的 **`agent-review-instant` 单个条目**合并进现有配置，保留其他服务器；已经有同名条目就更新，**不要新增重复项或覆盖整个配置文件**。
3. TOML 客户端：使用生成的 `mcp-config.local.toml` 对应段落；不要把 JSON 粘进 TOML。
4. 如果设置界面要求分别填写命令、参数、环境变量，分别使用生成配置中的 `command`、`args`、`env`；不要把全部参数拼进 executable 字段。
5. 保存并重新连接服务器。若当前对话没有工具，按该 Agent 软件的机制新开对话。应出现 `instant_start / instant_status / instant_submit / instant_result / instant_image / instant_stop / instant_run` 七个核心工具及两个恢复工具。

Merge only the named server into the existing configuration, or update it in place. Preserve other servers. Use the generated TOML section only for TOML clients. Reconnect; some clients need a new conversation to expose tools. If the folder is moved later, regenerate the snippets because paths are absolute.

## 5. 先做不输入的检查 / Run the no-input smoke first

在没有其他 Agent 操作桌面、没有运行中的本包会话时执行：

```powershell
.\.venv\Scripts\python.exe scripts\smoke_instant_mcp.py --model-directory "D:\AgentReviewModels\VISTA-4B" --data-dir "D:\AgentReviewInstantSmoke" --report "D:\AgentReviewInstant\smoke-report.json"
```

该脚本只验证 MCP 握手、七个核心工具及两个恢复工具、宿主启动、窗口发现、同 ID 回执及清理，**不发送键鼠、不截图、不进行模型推理**。注意：脚本为了覆盖实际配置通道，会在它自己隔离的宿主中启用本地输入能力，但脚本不提交输入命令；它不会修改你给 Agent 的配置。完成后应看到 `cleanup_verified=true`。

这个结果只代表连接正常。入口依赖检查可另执行：

```powershell
.\.venv\Scripts\python.exe scripts\check_instant_entrypoints.py --report "D:\AgentReviewInstant\entrypoint-report.json"
```

不要把两项检查通过写成“真实点击、显卡模型或完整任务通过”。新机依赖安装和硬件兼容性仍以该机实际结果为准。

The smoke sends no GUI input, takes no screenshots and performs no inference. It enables input capability only in its own test host to exercise that configuration; it submits no input commands and does not alter the agent configuration. Expect verified cleanup. The separate entrypoint check validates imports, not GUI behavior. Neither check certifies model/hardware compatibility or end-to-end task success.

## 6. 确认授权后再开启真实操作 / Explicitly enable supervised input

**只有你愿意让 Agent 实际控制键盘鼠标时才执行下面命令。** 该预览通道的自动风险拦截关闭，也没有逐动作人工审批；目标窗口、坐标和请求完整性等检查仍在。不能用于无人值守、发送、支付、删除或最终提交。一次只让一个 Agent 操作桌面。

```powershell
.\.venv\Scripts\python.exe scripts\configure_instant_mcp.py --model-directory "D:\AgentReviewModels\VISTA-4B" --data-dir "D:\AgentReviewInstantData" --enable-local-input
```

重新合并生成的同名服务器配置并重连，不要重复注册。`--enable-local-input` 会把 `--allow-local-input` 加入服务器启动参数。仅修改磁盘上的配置不会改变已经启动的宿主。

Only run this opt-in command when you consent to real keyboard/mouse input. It disables automatic risk interception and does not require per-action human approval; target/coordinate/integrity checks remain. Supervise low-risk tasks only. Merge the updated server entry and reconnect; an already-running host does not reload an edited file.

### 管理员目标（可选） / Elevated targets (optional)

如果目标软件以管理员运行，可由本机操作者再加 `--administrator`，例如：

```powershell
.\.venv\Scripts\python.exe scripts\configure_instant_mcp.py --model-directory "D:\AgentReviewModels\VISTA-4B" --data-dir "D:\AgentReviewInstantData" --enable-local-input --administrator
```

合并的是同一服务器条目，入口变为 `start_instant_mcp_admin.py`。它保留 MCP 的 stdio 通信，经 UAC 启动管理员子服务；请确认 UAC。客户端启动超时建议至少 180 秒。拒绝／超时会报错，不自动降级或反复提权。运行后核对 `instant_status.host_is_admin=true`。这不是给其他服务器或整个 Agent 软件提权；但该服务器收到的已开放操作具有管理员权限，务必监督。普通软件优先用非管理员入口。

Append `--administrator` only when needed, update the same entry and confirm UAC. The stdio relay launches an elevated MCP child, not an elevated copy of your entire Agent application. Allow at least 180 seconds for startup. Cancellation/timeout fails explicitly. Verify `instant_status.host_is_admin`; supervise this more powerful connection. Normal targets should use the non-elevated entrypoint.

测试开关关闭后，OCR／窄搜索和风险判断只记录、不自动否决当前候选；无候选、坐标越界、窗口身份变化仍不能执行。它不是修复模型准确率的捷径。访问拒绝会保留 Win32 错误与函数；错误 5 本身并不证明目标已经提权。

With test interception disabled, OCR/narrow-search/risk judgments are recorded rather than enforced. Missing candidates, invalid coordinates or changed windows still fail. This does not improve model accuracy. Win32 access-denied details are retained; error 5 alone does not prove elevation.

把包内 `AGENT_GUIDE.md` 交给 Agent，并要求按下列顺序测试：

1. 启动并等 `ready`，发现并确认目标窗口；启动失败时查看具体回执，不把“命令返回了”当作成功。
2. 截图，通过 `instant_image` 看原图，确认目标页面。聊天显示可能缩小，坐标必须使用原始截图像素。
3. `prepare_models`，确认模型准备结果；首次加载时间单独记录。
4. 每次只执行一个低风险动作：例如 Google 搜索 Google Maps、进入地图、在空搜索框输入地点并回车、查看结果、滚动详情。
5. 每步查询原请求 ID 并检查后图。超时／结果未知时不要换 ID 重发点击；先核对当前画面与旧回执。
6. 先用 `close_launched_window` 正常关闭本会话 `launch` 返回的确切 handle/process_id；有保存弹窗时先观察并处理本轮测试内容。再 `instant_stop`，查询至 `cleanup_verified=true` 且宿主退出，再结束连接。不要为了清理本测试而终止所有同名浏览器进程。

Give `AGENT_GUIDE.md` to the agent. Verify the target and original image, prepare models, perform one low-risk action at a time, then inspect its receipt and after-image. Poll original IDs; never blindly replay unknown outcomes. First use close_launched_window for the exact handle/process_id launched by this session and resolve only its test-content dialogs. Then stop and verify cleanup and host exit rather than killing every browser process. Keep the MCP connection alive during a task.

## 7. 本预览版边界与反馈 / Limits and useful feedback

**test.6 起的模型清理诊断 / Model cleanup diagnostics since test.6:** 清理失败时请保留回执 `diagnostics`、会话 `report.json`，以及诊断 `evidence_path` 指向的 `cleanup-evidence.json`（先脱敏），无需发整个目录。里面区分进程身份、Job 成员、连续零观测与 PID 文件删除结果。显存下降不等于全部清理通过；10 秒是观察预算，不是朋友故障已经解决的证明。`cleanup_pending` 解除阻塞后可再调用 `instant_stop` 只重试清理；不得删除历史指针来强开新会话。

For cleanup failures, share redacted receipt diagnostics, session report and the cleanup-evidence file referenced by `evidence_path`, not the entire data directory. VRAM release alone is insufficient. The new observation budget is not proof of a friend-machine fix. Resolve the blocker before explicitly retrying cleanup with `instant_stop`; preserve session records. [验证记录 / Verification](https://github.com/Desolate-Jix/agent-gui-runtime/blob/main/docs/verification/V5_MODEL_CLEANUP_FIXES.md).

**test.6 起的通用启动 / Generic launch since test.6:** 应用“未发现”不等于 MCP 未注册。可使用 launch.name、发现的 app_id 或本地 .exe/.lnk 绝对路径；同名候选必须消歧，UWP 专用启动不保证。test.6 及本次 test.7包含，旧 test.5 包不包含，详见 AGENT_GUIDE.md。

An undiscovered app is not an unregistered MCP server. Name, discovered ID and local executable/shortcut launch are included since test.6 and in test.7, not in older test.5 bundles.

模型准备错误新增 `diagnostics`：`phase`（preflight/launch/readiness）、`error_code`、`cause_type`，以及可取得的退出码、日志目录/路径、errno/winerror。提供脱敏错误、对应日志末尾、GPU/显存、模型目录及包名；不要发 token 或整个数据目录。模型加载完成前可能还未监听端口，单凭“拒绝连接”不能认定防火墙，也不能认定已修复。

Model errors now expose startup phase/code/type and available exit/log/OS details. Share minimal redacted logs and hardware information. Connection refusal alone does not diagnose the firewall or prove a fix: the worker may not listen until weights load.

- 填写支持 `clear_existing=true` 显式替换已有内容；不会自动回车。
- 自 test.5 起支持 23 种编辑键，完整列表见 AGENT_GUIDE.md。按键作用于当前焦点，x/y 不会点击；不是任意快捷键工具。
- `read_text` 从当前可见原图返回 OCR 文字与行框，不是 DOM 或整篇结构化内容提取；需要 Agent 看图核验错字和截断。
- 支持识别单击、右击和双击；不包含学习、自动流程记忆、拖拽或任意应用可靠性的保证。
- `verified=null` / `awaiting_agent_review` 表示还需要 Agent 检查实际效果；不能只凭 `returned`／成功标志判断业务目标完成。
- 截图可能遮罩被遮挡区域，这不是分辨率下降。不要点击遮罩内无法确认的目标。
- 日志可能包含填写的原文，原图会进入连接的 Agent 上下文并可能发送给其模型服务。请用无敏感内容的专用测试窗口；向开发者反馈时只提供脱敏必要片段，不转发整个数据目录、账号信息或模型访问令牌。

Since test.5, the runtime supports text replacement, 23 current-focus editing keys, single/right/double clicks and visible-image OCR. Arbitrary hotkeys, DOM/full-document extraction, learning and drag remain outside the supported surface. Inspect actual effects; receipts are not task proof. Occlusion masks are not downsampling. Logs may contain entered text and screenshots may reach the connected agent's model provider; share only minimal redacted diagnostics.

遇到问题请记录：包版本、Windows／GPU／驱动、失败命令类型和请求 ID、错误原文、每步 `command_wall_ms`、是否已经产生实际动作，以及清理结果。**不必为了收集报告而反复执行失败输入。**

Report the bundle version, OS/GPU/driver, operation and request ID, exact error, timing, observed effect and cleanup result. Do not repeat failed input just to collect a report.

</details>
