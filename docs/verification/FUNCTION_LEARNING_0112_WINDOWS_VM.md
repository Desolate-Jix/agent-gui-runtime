# Runtime 0.1.12 Function Learning · Windows VM acceptance

## Installed release results / 正式安装包实测

**Passed on December 5, 2026 (New Zealand time).** In Windows Calculator, the installed Runtime learned a successful action, tried the saved revision in a new session, enabled it and reused it in a third session. The same sequence passed for a two-click plan. The workbench retained the opt-in after a reload. After the final action, all 787 installed files matched the release manifest and the 0.1.12 uninstaller exited successfully. Guest run ID: `release-20261205-071855-cc38dd`.

**2026 年 12 月 5 日（新西兰时间）通过。** 在 Windows 计算器中，已安装的 Runtime 从成功操作中学到功能，在新会话试运行并启用同一修订，又在第三个会话中直接复用。两次点击组成的计划也走通了这三个阶段。刷新工作台后，自动学习仍已勾选。最后一次操作完成后，全部 787 个安装文件与发布清单一致，0.1.12 卸载器正常退出。

| Calculator task / 计算器操作 | Learn / 首次学习 | Trial and enable / 试运行并启用 | Enabled reuse / 启用后复用 |
| --- | ---: | ---: | ---: |
| Select Scientific in the open menu / 在已打开的菜单中选择科学模式 | 5.671 s | 4.531 s | 4.297 s |
| Open navigation and select Scientific / 打开导航，再选择科学模式 | 14.391 s | 12.234 s | 12.063 s |

These are single observations for each stage, timed around the action or plan and its result. Both trial and reuse used fresh screenshots and made zero external grounding calls. Each plan stage used the same revision within its sequence. The two-click test used a local Decision fixture, which also rejected both deliberately misplaced candidates. Each session ended in verified Scientific mode before the driver restored Standard mode. Across the two cases we checked the hashes of 12 before/after images, 24 distinct original input receipts including setup and restoration, and both service shutdowns.

每个数值为对应动作或计划及其结果处理的一次实测。试运行和复用都使用新截图，外部定位调用均为零。每组从学习到复用沿用同一修订。两步计划使用来宾本机的 Decision 测试服务，两个故意错位的候选都被拒绝。每轮先核验计算器已进入科学模式，再恢复标准模式。两组合计核对了 12 张前后截图的哈希值、包括准备和恢复动作在内的 24 份不同原始输入回执，以及两次服务退出结果。

| Saved revision / 学习修订 | SHA-256 |
| --- | --- |
| Single click / 单步点击 | `55ab42db996bc64887d49d1d0b75007a72079dd7d47ef78891b269d2a8dc4ce7` |
| Two-click plan / 两步计划 | `04101b15facac1824dcb81c1348472b0bc5d7440a9ec7122bf1ae6757855ab79` |

## Windows release artifacts / Windows 正式发布包

| 0.1.12 asset / 文件 | SHA-256 |
| --- | --- |
| `AgentGUIRuntimeExecution-Setup.exe` | `778c89925cf30f7e0c2fa1b9ade00ddcde355254dba523f56768dc7401b8bc32` |
| `AgentGUIRuntimeExecution-update.zip` | `b469886f19b1911b09c327b771d8a839b7683a5ed7e1f7f66c6489a5010f5e03` |
| `AgentGUIRuntime-0.1.12.zip` | `6e598cd32ef9153d4331168abcf971476ffed4503314a579c4c8bc02601a98a9` |

The release was built from a clean Git source export. Both distribution ZIPs contain the same 787 files, including 785 files matched byte for byte to their Git blobs and two generated manifests. The Windows EXE installed all 787 in a dedicated guest directory using its built-in installation check. The launcher verified the guest's existing Python 3.12.13 environment, and the workbench opened with input permission off by default. Shortcut and registry transaction checks used the installer's isolated integration backend. This run used an existing Python environment and did not register Start menu entries for the user's account.

