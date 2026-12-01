# Runtime workflow diagrams / Runtime 流程图

[English execution](#execution--english) · [English function memory](#function-memory--english) · [中文执行](#执行模式--中文) · [中文功能记忆](#功能记忆--中文)

These diagrams cover maintained execution contracts and the experimental `codex/function-memory-capabilities` source branch. Use the running server's actual capabilities and returned controls. Function memory stores stable software steps; the Agent prepares each task's data and checks its business result.

GitHub renders the four SVG diagrams below directly. Open a full-size SVG for readable detail and zoom; the tall technical flows are intended for scrolling. For the interactive offline viewer, download this folder with all eight SVG files and open [index.html](index.html) locally. Viewing needs no Python, model service or network connection.

以下直接展示两种模式的中英文技术详图。点击原始 SVG 可放大阅读；技术图应向下滚动查看，不必把整张长图缩到一屏。离线切换模式、语言和概览时，下载本文件夹及八张 SVG，再在本地打开 `index.html`。查看不需要 Python、模型服务或网络。

## Execution — English

Connection and input ownership → selected vision route → pre-action check → one dispatch → post-action check → task verification and cleanup. Decision and ordinary review use their configured contracts; original Main review and explicit continuation remain separate actions.

[Full-size SVG](execution-detail-en.svg) · [Raw SVG / download](execution-detail-en.svg?raw=1) · [Overview SVG](execution-en.svg)

[![Execution technical flow in English](execution-detail-en.svg)](execution-detail-en.svg)

## Function memory — English

Human or Agent evidence → variable/fixed separation → draft revision → review → real trial → explicit enablement → reuse with new task data → original Agent's business check. Failures retain original receipts. This is experimental function memory; the retired full learning workbench remains retired.

[Full-size SVG](learning-detail-en.svg) · [Raw SVG / download](learning-detail-en.svg?raw=1) · [Overview SVG](learning-en.svg)

[![Function-memory technical flow in English](learning-detail-en.svg)](learning-detail-en.svg)

## 执行模式 — 中文

接入与输入执行者 → 明确选择视觉路线 → 输入前核验 → 一次派发 → 输入后核验 → 业务核对与清理。Decision 与普通复核遵循实际配置；原 Main 审核和显式继续原等待是两个动作。

[打开原始 SVG](execution-detail-zh-CN.svg) · [原始文件／下载](execution-detail-zh-CN.svg?raw=1) · [概览 SVG](execution-zh-CN.svg)

[![执行模式中文技术流程图](execution-detail-zh-CN.svg)](execution-detail-zh-CN.svg)

## 功能记忆 — 中文

真人或 Agent 证据 → 区分变量与固定步骤 → 草稿修订 → 审核 → 真实试跑 → 显式启用 → 使用新的任务数据复用 → 原 Agent 核验业务结果。异常保留原回执。目前是实验功能记忆，历史完整学习工作台仍封存。

[打开原始 SVG](learning-detail-zh-CN.svg) · [原始文件／下载](learning-detail-zh-CN.svg?raw=1) · [概览 SVG](learning-zh-CN.svg)

[![功能记忆中文技术流程图](learning-detail-zh-CN.svg)](learning-detail-zh-CN.svg)

## Historical sources / 历史来源

These fixed-commit references retain their original versions and scope; they are not current acceptance evidence. 以下链接固定到当时提交，保留历史版本及范围，不作为当前验收证据。

- [Execution flow in “How Decision and the vision model work together”](https://github.com/Desolate-Jix/agent-gui-runtime/blob/61bd8dad0e133e19f8c6e0da152b25258bd3954e/README.md#L29-L48) — `README.md`, commit `61bd8dad0e133e19f8c6e0da152b25258bd3954e`, 2026-10-15.
- [GUI Agent Runtime Bilingual Layer Map](https://github.com/Desolate-Jix/agent-gui-runtime/blob/7d5e3773d1f03468393a84c9444c8b4eda6913c0/docs/gui-agent-runtime-layer-map.svg) — `docs/gui-agent-runtime-layer-map.svg`, commit `7d5e3773d1f03468393a84c9444c8b4eda6913c0`, 2026-05-14.

## Regenerating technical SVGs / 重新生成技术详图

The checked-in SVGs are ready to view. Regeneration uses Python 3.11 or later, the project's declared [Pillow dependency](../../../pyproject.toml), and an installed font supporting Latin and Simplified Chinese. Microsoft YaHei on Windows is the default; no font files are bundled. Use `--font` for another installed CJK font. Font metrics affect wrapping, so inspect diagrams after changing the font.

SVG 已随文件夹提供，查看时无需运行生成器。重新生成需要 Python 3.11 或更新版本、项目已声明的 Pillow，以及支持拉丁字母和简体中文的系统字体。默认使用 Windows 微软雅黑；没有打包字体。其他系统可用 `--font` 指定已安装的中文字体。换字体后需检查换行和布局。

From the repository root / 在仓库根目录运行：

```text
python docs/development/runtime-workflows/build_details.py
python docs/development/runtime-workflows/build_details.py --font /path/to/cjk-font.ttf
```

The generator reads no desktop state and writes the four `*-detail-*.svg` files beside itself. The four overview SVGs remain separate maintained assets. The viewer loads only local SVGs; historical links open online only when selected.

生成器不读取桌面状态，只写入同目录的四张 `*-detail-*.svg`。四张概览图独立维护。查看页仅加载本地 SVG；历史来源链接仅在主动点击后联网打开。
