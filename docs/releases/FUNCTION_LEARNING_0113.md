# Agent GUI Runtime 0.1.13 · Function Learning / 功能学习

[English](#english) · [中文](#中文) · [Windows x64 installer / 安装器](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.13/AgentGUIRuntimeExecution-Setup.exe) · [ZIP & SHA256SUMS.txt](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.13)

## English

**Teach a menu action through normal use.** In Notepad, ask “Use the menus to zoom in one level and keep the text unchanged.” In another chat, open a different note and ask “Make this one a little larger. Check the zoom.” The agent can choose the same function by meaning. It still checks which document is open and whether this particular request succeeded.

### Install and connect

1. **Before upgrading from 0.1.12**, finish outstanding requests, stop Runtime cleanly and back up your data folder and client configuration. The previous updater detects the release but stops at `manual_install_required_dependencies_changed`. This upgrade requires the new EXE and environment setup. [Update recovery](../RUNTIME_UPDATES.md) covers managed update transactions only.
2. **Install or upgrade.** Follow the [Windows setup and connection guide](../../FRIEND_SETUP.md#english). Run the EXE to install in the existing per-user path. For a ZIP installation, extract to a new short path and point the client at the new program and existing data. Keep the old folder until verified. With `uv` available, run `.\scripts\setup_function_learning.ps1 -NoLaunch` in the new Runtime folder to prepare Python and CPU recognition of learned button labels. Verify with `.\scripts\start_function_learning.ps1 -Check`.
3. To run a shared service, set a dedicated `AGENT_GUI_MCP_TOKEN` and start `.\scripts\start_function_learning.ps1 -Mode agent -AllowLocalInput`. This authorizes real desktop input for the session. Connect your image-capable MCP client to `http://127.0.0.1:17675/mcp` with the same bearer token and open the printed **Learning Studio** address. If your agent already has a dedicated connection, use the **Agent GUI Runtime Function Learning** shortcut for the workbench alone.
4. Turn on **Automatically learn and reuse completed fixed actions** once. This opt-in is stored in the local library. Screenshots may include visible document content. Choose sample data for your first task. To stop automatic learning and reuse, clear the same checkbox.

### Windows test

[Three chats, three notes and a menu interruption](../verification/FUNCTION_LEARNING_0113_WINDOWS.md). On the tested candidate the three local clicks totaled 9.70 s during learning, 4.37 s in the trial and 4.35 s on reuse. Full chats took 92.06 s, 67.97 s and 72.72 s. This small sample covers one Notepad sequence.

### What changed

- **New chats can use previous work.** A compatible agent discovers functions for the current application, compares their purpose with the request and uses the exact matching revision. You can change the wording or document without supplying IDs. The agent prepares changing selections, formulas and inputs, and verifies the final result.
- **A trial precedes activation.** Runtime saves eligible verified clicks and their visual context. A plan can yield just the continuous sequence it can verify. On the next match, the agent trials a reviewed revision on the live screen. Activation requires a successful trial and a check of the current task. Enabled revisions remain subject to checks on each use.
- **The agent can review a step sooner.** Prepared trials and reuses can return the current after image and review controls together. The agent checks the evidence and explicitly continues. A missing or ambiguous target can still stop a task.

### If something looks wrong

| What you see | What to do |
| --- | --- |
| An empty workbench or a disabled preference in the agent | Compare `.\scripts\start_function_learning.ps1 -ShowPaths` with the connected agent's `--data-dir`. Pass the same folder as `-DataRoot`, one level above `memory-library`. Check `automation_enabled` in `instant_status`. |
| The task succeeded but no reusable function appeared | Check `automatic_learning` on the original receipt. `needs_review` can mean the result was too difficult to recognize. The agent can perform the next task normally. |
| A button moved or disappeared | Inspect the original receipt and the current window. When `memory_handoff` proves the click was blocked before input, the agent can cancel and settle the plan, then continue only the remaining steps with fresh evidence. A fallback success cannot activate the failed revision. |
| A request is pending or its effect is unclear | Ask the original agent to read the same request ID. Do not repeat the input. Stop if the evidence remains unresolved. For a pending cancellation, check `task_plan_cancel_request_id` before trying to stop again. |
| `local_ocr_failed` or a missing OCR dependency | Stop the service and repeat setup for the managed environment. If you set `AGENT_GUI_PYTHON`, point it at a fully prepared Python executable or remove the override before setup. |

**Scope.** The agent must support screenshots and the [function discovery and review workflow](../../AGENT_GUIDE.md). A changed app, layout or language may require a fresh action. Current-agent operation supports reviewed visual steps. A `task_plan.v3` with ordinary visual clicks additionally requires a compatible [Decision profile](../development/DECISION_PROVIDERS.md) supplied via `-DecisionProfile`. Provider charges depend on your configuration. The [Windows chat record](https://github.com/Desolate-Jix/agent-gui-runtime/blob/main/docs/verification/FUNCTION_MEMORY_ORDINARY_CHAT_20261215.md) covers an earlier 0.1.13 candidate in English Notepad with a Calculator control case. Its local call times and whole-chat times describe that build and workload only.

## 中文

**照常给 Agent 下任务，就能教会它一项菜单操作。** 在记事本里说“通过菜单把显示放大一级，原文保持不变。” 换个对话，打开另一份笔记，说“这份也调大一点，检查缩放比例。” Agent 可以根据含义选择同一功能，同时核对当前文档和这一次的实际结果。

### 安装与连接

1. **从 0.1.12 升级前**，先核清未完成请求，正常停止 Runtime，备份数据目录和客户端配置。旧更新器能发现新版，但会停在 `manual_install_required_dependencies_changed`。本次需手动运行新版 EXE 并重新配置环境。[更新恢复](../RUNTIME_UPDATES.zh-CN.md)仅适用于内置更新器管理的更新事务。
2. **安装或升级。** 按 [Windows 安装与连接指南](../../FRIEND_SETUP.md#中文)操作。运行 EXE，沿用当前用户的安装路径。使用 ZIP 时，解压到新的短路径，将客户端指向新程序并沿用原数据目录。验证通过前保留旧目录。确认 `uv` 可用后，在新版 Runtime 目录运行 `.\scripts\setup_function_learning.ps1 -NoLaunch`，准备 Python 环境和核验按钮文字所需的 CPU 识别组件。用 `.\scripts\start_function_learning.ps1 -Check` 检查环境。
3. 若要共用一个服务，设置独立的 `AGENT_GUI_MCP_TOKEN`，再运行 `.\scripts\start_function_learning.ps1 -Mode agent -AllowLocalInput`。这会授权本轮操作真实桌面。让能看图的 MCP 客户端使用相同的 Bearer 密钥连接 `http://127.0.0.1:17675/mcp`，打开服务打印的 **Learning Studio** 地址。已有独立 Agent 连接时，可使用 **Agent GUI Runtime Function Learning** 快捷方式单独打开工作台。
4. 勾选一次 **自动学习并复用已完成的固定操作**，设置随本机功能库保留。截图可能包含文档中可见的内容，建议先用示例数据体验。取消勾选即可关闭自动学习和复用。

### Windows 实测

[三次对话、三份笔记和一次菜单中断](../verification/FUNCTION_LEARNING_0113_WINDOWS.md)。候选版的三步本地执行合计耗时依次为学习 9.70 秒、试运行 4.37 秒、复用 4.35 秒。完整对话分别用时 92.06 秒、67.97 秒和 72.72 秒。小样本只覆盖记事本中的这一组操作。

### 本版变化

- **新对话可复用已有功能。** 支持这一流程的 Agent 会查找当前应用的功能，按任务含义选择匹配的修订。换说法、换文档时无需提供编号。变化的选区、公式和输入仍由 Agent 准备，最终结果由它核验。
- **先试运行，通过后再启用。** Runtime 保存证据充分的点击及周围画面。一项计划可能只保存能核验的连续片段。下次匹配时，Agent 在当前界面试运行已审核的修订。试运行成功、本次任务结果也核验通过后才能启用。以后每次复用仍要检查。
- **Agent 能更早看到步骤结果。** 经准备的试运行和复用可以在同一回包中收到操作后截图与审核选项。Agent 核对画面后明确继续。找不到目标或存在歧义时，任务仍会停下来。

### 遇到问题怎么办

| 现象 | 处理方式 |
| --- | --- |
| 工作台为空，或 Agent 看到开关仍关闭 | 对比 `.\scripts\start_function_learning.ps1 -ShowPaths` 的输出和已连接 Agent 的 `--data-dir`。将相同目录传给 `-DataRoot`，它应是 `memory-library` 的上一级。检查 `instant_status` 的 `automation_enabled`。 |
| 任务已完成，但没有学到可复用的功能 | 查看原回执中的 `automatic_learning`。`needs_review` 可能表示画面不足以辨认结果。下次仍可由 Agent 正常执行。 |
| 按钮移位或消失 | 核对原回执和当前窗口。当 `memory_handoff` 证明点击在输入前已被拦截时，Agent 可以取消原计划，等结算完成，再根据新画面只做剩余步骤。接管成功也不会启用失败的修订。 |
| 请求仍在等待，或无法确认是否已执行 | 请原 Agent 用同一请求 ID 读取回执，避免重复输入。证据仍不明确就停止。如取消尚未完成，先查 `task_plan_cancel_request_id` 对应的回执，再尝试停止。 |
| `local_ocr_failed` 或缺少 OCR 依赖 | 停止服务后，重新执行托管环境配置。如果设置了 `AGENT_GUI_PYTHON`，请将它指向已备好依赖的 Python，或在配置前取消该环境变量。 |

**适用范围。** Agent 需要能看图并遵循[功能查找与核验流程](../../AGENT_GUIDE.md)。应用、布局或界面语言变化后，可能需要重新操作。当前 Agent 可以核验视觉步骤。包含普通视觉点击的 `task_plan.v3` 还需通过 `-DecisionProfile` 指定兼容的 [Decision 配置](../development/DECISION_PROVIDERS.zh-CN.md)。服务费用取决于实际配置。[Windows 对话测试记录](https://github.com/Desolate-Jix/agent-gui-runtime/blob/main/docs/verification/FUNCTION_MEMORY_ORDINARY_CHAT_20261215.md)使用较早的 0.1.13 候选构建，在英文记事本中验证，并用计算器做对照。其中的本地调用用时和整段对话用时仅适用于该构建与测试任务。