正式包从 Git 导出的干净源码构建。两个 ZIP 各含相同的 787 个文件，其中 785 个与 Git 中的原始字节逐一相符，另有两份构建时生成的清单。Windows EXE 通过内置安装检查在来宾专用目录安装了全部文件，启动器验证了来宾已有的 Python 3.12.13 环境，工作台默认关闭桌面输入授权。快捷方式和注册表的事务检查使用安装器的隔离测试环境，本轮没有在用户开始菜单写入条目，也没有重新下载 Python。

- The unchanged public 0.1.11 updater staged and applied the full 0.1.12 package at a short path, passed the new package's health check, then rolled back to the original bytes. On uninstall, its historical wrapper returned a process-query error. Independent checks found all managed payload files removed as designed, the retained ownership marker and original uninstaller intact, no remaining worker or diagnostic file, and all three user markers unchanged.
- A separate run used the 0.1.12 EXE to upgrade an actual 0.1.11 installation in place, at a location where the old staging path would reach 294 characters. The new installation passed its full health check. Upgrade and uninstall preserved the user's file, function library marker and Python environment marker. The installed 0.1.12 updater also staged, applied and rolled back the small frozen fixture at a 344-character path.

- 未修改的公开版 0.1.11 更新器在较短路径暂存并应用了完整 0.1.12 包，新包通过健康检查，回滚后逐文件恢复了原始字节。卸载时旧外层程序查询进程报错。独立核查确认应删除的受管文件已全部移除，保留标记和原卸载器正确，临时工作程序和诊断文件均已清理，三种用户标记的字节保持一致。
- 另一轮用 0.1.12 EXE 在原位置升级真实的 0.1.11 安装，旧更新器在该位置会形成 294 字符的暂存路径。新安装通过完整健康检查，在升级和卸载后均保留了用户文件、功能库标记和 Python 环境标记。已安装的 0.1.12 更新器还在 344 字符路径上完成了小型固定测试包的暂存、更新和回滚。

## Test setup

The test uses a dedicated Windows Hyper-V guest. The operator enables automatic learning in the shared workbench. A fresh browser load, the workbench state endpoint and the stored library preference must agree. The agent submits ordinary Runtime commands over loopback HTTP MCP. The Windows applications receive input through Runtime.

For the Calculator test, the starting state is Standard mode. The fixed action opens Scientific mode from the navigation menu. On the first pass a test driver locates the menu item from the Windows accessibility tree and submits the candidate through the current-agent interface. On later passes Runtime must locate the saved control from a fresh screenshot. An independent accessibility check and the before/after images establish the resulting mode. The test tracks input dispatch, revision identity and the automatic learning outcome separately. A new Runtime session reopens the same library between passes.

## Findings from the guest

The source candidate completed all three Calculator passes on the same revision, `5a428d4fea8b6fadd1792ed142e04c34c0ce1873a2cf6fd6af3f961429f346af`. The two memory passes requested zero external grounding calls. The guest returned to Standard mode and the MCP session closed normally.

| Calculator pass / 计算器轮次 | Automatic outcome / 自动学习结果 | Seconds / 秒 |
| --- | --- | ---: |
| First execution / 首次执行 | Learned / 已学习 | 5.718 |
| First trial / 首次试运行 | Enabled / 已启用 | 4.453 |
| Enabled reuse / 已启用复用 | Reused / 已复用 | 4.422 |

Each row times the single Scientific-menu action and its result handling. Service startup, switching back to Standard and cleanup are outside this interval. This is one sequence for one control.

A separate two-click plan opened the navigation menu and selected Scientific. It saved both controls, enabled them on the next session's trial, and reused the same revision `f7095adc582247f7725ea695329d51e3fe8606df5dba6f044f16d42b9fa55079`. This run used a test Decisions server on guest loopback. It checked the submitted screenshots and candidate positions against the Calculator controls. Both deliberately misplaced candidates were rejected. This measures the Runtime integration with a deterministic test provider. It does not measure an external model's accuracy or speed.

