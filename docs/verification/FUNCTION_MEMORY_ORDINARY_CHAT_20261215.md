# One opt-in, separate chats / 一次开启，跨对话复用

On December 15, 2026, nine fresh Codex CLI chats used the same installed Windows guest Runtime and one library. We clicked the actual workbench checkbox once in headless Edge, confirmed it stayed on after reload, then closed the workbench. No prompt supplied a function ID, a revision or an instruction to learn or reuse. The agent chose by meaning, then Runtime checked the live controls. The first trial of each function required agent verification before activation.

2026 年 12 月 15 日，在 Windows 虚拟机中启动同一套已安装的 Runtime，9 次独立 Codex CLI 对话共用一个功能库。通过无头 Edge 在实际工作台勾选一次，刷新确认生效后关闭工作台。任务没有指定功能编号、修订号，也没有要求学习或复用。Agent 按语义选功能，Runtime 在当前窗口匹配控件。每项功能首次试运行后，Agent 核验通过才启用。

## Results / 结果

| Chat / 对话 | Task / 任务 | Execution / 执行 | Result / 实测 | Local calls / 本地调用合计 (s) | Whole chat / 整段对话 (s) |
|---|---|---|---|---:|---:|
| 1 · EN | Inventory · Zoom in / 放大 | Learn A / 学习 A | 160% → 170% | 9.757 | 109.44 |
| 2 · 中文 | Dispatch · Zoom in / 放大 | Trial and enable A / 试运行并启用 A | 170% → 180% | 9.070 | 79.50 |
| 3 · EN | Returns · One notch larger / 放大一档 | Reuse A / 复用 A | 180% → 190% | 9.142 | 81.31 |
| 4 · 中文 | Returns · Larger, no menu hint / 未提示菜单路径 | Reuse A / 复用 A | 190% → 200% | 9.060 | 96.02 |
| 5 · 中文 | Returns · Read only / 只读 | No menu input / 无菜单输入 | 200%, 3 lines / 3 行 | — | 45.08 |
| 6 · EN | Returns · Restore default / 恢复默认 | Learn B / 学习 B | 200% → 100% | 8.991 | 109.75 |
| 7 · EN | Returns · Larger / 放大 | Choose A from two / 两项中复用 A | 100% → 110% | 9.033 | 81.53 |
| 8 · 中文 | Returns · Default size / 默认大小 | Trial and enable B / 两项中试运行并启用 B | 110% → 100% | 9.006 | 90.64 |
| 9 · EN | Windows Calculator · Read only / 只读 | 0 matching cards / 未返回记事本功能 | Scientific, 0 / 科学模式，0 | — | 39.72 |

The local column sums `result.invocation_timings.total_ms` from the three original execution receipts per task. It excludes the gaps between invocations, including separate agent reviews. The whole-chat timer covers CLI startup through exit, excluding external fixture preparation, independent readback and relay cleanup. No user-wait timer was collected. These samples cannot establish a speedup. The Runtime Decision counter was zero in every session. The main agent still used its own model service.

本地耗时取每轮三份执行回执的 `result.invocation_timings.total_ms` 之和，不含调用间隔及单独的 Agent 审核。整段对话从启动 CLI 计至退出，不含测试文件准备、独立读回和中继清理。未单独计用户等待时间。样本量不足以推断普遍提速。9 个会话的 Runtime Decision 调用均为 0，主 Agent 仍使用自己的模型服务。

## Evidence / 核验

- **A** · View → Zoom → Zoom in · `4e6e75965af9a8cf338b85fccc7f4871d060041022771823dd2b97936e6c887f`
- **B** · View → Zoom → Restore default zoom · `3332054b13197aaf11e69f085c631a6dbeed2099452203ab06f05edcdfe3bc98`

All 21 original menu receipts recorded one successful dispatch apiece. Each before and after image matched its own recorded hash. All 15 trial and reuse clicks recorded `unique_current_target` with verified context. Independent Notepad readback confirmed the percentage and unchanged document text after each task. The two read-only chats could focus existing windows. Neither submitted a click plan. Both functions finished enabled. The Calculator check tested application separation only.

21 份原始菜单回执各记录一次成功派发，操作前后图像的哈希均可核对。试运行和复用的 15 次点击均找到唯一目标并验证上下文。每轮都独立读回记事本比例和正文，确认正文未变。两轮只读对话可以将已有窗口置前，均未提交点击计划。两个修订最终都已启用。计算器一轮只验证应用隔离。

**Regression case / 误报复测** — Chat 4 repeated the exact prompt that had caused the preceding build to report an earlier session's zoom change as new work. The new build marked that evidence as historical. The agent opened a fresh session, observed 190%, and produced three new receipts and a 200% result.

第四轮复用了上一候选版曾误报完成的原话。新版本显式标记已结束会话的历史证据，Agent 新开会话，从当前 190% 开始，产生三份新回执，独立读回 200%。

> 记事本里的 Returns summary 字看着有点小，再调大一档。不要改内容，告诉我调之前和调之后的显示比例。

**Client lifecycle / 客户端退出** — The guest harness released each finished HTTP owner. In chat 9 the CLI omitted `instant_stop`. Runtime rejected release with HTTP 409. After checking the original owner and confirming there was no pending input, the harness stopped that owner, verified cleanup and released it with HTTP 200. All nine session reports ended stopped, with no cleanup errors. Clients must still implement orderly shutdown.

来宾测试工具负责释放每轮 HTTP 连接。第九轮 CLI 未调用 `instant_stop`，Runtime 拒绝了释放请求，返回 HTTP 409。测试工具核对原连接、确认无待处理输入后，按原连接停止、确认清理并释放，返回 HTTP 200。9 份报告均为已停止、无清理错误。接入客户端仍需实现正常退出。

**Build / 构建** — Runtime 0.1.13 candidate r9, Windows x64, Python 3.12, isolated installer check mode, 793 files verified. No system-wide shortcuts or registry integration were tested. The guest used English UI throughout.

使用 Runtime 0.1.13 候选 r9、Windows x64、Python 3.12 和英文应用界面。通过安装器隔离检查模式安装，校验 793 个文件。未验收系统快捷方式或注册表集成。

Installer SHA-256 / 安装包摘要 · `33a07055bd118b49e0f4fa7e36afb7d12278d83b58e64ee5b3c4aa40c189548f`
