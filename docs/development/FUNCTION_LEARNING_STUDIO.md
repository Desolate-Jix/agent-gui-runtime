# 功能学习界面（开发分支）

这个入口用于把稳定的软件功能教给 Runtime，再用截图匹配重复执行。主 Agent 仍负责每次变化的数据、选区及业务核对。例如插入图表时，先准备本次选区，记忆只保存打开图表菜单和选择图表类型的固定步骤。

本分支的本地候选包提供独立工作台和 Agent 共享工作台两个入口。第一次使用请看[学习模式快速开始](../FUNCTION_LEARNING_PREVIEW.zh-CN.md)。12 月 2 日的候选包已完成[英文 Excel 真机验收](../verification/FUNCTION_LEARNING_PREVIEW_EXCEL_20261203.zh-CN.md)。跨电脑安装和真人混合动作教学仍待验收。

早期实验包 `Function-Learning-Experiment-20261118-r5.zip` 带有三份草稿样例，使用开发分支 Runtime 0.1.11，曾在同机全新 Python 3.12 环境启动。

## 打开界面

在页顶的「界面语言 / Interface language」选择简体中文或 English。首次打开时采用浏览器偏好的受支持语言，以后记住手动选择。编辑时也可以切换。按钮、录制提示和截图选框标签会一起切换。功能名、步骤顺序图、准备清单和结果核对说明也会显示该功能已有的译文。缺少译文时显示原文。切换语言保留草稿原文、参数值和原始截图。

为已有功能添加译文时，在该工作台数据目录的 `function-studio/translations.json` 中按功能的 `memory_id` 登记完整原句。例如 `{"<memory_id>":{"打开数据选项卡":{"en":"Open the Data tab"}}}`。文件使用 UTF-8。修改后刷新工作台即可看到译文。译文只用于显示，修改过的原句需要对应的新译文。

在源码根目录或本轮生成的实验执行组件目录中打开 PowerShell。实验组件已包含独立启动脚本、页面资源和本说明；旧的已安装发行版不会因源码变化自动更新，本轮没有发布新安装器。

已有项目运行环境时，使用该环境的 Python 启动：

```powershell
python scripts/function_learning_studio.py
```

新解包的 Windows x64 实验组件若尚无运行环境，先安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，再使用既有的 API／Agent 依赖锁文件（已有 `.venv-agent` 时不重建）。请使用较短的解包路径，例如 `D:\FunctionLearning`；本轮实测过深目录会让 Pillow 原生模块导入报“文件名或扩展名太长”，短目录重新建环境后通过：

```powershell
uv venv --python 3.12 .venv-agent
uv pip install --python .venv-agent\Scripts\python.exe --require-hashes -r requirements/agent-runtime-api-win.lock.txt
.\.venv-agent\Scripts\python.exe scripts/function_learning_studio.py
```

此步骤仅准备依赖和打开本地学习页面，不启动桌面 Runtime、不下载本地模型或授予输入权限。页面连接时仍需明确选择本轮操作权限。实验组件的树外预检只验证页面、静态资源和默认离线编辑，不等同于新电脑上的依赖安装或真实输入验收。

终端会显示 `http://127.0.0.1:<端口>`，在浏览器中打开。界面默认只编辑，不操作桌面。默认数据保存在项目 `runtime-output/function-studio`，也可以用 `--data-root` 指定自己的学习目录。下次使用同一目录会恢复最近草稿和归档图；不会自动恢复输入权限或重新执行动作。

独立页面首次连接因数据目录被其他会话占用而失败，且确认尚未启动宿主时，释放原占用后可再次点击“连接桌面”。重试沿用原会话对象及原启动检查。已有活动输入、启动结果未知或清理未确认时不会开放这条重试入口；共享页面仍由原 Agent 管理会话。

### 打开功能样例

拿到本地实验样例包后，解压到自己的目录，例如 `D:\FunctionLearningExamples`；这一层应能看到 `README.md` 和 `memory-library`。在上述源码或实验组件目录中启动，替换为实际路径：

