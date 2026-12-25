<div align="center">

[English](README.md) · **简体中文**

<h1>
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme-hero.zh-CN.mobile.svg">
    <img src="docs/assets/readme-hero.zh-CN.svg" width="1120" alt="Agent Review Instant — 学习并复用 Windows 菜单操作">
  </picture>
</h1>

**Runtime 0.1.14 · Windows 操作学习与表单填写**

让 Agent 记住常用的菜单操作。<br>
下次换个说法、换份数据，照常交代任务就行。

**[下载 Windows x64 安装器](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.14/AgentGUIRuntimeExecution-Setup.exe)** · [试试学习模式](#function-learning) · [快速开始](#quick-start) · [演示](#demos) · [实测结果](#evaluation)

</div>

Agent Review Instant 让能看图、支持 MCP 的 Agent 在 Windows 桌面上点按钮、输入文字、检查结果。开启**学习模式**后，Runtime 可以把成功执行的固定点击步骤存入本地功能库。另开一段对话，换个说法，Agent 也能找回这些操作。

**0.1.14 新功能** · 在同一窗口示范一次订单排序、筛选和分组汇总。对于符合条件的菜单，Runtime 可以分别学会这三项功能，下次只用其中一项。填写表单时，一次请求也可以连续填写多个文本框，逐项核对输入结果。[发布说明](docs/releases/FUNCTION_LEARNING_0114.md#中文)

<a id="function-learning"></a>

## 用记事本试一试

[配置完成](#quick-start)后，打开一份笔记，让 Agent 通过菜单操作。

> 用记事本的“查看”菜单把这份笔记放大一档。不要改正文，告诉我操作前后的显示比例。

换一份笔记，新开一段对话。这次只说想要的结果。

> 这份字有点小，帮我放大一档，别改内容。

![记事本实测，在三份文档中学习、试运行并复用放大操作](docs/assets/demos/function-learning-0.1.13.zh-CN.gif)

**0.1.13 演示** · 由真实回执截图剪辑，已裁去标签栏和空白，播放速度经过调整。三次独立对话使用同一份记忆。三步本地执行合计从首次的 **9.70 秒** 到复用时的 **4.35 秒**。两轮完整对话分别为 **92.06 秒** 和 **72.72 秒**。 [本轮逐步计时与中断测试](docs/verification/FUNCTION_LEARNING_0113_WINDOWS.md)

| 什么时候 | 会发生什么 |
| --- | --- |
| **第一次成功执行** | Agent 依次点击**查看 → 缩放 → 放大**。Runtime 可以保存这三次点击、识别到的控件以及操作前后的截图。 |
| **第一次遇到相似任务** | Agent 审核已保存的步骤，在当前笔记上试运行。检查缩放比例正确、正文没变后，才启用这个版本。 |
| **之后再用** | Agent 可以直接复用已启用的步骤。Runtime 在当前画面重新找按钮，Agent 按本次要求检查每步结果。 |

勾选一次后就可以关掉工作台，保持本机服务运行。你不用亲自录制、记功能名，也不用特意提醒 Agent 调用旧步骤。

**哪些部分可以变？** 在早期 Excel 测试中，Agent 在 500 条库存明细上学会了筛选菜单操作。换到另一张表后，它重新选取 600 条调度明细，复用同一组菜单操作，并检查新表头上有没有筛选箭头。[早期 Excel 实测](docs/verification/ENGLISH_EXCEL_FUNCTION_MEMORY_20261202.md) · [复用原理](docs/development/FUNCTION_MEMORY_INTENT.md)

<a id="quick-start"></a>

## 快速开始

准备好 **Windows x64**、[uv](https://docs.astral.sh/uv/getting-started/installation/) 和支持看图、能通过 Streamable HTTP 连接 MCP 的客户端。记事本示例使用你现有的 Agent，消耗它原本的额度，不需要额外的视觉 API 密钥、本地模型权重或独立显卡。

1. **[安装 Runtime 0.1.14](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.14)**。首次配置会下载 Python 环境和依赖，包括用 CPU 识别按钮文字的组件。本版依赖与 0.1.13 相同。从 0.1.12 升级请使用 EXE 安装器，并按[安装指南](FRIEND_SETUP.md#中文)更新运行环境，补齐新增依赖。
2. **连接 Agent**。按[配置说明](FRIEND_SETUP.md#中文)生成专用的随机密钥。使用默认安装目录时，在 PowerShell 运行以下命令，并在隐藏输入提示中填入密钥。最后一条命令允许接入的 Agent 在这次会话中操作鼠标和键盘。

   ```powershell
   Set-Location -LiteralPath (Join-Path $env:LOCALAPPDATA 'Programs\AgentGUIRuntimeExecutionPreview')
   .\scripts\setup_function_learning.ps1 -NoLaunch
   $env:AGENT_GUI_MCP_TOKEN = [System.Net.NetworkCredential]::new('', (Read-Host 'Local MCP token' -AsSecureString)).Password
   .\scripts\start_function_learning.ps1 -Mode agent -AllowLocalInput
   ```

3. **让工作台和 Agent 共用一个服务**。将一个 MCP 客户端连接到 `http://127.0.0.1:17675/mcp`，用同一密钥做 Bearer 认证。保持 PowerShell 窗口开启，打开它打印的 **Learning Studio** 工作台链接，勾选**自动学习并复用已完成的固定操作**。本地功能库会记住这个设置。桌面操作权限单独授予。
4. **试试[记事本示例](#function-learning)**。Agent 操作时，请先不要移动鼠标。随时可以重新打开工作台，查看保存的步骤和操作前后的截图。

[安装与排查](FRIEND_SETUP.md#中文) · [0.1.14 更新说明](docs/releases/FUNCTION_LEARNING_0114.md#中文) · [升级与回滚](docs/RUNTIME_UPDATES.zh-CN.md)

<a id="evaluation"></a>

## 实测结果

### 表单填写与桌面任务

| Windows 11 虚拟机 | 0.1.13 | 0.1.14 源码 |
|---|---:|---:|
| 模拟申请表 | 158.521 秒 | **117.845 秒** |
| 表单 MCP 调用数 | 188 | **43** |
| 慢加载页面 | 30.049 秒 | 36.722 秒 |
| 十项场景合计 | 341.819 秒 | **286.202 秒** |

两版均通过表单的七项核验，也都通过了覆盖 Edge、记事本、资源管理器、计算器和原生复选框的十项场景测试。新版在慢加载页面用时更长。测试调用方连续两次观察到同一个目标可用后才继续，两版均未提前点击。

测试在使用软件模拟 CPU 的断网虚拟机中由脚本执行。从选窗计时到最终核验，包含调用间隔，未计启动时间，未涉及模型请求、人工等待或真实申请提交。[测试方法、逐项结果与限制](docs/verification/FORM_REVIEW_HANDOFF.md)

### 记事本学习实测 · 0.1.13

三轮独立对话在英文记事本中操作不同的文件，使用的是 **同一份修订**。每轮核对当前比例和全部原文。

| 文档 | 实际执行 | 缩放比例 | 三步本地用时 | 完整对话 |
| --- | --- | --- | ---: | ---: |
| Inventory | 学习 | 120% → 130% | 9.70 秒 | 92.06 秒 |
| Dispatch | 试运行并启用 | 130% → 140% | 4.37 秒 | 67.97 秒 |
| Returns | 换说法复用 | 140% → 150% | 4.35 秒 | 72.72 秒 |

同一候选版还测试了中途切换菜单。第二次点击在执行前停住，系统将余下两步交回主 Agent。数据取自 0.1.13 候选版 r11，每种情况各一次。[逐步计时、干扰测试与限制](docs/verification/FUNCTION_LEARNING_0113_WINDOWS.md)

### 多功能与只读任务

在 Windows 虚拟机中只勾选一次学习选项，随后关闭工作台。**9 次独立的 Codex CLI 对话**共用同一个本地功能库，交替使用英文和中文下达任务，全程没有提供保存的功能名或编号。

| 桌面任务 | 观察到的结果 |
| --- | --- |
| 分别放大三份笔记 | 第一次学习 160% → 170%，第二次试运行 170% → 180%，第三次复用 180% → 190%。 |
| 用中文换个说法，不提菜单 | 显示比例从 190% 变为 200%，正文没变。 |
| 在放大和恢复默认大小之间选择 | Agent 为各次请求选对了操作。两个功能都通过试运行。 |
| 只读笔记或查看计算器 | 两次都没有提交点击。切到计算器后，没有返回记事本的功能。 |

这些数据来自英文 Windows 上的 **0.1.13 候选版 r9**，只覆盖特定菜单流程。中文放大任务的三次本地调用合计 **9.06 秒**，不含 Agent 审核和调用间隔。从启动 CLI 到退出，整段对话耗时 **96.02 秒**。这组数据还不能证明普遍提速。[原始计时、客户端退出与限制](docs/verification/FUNCTION_MEMORY_ORDINARY_CHAT_20261215.md)

<a id="demos"></a>

## Excel 执行模式演示

这段早期视频展示 Runtime 如何在 Excel 中处理 3,000 条模拟订单。中文片展示数据清洗、毛利计算和销售汇总。英文片还展示月度透视表、门店排名和图表。主 Agent 负责规划、核对和纠错。

<p align="center">
  <a href="https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.11/AgentReviewInstant-Excel-zh-CN-20261108-1080p.mp4">
    <img src="docs/assets/demos/excel-zh-CN-20261108.gif" width="960" alt="中文 Excel 演示：数据清洗、毛利计算和销售汇总。点击观看完整中文视频。">
  </a>
</p>

**[观看中文版 · 2:59](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.11/AgentReviewInstant-Excel-zh-CN-20261108-1080p.mp4)** · [4K 视频](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.11/AgentReviewInstant-Excel-zh-CN-20261108-4k.mp4) · [English walkthrough](README.md#demos)

动图选用原速片段。完整版经过剪辑，英文片保留了一段连续 20 秒的原速透视表操作。片长不代表任务总耗时。

<details>
<summary>更多执行模式实录 · 浏览器、记事本和 7-Zip（0.1.4）</summary>

以下为 **0.1.4** 已发布视频的压缩预览，降低尺寸与帧率，**不加速播放**。浏览器与记事本片剪去了开头等待，GIF 长度不代表性能。[完整视频与真实计划耗时 →](#evaluation)

<p align="center">
  <a href="https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-Browser.mp4">
    <img src="docs/assets/demos/browser-0.1.4.gif" alt="浏览器：Google URL、搜索 java、首个普通结果">
  </a>
</p>

Google URL → 搜索 java → 打开首个普通结果。[完整 MP4](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-Browser.mp4)

<p align="center">
  <a href="https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-Notepad-FullWindow.mp4">
    <img src="docs/assets/demos/notepad-0.1.4.gif" alt="记事本：编辑便笺、打开 File、Save">
  </a>
</p>

编辑便笺 → File → Save。[完整 MP4](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-Notepad-FullWindow.mp4)

<p align="center">
  <a href="https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-7Zip.mp4">
    <img src="docs/assets/demos/7zip-0.1.4.gif" alt="7-Zip：导航目录及预制 ZIP">
  </a>
</p>

导航 A → nested → Up → root → B → bundle.zip。[完整 MP4](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-7Zip.mp4)

</details>

<a id="architecture"></a>

## 会保存什么

Runtime 在本地保存固定步骤、用于识别目标的图像，以及操作前后的截图。下次可以据此在新画面上认出菜单。用哪份数据、最终结果是否符合要求，仍由 Agent 判断。

- **适合的任务** — 在同一应用里反复点击文字或图标清晰的按钮。Agent 需要支持 Runtime 的学习工具。布局变化或要求不明确时，可能找不到匹配项。
- **遇到变化** — 目标不明确时，Runtime 可以暂停，让 Agent 查看原始截图和操作结果。上次操作是否生效还不清楚时，应先查清原操作，再决定是否继续输入。
- **隐私** — 截图可能含有私人信息。Agent 审核的图片可能会发送给它的模型服务商。建议先用模拟数据和可信应用试用。
- **可选的 GPT Live 辅助** — 默认在本地学习。单独勾选不会开始录制或发送截图。另行接入并授权的观察客户端可以建议如何拆分操作，由 Runtime 对照原始证据核验。
- **使用范围** — 学习默认关闭。打开后也不会自动录下桌面上的所有操作。上面的例子里，输入文字、选择范围和核验最终结果仍交给 Agent。安装器尚未签名。


[Agent 如何复用](docs/development/FUNCTION_MEMORY_INTENT.md) · [MCP 工具与存储内容](docs/development/FUNCTION_MEMORY_API.md)

<details>
<summary>其他桌面操作方式 · 模型 API 与 Amadeus</summary>

不开学习模式也能执行桌面任务。使用外部 Luna 和 Decision 服务时，请按[执行模式安装说明](docs/EXECUTION_GUIDE.zh-CN.md#安装与配置)复制[视觉配置](configs/vision-api-openai-luna.example.json)和 [Decision 配置](configs/decision-profile.visual-execution.example.json)，并让 MCP 进程能读取 `OPENAI_API_KEY`。服务商可能收费。[本地模型](FRIEND_SETUP.md)需要另装依赖和权重。[委派识图](AGENT_GUIDE.md)使用持续复用的视觉 Agent 会话。

0.1.7 引入的独立 `--current-agent` 适配器仅支持[基础点击](docs/development/CURRENT_AGENT_MODE.zh-CN.md)。按本文配置共享工作台和 Agent 时请使用 `-Mode agent`。

**Amadeus 和 Pi** · [Windows 桌面操作扩展 0.0.10](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/amadeus-extension-v0.0.10/amadeus_agent_gui_runtime-0.0.10-py3-none-any.whl) 连接单独安装的 Runtime 0.1.14。在共享工作台开启功能学习后，可以跨 Work 会话复用固定操作。请核对所用 Amadeus 的图片传递能力和所需工具。[安装方法与限制](integrations/amadeus/agent-review-instant/README.zh-CN.md)。卸载扩展不会停止或卸载 Runtime，也不会删除其数据。

[早期连接器测试](docs/verification/AMADEUS_CONNECTOR_005_20261026.md) · [旧版 0.0.2 stdio 指南](integrations/amadeus/agent-review-instant/README.stdio-0.0.2.zh-CN.md) · [执行模式历史与限制](docs/EXECUTION_GUIDE.zh-CN.md#发布边界与历史记录)

使用模型 API 时，Decision 无法确认的目标或结果会交给普通 Luna 复核。两次检查都没通过，原 Agent 可查看截图，明确继续受支持的操作，避免重复已完成的输入。[点击前审核](docs/verification/MAIN_PRE_ACTION_REVIEW_20261023.md) · [输入后审核](docs/development/MAIN_FIELD_REVIEW_RESUME.md) · [实测范围](docs/verification/AMADEUS_PI_MAIN_REVIEW_20261015.md) · [服务配置](docs/development/DECISION_PROVIDERS.zh-CN.md)

模型仍可能认错目标。第一层通过后会跳过二次复核。线性计划[没有固定步数上限](docs/verification/UNBOUNDED_TASK_PLANS_20261015.md)，仍受时间、上下文和 API 额度限制。

[详细执行流程 →](docs/EXECUTION_GUIDE.zh-CN.md#decision-和视觉模型如何配合) · [任务计划协议 →](docs/development/TASK_PLAN.md) · [Choice 协议 →](docs/development/DECISION_CHOICE.md)

</details>

## 下载统计

<!-- DOWNLOAD-STATS:START -->
![按版本发布日期累计下载量](docs/assets/downloads/download-trend.zh-CN.svg)

截至 2026-12-25，将各版本当前下载量按版本发布日期累加，每日更新。包含安装包、更新包、扩展及重复下载。[各版本数据](docs/data/downloads-by-release.json)。
<!-- DOWNLOAD-STATS:END -->

## 文档导航

| 开始使用 | 理解架构与接入 |
| --- | --- |
| [0.1.14 发布说明](docs/releases/FUNCTION_LEARNING_0114.md#中文) | [Excel 预览版实测](docs/verification/FUNCTION_LEARNING_PREVIEW_EXCEL_20261203.zh-CN.md) |
| [安装指南](FRIEND_SETUP.md#中文) | [执行详细指南与完整流程图](docs/EXECUTION_GUIDE.zh-CN.md) |
| [Agent / MCP 指南](AGENT_GUIDE.md) | [Decision API 配置](docs/development/DECISION_API.md) |
| [外部视觉 API](docs/development/EXTERNAL_VISION_API.md) | [视觉文字输入](docs/development/VISUAL_EXECUTION_INPUT.md) |
| [0.1.11 发布记录与校验文件](docs/releases/EXECUTION_0111_20261028.md) | [0.1.4 历史多应用证据](docs/verification/MULTI_APP_EXECUTION_20261015.md) |

---

[ISC 许可证](LICENSE)。依赖和模型权重遵循各自许可证。横幅为工作流程示意，不是实机录屏。

## 可选 benchmark 数据

[Benchmark 备份](https://github.com/Desolate-Jix/agent-gui-runtime-benchmarks) 保存在独立的**公开仓库**，可按需下载。冻结套件包含 **39 张原图、30 个界面族、254 个标注案例**。数据集图片、标注和原始评测记录不随执行安装器分发，安装时也不会自动下载；需要时单独克隆。

<details>
<summary>历史执行模式测试 · 0.1.3 至 0.1.7</summary>

**0.1.7 当前 Agent 源码实测：** 同连接 7-Zip 20 步及独立负控通过，详见[原图、回执与取消记录](docs/verification/CURRENT_AGENT_LIVE_20261024.md)。独立安装态计算器五次点击、取消负控与清理也已通过，见[发布记录](docs/releases/EXECUTION_017_20261024.md)；本轮不形成性能、成本节省比例或通用成功率结论。

**0.1.5 同版本更新 — 构建 20261017-01：** Enter 后自适应观察，当前结果复核与下一步只读定位并行。新安装包使用同一冻结载荷完成以下任务：

| 安装态任务 | 第一轮 | 第二轮 | 两轮 API 请求合计 | 两轮已报告 token 合计 |
| --- | ---: | ---: | ---: | ---: |
| 记事本：编辑 → File → Save | **20.744 秒** | **18.191 秒** | 21 | 37,482 |
| Edge：Bing → 搜索 → 维基百科文章 | **27.043 秒** | **27.430 秒** | 27 | 42,111 |
| 7-Zip：目录／预制 ZIP 浏览 | **25.918 秒** | **24.324 秒** | 18 | 47,585 |

**六个计划／18 步均首次自动完成。** Main 验收记事本和 Edge，独立 Sol 验收 7-Zip；原始截图、记事本磁盘内容精确核对及本轮窗口／宿主收尾均通过。表中每轮是包含视觉核验的完整三步计划，耗时不含启动、轮间人工查看和收尾。7-Zip 未测试压缩或解压。

安装态共 **66 次 API：定位 18＋Decision 46＋普通复核 2；127,178 个已报告 token**，无缺失用量。预取消费副本只计一次，不含 Main／工作 Agent 套餐用量；限定场景通过不等于通用成功率。

**真实动作间隔，源码 A → B：** **记事本 5.803→5.597 秒、7-Zip 7.805→7.254 秒、Edge 10.786→9.280 秒**。按相邻逻辑步骤的首次真实鼠标按下统计中位数，每应用／组四个匹配区间。A 已含此前普通点击／SSL 优化，B 再加入 Enter 观察和并行，并非旧安装器与新安装器的直接对照。Edge 的一轮 B 比 A 慢，模型、网络和缓存波动未受控。**尚未达到四秒操作间隔目标。** 模型、提示词及通过规则不变。

**验证：** 395 项相关检查通过；竞态修复后 82 项重叠检查通过，不相加为独立测试数。实测前后 **659 个安装载荷文件哈希**一致；新建隔离 Python 3.11 环境，安装 **45 个锁定 API 路线依赖**，真实功能入口验证通过。[完整测量、源码对照用量与限制 →](docs/verification/EXECUTION_015_REFRESH_20261017.md) · [日期安装包与校验文件 →](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.5)

**0.1.5 原构建的已安装 Amadeus／Pi 路线：** 两项正常合成记事本任务完成六步、磁盘精确核对与收尾；无 Main 语义接管，外层自纠错仍保留。最终源码回归 **135 项通过**。最终安装包另经独立验收，三步记事本计划首次通过，**27.70 秒／10 次 API 请求**，文件内容与收尾通过。这是单个限定样本，总 token 数未知。[范围与限制 →](docs/verification/AMADEUS_PI_MAIN_REVIEW_20261015.md) · [发布说明与校验文件 →](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.5)

**0.1.4 历史安装态任务，浏览器之外：** 通过维护的视觉执行路线，在记事本和 7-Zip 中使用全新内容。

| 任务 | 实际结果 | 计划耗时 |
| --- | --- | ---: |
| 记事本第一轮：编辑 → File → Save | 3 步全部自动完成，保存的 UTF-8 alpha 内容完全匹配 | 30.621 秒 |
| 记事本同窗口第二轮 | 3 步全部自动完成，保存的 UTF-8 beta 内容完全匹配 | 22.873 秒 |
| 7-Zip：A → nested → Up → root → B → bundle.zip | 6 步全部自动完成，压缩包内 package 目录可见 | 69.515 秒 |

安装版 12 步全部无 Main 审核完成，一次普通复核自动解决。本轮窗口关闭及宿主收尾通过。独立 Sol 随后完成全新记事本 3 步和 7-Zip 3 步任务，磁盘／原图核对及收尾通过。7-Zip 范围为目录及预制 ZIP 导航，没有测试压缩或解压。

**0.1.4 历史实录演示：** [记事本，完整窗口](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-Notepad-FullWindow.mp4) · [浏览器](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-Browser.mp4) · [7-Zip](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-7Zip.mp4)。新记事本／浏览器片剪掉首次等待，保留首次输入前约 1 秒；后续动作和等待均为 **1× 原速**，无旁白。成片为 **19.8 秒／27.2 秒**，原始完整三步计划耗时为 **28.0 秒／31.4 秒**。[录制范围与剪辑说明 →](docs/verification/DEMO_RECORDING_20261015.md)

另有历史 0.1.4 source02 的 **12 步计划及后续 4 步**证据。非空线性计划不设固定步数上限，预算及证据检查继续有效。此前源码误拒及公共客户端回执上限导致的失败，继续记为失败。[本轮结果、精确计时及失败历史 →](docs/verification/MULTI_APP_EXECUTION_20261015.md) · [长计划回归 →](docs/verification/UNBOUNDED_TASK_PLANS_20261015.md)

**0.1.3 历史浏览器任务：** 安装候选在同一窗口／会话中两轮完成 Bing → Rust collections 文档，耗时 **30.809 秒／27.354 秒**，使用 **41,097 个 API token**，无 Main 接管或普通 Luna 复核。这些是历史指定任务耗时，不构成受控提速比较；token 不含 Main／worker 套餐用量。[计时与恢复证据 →](docs/verification/EXECUTION_SPEED_20261015.md) · [逐操作拆分 →](docs/verification/EXECUTION_OPERATION_TIMINGS_20261015.md)

0.1.3 历史提示词评测包含 **39 张真实界面截图、30 个场景族**。保留集三分类标签一致率由 **92.5% 提升至 95.0%**，Decision 输入 token 减少 **1.64%**。通过／不通过准确率仍为 95%；两级最终结果仍为 149/160，当前提示词下包含 7 次误放和 1 次误拒。标签由 AI 复核，**这些数据不等于通用 GUI 任务成功率**。[查看方法、数据划分与失败案例 →](docs/verification/DECISION_PROMPT_BENCHMARK_20261015.md)

</details>

<details>
<summary>历史版本更新</summary>

### 0.1.13

开启自动学习后，Agent 可以在新对话中根据任务含义找到已学的功能，在当前画面上试运行，核验通过后再复用。[发布说明](docs/releases/FUNCTION_LEARNING_0113.md#中文) · [0.1.13 下载](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.13)

### 0.1.12

Windows 虚拟机测试记录了计算器里的一次操作如何从首次点击成功，到新会话试运行，再到启用后复用。测试也核对了从 0.1.11 升级和回滚后，原有用户数据是否保留。[0.1.12 Windows 实测结果](https://github.com/Desolate-Jix/agent-gui-runtime/blob/instant-v0.1.12/docs/verification/FUNCTION_LEARNING_0112_WINDOWS_VM.md)

[0.1.12 下载](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.12)。旧版配置请查看[安装与配置](docs/releases/FUNCTION_LEARNING_0112.md#中文)。0.1.7 及更早版本需手动安装；受影响的 0.1.8／0.1.9 会话需先按[结算流程](docs/RUNTIME_018_SETTLEMENT_RECOVERY.md)处理。旧证据可能仍不充分，不保证所有会话均可恢复。

### 0.1.11

- **释放有证明的未启动 HTTP 所有者：** 仅当生命周期证据证明从未尝试 start、未附着资源、没有待处理工作时，已初始化的所有者才可在 `cleanup_verified=false` 时删除；仅有看似初始的状态不足以放行。
- **保留原清理门禁：** `cleanup_verified=true` 的释放路线继续保留；任何启动尝试、活动或未知工作、附着资源及未核验清理仍须走原清理路线。
- **连接器 0.0.8：** 推荐 Runtime 0.1.11，连接设置、权限、模型策略和仅限操作员恢复的边界不变。具体回归、包体及安装态结果见[发行验证记录](docs/releases/EXECUTION_0111_20261028.md)，不新增速度或准确率成绩。

### 0.1.10

- **结算有证明的派发前拒绝：** 用原始持久处理记录区分被拒控制和未知输入，不凭错误文字或记录缺失放行维护。
- **观察不重放：** 只读观察绑定原截图和更新后的审核 packet，再结算完成的原任务；未知、中断或篡改证据仍拒绝。
- **连接器 0.0.7：** 更新推荐已测 Runtime 组合，设置和权限不变；高级 `recover`／`resume_pre_dispatch` 结算仍未认证。见[范围与验证](docs/releases/EXECUTION_0110_20261027.md)。

### 0.1.9

- **按原计划证据结算：** 对已完成、已证明取消的任务计划，维护入口核对冻结计划、runner 和输入回执；活动／未知输入及证据不完整仍阻止安装。
- **处理受影响的 0.1.8 安装：** 从独立核验的新发行目录运行维护脚本检查旧安装，再正常确认升级，不删除任务登记。见[恢复流程](docs/RUNTIME_018_SETTLEMENT_RECOVERY.md)。
- **Amadeus 连接器 0.0.6：** 推荐 Runtime 0.1.9，连接设置、权限和同会话 Main 审核续行不变。见[发布范围与验证](docs/releases/EXECUTION_019_20261027.md)。不新增速度、准确率或 token 节省结论。

### 0.1.8

- **自动检查，确认后安装：** 启动时在后台检查稳定版，每天最多一次，可关闭。通过 `update_runtime.ps1 -Action stage` 下载核验，再用 `-Action apply` 明确确认确切目标后安装。
- **保留运行中的任务：** 安装级锁和原会话清理证据阻止客户端、宿主、模型 worker 或未结算输入尚存时进行维护，更新器不会为了安装而关闭任务。
- **恢复已验证版本：** 保留备份与持久事务日志，进行无输入安装健康检查，失败时回滚；中断更新提供外部恢复入口，未知状态保留备份并阻止继续。兼容补丁不要求更换 Amadeus wheel。[命令与边界](docs/RUNTIME_UPDATES.zh-CN.md) · [发布记录](docs/releases/EXECUTION_018_20261024.md)。

### 0.1.7

- **原图与原任务闭环：** prepare → 读取原图 → resolve → continue → 读取后图 → verify；同一连接、单输入所有者，pending 只读原 ID，不重放未知输入。
- **源码实测：** 7-Zip 同连接 20 步通过；错 hash、不确定判断、完成后输入均被阻止，定位等待中的取消到达真实 cancelled、未输入且清理通过。未使用独立视觉／Decision 配置或服务密钥。[实机证据](docs/verification/CURRENT_AGENT_LIVE_20261024.md)。安装版 0.1.7 另测计算器 C → 1 → + → 2 → = 显示 3，逐帧由 Agent 读取核验；动作后取消、定位等待取消及清理均通过。[安装证据与发布记录](docs/releases/EXECUTION_017_20261024.md)。
- **更新边界：** 兼容的 HTTP 合同不要求每个 Runtime 补丁重装未变化的 wheel。Runtime 与 Amadeus 扩展分别发布和管理版本。

### 0.1.6

- **通过 HTTP MCP 接入 Amadeus：** 保留 stdio，新增仅绑定本机、带鉴权的服务入口。可选的 0.0.4 扩展为 Pi 提供连接声明和执行 Skill；Runtime 仍需单独安装、启动。[扩展安装说明](integrations/amadeus/agent-review-instant/README.zh-CN.md)。
- **点击前也可由 Main 兜底：** Decision 与普通 Luna 均未通过时，返回原候选和绑定的操作前截图，供 Main 明确审核、单独继续同一任务。已完成输入不会重放，输入授权、截图新鲜度和取消检查继续保留。
- **修复队列续行：** 临时命令队列锁竞争不再被误记为永久任务绑定失效。Decision／Luna 的阈值、提示词和默认服务均未改动。
- **限定范围验收：** 本体五步、原生 Amadeus／Pi 四步流程均在显式 TEST 双拒、实际 Main 看图审核后完成。Python 3.11 和 3.12 各通过 188 项相关回归。这些是功能恢复结果，不是新的速度、准确率或 token 节省结论。[证据与已知限制](docs/verification/MAIN_PRE_ACTION_REVIEW_20261023.md)。

</details>
