# Function Learning · Runtime 0.1.12

## English

Install the [Windows x64 setup for 0.1.12](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.12). On a new PC, install [uv](https://docs.astral.sh/uv/getting-started/installation/) and confirm that `uv --version` works in a new terminal. Open **Agent GUI Runtime Function Learning** from the Start menu. The first launch uses uv and an internet connection to prepare the Python environment and locked dependencies. In the workbench, turn on **Automatically learn and reuse completed fixed actions**. This preference is stored with your local function library.

If you used Runtime's built-in source updater, run `.\scripts\setup_function_learning.ps1` from the Runtime directory to open the workbench. Running the Windows installer also adds the Start menu shortcut.

If the 0.1.11 updater reports Windows error 206 while staging files in a deep installation directory, close Runtime and run the 0.1.12 Windows installer against the existing installation. Keep your function library and Python environment in place.

To let an MCP agent execute tasks and show its memories in the same workbench, launch agent mode from the installed Runtime directory. In PowerShell, set `AGENT_GUI_MCP_TOKEN` to your local connection token, then run the command below. Connect the client to `http://127.0.0.1:17675/mcp` with that bearer token. Open the workbench link printed by this service. The session's desktop input permission is separate from its learning preference.

```powershell
.\scripts\start_function_learning.ps1 -Mode agent -AllowLocalInput
```

For a single GUI click, the current agent can locate the control without a separate model API. To learn a multi-step `task_plan.v3` that includes an ordinary visual click, also pass `-DecisionProfile` with the absolute path to your configured JSON file. That route checks the candidate before the click and requires an active Decision v2 profile in auto mode with the candidate condition approved. Model requests follow the provider and budget in your profile. [Decision configuration](https://github.com/Desolate-Jix/agent-gui-runtime/blob/main/docs/development/DECISION_PROVIDERS.md)

Ask the agent to perform a task in the target app. Runtime learns from original successful actions, keeps the function locally and tries it on the next matching request. The trial uses current screenshots and the saved revision. A verified trial enables the revision for subsequent runs. A missing or ambiguous control requires fresh evidence. The agent still selects the current data and verifies the business result.

The launcher prints the data directory. It normally uses `%LOCALAPPDATA%\AgentGUIRuntime\data`. If only the preview library exists, it opens that library in place. Use `-DataRoot` to select an existing library explicitly. Screenshots can contain the data visible in the application.

The Windows test record identifies the build, applications, operations and outcomes verified on the guest. [Windows VM acceptance record](https://github.com/Desolate-Jix/agent-gui-runtime/blob/main/docs/verification/FUNCTION_LEARNING_0112_WINDOWS_VM.md)

## 中文

从 [0.1.12 发布页](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.12)下载 Windows x64 安装器。新电脑需先安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，在新终端运行 `uv --version` 确认安装成功。从开始菜单打开 **Agent GUI Runtime Function Learning**。首次启动会用 uv 联网准备 Python 环境并安装项目锁定版本的依赖。在工作台勾选 **自动学习并复用已完成的固定操作**，这个设置会随本机功能库保留。

如果通过 Runtime 内置的源码更新功能升级，请在 Runtime 安装目录运行 `.\scripts\setup_function_learning.ps1` 打开工作台。使用 Windows 安装器升级还会添加开始菜单快捷方式。

若 0.1.11 更新器在较深的安装目录准备文件时报 Windows 错误 206，请关闭 Runtime，用 0.1.12 Windows 安装器更新现有安装。原功能库和 Python 环境均应保留。

要让 MCP Agent 执行任务，同时在工作台查看它学到的内容，请在安装目录打开 PowerShell，将 `AGENT_GUI_MCP_TOKEN` 设为本地连接密钥，运行上面的命令。客户端用同一 Bearer 密钥连接 `http://127.0.0.1:17675/mcp`，工作台地址以进程打印的链接为准。学习开关和本轮桌面输入权限分别生效。

单步点击可以由当前 Agent 识别控件，无需额外的模型 API。如果要学习含普通视觉点击的多步 `task_plan.v3`，启动时还需通过 `-DecisionProfile` 传入已配置的 JSON 文件绝对路径。这条路线会在点击前审核候选位置，要求 Decision v2 配置启用 auto 模式并准许相应的候选审核条件。模型请求使用该配置指定的服务和预算。[Decision 配置](https://github.com/Desolate-Jix/agent-gui-runtime/blob/main/docs/development/DECISION_PROVIDERS.zh-CN.md)

让 Agent 在目标应用中完成任务。Runtime 根据成功动作的原始证据在本机保存功能，下次收到匹配请求时自动试运行。试运行用当前截图定位，并核对保存的修订；通过后，该修订可继续复用。无法定位或遇到多个相似控件时需要重新核对。每次要处理的数据和最终业务结果仍由 Agent 确认。

启动器会显示实际数据目录。默认使用 `%LOCALAPPDATA%\AgentGUIRuntime\data`；若本机只有预览版的功能库，会直接打开原库。也可以用 `-DataRoot` 指定原有目录。截图可能包含应用中当时显示的数据。

Windows 虚拟机验收记录列出了实测构建、应用、操作和结果。[查看虚拟机验收记录](https://github.com/Desolate-Jix/agent-gui-runtime/blob/main/docs/verification/FUNCTION_LEARNING_0112_WINDOWS_VM.md)