```powershell
python scripts/function_learning_studio.py --data-root "D:\FunctionLearningExamples"
```

页面中选择 Excel 插入折线图、7-Zip 详细信息视图或记事本自动换行样例，打开后即可查看原图、区域和固定步骤，不必先连接桌面。目录保存的是软件功能；Excel 的数据与选区、7-Zip 的本次目录、记事本的本次正文由 Agent 另外准备。

样例均为待审核草稿，没有迁入原电脑的启用状态或试运行成功记录。先核对应用版本、界面语言、窗口尺寸及开始状态；必要时修改区域或重新示范，再审核、试运行、启用。归档截图可能包含示范时的本机路径，只用于查看与匹配，不能证明当前窗口已满足条件。

开发者可用 `scripts/build_function_learning_examples.py` 从明确指定的功能与版本生成独立样例目录；仅复制所选功能需要的原图、模板和来源档案，不打包 Runtime 会话或 API 配置。当前仅支持本界面维护的图像目标／参照模板。输出必须是新目录，不覆盖已有数据；不使用“最新版本”替代明确版本。

## 教学、编辑与使用

固定按钮优先沿用示范位置附近的图片匹配。若按钮和旁边的定位参照在同一排一起横移，Runtime 会在原来那一排分别寻找两者，先比对图像，外观有变化时再用本地 OCR 比对完整文字。两处都唯一、相对位置仍吻合才点击。纯图标可走图像路径。有重复候选或窗口尺寸改变时，保留原任务交给 Agent 核对。文字回退需要本地 RapidOCR ONNX；精简 API 环境未安装该依赖时仍可用图像匹配。

Learned buttons use image matching near their demonstrated position first. If a button and its visual anchor move horizontally together, the runtime searches their original row for both. It compares images first and can use exact, locally recognized labels when their appearance changes. Both controls must be unique and retain their relative positions. Icon-only buttons can use image matching. Ambiguous candidates and changed window dimensions return to the Agent for review. Text fallback requires local RapidOCR ONNX. Image matching remains available in the minimal API environment.

可以录制自己的一段操作，也可以导入 Agent 已经完成的 Runtime 操作。两种来源都进入步骤编辑器。导入和框选只编辑草稿。

### 选择已有功能和版本

先选择“已保存的功能”，再选择“版本”，点击“打开所选功能”。有已启用版本时默认选择“正在使用”的版本；没有时默认选择“最新保存”的版本。版本列表也保留历史修订，可查看当时的步骤和原图。

保存新版草稿后，版本下拉框会选中刚保存的修订，与编辑区保持一致；普通刷新不会改掉你手动选中的版本。保存不会停用原来正在使用的版本。例如修改了一处模板但还没完成试运行，可以继续选择旧的已启用版本运行。新草稿仍须审核、试运行和启用；只有真正启用新版后，它才替换原来的已启用版本。

“启用此版本”在这个功能的当前版本试运行成功并完成核验后可用。其他功能或旧版本的试运行单独记录。

历史版本可查看、预览，并按其审核／启用状态试运行或复用。需要修改时，选择最新保存的版本；界面不会让你编辑完历史版才在保存时遇到版本冲突。切换功能或版本前，有未保存的修改会先提示保留或放弃。

同一草稿在另一页面被修改后，当前页面会保留尚未应用的内容并提示冲突，不会用旧内容覆盖新修改。先保留仍需要的文字和区域坐标，再选择“放弃本地修改”读取最新草稿，核对后重新编辑。普通刷新和归档预览不会单独造成编辑冲突。

使用同一数据目录的两个学习服务也会核对草稿版本。如果你确认新建或打开期间另一页面提交了编辑，需要先读取最新状态，再决定是否切换。草稿文字和图片引用保存在同一份快照中；旧目录在下一次成功写入时迁移。

