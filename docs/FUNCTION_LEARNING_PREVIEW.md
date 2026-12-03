# Teach your Agent an Excel function

[简体中文](FUNCTION_LEARNING_PREVIEW.zh-CN.md)

Ask the Agent to turn on filters once. On the next worksheet it can use the same menu clicks with different headers, values and row counts. This local Windows preview covers three functions in English desktop Excel: filtering a selected range, inserting a standard 2-D Line with Markers and sorting whole rows by a chosen column.

## Open the preview

If you are starting from this development branch, use the project's prepared Windows Python environment to build the ZIP. From the repository root, run `python scripts/build_function_learning_preview.py --candidate local-preview --output runtime-output/FunctionLearningPreview`. The builder writes `FunctionLearningPreview.zip` next to the new output directory.

1. Extract the candidate ZIP to a short path such as `D:\FunctionLearning`. Open PowerShell in the folder containing `Start-Agent-Connection.cmd`. Use Windows x64, desktop Excel and an image-capable MCP client. The ZIP includes the workbench and Runtime code. Python and its dependencies are installed separately.
2. If you already have the project's Windows API/Agent Python environment, set `$env:AGENT_GUI_PREVIEW_PYTHON` to its full `python.exe` path. Otherwise, with uv installed, prepare the locked environment once:

   ```powershell
   uv venv --python 3.12 .venv-agent
   uv pip install --python .\.venv-agent\Scripts\python.exe --require-hashes -r .\runtime\requirements\agent-runtime-api-win.lock.txt
   $env:AGENT_GUI_PREVIEW_PYTHON = (Resolve-Path .\.venv-agent\Scripts\python.exe).Path
   ```

3. Run `.\Start-Agent-Connection.cmd --check` to check the environment. To inspect an existing library on its own, open `Start-Learning-Preview.cmd`. For teaching while the Agent operates Excel, start the shared workbench and MCP service from PowerShell:

   ```powershell
   $env:AGENT_GUI_MCP_TOKEN = & $env:AGENT_GUI_PREVIEW_PYTHON -c "import secrets; print(secrets.token_urlsafe(32))"
   .\Start-Agent-Connection.cmd --allow-local-input
   ```

4. If you opened the standalone editor earlier, close its console first. Open the shared workbench address printed in the new console. Connect your Agent to `http://127.0.0.1:17675/mcp` using Streamable HTTP and the same bearer token. A client started separately needs that token in its own local secret configuration. If the port is in use, add `--port 17676` and use the printed address plus `/mcp`. Keep the shared console and connection open through teaching and trial. The flag authorizes desktop input for this session. The workbench language selector is at the top.

## Try it on two worksheets

| Stage | What to say to the Agent | What to look for |
| --- | --- | --- |
| Teach | “Turn on filters for this selected table. Verify an arrow on each header. Remember the menu clicks as *Filter the current selection* and show me the saved draft.” | On a practice table with filters off, the Agent clicks Data → Filter. Open the saved draft to see both steps and their before-and-after images. |
| Try on new data | “On the second sheet, select this new table and use the same Filter revision. Check its headers, then enable it if the trial passes.” | Use a different table with filters off. Each new header gets an arrow. The Agent can review and trial the draft without asking you to approve each click. |
| Reuse | “Apply the enabled Filter revision to this third table and verify its filter arrows.” | The Agent supplies the new selection. The workbench retains the same revision. If the outcome is unclear, the Agent checks the original action receipt before proceeding. |

For a chart, let the Agent build and select the current summary first. Teach **Insert → line chart gallery → Line with Markers**. When reusing it, verify the series and points against the new values. For sorting, select the new sort column first and verify that complete rows moved together. Keep ranges, formulas and filenames outside the saved function. Clicking Filter again can turn existing arrows off, so check the starting state.

## Find your work and report a problem

The default library and screenshots stay under `%LOCALAPPDATA%\AgentGuiRuntime\FunctionLearningPreview\data` when you close the workbench or replace the extracted folder. Reopen with the same data directory. If you specified `--data-root`, pass that path again. Screenshots may include worksheet content.

On 3 December 2026, the 2 December candidate passed a live test in English Excel. The Agent learned three functions on 500 rows, enabled them after a trial on 600 rows, and reused the same revisions after three Runtime host restarts. All 12 function runs passed. Median end-to-end reuse time was **122.95 seconds** for all three functions, including Agent review. A first installation on a clean Windows machine is still pending. [Test conditions and timings (Chinese)](verification/FUNCTION_LEARNING_PREVIEW_EXCEL_20261203.zh-CN.md)

If a control is covered, several controls match, or a result needs review, the Agent can inspect the original action receipt. Include the revision ID, run or request ID, expected result and observed result in feedback. Share screenshots only if suitable. [Report an issue](https://github.com/Desolate-Jix/agent-gui-runtime/issues)