- A fresh workbench page briefly allowed clicks before it had read the saved preference. The checkbox now stays disabled until its initial state arrives.
- Calculator switched to Scientific mode on the first trial, but the revision stayed under review. The recorder and memory matcher had captured the same pixels under different capture IDs. Runtime now checks the actual dispatched point against the matched candidate and validates the dispatch image, saved revision and original result. The failed trial is retained as a failed attempt.
- An ordinary visual click in a v3 task plan stopped before input when the Decision service was disabled. The agent-mode launcher now accepts an explicit Decision profile. The default single-click route uses the connected agent. The original v3 candidate review still applies.
- The published 0.1.11 updater hit Windows error 206 while staging the full 0.1.12 payload below a deep guest directory. In the next candidate, the installed 0.1.12 updater staged, applied and rolled back a small frozen test package at a 344-character path. The original owned files, separate user data and environment markers were restored. A separate full-package run then reached its health check and rolled back when a Windows test directory could not be removed (error 145).
- The health check had written the graph revision and task program successfully. Reading them and removing their temporary directory still used paths subject to the classic Windows length limit. Once corrected, a new full-package run upgraded from 0.1.11, passed the health check, and rolled back to the original installation. The 0.1.11 uninstall wrapper then reported a partial process-memory read while checking cleanup. The 0.1.12 installer now checks the process image and creation time using the same Windows handle. Its 50 installer regression tests passed, including native 32- and 64-bit test installers.

## 中文

在独立 Hyper-V Windows 来宾中，先在工作台勾选自动学习。刷新页面后，复选框、工作台状态接口和本地功能库中的设置必须一致。测试通过本机 HTTP MCP 调用 Runtime，实际输入由 Runtime 派发。

计算器从标准模式开始，示范的固定操作是在导航菜单中打开科学模式。首轮由测试程序从 Windows 辅助功能树识别菜单项，经当前 Agent 接口提交候选。后续各轮重启 Runtime 会话并打开同一功能库，要求 Runtime 根据新截图识别已保存的控件。测试用独立的辅助功能读取和操作前后截图核对计算器模式，分别记录动作是否派发、修订 ID 和启用结果。

源码候选包的三轮均通过，使用表格上方的同一修订。后两轮的外部定位调用均为零。表中耗时覆盖一次科学模式菜单操作和结果处理。服务启动、恢复标准模式及收尾另计。该记录覆盖一个控件的一组三轮测试。

另一个两步计划先打开导航菜单，再选择科学模式。两个控件均成功保存，下次会话试运行后启用，再次执行复用了英文段中列出的同一修订。来宾本机的测试 Decisions 服务用实际截图和候选位置核对计算器控件。两个故意错位的候选均被拒绝。这组数据覆盖 Runtime 和测试服务的接口行为，外部模型的准确率及速度需另测。

- 工作台初次加载时曾短暂允许提前点击，现会等到本地学习设置读取完毕再启用复选框。
- 计算器在首次试运行中确实进入科学模式，但修订未获启用。录制器和记忆匹配器各自截图，画面像素相同，截图 ID 不同。现按实际点击点、匹配候选、派发画面、原修订和原结果核验。此前失败的试运行保留为失败记录。
- 未配置 Decision 时，普通 v3 视觉点击在输入前停止。共享 Agent 启动器现可显式指定 Decision 配置。默认单步点击使用当前 Agent，v3 仍执行原有候选审核。
- 已发布的 0.1.11 更新器在来宾深目录暂存完整 0.1.12 包时遇到 Windows 错误 206。下一候选包中安装的新版更新器在 344 字符路径完成了小型固定测试包的暂存、应用和回滚，核对了原文件、用户数据和环境标记。另一轮完整包升级进入健康检查后，Windows 因测试目录未清理干净报错 145，更新器执行了回滚。
- 健康检查已成功写下流程图修订和任务步骤，但读回这些文件和删除临时目录时仍受 Windows 传统路径长度限制。修复后，完整包从 0.1.11 升级，健康检查通过，再回滚到原安装。随后 0.1.11 的卸载程序检查清理结果时报告进程内存读取不完整。0.1.12 安装器改用同一个 Windows 句柄核对进程映像和创建时间。50 项安装器回归通过，包含原生 32 位和 64 位测试安装器。

## Regression and application coverage / 回归与应用覆盖