一处正在录制时，请在原会话暂停或结束。原页面意外关闭而录制尚未结算时，恢复连接会核对原会话目录和宿主身份。若原运行服务仍占用输入，请回到原服务结束示范。其他学习服务在确认录制结束后可以继续编辑这份草稿。

打开其他功能时，如果原图或模板缺失，仍保留原来正在编辑的功能。目录中有损坏的功能或修订时，页面会列出其标识，其他可用版本仍可打开。恢复原修订文件后，刷新即可重新读取。保存过的 v1 功能可沿用原参数试运行和复用，v2 功能按各自声明填写本次准备说明。

### 从 Runtime 已完成的操作开始

让 Runtime 先完成一次要学习的功能，再用同一个数据目录打开学习界面：

```powershell
python scripts/function_learning_studio.py --data-root "本次 Runtime 使用的数据目录"
```

1. 新建功能，打开“从操作历史导入”，选择原操作所在的会话。这里读取该数据目录内的历史会话，无需连接桌面或再次执行任务。
2. 勾选属于固定功能的步骤。比如插入折线图，只选择打开“插入”、展开折线图菜单、选择图表样式；本次数据选区、保存位置和额外纠错不放进这段记忆。
3. 导入后检查前后图，在步骤列表中调整顺序、改名和移除多余步骤，再框选目标、参照与完成区域。
4. 完整的文字输入操作需要填写独立参数名，之后每次使用填写本次值；本次操作的字符串参数使用多行文本框，保留换行和空行，单行文字也可直接填写。示范文字不会成为默认输入。单独的打字或按键记录不能冒充已核验的完整输入步骤。
5. 保存、审核后，在目标软件准备新的起始状态，试运行这个修订；真实试运行通过后才能启用。

只接纳具有完整原图和成功结果的点击、完整 `input_sequence`。历史双击还须保留原实际派发时序和两次完整点击序列；缺少证据的旧回执不能自动导入，需要重新示范。单击来源和旧的已保存记忆不会因此重写。失败、尚未完成、结果未知、缺图或来源改变的记录会显示不可用原因；一个固定功能不能拼接不同原窗口的步骤。列表仅供选择，导入后仍需核对并调整执行顺序。原会话和原回执保留，不改写成人工录制来源。

### 录制一次完整示范

1. 打开要教学的软件，允许本轮操作并连接桌面。第一次录制会自动新建草稿，名称可以稍后修改。
2. 准备快捷键，切到目标软件，按 `Ctrl+Alt+F8` 开始，再按一次结束。也可以在工作台选择窗口后点击「开始录制」，完成后点击「结束录制」。
3. 照常操作。例如先在 Excel 拖选数据，点击「插入」，滚动列表，双击标题，输入新标题后按 Enter。动作类型自动识别，整轮共用一条时间线。右击、拖动、滚动、按键和文字输入活动均可进入草稿。文字和粘贴记为参数占位；录制器不读取键入文字或剪贴板。应用画面中原本可见的文字仍可能出现在操作截图里。
4. Windows 角落的录制条显示目标应用和已记录步数。结束示范后，工作台用可用的前后图为固定控件建议目标、定位参照和完成区域。旧录制可用页面的整理按钮生成建议。打开待判断步骤，区分“选择哪份数据”和“执行哪个软件功能”。使用共享 Agent 时，可让它直接读取原图并填写草稿。
5. 选择一个候选点击，预览它在原始截图上的匹配情况。即使后面还有文字输入等步骤待 Agent 处理，也可以先检查这个点击。预览不操作桌面。整段试运行仍需先整理所有待处理步骤。
6. 点击「保存草稿」。包含待判断步骤的时间线可重新打开。助手可以把开头的拖选解释为本次任务的数据准备；尚未解释的中途步骤会阻止整段直接回放。整理成可执行功能后确认步骤，在软件中准备本次数据或选区，再点击「试运行」。
7. 真实试运行通过后才能启用该修订。之后准备新的数据或选区，运行同一已启用功能，并核对本次业务结果。

