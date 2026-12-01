# Learning and reusing Excel ribbon actions

On 2 December 2026 the Runtime completed the same three functions in a live English-language Excel window: turn on filters for a selection, insert a standard 2-D Line with Markers chart, and sort whole records in descending order. The Agent demonstrated the seven ribbon clicks on Inventory. Three new English function revisions passed their first trials on Dispatch. The Agent then reused all three enabled revisions on a fresh copy of Dispatch.

## What each run produced

| | Inventory, direct execution | Dispatch, trial and subsequent reuse |
|---|---|---|
| Original detail range | C6:E506, 500 records | B9:D609, 600 records |
| Filter arrows | Region, Units, Revenue | Depot, Jobs, Hours |
| Grouped summary | H6:I12, mean Revenue for six Units bands of width 10 | H9:I13, mean Hours for four Jobs bands of width 5 |
| Chart | “Average Revenue by Units per Record”, one series, six points | “Average Hours by Jobs per Record”, one series, four points |
| Sort | Revenue, descending | Hours, descending |

The Agent chose the current data range with a mouse drag and expanded the selection in Excel. It entered the appropriate formulas for each sheet, dragged across the summary with its headers and positioned the chart to its right. The saved functions contain only the two filter clicks, three chart clicks and two sort clicks. The Agent inspected the after-image and checked the workbook result for each function before continuing.

## What the clock measured

| Elapsed seconds | Direct execution, Inventory | First trial, Dispatch | Enabled reuse, fresh Dispatch |
|---|---:|---:|---:|
| Filter menu, 2 clicks | 18.673 | 4.447 | 4.438 |
| Chart menu, 3 clicks | 27.451 | 5.376 | 5.568 |
| Sort menu, 2 clicks | 18.225 | 4.314 | 4.477 |
| **Seven menu clicks combined** | **64.349** | **14.137** | **14.483** |
| **First selection through final sort verification** | **114.270** | **76.570** | **94.519** |

Each menu interval starts with the first action receipt and ends at the last action’s after-image. The full interval also includes selection, formula entry, chart placement, Agent handoffs, business verification and any recovery before the final sort read-back. Excel startup, worksheet switching, final saving and the independent file audit fall outside that interval. There was one run per column. The direct run used a different table and a different number of groups, so the full-task figures describe these three runs only.

On the subsequent reuse run, the Runtime detected a changed drag endpoint region and stopped before sending mouse input. Excel still had the previous H9:I13 selection. The Agent selected H9, dragged to I13 again and checked the new selection before opening the chart menu. The 94.519 seconds include that recovery. The receipt does not identify which pixels changed.

## Independent checks after saving

- Read the closed workbooks as OOXML and independently recalculated all band averages from the original detail rows. The saved `AVERAGEIFS` ranges and bounds, cached worksheet values and chart values agreed.
- Checked the multiset of complete rows against the original sheet. All 500 Inventory rows and all 600 Dispatch rows, including the repeated Dispatch records, were present with their fields intact and the requested sort order. Each sheet retained its three filter buttons.
- On each of the three output sheets there was exactly one standard line chart with circle markers, one series, the expected categories in band order and the expected number of values. The chart began in column J. Excel derived the displayed English title from the one series’ header.
- The original workbook’s SHA-256 digest was unchanged. The first trial and subsequent reuse used the same three saved revisions. This run tested English Excel with the demonstrated ribbon layout; other ribbon configurations, display scales and Office versions need separate trials.

Four targeted offline regression groups also passed with the project’s Python environment. The groups covered text comparison and frontend functions (167 tests), drag transport and Studio HTTP (75), resized-window matches and rejections, source identity, catalog and MCP handoff (122), and recording, import, ambiguous matches and concurrency (397). The live workbook checks above are separate from those regression runs.

[How execution and function learning work](../development/runtime-workflows/README.md) · [Function Learning Studio](../development/FUNCTION_LEARNING_STUDIO.md) · [Function memory API](../development/FUNCTION_MEMORY_API.md)
