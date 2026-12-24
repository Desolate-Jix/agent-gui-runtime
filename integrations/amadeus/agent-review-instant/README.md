# Windows Desktop Automation for Amadeus · 0.0.10

[简体中文](README.zh-CN.md) · [Download the connector](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/amadeus-extension-v0.0.10) · [Install Runtime 0.1.14](https://github.com/Desolate-Jix/agent-gui-runtime/releases/tag/instant-v0.1.14)

**Ask Pi to work in your Windows apps.** For example, ask it to search the web, edit a note or navigate folders. Runtime locates the controls, clicks or types and captures what changed. Pi checks the result and stops when it cannot confirm what happened.

**Teach a repeatable action during a normal task.** Turn on Function Learning once in Learning Studio. In the next Work session, describe the outcome in your own words. Pi can look for a matching function, use the current data and check the result. For example, a saved sequence for opening a chart menu can be useful on a new worksheet. The agent still has to choose the data. Learning does not approve future tasks or guarantee that every demonstration produces a reusable function.

## What to install

1. On Windows x64 install [GUI Runtime 0.1.14](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/instant-v0.1.14/AgentGUIRuntimeExecution-Setup.exe) separately. See the [Runtime setup guide](https://github.com/Desolate-Jix/agent-gui-runtime/blob/instant-v0.1.14/FRIEND_SETUP.md#english). You manage updates, shutdown and removal.
2. Use Amadeus with Pi, native Streamable HTTP MCP and Skill support. The connector contributes the server declaration and instructions. It cannot install or run Runtime. Existing 0.0.8 and 0.0.9 connections keep their settings if you keep the same URL and token.
3. Choose **one** of the two Runtime services below. Give permission only for the intended task. A Pi model that can inspect the returned images is needed for visual decisions. Screenshots and task information may reach the model services you choose, which may charge for calls. No local GPU is required.

[Wheel](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/amadeus-extension-v0.0.10/amadeus_agent_gui_runtime-0.0.10-py3-none-any.whl) · [Source](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/amadeus-extension-v0.0.10/extension-source-0.0.10.zip) · [Preflight](https://github.com/Desolate-Jix/agent-gui-runtime/releases/download/amadeus-extension-v0.0.10/preflight.json) · [Verification scope](https://github.com/Desolate-Jix/agent-gui-runtime/blob/amadeus-extension-v0.0.10/docs/releases/AMADEUS_CONNECTOR_0010.md)

## A. Share Learning Studio with Pi

From the installed Runtime folder in PowerShell, run setup once. On subsequent launches, run the last two lines. Use a private random URL-safe local token of 32–256 characters, such as the output of `secrets.token_urlsafe(32)`. Keep it out of chat, URLs and logs.

```powershell
.\scripts\setup_function_learning.ps1 -NoLaunch
$env:AGENT_GUI_MCP_TOKEN = [System.Net.NetworkCredential]::new('', (Read-Host 'Local MCP token' -AsSecureString)).Password
.\scripts\start_function_learning.ps1 -Mode agent -Port 17665
```

- For an authorized desktop task, append `-AllowLocalInput` to the launch command. Input is disabled by default. Enabling it also disables automatic risk interception. This grants no permission to submit forms, pay or perform unrelated actions.
- Open the printed **Learning Studio** address, enable **Automatically learn and reuse completed fixed actions** and keep the service running. Use the same data directory each time. If you use a custom library, pass the same `-DataRoot` to setup and startup. Never run two input owners on one desktop.
- Connect Pi as described below. In a test window, try “Open the View menu and zoom in once. Keep the text unchanged.” On a second document try “Make this note one level larger.” Pi checks the current app, original images and receipts. A matching draft needs a successful trial and a result check. Ambiguous matches, changed controls or incomplete evidence may require fresh recognition or a stop. Check the library to see what was actually saved.
- This service uses `agent_current`. Pi needs access to the actual images and must be able to return correctly bound targets. No separate Runtime vision key is needed for this route. **GPT Live is optional and off by default.** It needs a separately authorized observer. The connector provides no observer, recording service or Live credentials.

## B. Keep using an external vision API

Use this alternative if you already run a separate vision and Decision service. The existing connection fields still apply. This route alone does not open the shared Studio. Do not start both examples on the same port.

Install the Runtime first. Install `uv` if setup requests it. Copy
`configs/vision-api-openai-luna.example.json` and
`configs/decision-profile.visual-execution.example.json` to private profile
files, then configure endpoints, models and task conditions according to the
Runtime guide. Keep Decision thresholds and ordinary-review policy explicit.
Screenshots and task information used for recognition/review are sent to the
selected model services. Those services may charge for calls; this wheel
includes no model service or API credit. Set each profile's `api_key_env` only
in the Runtime process environment. The examples use `OPENAI_API_KEY`; never
put a provider key in connector settings.

Generate and privately store a strong random URL-safe **local connection
token** of 32–256 characters (for example, using `secrets.token_urlsafe(32)` in
your trusted Python environment). It is distinct from every model-provider API
key. Prompt for secrets without echoing them, then start the service in a
dedicated console:

```powershell
$RuntimeRoot = 'C:\Path\To\Runtime'
$RuntimeData = 'C:\Path\To\GuiRuntimeData'
$VisionProfile = 'C:\Path\To\Config\vision-api.json'
$DecisionProfile = 'C:\Path\To\Config\decision.json'
$env:OPENAI_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'Provider API key' -AsSecureString)).Password
$env:AGENT_GUI_MCP_TOKEN = [System.Net.NetworkCredential]::new('', (Read-Host 'Local MCP connection token' -AsSecureString)).Password
Set-Location -LiteralPath $RuntimeRoot
& '.\scripts\setup_instant.ps1' -RecognitionSource external_api -ApiProfile $VisionProfile -DataDirectory $RuntimeData
& '.\.venv-agent\Scripts\python.exe' -I -B -X utf8 scripts/start_instant_mcp_http.py `
  --data-dir $RuntimeData --port 17665 --recognition-source external_api `
  --api-profile $VisionProfile --decision-profile $DecisionProfile
```

Run setup once; it may download locked dependencies. Its generated standalone
stdio MCP configuration is not needed for this connector. Omit `-PythonVersion`
to retain an existing supported API environment. An explicit different minor
version requires a separate environment rather than an in-place replacement.
Keep this console open while Amadeus uses the service.

Input is disabled by default. For an explicitly authorized desktop task, append
the existing `--allow-local-input` option to the final startup command. **This
option also turns automatic risk interception off.** A token authenticates the
connection; it does not authorize arbitrary clicks, submissions, payments or
unrelated file changes. The service binds only `127.0.0.1`, validates Host and
rejects browser Origin headers before MCP processing. Do not expose it through
a public bind, tunnel or reverse proxy.

## Install and connect

1. Use an Amadeus build with native Streamable HTTP MCP and Skill contributions;
   compare your installed build with the linked verification scope.
2. Download and install the **0.0.10 wheel** in Settings → Extensions. Inspect its
   identity and disclosure; installation starts disabled.
3. Set `runtime_url` to `http://127.0.0.1:17665/mcp`, or the port you selected.
   Use only your trusted local Runtime. Set secret `connection_token` to the
   same local token supplied to the Runtime console, not a model API key.
4. Bind both MCP and Skill to Pi, explicitly enable, apply the backend restart,
   and open a new Work session. Saved configuration does not prove it is loaded.
5. Inspect the MCP initialization version and discovered tools, then read
   `instant_status` before requesting input. Required tools are `instant_start`,
   `instant_status`, `instant_run`, `instant_result`, `instant_image` and
   `instant_stop`; their schemas must support the task-plan, original-command
   status and review/continue operations described in the packaged Skill.
   Check actual returned review recipes when that state occurs. This is a
   manual check, not automatic compatibility certification.

The connector cannot start, install, upgrade or reconfigure the external
Runtime and does not receive provider API keys. `network: ["*"]` discloses
configurable HTTP access; it is not an OS sandbox or desktop authorization.

Before sending input, check the running version, authentication, delivery of original images and review/continue support. Runtime 0.1.6 is the HTTP MCP protocol minimum. Check each later release separately. Learning also needs `instant_memory` and function discovery. Stop if a required capability is missing. Amadeus uses Python 3.12. Runtime uses its own Python 3.11 or 3.12 environment. For a handoff, open the application independently before the task.

## A small reproducible task

Use a synthetic temporary fixture; do not open personal files. Install 7-Zip
yourself. Before connecting Pi, manually prepare two empty folders in a new
temporary root, for example:

```powershell
$FixtureRoot = Join-Path $env:TEMP ('amadeus-gui-demo-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path (Join-Path $FixtureRoot 'Documents\Reports'), (Join-Path $FixtureRoot 'Documents\Receipts')
$FixtureRoot
```

Manually open a fresh 7-Zip File Manager window at that exact root. Record its
actual path, and tell Pi to select that observed window. The prepared window is
operator-owned; selecting it does not make it task-owned. Authorize only this
task, with local input explicitly enabled:

> In the prepared 7-Zip window at `<actual FixtureRoot>`, use folder navigation
> only: open Documents, open Reports, go Up once, then open Receipts. Verify the
> displayed path is `<actual FixtureRoot>\Documents\Receipts`. Do not create,
> rename, delete, edit, compress or extract anything, enter credentials, open
> another location or close the operator-prepared window. Stop and report any
> uncertain input or review without a valid ticket. After the task, settle the
> original receipts and verify Runtime host cleanup.

Acceptance requires four successful original navigation steps, bound image
evidence of the final path, an unchanged fixture tree and verified host cleanup.
Report any Main review or assistance. Do not count launch acknowledgements,
pending receipts or an uninspected screenshot as success. No external data write
is authorized; the fixture is created manually beforehand. It is a
navigation example, not compression/extraction or a performance benchmark.

## Task, review and cleanup

Use the packaged [Skill](https://github.com/Desolate-Jix/agent-gui-runtime/blob/amadeus-extension-v0.0.10/integrations/amadeus/agent-review-instant/src/amadeus_agent_gui/skills/gui-execution/SKILL.md)
and [reference](https://github.com/Desolate-Jix/agent-gui-runtime/blob/amadeus-extension-v0.0.10/integrations/amadeus/agent-review-instant/src/amadeus_agent_gui/skills/gui-execution/references/runtime.md).
Keep one MCP connection and one input owner for the whole Work. Pending,
unknown or interrupted input keeps its original request/run/command IDs; never
replay it with a new ID to extend a wait.

At a genuine `pre_action_review_packet.v1`, read the original job through a new
status request, inspect that status request's bound **before** image, then copy
the returned review recipe and use its separately returned continue recipe.
Review itself does not click. Continuation retains the original job/candidate
and must pass a fresh target-region check and existing input gates before one
dispatch. At `field_review_packet.v1`, inspect the bound **after** image of the
already-entered text; continuation does not retype. A field review does not
approve a candidate or prove a later submission succeeded. Without a genuine
resumable ticket, or with stale evidence, stop and report the original state.

Historical Pi evidence used a natively resized complete bound frame, not
byte-identical original PNG delivery. The controlled, assisted 0.0.4/0.1.6
tests establish their stated recovery scope, not unattended accuracy, speed or
new-combination acceptance.

Close only task-launched windows using their returned identities, and verify
`window_closed`; retain an operator-prepared window as in the example above.
Then call `instant_stop` and poll until `host_alive=false`, `pending_ids=[]` and
`cleanup_verified=true`. Only then release the HTTP MCP owner so another Work
can connect. A disconnect is not cancellation or cleanup. Disabling/removing
the connector changes its Host-side connection configuration; backend changes
follow the Host's restart requirements. It does not stop or uninstall the external
Runtime or delete its data. Finish cleanup before disabling/removing;
stop the independent service deliberately afterward if desired.

## Troubleshooting and recovery

| Symptom | What to check and do |
| --- | --- |
| Connection refused, timeout or no tools | Confirm the Runtime console is still running, setup succeeded, and `runtime_url` uses the actual loopback port and `/mcp`. Start the service with the command above if it was never started. Do not launch a second copy while another owner/input is unresolved. |
| HTTP 401 / `authentication_required` | The two local tokens must match. Enter the local token in secret `connection_token`; a provider API key is wrong here. Do not paste secrets into logs. If the daemon token must change, first settle the old task and cleanup, then restart deliberately and reconnect. |
| HTTP 404, 421 or 403 | Use `http://127.0.0.1:<port>/mcp` directly through Amadeus's native MCP client. Check the endpoint/port; remove any proxy or browser route. The server rejects invalid Host or browser Origin headers. |
| Missing HTTP, tools, schema or review/continue recipe | Manually check the installed and MCP-reported Runtime version and actual schemas. 0.1.5 cannot serve this connector. For an unsupported contract, stop before new input; after settling any old owner, install/configure the recommended Runtime separately and recheck. Never invent a ticket or assume a later version is compatible. |
| Input disabled or model/profile error | Confirm the private API/Decision profiles and their environment-variable names in the Runtime console. Enable `--allow-local-input` only for an authorized task, remembering that it turns automatic risk interception off. Do not change thresholds/prompts to force a pass; settle the current task before restarting configuration. |
| Cancel requested, timeout or disconnect during input | Preserve original IDs and inspect original status/results. Cancellation is not terminal until confirmed. If the original live connection remains usable, follow its actual cancel/status recipe and wait for settlement, then clean up. If it is lost, preserve diagnostics and stop for operator recovery; a new Work is not the old MCP owner. Never replay unknown input. |
| `input_owner_conflict`, `runtime_cleanup_required` or old owner not released | Return to the original live Work, settle pending receipts, close its owned windows, call `instant_stop`, verify all cleanup conditions and release that native session. Inspect `cleanup_pending` diagnostics and resolve the specific blocker before retrying cleanup only. If the original owner is unavailable, retain evidence and obtain Runtime maintenance help. Do not steal ownership, delete queues/locks/session records or repeatedly reconnect/restart to bypass the gate. |

After Pi disconnects or reports an owner conflict, both
`instant_recovery_preview` and `instant_recover_session` remain **operator-only**;
Pi must not call them to take over the old session or continue its workflow.
This restriction does not remove Main's bound-image review/continue path in
the original live session: that path retains the original job and existing
input gates. For settlement diagnostics and migration from Runtime 0.1.8, see
the [Runtime settlement recovery guide](https://github.com/Desolate-Jix/agent-gui-runtime/blob/instant-v0.1.14/docs/RUNTIME_018_SETTLEMENT_RECOVERY.md).
Runtime 0.1.11 fixed release of an initialized HTTP owner before any
Runtime start attempt. DELETE can accept `cleanup_verified=false` only when the
server's lifecycle evidence proves no start attempt, attached resources or
pending work. Initial phase or `host_alive=false` alone is insufficient. Any
attempted/failed start, active or unknown work, or unverified cleanup must follow
the existing cleanup gate; the `cleanup_verified=true` path is unchanged. This
exception releases an unused transport owner, not a task or recovery workflow.
Do not start/stop a host or invoke recovery merely to make an unused owner
releasable.

Runtime 0.1.10 extends `task_plan` input-settlement validation to proven rejected
control requests and successful `observe` requests. A rejection must have its
original durable before-dispatch proof; an error string alone does not prove
zero input. Successful observation must bind the original capture and ledger
evidence. `recover` and `resume_pre_dispatch` settlement remain unqualified;
this release does not claim support for them. Follow the guide to verify
retained evidence through the maintained settlement entry point.
Keep original evidence; an unknown settlement is not proof that no input ran.

## Version changes and installation scope

**0.0.10** restores installation requirements in both store descriptions and adds instructions for Pi to discover, try and reuse learned actions with Runtime 0.1.14. Connection fields and permissions are unchanged.

### Earlier releases

**0.0.9** makes the store title, description and bilingual introduction easier to understand: what desktop tasks Runtime can help with, why to install it, and what setup is needed. Connection fields, permissions, HTTP transport and execution/review behavior are unchanged from 0.0.8. Existing 0.0.8 settings need no migration. Runtime remains a separate installation; 0.1.11 was recommended at the time. This is a documentation/metadata update, with no new GUI performance or compatibility claim.

Previous release:

0.0.8 updates package metadata and bilingual installation/recovery guidance,
and recommends Runtime 0.1.11 for the never-started-owner release fix. Exact
checks and remaining qualification are recorded in the [Runtime release validation record](https://github.com/Desolate-Jix/agent-gui-runtime/blob/instant-v0.1.11/docs/releases/EXECUTION_0111_20261028.md).
Runtime fixes are delivered separately; this wheel
does not change connection configuration, permissions or input execution.
Existing 0.0.3/0.0.4/0.0.5/0.0.6/0.0.7 `runtime_url` and `connection_token` settings need no
migration. The historical 0.0.2 stdio launcher and earlier release artifacts
remain intact.
When migrating from 0.0.2, configure Runtime paths, profiles, provider keys and
local-input settings at the independent service; explicitly fill the two
connector settings. Never reinterpret an old provider key as a connection token.

Author publication, wheel/preflight checks, protocol checks, installed GUI
execution and independent catalog approval are separate results. Read the exact
scope and version of each linked result. Installing this connector does not
establish acceptance of a particular Runtime/Amadeus combination.

The connector code is ISC. Runtime and third-party licensing remain separate.
The wheel embeds no user data, real profiles, secrets, model weights or Runtime
payload.