录制时，如果刚点击按钮就按下 Alt，工作台只用按下 Alt 之前的画面确认按钮结果。来不及获得稳定画面时，该步骤会交给 Agent。若在最后一步刚结束时关闭了工作台服务，重开后会从原录制回执补回已结算的步骤。

**English quick start.** Choose **English** from the language selector at the top of the page. The studio remembers your choice. You can switch languages while editing or waiting for a result. Function names, step cards, the step diagram and verification instructions use the translations available for that function. Text without a translation appears in its original language. Switching languages preserves draft content, parameter values and original screenshots.

To add translations for an existing function, create a UTF-8 file at `function-studio/translations.json` in the studio data directory. Key each entry by its `memory_id` and the exact source text, for example `{"<memory_id>":{"打开数据选项卡":{"en":"Open the Data tab"}}}`. Refresh the studio to load the changes. Editing the source text requires a matching entry for the new text.

If an older tab shows a Chinese page heading with English selected, save any edits and reload the page. Page controls, system messages and screenshot region labels load together. A recording indicator also follows the selected language when the running host supports it.

Connect to the desktop with permission for this session, select your application window and choose **Record**. You can also arm the shortcut, switch to the application and press **Ctrl+Alt+F8** to start or stop. Mix clicks, drags, scrolling, typing and shortcuts in a single demonstration. The corner indicator shows the application and recorded count. **Stop recording** opens the timeline for editing. Typing and paste become parameter slots. A saved timeline can include steps awaiting Agent interpretation. Review and trial the resulting function before reusing it with new data.

You can preview a candidate click against its original screenshots while other steps still need the Agent. After reopening a draft, use **Generate teaching suggestions** to fill in missing suggestions for eligible clicks. Resolve outstanding steps before running the entire function.

If you press Alt immediately after clicking a button, only frames captured before Alt count toward the click result. The Agent reviews the step if there were too few stable frames. If you close the studio service just after the final action, reopening the studio recovers finalized steps from the original recording.

例如，教“给当前数据开启筛选”时，Excel 顶部的“数据”页签和“筛选”按钮可以组成固定步骤。若示范第一步是点击表格中的某个金额，应让 Agent 记录怎样根据本次任务找到对应数据。下次换表时它可以选择不同的单元格，再调用同一固定功能。表头上的筛选箭头可以帮助 Agent 核对实际效果。准备步骤若出现在两个固定操作之间，应从此处拆开功能，以保留操作顺序。

### 跨窗口示范的设计目标

