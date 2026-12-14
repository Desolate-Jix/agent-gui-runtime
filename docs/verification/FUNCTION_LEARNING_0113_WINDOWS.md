# Function Learning on Windows · 0.1.13

**One opt-in, three separate chats.** On 15 December 2026 we opened the installed Learning Studio in headless Edge on a Windows x64 Hyper-V guest, changed its real checkbox from off to on, confirmed the setting after a reload and closed the workbench. Three fresh Codex CLI sessions used the same local library. They received only the requests below. All three documents contained different synthetic text.

**勾选一次，分三次对话完成。** 2026 年 12 月 15 日，在 Windows x64 虚拟机中通过无头 Edge 打开已安装的学习工作台，勾选自动学习，刷新确认后关闭工作台。三个独立的 Codex CLI 会话共用本机功能库，收到的指令只有下方三条。三份文档分别使用不同的测试文字。

1. **Learn / 学习** · In the open Inventory count note, use the View menu in Notepad to zoom in one level. Leave the text unchanged and tell me the zoom percentage before and after.
2. **Trial / 试运行** · 这份 Dispatch load report 看起来有点小。请用记事本的查看菜单把显示放大一档，别动正文，告诉我缩放比例前后各是多少。
3. **Reuse / 复用** · 记事本里的 Returns summary 字看着有点小，再调大一档。不要改内容，告诉我调之前和调之后的显示比例。

| File / 文档 | Zoom / 比例 | View (ms) | Zoom (ms) | Zoom in (ms) | Local total / 本地合计 (s) | CLI chat / 完整对话 (s) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Inventory | 120% → 130% | 3,916 | 2,878 | 2,908 | 9.702 | 92.06 |
| Dispatch | 130% → 140% | 1,568 | 1,427 | 1,374 | 4.368 | 67.97 |
| Returns | 140% → 150% | 1,512 | 1,434 | 1,406 | 4.351 | 72.72 |

Local time sums the original three unrounded `result.invocation_timings.total_ms` values. Per-step figures are rounded independently. CLI time runs from client launch to exit and includes the main agent's model calls, reviews and gaps. It excludes test document preparation, independent readback and relay cleanup. There was no separate user-wait timer. One run per condition cannot establish a general speedup.

本地用时按三份原始执行回执的 `result.invocation_timings.total_ms` 未取整值求和，表内每步分别取整。完整对话从客户端启动计至退出，包含主 Agent 模型调用、审核和调用间隔，不含准备文档、独立读回和中继清理。没有单独计时用户等待。每种情况只测了一次，不能据此推断普遍提速。

## Evidence / 核验依据

The revision below was saved for trial, enabled after checking Dispatch, then reused on Returns. All nine original execution IDs were distinct. Each receipt matched its recorded hash and showed one successful single-click attempt. Each of the six trial and reuse matches reported a unique current target with verified context. Independent readback checked zoom and the complete three-line text after each task. The agent still reviewed each step and the final document.

下方同一修订依次经历保存待试、Dispatch 试运行通过后启用、Returns 复用。九份执行回执的 ID 各不相同，摘要与记录一致，每份只执行了一次单击。试运行和复用的六次定位均找到唯一目标并核实上下文。每轮独立读回缩放比例和三行完整原文，主 Agent 逐步审核并核对最终文档。

| Record / 记录 | ID |
| --- | --- |
| Revision / 修订 | `4b47ce3f6785c75b0bc41014fa96fab1d7063aa3c8dac00107ff0d22b1acf337` |
| Inventory | `trial-b38599b9073393d8d2e331b197727d08274f1b179bd29aeca459a487a38d37b3` |
| Dispatch | `trial-9f99453ec6a5e2d1a604f522e539c01fe4ea09d4f2472169988b8c4a374a64a0` |
| Returns | `trial-afb4a84107edb9ad60d4acabf2c17c897a645d4fc76e98857e1fa7ce93d7cb7b` |

## When the menu changes / 菜单中途变化

In a separate controlled test, the agent confirmed **View** had opened. Before continuing, the guest fixture opened **File**. Runtime could no longer verify the anchor for **Zoom**. The original worker receipt matched its hash and said `action_executed=false`. The agent received only **Zoom → Zoom in** as remaining work. It cancelled and checked the settled result. **View** ran once, the second click never fired, no third click ran, the text was unchanged and zoom stayed at 150%. This test covered stopping and handing control back, with no claim of automatic recovery.

在单独的干扰测试中，主 Agent 核对“查看”菜单已打开，测试工具在下一步执行前切换到“文件”。Runtime 未能确认“缩放”的参照位置。原始执行回执哈希一致，显示 `action_executed=false`。系统只把“缩放 → 放大”作为剩余步骤交回。主 Agent 取消并确认任务已结束。“查看”只点击一次，第二步未点击，第三步未运行，文字未变，比例保持 150%。本项验证停下与接管，没有自动恢复。

A separate recovery run started with File still open. An unsupported key request was rejected without input. After cancelling the blocked plan, the agent used a verified visual click to dismiss File. The candidate incorrectly treated this successful click as unsettled and rejected the linked continuation. Ordinary execution then reached 160% from 150% with the text intact. We excluded this 155.02 s chat from the reuse measurements. The fix checks the original grounding handoff and nested dispatch evidence. It keeps partial, conflicting and unknown input blocked.

另一次恢复实测开始时“文件”菜单仍然开着。一次缺少坐标的按键请求在输入前被拒绝。主 Agent 取消受阻计划后，用一次视觉点击收起菜单。候选版误将这个成功点击判为未结束，拒绝接续计划。随后普通执行从 150% 调到 160%，原文未变。这次对话耗时 155.02 秒，未计入复用耗时。修复后会核对定位交接记录与嵌套的输入证据，继续阻止部分执行、证据冲突或未知的输入。

## Scope / 范围

This was candidate r11 with English Windows Notepad and Python 3.12. Installation used the real EXE in isolated check mode. System shortcuts and registry integration were excluded. The released build shortens the no-match hint when cards already exist. The main agent chose the revision and performed the reviews. A stale starting value in an earlier candidate caused the agent to learn a second sequence. Guidance now separates relative UI effects from document-specific values. An incompatible saved condition can still require a new action. See the [earlier nine-chat test](FUNCTION_MEMORY_ORDINARY_CHAT_20261215.md) for more cases.

实测使用 r11 候选包、英文版 Windows 记事本和 Python 3.12。真实 EXE 在隔离检查模式下安装，不写系统快捷方式和注册表。交付版缩短了已有功能卡时的未匹配提示。选择修订和核验结果仍由主 Agent 负责。较早一版曾把起始比例写进固定条件，导致换文档后重新学习。现已引导 Agent 分开描述相对界面变化与当前文档数据。已保存条件不适用时，仍可能需要重新操作。更多场景见[此前九轮对话](FUNCTION_MEMORY_ORDINARY_CHAT_20261215.md)。