One installed candidate completed both Calculator sequences. Independent checks verified the twelve exported before/after images and all 787 installed files. Uninstall then found five remaining session registrations. Reading the original records showed that two standalone sessions had already settled. Three plan sessions still failed the input-evidence check. This candidate did not pass the complete release check.

一份安装候选包完成了计算器的两组流程，独立核对了 12 张前后截图和全部 787 个安装文件。随后卸载发现仍有五个会话登记。读回原始记录后确认，两条单步会话已具备结清证据，另外三条计划会话仍无法通过输入核验。这份候选包未通过整轮发布验收。

On Windows the Python launcher can remain alive briefly after its worker finishes. The parent now checks the original input and resource records before releasing the old registration and starting a new session. For an automatically learned plan, settlement also binds the caller's original request to the saved revision, the plan Runtime actually ran and its original dispatch records. A read-only check inside the VM verified all five original registrations with these changes. No action was replayed during this check.

在 Windows 上，Python 工作进程结束时，其启动器可能还在运行。现在父进程在换轮前核对原输入与资源回执，再释放旧会话登记。对自动学习的计划，结清检查把调用方的原请求、学习修订、Runtime 实际执行的计划和原始派发记录逐一对应。修复后在来宾里只读核对上述五个会话，均有原始证据支持正常结清，此次核对没有重放动作。

The final regression run for session changes covered the host lifecycle, resource journals, input receipts, updater and release acceptance. It finished with **438 passed and one skipped in 107.51 seconds**. Tests included a real host opening three consecutive sessions, unknown input outcomes, a still-running worker and a changed plan record.

最后针对会话修复的回归覆盖宿主生命周期、资源记录、输入回执、更新器和发版验收，**438 项通过、1 项跳过，耗时 107.51 秒**。其中包括真实宿主连续开启三个会话，以及输入结果未知、工作进程仍活动、计划记录被改动时的处理。

In one earlier installed-package run, the click handler tried to create a `logs` directory under the read-only installation. Windows returned error 5. The original receipt left `action_executed` unknown, so the driver did not retry the request. Runtime now writes this evidence under the active user's session directory. A separate set of 218 regression tests passed, including a real Windows ACL test that ran the installed action handler and checked that the installation tree stayed unchanged.

在此前一轮已安装包测试中，点击处理程序尝试在只读安装目录中新建 `logs`，Windows 返回错误 5。原回执中的 `action_executed` 为未知，测试保留回执并停止重试。现在这类证据写入当前用户的会话目录。针对相关路径的 218 项回归通过，其中一项以真实 Windows 文件权限运行已安装的动作处理程序，并核对安装目录未被写入。

The repository regression run covered the main test suite, the Amadeus connector tests and the download-statistics tests. It completed in 23 minutes with **12,374 passed, 17 skipped and two WebSocket deprecation warnings**. After the Windows path fixes, a separate run covered the updater, task ledger, lifecycle locks, installation, workflow records and exact-package health checks. It finished with **170 passed and one skipped in 221.20 seconds**.

Desktop Excel was unavailable in this Windows guest. The earlier English Excel preview tested filtering, charting and sorting across two sheets, with 500 and 600 detail rows respectively. The preview report also records separate guest tests on Notepad and an Edge sorting page. [Excel, Notepad and Edge preview results](FUNCTION_LEARNING_PREVIEW_EXCEL_20261203.zh-CN.md)

仓库回归覆盖主测试集、Amadeus 连接器和下载统计脚本。23 分钟内 **12,374 项通过、17 项跳过，另有两条 WebSocket 弃用提示**。Windows 路径修复后，单独复测更新器、任务账本、运行锁、安装、工作流记录和实际包的健康检查，**170 项通过、1 项跳过，耗时 221.20 秒**。

这台来宾没有桌面 Excel。此前英文 Excel 预览验收在 500 行和 600 行的两张表之间完成了筛选、作图和排序。预览记录另含记事本与 Edge 排序页的独立来宾测试。[Excel、记事本和 Edge 实测](FUNCTION_LEARNING_PREVIEW_EXCEL_20261203.zh-CN.md)