后续开发顺序、简中和英文的覆盖范围，以及实机验收场景见[桌面示范、跨窗口复用与中英文支持](GENERAL_FUNCTION_LEARNING_PLAN_20261116.md#desktop-learning-next)。

快捷键可以在目标应用中开始和结束录制。当前时间线能区分同一应用所属弹窗中的操作。弹窗步骤缺少对应原图时会交给助手处理。已经可以回放的固定图像步骤仍绑定原窗口。后续跨窗口回放会用两个场景验收：一是从 Excel 工作簿打开「选项」再返回；二是一次任务先操作 Excel，再操作记事本。

示范期间，窗口获得焦点时可以识别它。只有用户实际操作时才把窗口和这一步关联起来，短暂弹出的通知不会单凭焦点变化成为步骤。若用户用鼠标点另一个窗口，按下时的前台窗口可能仍是旧窗口，还要核对鼠标实际点到了哪里。一次打开对话框的点击只记录一次，新窗口的出现作为该步的结果。

复用时按步骤寻找本次任务的工作簿、它打开的对话框或另一个软件窗口。窗口、所属关系和画面都能对应时自动切换；同时有多个候选或预期窗口没有出现时，由主 Agent 核对后继续。原工作簿返回前台时应接回原流程。验收还需覆盖无关窗口抢焦点、用户只切换查看而未操作，以及窗口在一次点击中途消失。

若表头随本次选区移动，Agent 可以在固定按钮步骤同时填写 `result_instruction`。工作台保存示范里的筛选箭头区域作教学参照；试运行和复用都把当前画面交给原 Agent，让它按本次选区核对筛选效果。固定位置的结果仍可用本地截图匹配。

共享工作台通过 `instant_teaching` 向已连接的原 Agent 提供这次示范。Agent 用 `get` 查看功能目标与步骤，对需要判断的行用 `inspect` 读取原始前图、后图和物理点击点。能确定时，用 `decide` 写入固定控件的名称和三个选框，或把起始的数据选择写入本次任务的准备说明。若数据在开始示范前就已经选好，可用 `context` 补上复用前如何选数据、完成后应核对什么。后续调用使用返回的新草稿标识。独立页面也能生成本地建议；有歧义的示范会保留给人工或已连接的 Agent。工作台本身不发起模型请求。

已存记忆的独立完成条件默认保留。如果移除或重排了最后一步，确实需要改为最后一步的完成区域，须明确勾选替换原完成条件，再重新审核、试运行和启用。步骤名称属于展示信息，不会偷偷改变已存动作的语义。

## 重新示范其中一步

选中一个单击或双击步骤，点击“重新示范所选一步”。先在目标软件中准备好该步的起始状态；开始后只示范需要替换的操作，再结束示范。原步骤会一直保留，不会边录制边覆盖。

结束后选择一项完整记录，查看它的原始前后图，再确认替换。录到多次操作时不会默认采用第一项；结果未知、缺图或图像已改变的记录不能采用。取消替换保留原步骤。重新示范锁定原步骤的单击／双击模式，双击不会被降成单击。当前不支持重新示范文字输入、右击或拖动。

确认替换仅修改当前草稿，保留该步名称和位置，清空旧框与旧预览。重新框选、保存新修订、审核并试运行后才能启用；旧的已保存修订仍可读取。原独立完成条件继续保留，不能把新步骤的局部成功自动当成整个功能成功。

确认替换会使旧页面的编辑请求失效。若另一标签页仍有未保存文字，页面会保留这些本地内容，但不能把旧框写入新截图；明确载入新草稿、重新框选后再保存。

页面或服务重启后只读取原示范会话的记录，不自动重发点击或另开一轮录制。原输入或资源释放未确认时，先核对原会话，不能用新请求掩盖未完成的结算。

## 与原 Agent 共用运行会话

需要原 Agent 读取本页运行、审核原结果并选择下一功能时，使用正式 HTTP MCP 的可选共享入口：

```powershell
python scripts/start_instant_mcp_http.py --data-dir "本次学习数据目录" --recognition-source agent_current --allow-local-input --learning-studio
```

启动前按 HTTP MCP 安装说明设置连接密钥环境变量 `AGENT_GUI_MCP_TOKEN`。Agent 连接同一服务的 `/mcp`，浏览器打开终端输出的学习界面地址；两端使用同一个 Runtime 会话和输入所有者。此命令显式授予本轮本地输入权限，原窗口、任务和动作准入仍然生效。

共享页面不提供“另开运行会话”，由原 Agent 调用 `instant_start` 启动宿主。尚未启动或服务未授予输入权限时，页面可以编辑，不能执行。关闭页面不会停止共享宿主；关闭整个 HTTP MCP 服务仍按原协议清理宿主。浏览器使用独立页面令牌，不接收 MCP 连接密钥。

单独运行 `function_learning_studio.py` 仍适合编辑和独立试运行。它与另一个 stdio／HTTP MCP 进程即使使用同一数据目录，也不是同一活动运行会话；不要用新会话代替原 Agent 接管尚未结算的任务。

## 固定功能完成后交回 Agent

“本轮固定功能结果”显示原运行的后图、本次准备说明及业务核验清单。修改编辑区草稿或切换版本，不会替换这份原运行证据。图像丢失或内容变化时明确显示不可用，不拿编辑器的存档图代替。

原 Agent 可通过 `instant_memory` 的 `handoff_create/get/decide` 记录下一步判断；接口见 [功能记忆 API](FUNCTION_MEMORY_API.md#固定功能之间的-agent-交接)。页面只展示“固定功能 → 原 Agent 判断”、候选功能和判断理由，不替 Agent 作出决定。

- `next`：原固定功能与原运行票据均已结算后，准备所选已启用修订的正式执行命令。Agent 仍需通过同一 MCP 会话提交；“已准备下一功能”不表示它已经执行。
- `wait`：保留当前交接，等待业务信息或原任务处理。
- `stop`：结束本次功能选择，不会自动取消或结算原运行。

固定点击顺序完成不等于本次业务结果正确。图表数据源、文字内容等由原 Agent 检查。原运行失败或未知时，先读取原 `caller_controls`；只有它明确提供审核或 `continue` 时才使用对应原请求。没有票据或续行资格时不能强行继续，交接记录不能批准失败、改写未知输入或绕过原任务。

当前源码对固定点击前的模板定位失败补充了原因提示。原回执明确记录尺寸变化时，会显示教学尺寸和本次截图尺寸；同尺寸找不到参照时，提示检查弹窗、菜单和布局。提示仅解释原失败，不会重试点击或批准继续。旧回执缺少详情、输入结果未知，以及文字输入组合的失败仍使用原通用提示，由原 Agent 核对。这项改动包含在本地 `r2` 实验包中，原 `experiment-002` ZIP 不变。

## 当前范围

- 默认示范观察授权窗口中的真实输入。未修饰的左键单击或双击，具备原始物理手势、前图和稳定后图时可生成固定控件候选。连续操作间没有合格截图，草稿会显示缺口。短暂失焦会截断截图关联，切回工作台结束录制也不会多出一步。另一个应用中的操作不属于这轮窗口授权。
- 草稿区分人工示范与 Runtime 原回执来源，不互相改写。画面稳定只表示可以关联后图，不证明业务完成。
- 已有参数化文字步骤可编辑参数名，复用时填写新的值；自由输入法录制尚未接入此入口。
- 每轮运行明确结束后，会清空“本次操作参数”和“本次准备说明”，下一轮填写当前任务的值。运行中、结果尚未确认或原继续操作尚未结算时，保留原值并禁止编辑；重复刷新不会清掉为下一轮刚填写的内容，也不会自动重发。
- 本地固定模板流程不配置额外模型 API。匹配或核验无法确认时保留原任务，由原 Agent 看原证据处理；界面“继续原运行”只提交原任务已允许的续行操作，不自动批准失败结果。
- 编辑、预览和查看原图无需桌面权限。更换草稿或运行后，旧页面上的审核、执行、取消和继续请求会被拒绝，防止作用到另一任务。

## 验证状态

截至 2026-11-17，Excel、7-Zip、记事本已分别完成三组数据、每组三次的同修订正常复用，共 27 轮；Main 末步核验失败后原任务收尾，以及中途核验失败后继续原剩余步骤的两种恢复实例也已实际走通。最新 Excel 保存后验证了九图、12 系列和 135 个原单元格，详见 [最新矩阵与交付状态](GENERAL_FUNCTION_LEARNING_PLAN_20261116.md#22-excel-九表实机矩阵反例与实验交付现状2026-11-17)。

本地实验 ZIP 已在同机全新 Python 3.12.13 环境中按 hash lock 安装 45 个依赖，实际启动页面、脚本和样式均正常，三份草稿的 16 张原图和 8 个归档步骤预览通过。另完成 7-Zip 弹窗遮挡及记事本窗口尺寸变化的输入前拒绝与取消实测，见 [反例与新环境检查](GENERAL_FUNCTION_LEARNING_PLAN_20261116.md#23-弹窗尺寸变化与新环境检查2026-11-17)。三份样例仍为 draft，不能直接执行。物理人工示范与 100 个物理事件、用户教学闭环、完整几何／反例和其他电脑安装尚未完成，不能据上述正常复用宣布 M0–M3 全部验收。

以下按时序保留历史记录，其中“仍待”“尚未”等措辞描述当时状态；最新完成范围以上述摘要及最新计划章节为准。

已完成离线来源、编辑、审核、HTTP 边界、前端事件及录制状态机测试，并实际打开浏览器验证新建草稿和宽／窄布局。删除录制步骤会保留独立的导入历史，原事件的后续轮询及草稿重开不会把刚删除的步骤加回来；排序和名称也会保留。旧开发草稿若从未保存删除历史，无法自动还原此前的删除意图。

2026-11-17 已在新建的受控 Windows 窗口上验证原生鼠标钩子的启动、暂停、恢复及停止，停止后线程退出、输入占用释放，宿主清理完成；本轮没有点击业务按钮，额外模型 API 为零。首次测试的虚拟环境 Python 启动器把窗口交给系统解释器，导致窗口匹配等满 60 秒；保留原失败回执，随后显式选择实际窗口继续，没有重复启动。证据保存在本地 `runtime-output/function-learning-live-20261117/`。

最终源码随后用系统解释器重新验证：正式启动测试窗口、开始／暂停／恢复／停止、停止后新一轮录制、通过正式接口关闭本轮窗口，以及宿主清理全部通过，业务按钮计数仍为零。证据位于 `runtime-output/function-learning-live-20261117-v2/`。相关离线回归 **1,083 passed，0 failed，0 skipped，54.15 秒**；主目录 **10,468 项成功收集**，不是全量执行通过。

随后单独用程序生成的意图调用正式 Recorder／RecordedClickAdapter，在同类受控窗口执行“打开样式→选择蓝色→确认应用”。三步均有原前图、一次真实派发和稳定后图，实际按钮计数各为 1，最终蓝色状态已核对；窗口和宿主正常退出，零额外模型 API。来源明确为 `synthetic_intent_integration`，不写成人工示范回执，不导入人工记忆目录。原始记录位于 `runtime-output/function-learning-adapter-live-20261117/run01/`。

这两类检查分别证明原生钩子生命周期和真实输入适配链，尚未证明两者组成的物理人工录制闭环，也不证明记忆复用成功。真实人工点击示范、三应用复用和功能间 Agent 判断仍需按 [通用学习计划](GENERAL_FUNCTION_LEARNING_PLAN_20261116.md) 验收；离线或测试驱动生成的意图不能当成人工鼠标验收次数。

另用最新源码完成原 Excel 三组选区的真实记忆复用，九个固定步骤全部完成，三步片段平均 5.950 秒、实际点击间隔平均 1.798 秒，未调用额外模型 API。保存后的三类图表各增加一张，数据引用、分类与数值核对一致，45 个已有数据单元格未变。这是已有记忆的复用，不是通过本页面新录制的验收；窗口大小与 11 月 15 日测速不同，不能直接比较提速。启动临时窗口绑定和关闭后截图失败的原记录保留，最终窗口及宿主已清理。范围与原始证据位置见 [最新实测](GENERAL_FUNCTION_LEARNING_PLAN_20261116.md#11-单步重新示范与最新匹配实测2026-11-17)。

历史来源导入已使用这批真实 Excel 记录完成浏览器验收：选择三步、改名、填写框选区域、保存、审核，并在服务重启后恢复。第一次保存的旧修订缺少采集标识，组合预览明确显示不可用；该原件和旧修订保留，见 [首次导入验收](GENERAL_FUNCTION_LEARNING_PLAN_20261116.md#12-从-runtime-原操作导入功能2026-11-17)。

随后补齐正式采图标识的贯穿；历史记录仅在原回执的共享采集、图片、窗口与几何证据一致时恢复原有标识，不生成替代身份。通过页面重新导入为独立修订，三步组合预览全部通过。该修订已在 Excel 的 Monthly 选区完成真实试运行，并由页面启用；同一修订在 Regions 选区复用完成。Monthly 保存后核对新增一张正确数据源的折线图，45 个原数据单元格未变。Weekly 第三轮在首步按下前因鼠标位置回读不符被拦截，原票据仍为未知、取消未结算，不能计为第三组成功；宿主已停止，测试工作簿保留待人工保存关闭。新修订和这次失败分别保留，详细记录见 [采图标识与真实试运行](GENERAL_FUNCTION_LEARNING_PLAN_20261116.md#13-采图标识与页面真实试运行2026-11-17)。


本轮显式单击／双击选择、模式门禁、双击来源与重新示范链使用离线测试验证。实机物理双击从钩子到真实派发、保存及复用的完整闭环尚未验收；上述历史实测不计为本轮物理双击验收。

记事本的同修订参数复用已于 2026-11-17 通过实际页面验证：导入完整 Runtime 输入操作、将文字设为本次参数、试运行后启用，再输入另一段不同文字。两次均保留空行，第二次也保留末尾换行；原 UIA 全文读回与原后图已核对，未残留教学或上次文字。Windows LF／CRLF 的编码差异仅在最终完整字段比较时等价处理，空格、空行和实际内容仍须一致。原输入序列耗时分别为 1.482／1.400 秒，不包含页面填参及 Agent 往返；没有调用额外模型 API。原失败记录、修复范围及剩余验收见 [同修订多行参数实测](GENERAL_FUNCTION_LEARNING_PLAN_20261116.md#17-同修订多行参数的实际输入2026-11-17)。

同日另通过页面保存、审核、试运行并启用记事本“开启自动换行”三步功能。实际完成后，原 Agent 核对勾选状态、准备下一步，再通过正式交接调用已启用的文字输入功能，写入另一份本次文字并核对完整读回。页面展示原结果与 Agent 结束交接的判断。这证明一条正常的两功能接续；三应用完整矩阵、真实失败后的原任务续行和物理人工示范仍待完成。详见 [两功能真实接续](GENERAL_FUNCTION_LEARNING_PLAN_20261116.md#18-两个固定功能之间的真实-agent-接续2026-11-17)。

另已实际验证末步结果图不匹配后，由原 Main 核对原图和完整字段读回、审核原结果，再提交原 wait_id 继续；原输入未重放，失败原件保留。此例只覆盖末步恢复，中间失败后的剩余步骤及物理人工示范仍待验收，见 [末步核验失败后的原任务恢复](GENERAL_FUNCTION_LEARNING_PLAN_20261116.md#19-末步图像核验失败后的原任务恢复2026-11-17)。

随后已用学习页面保存、审核、试运行并启用 7-Zip“切换详细信息视图”，同一修订在三个目录各复用三次，九次原运行全部完成；首次测试 helper 的提前返回通过读取原运行确认，没有重发。原文件未变，窗口及宿主已正式收尾；计时口径和剩余验收见 [7-Zip 三组九次复用](GENERAL_FUNCTION_LEARNING_PLAN_20261116.md#20-7-zip-同修订三组九次复用与本轮收尾2026-11-17)。

记事本“开启自动换行”同一已启用修订已完成三组文字、九轮正常复用；另用未启用的实验修订走通首步核验失败后，由 Main 审核原结果、继续同一原运行的后两步，首步未重放。准备失败另开新命令的路径、全文核对边界与计时口径分别保留，见 [记事本矩阵与中途恢复](GENERAL_FUNCTION_LEARNING_PLAN_20261116.md#21-记事本三组复用与中途-main-恢复2026-11-17)。

随后 Excel 也完成同一启用修订、九个独立工作表的九次正常复用，保存后逐表核对图表公式、缓存和原单元格；错入口零输入、原取消、启动绑定失败和关闭后取图失败均保留，宿主已清理。计时口径、独立复核及实验包／样例现状见 [Excel 九表矩阵与当前交付](GENERAL_FUNCTION_LEARNING_PLAN_20261116.md#22-excel-九表实机矩阵反例与实验交付现状2026-11-17)。
