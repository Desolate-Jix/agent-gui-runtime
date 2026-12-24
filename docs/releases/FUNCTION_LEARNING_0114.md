# Agent GUI Runtime 0.1.14 · Function Learning and forms / 功能学习与表单填写

[English](#english) · [中文](#中文) · [Windows x64 installer / 安装器](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.14/AgentGUIRuntimeExecution-Setup.exe) · [ZIP & SHA256SUMS.txt](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.14)

## English

**Teach several menu actions in one demonstration.** Select this month's orders, sort them by value, show open orders and group totals by region. Next time, ask for just the regional totals on another month's data. Runtime can retain the menu sequences separately. The agent chooses the data and checks the result each time.

### Learning Studio

- Turn on **Automatically learn and reuse completed fixed actions** once. The new split works within one window on a row of clearly labelled buttons. Runtime checks the original screenshots and receipts. It can exclude a detour if returning to the menu restores the original screen and the data area stayed unchanged. A missing frame, window change or unfinished menu can block saving.
- After a successful import of an agent demonstration, Runtime archives redundant, unactivated single clicks learned from that same sequence. It preserves manual edits, verified functions and enabled revisions. Each new function needs a successful trial and a check of the current task before activation.
- Local learning is the default. **GPT Live assistance** is optional and off by default. Enabling it alone starts no recording and sends no screenshots. A separately authorized observer can propose groups for Runtime to check against the original evidence. Sharing screenshots with a provider may incur charges. [Supported demonstrations and limits](../development/FUNCTION_MEMORY_API.md)

### Filling and handing back forms

- A single form request can cover consecutive text fields. Runtime checks the next control and its label before using Tab, confirms focus before typing and reads back each value. If it cannot establish the next target in advance, it locates the field separately. A mismatch after input stops the sequence. Check the original receipt before resuming.
- A checkbox or radio click can return early when the same control changes state and the local image settles. Loading, navigation or missing evidence retains the full wait. Runtime can wait up to four seconds for a running command to return its receipt, reducing repeated status requests.
- When a supported file dialog closes, Runtime can return to the verified parent window. The agent still checks that the attachment appears.
- For human review, open the browser independently or check that the managed Windows JSONL client reports `independent_of_mcp`. Settle pending input, request `handoff` on that connection and verify shutdown. External transports reject this command. Handing back control does not save or submit the form. [Client-specific steps](../verification/FORM_REVIEW_HANDOFF.md)

### Windows comparison

| Test | 0.1.13 | 0.1.14 source |
|---|---:|---:|
| Synthetic application form, 7/7 checks on both | 158.521 s | 117.845 s |
| Three text fields within that form, command round trip | 96.788 s | 44.839 s |
| Form commands / MCP calls | 29 / 188 | 23 / 43 |
| Delayed result page | 30.049 s | 36.722 s |
| Ten scenarios combined, 10/10 checks on both | 341.819 s | 286.202 s |
| Total commands / MCP calls | 83 / 382 | 77 / 131 |

The form took 25.7% less time and the ten scenarios took 16.3% less time than 0.1.13. The delayed page took longer. The test caller required two observations of the same enabled target before a fresh lookup. Neither build clicked early. In a separate read-only test, the first scan of 39 controls in Edge went from 5.552 s to 1.493 s.

The disconnected Windows 11 VM used software CPU emulation, synthetic data and a scripted caller that located targets from original images or checked control geometry. Timing runs from window selection through the last check, including caller gaps and excluding app and session startup. There were no model calls, user waits or real submissions. The ten cases include eight initial runs and two separate native checkbox trials. Their sum was 3.5% slower than the immediately preceding development snapshot. These results describe this test set only. [Protocol, reruns and failed attempts](../verification/FORM_REVIEW_HANDOFF.md)

### Install or upgrade

1. Finish pending requests, stop Runtime and back up your data folder and client settings. Dependencies are unchanged from 0.1.13. If an older updater reports `manual_install_required_dependencies_changed`, use the installer and rerun setup.
2. Follow the [Windows setup guide](../../FRIEND_SETUP.md#english). Run the EXE to update a managed installation in place. For a portable install, extract the ZIP into a new short path and keep the old directory until you verify the new one.
3. In the new Runtime directory run `.\scripts\setup_function_learning.ps1 -NoLaunch` and `.\scripts\start_function_learning.ps1 -Check`. Reconnect your client and verify your library on sample data. [Managed update recovery](../RUNTIME_UPDATES.md)

## 中文

**一次示范，学会多个菜单操作。** 例如选中本月订单，按金额排序、筛选未结订单，再按地区汇总。下次换一批数据，只想看地区汇总，就可以单独调用这一项。每次选哪些数据、结果是否符合要求，仍由 Agent 判断。

### 学习工作台

- 勾选一次「自动学习并复用已完成的固定操作」即可开启自动学习。新增的功能拆分适用于同一窗口、同一排且文字清晰可辨的按钮。Runtime 核对原始截图和回执。误入菜单后，如果画面完全恢复且期间数据区未变，可以排除这段往返。缺帧、换窗或菜单操作未完成时，可能无法自动保存。
- 成功导入 Agent 的整段示范后，Runtime 会归档同一次示范中多余且尚未启用的自动单击记录，保留手动修改、已验证的功能和已启用的修订。每个新功能均须试运行成功并通过当次任务核验，才能启用。
- 默认在本地学习。**GPT Live 辅助**为可选项，默认关闭。单独勾选不会开始录制或发送截图。另行接入并授权观察客户端后，它可以建议如何分组，由 Runtime 根据原始证据核对。向服务商发送画面可能产生费用。[适用范围与限制](../development/FUNCTION_MEMORY_API.md)

### 填写表单与交回审核

- 一次表单请求可以连续填写多个文本框。Runtime 会先核对下一个控件和标签，再决定是否按 Tab，输入前确认焦点，输入后逐项回读。无法事先确认下一目标时，改为单独定位该字段。输入后发现不一致会停止，继续前需核对原请求的回执。
- 单击复选框或单选框后，若确认同一控件的状态已改变且局部画面稳定，可以提前返回。遇到加载、跳转或证据不足时，仍会完整等待。对执行中的命令，Runtime 可在一次状态查询内等待回执，最长四秒，减少重复查询。
- 受支持的文件选择框关闭后，Runtime 可以回到已核实的父窗口。Agent 仍须检查附件是否出现。
- 如需交回人工审核，请事先独立打开浏览器，或确认受管的 Windows JSONL 客户端报告 `independent_of_mcp`。处理完待决输入后，在原连接请求 `handoff` 并核验自动化已释放。外部传输不接受该命令。交回控制权不会自动保存或提交表单。[各类客户端的交回步骤](../verification/FORM_REVIEW_HANDOFF.md)

### Windows 对比实测

| 项目 | 0.1.13 | 0.1.14 源码 |
|---|---:|---:|
| 模拟申请表，两版均通过 7/7 项核验 | 158.521 秒 | 117.845 秒 |
| 其中三个文本框的命令往返 | 96.788 秒 | 44.839 秒 |
| 表单命令数 / MCP 调用数 | 29 / 188 | 23 / 43 |
| 慢加载页面 | 30.049 秒 | 36.722 秒 |
| 十项场景合计，两版均通过 10/10 项核验 | 341.819 秒 | 286.202 秒 |
| 命令总数 / MCP 调用总数 | 83 / 382 | 77 / 131 |

与 0.1.13 相比，模拟申请表耗时减少 25.7%，十项合计减少 16.3%。慢加载页面用时更长。测试调用方连续两次观察到同一个目标可用后才重新定位，两版均未提前点击。另一次只读测试中，Edge 首次遍历 39 个控件的耗时从 5.552 秒降至 1.493 秒。

测试使用断网的 Windows 11 虚拟机、软件模拟 CPU 和虚构资料。脚本调用方根据原图或已核对的控件几何信息定位。从选窗计时到最后一项检查，包含调用间隔，未计应用启动和会话准备时间。测试未涉及模型请求、用户等待或真实提交。十项包括首轮八项和另测的两次原生复选框操作。与本轮改动前的开发快照相比，十项合计耗时增加 3.5%。结果仅适用于这组测试。[测试方法、复测与失败记录](../verification/FORM_REVIEW_HANDOFF.md)

### 安装或升级

1. 处理完待决请求，停止 Runtime，备份数据目录和客户端配置。依赖与 0.1.13 相同。如果旧版更新器提示 `manual_install_required_dependencies_changed`，请使用安装器并重新执行环境配置。
2. 按[Windows 安装指南](../../FRIEND_SETUP.md#中文)操作。使用 EXE 更新原有的受管安装。便携版请将 ZIP 解压到新的短路径，验证新版前保留原目录。
3. 在新版 Runtime 目录运行 `.\scripts\setup_function_learning.ps1 -NoLaunch` 和 `.\scripts\start_function_learning.ps1 -Check`，重新连接客户端，用示例数据核对功能库。[托管更新恢复](../RUNTIME_UPDATES.zh-CN.md)
