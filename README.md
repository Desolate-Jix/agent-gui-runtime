<div align="center">

**English** · [简体中文](README.zh-CN.md)

<h1>
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme-hero.mobile.svg">
    <img src="docs/assets/readme-hero.svg" width="1120" alt="Agent Review Instant — Learn and reuse Windows menu actions">
  </picture>
</h1>

**Runtime 0.1.14 · Function Learning and Form Filling for Windows**

Let your agent learn the menu actions you repeat.<br>
Next time, use your own words, even if the data has changed.

**[Download for Windows x64](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.14/AgentGUIRuntimeExecution-Setup.exe)** · [Try it](#function-learning) · [Quick start](#quick-start) · [Demos](#demos) · [Test results](#evaluation)

</div>

Agent Review Instant connects an image-capable MCP agent to your Windows desktop. The agent can click buttons, enter text and check what changed. With **Function Learning** turned on, Runtime saves reusable sequences from successful clicks in a local library. Your agent can find them again in a new chat, even when you change the wording.

**New in 0.1.14** · Demonstrate how to sort, filter and group orders in one window. On supported menus, Runtime can learn all three functions separately, so you can reuse just one. It can also fill consecutive text fields in a single request and check each value as it goes. [Release notes](docs/releases/FUNCTION_LEARNING_0114.md#english)

<a id="function-learning"></a>

## Try it in Notepad

After [setup](#quick-start), open a note and ask your agent to use the menus.

> Make the text in this note one size larger using the View menu. Keep the text unchanged and tell me the zoom level before and after.

Open another note in a new chat. This time, just describe the result.

> This one is hard to read. Zoom in one notch without editing it.

![Three live Notepad sessions showing learning, trial and reuse](docs/assets/demos/function-learning-0.1.13.en.gif)

**0.1.13 demo** · Edited from original Windows receipts. Tabs and blank space are cropped. Playback is accelerated. Three independent chats used the same revision. The three local calls totaled **9.70 s** on the first run and **4.35 s** on reuse. The full chats took **92.06 s** and **72.72 s**, respectively. [Step timings and the interrupted menu test](docs/verification/FUNCTION_LEARNING_0113_WINDOWS.md)

| When | What happens |
| --- | --- |
| **First successful run** | The agent opens **View → Zoom → Zoom in**. Runtime can save the three clicks, the controls it recognized and the screenshots showing what changed. |
| **First matching request** | The agent reviews the saved sequence and tries it on the current note. It checks the new zoom level and confirms the text is unchanged before enabling that version. |
| **Later requests** | The agent can reuse the enabled sequence. Runtime locates the buttons on the current screen. The agent checks each result against your request. |

You can close the workbench after turning learning on. Keep the local service running. You don't have to record the routine yourself, memorize a function name or ask the agent to reuse it.

**What can change?** In an earlier Excel test, the agent learned the filter menu on 500 inventory records. It selected 600 dispatch records on another sheet, reused the same menu and checked the arrows on the new headers. [Earlier Excel test](docs/verification/ENGLISH_EXCEL_FUNCTION_MEMORY_20261202.md) · [How reuse works](docs/development/FUNCTION_MEMORY_INTENT.md)

<a id="quick-start"></a>

## Quick start

You need **Windows x64**, [uv](https://docs.astral.sh/uv/getting-started/installation/) and an MCP client that can use images and connect over Streamable HTTP. Your existing agent handles the Notepad example. Its own usage limits apply. You don't need a separate vision API key, local model weights or a GPU for this example.

1. **Install [Runtime 0.1.14](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.14)** using the Windows installer. First setup downloads the Python environment and dependencies, including CPU-based text recognition. Dependencies are unchanged from 0.1.13. Upgrading from 0.1.12? Use the EXE and follow the [environment update instructions](FRIEND_SETUP.md#english) to pick up changed dependencies.
2. **Connect your agent.** Create a private random token as described in the [setup guide](FRIEND_SETUP.md#english). For the default installation, run these commands in PowerShell and enter the token at the hidden prompt. The last command allows the connected agent to operate the mouse and keyboard for this session.

   ```powershell
   Set-Location -LiteralPath (Join-Path $env:LOCALAPPDATA 'Programs\AgentGUIRuntimeExecutionPreview')
   .\scripts\setup_function_learning.ps1 -NoLaunch
   $env:AGENT_GUI_MCP_TOKEN = [System.Net.NetworkCredential]::new('', (Read-Host 'Local MCP token' -AsSecureString)).Password
   .\scripts\start_function_learning.ps1 -Mode agent -AllowLocalInput
   ```

3. **Use the same service for both.** Point one MCP client to `http://127.0.0.1:17675/mcp` with the same bearer token. Keep PowerShell open. Follow the **Learning Studio** link it prints and select **Automatically learn and reuse completed fixed actions**. The preference stays with the local library. Desktop input permission is separate.
4. **Try the [Notepad example](#function-learning).** Let the agent finish before using the mouse. To see what it learned, reopen the workbench and inspect the saved steps and before-and-after images.

[Installation and troubleshooting](FRIEND_SETUP.md#english) · [What's new in 0.1.14](docs/releases/FUNCTION_LEARNING_0114.md#english) · [Update and rollback](docs/RUNTIME_UPDATES.md)

<a id="evaluation"></a>

## What we tested

### Form filling and desktop tasks

| Windows 11 VM | 0.1.13 | 0.1.14 source |
|---|---:|---:|
| Synthetic application form | 158.521 s | **117.845 s** |
| MCP calls for the form | 188 | **43** |
| Delayed result page | 30.049 s | 36.722 s |
| All ten scenarios combined | 341.819 s | **286.202 s** |

Both builds passed all seven form checks and all ten scenarios across Edge, Notepad, File Explorer, Calculator and native checkboxes. The delayed page took longer. The caller waited for the same enabled target in two observations. Neither build clicked early.

These were scripted runs in a disconnected VM with software CPU emulation. Times include caller gaps from window selection through final checks. They exclude startup, model calls and human waits. No real application was submitted. [Test method, individual results and limits](docs/verification/FORM_REVIEW_HANDOFF.md)

### Learning in Notepad · 0.1.13

Three independent chats operated on different files in English Notepad using **one revision**. Each run checked the current zoom and the entire text.

| Document | What ran | Zoom | Three local calls | Full chat |
| --- | --- | --- | ---: | ---: |
| Inventory | Learn | 120% → 130% | 9.70 s | 92.06 s |
| Dispatch | Trial and enable | 130% → 140% | 4.37 s | 67.97 s |
| Returns | Reuse after rephrasing | 140% → 150% | 4.35 s | 72.72 s |

When we switched menus mid-task, Runtime stopped before the second click and handed the two remaining steps back to the agent. These are single observations from candidate 0.1.13 r11. [Timings, interruption test and limits](docs/verification/FUNCTION_LEARNING_0113_WINDOWS.md)

### Multiple functions and read-only requests

In **nine separate Codex CLI chats** on a Windows VM, we enabled learning once, closed the workbench and switched between English and Chinese requests. The chats shared one local library. We supplied no saved function names or IDs.

| On-screen task | Observed result |
| --- | --- |
| Enlarge text in three different notes | Learned at 160% → 170%, passed a trial at 170% → 180% and reused the sequence at 180% → 190%. |
| Ask again in Chinese without naming a menu | The zoom changed from 190% to 200%. The text stayed intact. |
| Choose between zooming in and restoring the default | The agent picked the right action for each task. Both sequences passed their trials. |
| Read the note or inspect Calculator | Neither read-only task submitted clicks. Calculator returned no Notepad functions. |

These results come from the **0.1.13 r9 candidate** on English Windows. They cover a specific menu workflow. For the Chinese zoom request, the three local calls totaled **9.06 s** excluding agent reviews and gaps. The full CLI chat took **96.02 s** from startup to exit. These measurements do not establish a speedup. [Original timings, client cleanup and limits](docs/verification/FUNCTION_MEMORY_ORDINARY_CHAT_20261215.md)

<a id="demos"></a>

## Execution mode in Excel

This earlier video shows Runtime working through 3,000 synthetic orders in Excel. The Chinese walkthrough covers data cleanup, gross profit and sales totals. The English walkthrough also shows a monthly PivotTable, store rankings and charts. The main agent plans, checks and corrects the work.

<p align="center">
  <a href="https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.11/AgentReviewInstant-Excel-en-20261108-1080p.mp4">
    <img src="docs/assets/demos/excel-en-20261108.gif" width="960" alt="English Excel demonstration: monthly PivotTable, sales summaries and charts. Click to watch the full English video.">
  </a>
</p>

**[Watch in English · 3:05](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.11/AgentReviewInstant-Excel-en-20261108-1080p.mp4)** · [4K video](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.11/AgentReviewInstant-Excel-en-20261108-4k.mp4) · [中文演示](README.zh-CN.md#demos)

The preview uses excerpts at their original speed. The full video is edited and includes one continuous 20-second PivotTable segment at 1× speed. Video duration is not the end-to-end task time.

<details>
<summary>More execution demos · Browser, Notepad and 7-Zip (0.1.4)</summary>

These **0.1.4** demos are compressed previews of the published videos, with lower resolution/frame rate and **no playback acceleration**. Browser and Notepad clips trim the initial wait; GIF length is not a performance measurement. [Full videos and actual plan timings →](#evaluation)

<p align="center">
  <a href="https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-Browser.mp4">
    <img src="docs/assets/demos/browser-0.1.4.gif" alt="Browser: Google URL, java search, first ordinary result">
  </a>
</p>

Google URL → search java → open the first ordinary result. [Full MP4](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-Browser.mp4)

<p align="center">
  <a href="https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-Notepad-FullWindow.mp4">
    <img src="docs/assets/demos/notepad-0.1.4.gif" alt="Notepad: edit a note, open File, Save">
  </a>
</p>

Edit a note → File → Save. [Full MP4](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-Notepad-FullWindow.mp4)

<p align="center">
  <a href="https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-7Zip.mp4">
    <img src="docs/assets/demos/7zip-0.1.4.gif" alt="7-Zip: navigate folders and a prepared ZIP">
  </a>
</p>

Navigate A → nested → Up → root → B → bundle.zip. [Full MP4](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-7Zip.mp4)

</details>

<a id="architecture"></a>

## What gets saved

Runtime keeps a local record of the fixed steps, their visual targets, and screenshots from before and after the actions. This lets the agent recognize a menu on a fresh screen. The agent still chooses which data to use and checks whether the task succeeded.

- **Best fit** — Repeated clicks in the same app with recognizable labels or icons. The agent must support Runtime's learning tools. A different layout or an ambiguous request can prevent a match.
- **If something changes** — If a target is unclear, Runtime can stop for the agent to inspect the original screenshot and action result. If the outcome is unknown, resolve the original action before attempting another input.
- **Privacy** — Screenshots can include private information. Images your agent reviews may reach its model provider. Start with sample data and an app you trust.
- **Optional GPT Live assistance** — Local learning is the default. The switch alone starts no recording and sends no screenshots. A separately authorized observer can suggest how to group actions. Runtime checks each suggestion against the original evidence.
- **Scope** — Learning is off by default. It does not automatically record everything on your desktop. Typing, selecting a range and checking the final result stay with the agent in the examples above. The installer is unsigned.


[What the agent does](docs/development/FUNCTION_MEMORY_INTENT.md) · [MCP tools and saved data](docs/development/FUNCTION_MEMORY_API.md)

<details>
<summary>Other ways to run desktop tasks · Model APIs and Amadeus</summary>

You can run desktop tasks without learning. For external Luna and Decision services, follow the [execution setup](docs/EXECUTION_GUIDE.md#install-and-configure), copy the [vision profile](configs/vision-api-openai-luna.example.json) and [Decision profile](configs/decision-profile.visual-execution.example.json), and supply `OPENAI_API_KEY` to the MCP process. Provider charges may apply. [Local models](FRIEND_SETUP.md) require their own dependencies and weights. [Delegated vision](AGENT_GUIDE.md) uses a persistent visual-agent session.

The separate `--current-agent` adapter introduced in 0.1.7 supports [basic clicks](docs/development/CURRENT_AGENT_MODE.md). For the shared workbench and agent in this guide, use `-Mode agent`.

**Amadeus and Pi** · [Windows Desktop Automation 0.0.10](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/amadeus-extension-v0.0.10/amadeus_agent_gui_runtime-0.0.10-py3-none-any.whl) connects to a separately installed Runtime 0.1.14. Enable Function Learning in the shared Studio to reuse fixed actions across Work sessions. Check image support and the required tools in your Amadeus build. [Setup and limits](integrations/amadeus/agent-review-instant/README.md). Removing the connector leaves Runtime and its data in place.

[Earlier connector test](docs/verification/AMADEUS_CONNECTOR_005_20261026.md) · [Archived 0.0.2 stdio setup](integrations/amadeus/agent-review-instant/README.stdio-0.0.2.md) · [Execution history and limits](docs/EXECUTION_GUIDE.md#release-boundaries-and-history)

With model APIs, a target or result that Decision cannot confirm goes to ordinary Luna for a second check. If both checks fail, the original agent can inspect the screenshot and explicitly continue a supported action without repeating completed input. [Before a click](docs/verification/MAIN_PRE_ACTION_REVIEW_20261023.md) · [After typing](docs/development/MAIN_FIELD_REVIEW_RESUME.md) · [Test scope](docs/verification/AMADEUS_PI_MAIN_REVIEW_20261015.md) · [Provider settings](docs/development/DECISION_PROVIDERS.md)

Models can occasionally accept a wrong target. A first check that passes skips secondary review. Linear plans have [no fixed step limit](docs/verification/UNBOUNDED_TASK_PLANS_20261015.md). Time, context and API limits still apply.

[Detailed execution flow →](docs/EXECUTION_GUIDE.md#how-decision-and-the-vision-model-work-together) · [Task-plan contract →](docs/development/TASK_PLAN.md) · [Choice contract →](docs/development/DECISION_CHOICE.md)

</details>

## Download statistics

<!-- DOWNLOAD-STATS:START -->
![Cumulative downloads by release date](docs/assets/downloads/download-trend.en.svg)

Each release's current downloads, accumulated by release date as of 2026-12-25; refreshed daily. Includes installers, updates, extensions and repeat downloads. [Per-release data](docs/data/downloads-by-release.json).
<!-- DOWNLOAD-STATS:END -->

## Documentation

| Start using it | Understand and integrate |
| --- | --- |
| [0.1.14 release notes](docs/releases/FUNCTION_LEARNING_0114.md#english) | [Excel preview results](docs/verification/FUNCTION_LEARNING_PREVIEW_EXCEL_20261203.zh-CN.md) |
| [Installation guide](FRIEND_SETUP.md#english) | [Execution guide and detailed flow](docs/EXECUTION_GUIDE.md) |
| [Agent / MCP guide](AGENT_GUIDE.md) | [Decision API configuration](docs/development/DECISION_API.md) |
| [External vision API](docs/development/EXTERNAL_VISION_API.md) | [Visual text input](docs/development/VISUAL_EXECUTION_INPUT.md) |
| [0.1.11 release record and checksums](docs/releases/EXECUTION_0111_20261028.md) | [Historical 0.1.4 multi-application evidence](docs/verification/MULTI_APP_EXECUTION_20261015.md) |

---

[ISC License](LICENSE). Dependencies and model weights retain their own licenses. The banner illustrates the workflow; it is not a recorded run.

## Optional benchmark data

The [benchmark backup](https://github.com/Desolate-Jix/agent-gui-runtime-benchmarks) is available in a separate **public repository**. The frozen suite contains **39 original screenshots, 30 interface families and 254 labelled cases**. Dataset images, annotations and raw evaluation records are not bundled with the execution installer or downloaded during setup. Clone separately when needed.

<details>
<summary>Earlier execution tests · 0.1.3 to 0.1.7</summary>

**0.1.7 current-agent source acceptance:** 20 live 7-Zip steps on one connection and separate refusal controls passed; see the [original-image, receipt and cancellation record](docs/verification/CURRENT_AGENT_LIVE_20261024.md). The separate installed five-click Calculator workflow, cancellation controls and cleanup also passed; see the [release record](docs/releases/EXECUTION_017_20261024.md). This does not establish a performance gain, cost-saving percentage or general success rate.

**0.1.5 refresh — build 20261017-01:** adaptive observation after Enter and next-step read-only grounding alongside current-result verification. The refreshed installer completed the following tasks on the same frozen payload:

| Installed task | Round 1 | Round 2 | API requests, both rounds | Reported tokens, both rounds |
| --- | ---: | ---: | ---: | ---: |
| Notepad: edit → File → Save | **20.744 s** | **18.191 s** | 21 | 37,482 |
| Edge: Bing → search → Wikipedia article | **27.043 s** | **27.430 s** | 27 | 42,111 |
| 7-Zip: folder / prepared-ZIP navigation | **25.918 s** | **24.324 s** | 18 | 47,585 |

**Six plans / 18 steps completed automatically on their first attempt.** Main checked Notepad and Edge; independent Sol checked 7-Zip. Original screenshots, exact Notepad disk contents and owned-window/host cleanup passed. Each run above is a complete three-step plan including visual verification; launch, between-round inspection and cleanup are excluded from its time. 7-Zip compression/extraction was not tested.

The installed runs used **66 API requests: 18 grounding + 46 Decision + 2 ordinary review; 127,178 reported tokens**, with no missing usage. Consumed prefetch copies are counted once; Main/worker subscription usage is excluded. These scoped passes do not establish a general success rate.

**Measured action intervals, source A → B:** **5.803→5.597 s (Notepad), 7.805→7.254 s (7-Zip), 10.786→9.280 s (Edge)**. These are medians from the first physical mouse-down of one logical step to the next, four matched intervals per application/arm. A already includes the earlier ordinary-click/SSL changes; B adds Enter observation and overlap. This is not a direct old-installer/new-installer comparison. One Edge B plan was slower than A; model/network/cache variation was uncontrolled. **The four-second interval objective is not yet reached.** Models, prompts and acceptance rules are unchanged.

**Verification:** 395 affected checks passed; after race fixes, 82 overlapping checks passed (not added as unique tests). All **659 installed payload hashes** matched before/after acceptance. A new isolated Python 3.11 environment installed **45 locked API-route dependencies** and passed functional-entrypoint checks. [Full measurements, source-comparison usage and limits →](docs/verification/EXECUTION_015_REFRESH_20261017.md) · [Dated installer and checksums →](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.5)

**Original 0.1.5 build, installed Amadeus/Pi route:** two normal synthetic Notepad tasks completed six steps, exact disk checks and cleanup; no Main semantic override was needed, and outer self-corrections remain recorded. Final source regression: **135 passed**. The final installer independently completed a three-step Notepad plan on its first attempt in **27.70 s / 10 API requests**, with exact disk output and cleanup. This is one scoped sample; total token usage is unknown. [Scope and limitations →](docs/verification/AMADEUS_PI_MAIN_REVIEW_20261015.md) · [Release and checksums →](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.5)

**Historical 0.1.4 installed tasks, beyond the browser:** fresh Notepad and 7-Zip tasks used the maintained visual execution route.

| Task | Observed result | Plan time |
| --- | --- | ---: |
| Notepad, first round: edit → File → Save | All 3 steps completed automatically; saved UTF-8 alpha content matched exactly | 30.621 s |
| Notepad, same-window second round | All 3 steps completed automatically; saved UTF-8 beta content matched exactly | 22.873 s |
| 7-Zip: A → nested → Up → root → B → bundle.zip | All 6 steps completed automatically; the archive's package folder was visible | 69.515 s |

All 12 installed steps completed without Main review; one ordinary review resolved automatically. Owned-window closure and host cleanup passed. Independent Sol then completed fresh 3-step Notepad and 3-step 7-Zip tasks, with disk/image checks and cleanup. The 7-Zip scope is directory/prepared-ZIP navigation; compression and extraction were not tested.

**Historical 0.1.4 recorded demos:** [Notepad, full window](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-Notepad-FullWindow.mp4) · [Browser](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-Browser.mp4) · [7-Zip](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.4/AgentGUIRuntime-0.1.4-7Zip.mp4). The new Notepad/Browser clips skip the initial wait, retaining about one second before first input; later actions and waits play at **1× speed**, with no narration. Clip lengths are **19.8 s / 27.2 s**; the original complete three-step plans took **28.0 s / 31.4 s**. [Recording scope and edits →](docs/verification/DEMO_RECORDING_20261015.md)

Separate historical 0.1.4 source02 evidence covers a **12-step plan plus 4-step continuation**. Nonempty linear plans have no fixed step-count cap; budgets and evidence checks remain. Earlier source false rejection and public-client receipt-cap failures remain recorded as failures. [Current results, exact timings and failure history →](docs/verification/MULTI_APP_EXECUTION_20261015.md) · [Long-plan regression →](docs/verification/UNBOUNDED_TASK_PLANS_20261015.md)

**Historical 0.1.3 browser task:** the installed candidate completed Bing → Rust collections documentation twice in the same window/session, in **30.809 s / 27.354 s**, using **41,097 API tokens**, without Main intervention or ordinary Luna review. These are historical task-specific times, not a controlled speed comparison; token totals exclude Main/worker subscription usage. [Timing and recovery evidence →](docs/verification/EXECUTION_SPEED_20261015.md) · [Operation breakdown →](docs/verification/EXECUTION_OPERATION_TIMINGS_20261015.md)

Historical 0.1.3 prompt evaluation used **39 real UI screenshots across 30 scenario families**. On the held-out set, three-way label agreement rose from **92.5% to 95.0%**, with **1.64% fewer Decision input tokens**. Pass/nonpass accuracy stayed at 95%; the two-stage result stayed at 149/160, including 7 false accepts and 1 false rejection with the adopted prompts. Labels were AI-reviewed: **these are not general GUI success rates**. [Method, split and failure cases →](docs/verification/DECISION_PROMPT_BENCHMARK_20261015.md)

</details>

<details>
<summary>Release history</summary>

### 0.1.13

Opt-in learning lets a new chat find a previously learned function by meaning, trial it on the current screen and reuse it after verification. [Release notes](docs/releases/FUNCTION_LEARNING_0113.md#english) · [0.1.13 download](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.13)

### 0.1.12

The Windows VM test follows a Calculator action from its first successful click through a fresh-session trial and enabled reuse. It also checks upgrading from 0.1.11 and rolling back with existing user data. [0.1.12 Windows test results](https://github.com/Desolate-Jix/agent-gui-runtime/blob/instant-v0.1.12/docs/verification/FUNCTION_LEARNING_0112_WINDOWS_VM.md)

[0.1.12 download](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.12). [Historical Function Learning setup](docs/releases/FUNCTION_LEARNING_0112.md#english). Versions 0.1.7 and earlier require manual installation; affected 0.1.8/0.1.9 sessions need the [settlement procedure](docs/RUNTIME_018_SETTLEMENT_RECOVERY.md) first. Old evidence may remain insufficient; recovery of every session is not guaranteed.

### 0.1.11

- **Release a proven never-started HTTP owner:** an initialized owner may be deleted with `cleanup_verified=false` only when lifecycle evidence proves no start attempt, attached resources or pending work. An initial-looking status alone is insufficient.
- **Keep existing cleanup gates:** the `cleanup_verified=true` release path remains available. Any attempted start, active or unknown work, attached resources or unverified cleanup still requires the original cleanup path.
- **Connector 0.0.8:** recommends Runtime 0.1.11 with unchanged connection settings, permissions, model policy and operator-only recovery. Exact regression, package and installed results belong to the [release validation record](docs/releases/EXECUTION_0111_20261028.md); no new speed or accuracy result is claimed.

### 0.1.10

- **Settle proven pre-dispatch refusals:** original durable processing evidence distinguishes a rejected control from unknown input; an error string or missing record alone never permits maintenance.
- **Observe without replay:** bind read-only observation to its original capture and revised review packet, then settle the completed original task. Unknown, interrupted or altered evidence remains blocked.
- **Connector 0.0.7:** recommends the tested Runtime combination with unchanged settings and permissions. Advanced `recover`/`resume_pre_dispatch` settlement remains unqualified. [Scope and validation](docs/releases/EXECUTION_0110_20261027.md).

### 0.1.9

- **Settle the original plan:** maintenance validates the frozen plan, runner and input receipts for completed or proven-cancelled task plans. Active or unknown input and incomplete evidence still block installation.
- **Upgrade affected 0.1.8 installations:** run the verified new release's maintenance script against the old installation, then use the normal confirmed update path. Do not delete task registrations. [Recovery procedure](docs/RUNTIME_018_SETTLEMENT_RECOVERY.md).
- **Amadeus connector 0.0.6:** recommends Runtime 0.1.9 with unchanged connection settings, permissions and same-session Main review/continue behavior. [Release scope and validation](docs/releases/EXECUTION_019_20261027.md). No new speed, accuracy or token-saving claim.

### 0.1.8

- **Check automatically, install after confirmation:** launchers check stable releases at most daily, in the background; checks can be disabled. Download/verify with `update_runtime.ps1 -Action stage`, then explicitly confirm the exact target with `-Action apply`.
- **Keep tasks intact:** installation-wide locks and original-session cleanup evidence prevent maintenance while clients, hosts, model workers or unresolved input remain. The updater never closes a task to install.
- **Restore a verified version:** retain backups and a persistent journal, run a no-input installation health check, and roll back on failure. Interrupted updates have an external recovery entry; unknown states retain backups and block further action. Compatible patches keep the Amadeus wheel unchanged. [Commands and limits](docs/RUNTIME_UPDATES.md) · [Release record](docs/releases/EXECUTION_018_20261024.md).

### 0.1.7

- **Original-image, original-command loop:** prepare → inspect original image → resolve → continue → inspect after image → verify. Keep one connection and one input owner; pending reads keep the original IDs and never replay unknown input.
- **Source acceptance:** 20 live 7-Zip steps passed on one connection. Wrong-hash review, uncertain judgment and input after completion were blocked. Cancellation while awaiting grounding reached real cancelled state with no input, and cleanup passed. No independent vision/Decision profile or provider key was used. [Live evidence](docs/verification/CURRENT_AGENT_LIVE_20261024.md). Installed 0.1.7 separately passed Calculator C → 1 → + → 2 → =, showing 3, with per-frame Agent review; post-action and awaiting-grounding cancellation controls and cleanup passed. [Installed evidence and release](docs/releases/EXECUTION_017_20261024.md).
- **Update boundary:** a compatible HTTP contract does not require reinstalling an unchanged wheel for each Runtime patch. Runtime and the Amadeus extension have independent release lifecycles.

### 0.1.6

- **Amadeus over HTTP MCP:** keep the existing stdio route or use the new authenticated, loopback-only service. The optional 0.0.4 extension connects Pi and supplies its execution Skill; install/start Runtime separately. [Install the extension](integrations/amadeus/agent-review-instant/README.md).
- **Main can recover before a click:** Decision and ordinary Luna nonpasses return the original candidate and bound before image for explicit Main review and separate continuation. The same job continues; completed input is not replayed. Existing input, freshness and cancellation checks remain.
- **Queue recovery:** temporary command-queue lock contention no longer becomes a permanent task-binding failure. Decision/Luna thresholds, prompts and provider defaults are unchanged.
- **Scoped acceptance:** a five-step direct Runtime workflow and a four-step native Amadeus/Pi workflow completed after explicit TEST double refusal and actual Main image review. Python 3.11 and 3.12 each passed 188 affected regression checks. These are functional recovery results, not new speed, accuracy or token-saving claims. [Evidence and known limits](docs/verification/MAIN_PRE_ACTION_REVIEW_20261023.md).

</details>
