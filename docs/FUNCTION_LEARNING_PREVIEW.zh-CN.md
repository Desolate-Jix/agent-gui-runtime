# 让 Agent 学会一个 Excel 功能

[English](FUNCTION_LEARNING_PREVIEW.md)

让 Agent 开一次筛选。下次换表，即使表头、数值和行数都变了，也可以复用相同的菜单步骤。这个 Windows 本地候选版面向英文桌面 Excel，首批场景是给选区开启筛选、插入标准二维带数据标记折线图、按指定列对整行排序。

## 打开预览版

如果从开发分支源码开始，请在仓库根目录用本项目已配好依赖的 Windows Python 环境运行 `python scripts/build_function_learning_preview.py --candidate local-preview --output runtime-output/FunctionLearningPreview`。构建器会在新建的输出目录旁生成 `FunctionLearningPreview.zip`。

1. 将候选 ZIP 解压到较短的路径，例如 `D:\FunctionLearning`。在含 `Start-Agent-Connection.cmd` 的目录打开 PowerShell。需要 Windows x64、桌面 Excel 和支持看图的 MCP 客户端。包内含工作台和 Runtime 源码，Python 和依赖需要单独准备。
2. 如果已有本项目 Windows API／Agent 环境，把 `$env:AGENT_GUI_PREVIEW_PYTHON` 设成该环境中 `python.exe` 的完整路径。否则，在已安装 uv 的情况下，按锁定版本准备一次环境：

   ```powershell
   uv venv --python 3.12 .venv-agent
   uv pip install --python .\.venv-agent\Scripts\python.exe --require-hashes -r .\runtime\requirements\agent-runtime-api-win.lock.txt
   $env:AGENT_GUI_PREVIEW_PYTHON = (Resolve-Path .\.venv-agent\Scripts\python.exe).Path
   ```

3. 运行 `.\Start-Agent-Connection.cmd --check` 检查环境。只想查看已有功能，可以打开 `Start-Learning-Preview.cmd`。要让 Agent 一边操作 Excel 一边学习，请在 PowerShell 启动共享工作台与 MCP 服务：

   ```powershell
   $env:AGENT_GUI_MCP_TOKEN = & $env:AGENT_GUI_PREVIEW_PYTHON -c "import secrets; print(secrets.token_urlsafe(32))"
   .\Start-Agent-Connection.cmd --allow-local-input
   ```

4. 如果已打开独立工作台，先关闭它的控制台，再打开新控制台给出的共享工作台地址。Agent 客户端选择 Streamable HTTP，连接 `http://127.0.0.1:17675/mcp`，并使用同一个令牌做 Bearer 认证。单独启动的客户端需要在其本地密钥配置里设置该令牌。如果端口被占用，在启动命令后加 `--port 17676`，用控制台地址加 `/mcp` 连接。教学和试运行期间保持共享控制台与这条连接打开。启动参数授权本次会话操作桌面。工作台顶部可以切换中英文。

## 换一张表试试

| 阶段 | 对 Agent 说什么 | 看什么结果 |
| --- | --- | --- |
| 学一次 | “给当前选中的表开启筛选，确认每个表头都有箭头。把菜单点击记成‘筛选当前选区’，打开草稿给我看。” | 从尚未筛选的练习表开始。Agent 点击“数据 → 筛选”。工作台里可以看到两步和每步的前后截图。 |
| 换表试用 | “到第二张表，选中这份新数据，试运行刚才那个筛选修订。检查新表头，通过后启用。” | 换一份尚未筛选的数据，每个新表头都应出现箭头。Agent 可以完成审核与试运行，正常情况下用户无需逐次确认点击。 |
| 再次复用 | “用已启用的筛选修订处理第三份表，确认筛选箭头。” | Agent 准备本次选区，使用同一修订。结果有疑问时，先查看原动作回执再继续。 |

作图时，先让 Agent 计算并选中本次汇总区域，再记住 **插入 → 折线图菜单 → 带数据标记的折线图**。换表后用新汇总值核对系列和点数。排序时，先选本次排序列，操作后核对整行一起移动。选区、公式和文件名都留给本次任务。筛选按钮再次点击会关闭筛选，所以执行前要先看表头的当前状态。

## 找回已学功能与反馈问题

默认数据保存在 `%LOCALAPPDATA%\AgentGuiRuntime\FunctionLearningPreview\data`。关闭工作台或更换解压目录后，使用相同的数据目录即可找回修订和截图。如果指定过 `--data-root`，下次传入同一路径。截图可能含有表格内容。

2026 年 12 月 3 日，12 月 2 日的候选包通过了英文 Excel 实机测试。Agent 在 500 行表上学会三项功能，在 600 行表上试运行后启用，随后三次重启 Runtime 宿主，均成功复用原修订。12 个功能运行全部通过。三项功能合计的端到端复用中位数为 **122.95 秒**，包含 Agent 审核时间。干净 Windows 环境首次安装仍待验收。[测试条件与逐轮耗时](verification/FUNCTION_LEARNING_PREVIEW_EXCEL_20261203.zh-CN.md)

按钮被遮挡、功能区出现多个匹配或结果需要复核时，Agent 可以查看原动作回执。反馈时请附修订 ID、运行或请求 ID、预期结果和实际结果；按需提供可以分享的截图。[反馈问题](https://github.com/Desolate-Jix/agent-gui-runtime/issues)
