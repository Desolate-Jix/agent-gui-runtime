# Amadeus Windows Desktop Automation 0.0.10 · Windows 桌面操作

[Download / 下载](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/amadeus-extension-v0.0.10/amadeus_agent_gui_runtime-0.0.10-py3-none-any.whl) · [English setup](../../integrations/amadeus/agent-review-instant/README.md) · [中文安装](../../integrations/amadeus/agent-review-instant/README.zh-CN.md) · [Checksums / 校验值](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/amadeus-extension-v0.0.10/SHA256SUMS.txt) · [Store PR / 商店审核](https://github.com/Code-Amadeus/Amadeus-Extensions/pull/13)

## English

The store description now explains why to install the extension and what to set up first. Install and run Windows GUI Runtime separately. We recommend [0.1.14](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.14). The protocol floor of 0.1.6 does not guarantee learning support. Check the running service, image delivery, permissions, authentication and the available review and continuation tools.

The updated Skill teaches Pi to discover a saved control for the selected application, prepare the current task, trial an eligible draft, verify the original result, then enable the same revision. A new Work session can reuse the fixed action with different data. Learning requires explicit opt-in in the shared Studio. Desktop authorization is separate. A disconnect or ownership conflict still requires operator intervention.

Existing 0.0.8 and 0.0.9 connection fields and permissions are unchanged. Bind both MCP and Skill to Pi. Keep the local connection token separate from model credentials. Disabling or uninstalling the extension leaves Runtime and its library in place. Models you configure may receive images and task details and may incur charges.

### Author validation

- **Package.** Built on Windows x64 with Python 3.12.10, setuptools 83.0.0 and wheel 0.47.0. The [pinned preflight](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/amadeus-extension-v0.0.10/preflight.json) uses [Host 1840c8e](https://github.com/Code-Amadeus/Amadeus/commit/1840c8e4f646992ddaebea3139c8895f29743a8f). The wheel passed package, Host and catalog checks. Compared with approved 0.0.8, the only manifest changes were the display name, descriptions, homepage and version. The bundled Skill and its reference also changed.
- **Integration.** An offline Windows 11 QEMU guest ran the Amadeus [b6616a1](https://github.com/Code-Amadeus/Amadeus/commit/b6616a166925963ad6de4ab0a02f4eef2dccd657) wheel loader, Skill discovery and native Pi 1.2.0 adapter under Python 3.12.13. We used the released Runtime 0.1.14 update payload with the guest's existing Python dependencies. One shared Studio served authenticated loopback HTTP MCP in `agent_current` mode. A wrong bearer token returned 401. Studio rejected an anonymous state read with 403. Learning was off initially and was enabled once through the Studio API. Live stayed off.
- **Method.** A deterministic local model fixture provided tool requests and checked original image pixels. The test harness answered permission requests only for the expected tool, arguments and connection. Pi read both packaged instruction files in each session. Real Runtime mouse input operated a synthetic Win32 ledger. An independent counter and the active record's values checked the action and total. Only the first session supplied a new location. Each session verified host cleanup, zero pending requests and preservation of the ledger window before disconnecting.
- **Scope.** This checks a single fixed control on three records. It does not measure natural-language understanding, paid models, other apps, layout changes, installer or storefront UI, or overall success rate. The store maintains its own approval and publication process.

## 中文

商店简介补充了用途与安装前提。请单独安装并启动 [Windows GUI Runtime 0.1.14](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.14)。0.1.6 仅是协议起点，不能据此推断支持学习。使用前请核对实际运行的服务、图片传递、权限、鉴权以及审核和继续工具。

更新后的 Skill 指导 Pi 查找所选应用的已学控件，准备当前任务，试运行符合条件的草稿，核对原始结果后再启用同一修订。新 Work 会话可以换数据复用固定操作。用户需在共享工作台主动开启学习，桌面输入另行授权。断开连接或发生所有者冲突时，仍由操作员处理。

0.0.8 和 0.0.9 的连接字段及权限不变。将 MCP 与 Skill 都绑定到 Pi，本地令牌与模型密钥分开。停用或卸载扩展会保留 Runtime 及其功能库。所配置的模型服务可能接收图片和任务信息并收费。

### 作者验收

- **安装包**在 Windows x64 上使用 Python 3.12.10、setuptools 83.0.0 和 wheel 0.47.0 构建。[固定环境预检](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/amadeus-extension-v0.0.10/preflight.json)使用 Host 1840c8e，包格式、目标宿主和商店策略检查通过。与在架 0.0.8 对比，清单只改动了显示名称、描述、主页和版本。随包 Skill 和参考文档也有更新。
- **集成环境**为离线 Windows 11 QEMU 虚拟机。使用 Python 3.12.13、Amadeus b6616a1 的 wheel 加载器、Skill 发现与原生 Pi 1.2.0 适配器，以及 Runtime 0.1.14 正式更新包和来宾已有的 Python 依赖。共享工作台使用 `agent_current` 和带鉴权的本机 HTTP MCP。错误令牌返回 401，未授权读取工作台状态返回 403。学习初始关闭，通过工作台 API 开启一次。Live 保持关闭。
- **验证方式**为本地确定性模型按规则发出工具请求并检查原图像素。测试程序仅应答预期工具、参数和连接对应的授权请求。每次会话 Pi 都读取两份随包说明。Runtime 真实点击模拟的 Win32 账单窗口。独立计数器与当前账单数据核对点击及金额。仅首次会话提供新定位。每轮断开前确认工作进程退出、待处理请求为零、账单窗口保留。
- **范围**仅覆盖三份数据上的一个固定控件，未评测自然语言理解、付费模型、其他软件、布局变化、安装器或商店界面，也不代表通用成功率。商店审核及上架独立进行。

## Results / 结果

| Work | Items / 输入 | Mode / 阶段 | Total / 合计 | Clicks / 点击 | Studio | HTTP DELETE |
| --- | --- | --- | ---: | ---: | --- | ---: |
| 1 | 40 + 50 + 60 | Learn / 学习 | 150 | 1 | `reviewed` | 200 |
| 2 | 80 + 95 + 100 | Trial and enable / 试运行后启用 | 275 | 1 | `enabled` | 200 |
| 3 | 100 + 140 + 180 | Reuse / 直接复用 | 420 | 1 | `enabled` | 200 |

Shared revision / 三轮共用修订 `5d8bb8f6aa48104c0bf31c6efb08e4af320ec2036c9c0737d050fe40ee7b26fd`.

The first Pi credential probe took 261.91 seconds under software emulation. This is startup overhead in the test environment. No performance claim is made. A separate direct-MCP comparison ended when the VM shut down before the third result. The table uses only the subsequent uninterrupted Pi run with a fresh library.

纯软件模拟环境中，首次 Pi 凭据检查耗时 261.91 秒，属于测试环境的启动开销，不据此推断实际性能。此前单独的 MCP 对照测试因虚拟机关机未取得第三轮结果。上表仅统计重启后从空库连续跑完的 Pi 三轮验收。

[Build details and run IDs / 构建信息与运行编号](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/amadeus-extension-v0.0.10/BUILD_VERIFICATION.json) · [Connector source / 扩展源码](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/amadeus-extension-v0.0.10/extension-source-0.0.10.zip)
