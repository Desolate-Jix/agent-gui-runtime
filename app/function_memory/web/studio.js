/* Browser editing only; the server owns action admission, receipts and input. */
const copy = value => value == null ? value : JSON.parse(JSON.stringify(value));
const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

export function imagePoint(clientX, clientY, rect, width, height) {
  if (![clientX, clientY, rect?.left, rect?.top, rect?.width, rect?.height, width, height].every(Number.isFinite)
      || rect.width <= 0 || rect.height <= 0 || width <= 0 || height <= 0) throw new Error("原图尺寸不可用");
  return [clamp((clientX - rect.left) * width / rect.width, 0, width),
    clamp((clientY - rect.top) * height / rect.height, 0, height)];
}

export function validBox(box, width, height) {
  return Array.isArray(box) && box.length === 4 && box.every(Number.isInteger)
    && box[0] >= 0 && box[1] >= 0 && box[2] > 0 && box[3] > 0
    && box[0] + box[2] <= width && box[1] + box[3] <= height;
}

export function boxFromPoints(start, end, width, height) {
  if (![...start, ...end, width, height].every(Number.isFinite) || width <= 0 || height <= 0) return null;
  const left = clamp(Math.floor(Math.min(start[0], end[0])), 0, width);
  const top = clamp(Math.floor(Math.min(start[1], end[1])), 0, height);
  const right = clamp(Math.ceil(Math.max(start[0], end[0])), 0, width);
  const bottom = clamp(Math.ceil(Math.max(start[1], end[1])), 0, height);
  const box = [left, top, right - left, bottom - top];
  return validBox(box, width, height) ? box : null;
}

export function translateBox(box, dx, dy, width, height) {
  if (!validBox(box, width, height) || !Number.isInteger(dx) || !Number.isInteger(dy)) return null;
  return [clamp(box[0] + dx, 0, width - box[2]), clamp(box[1] + dy, 0, height - box[3]), box[2], box[3]];
}

export function createRequestQueue() {
  let tail = Promise.resolve();
  return operation => {
    const result = tail.then(operation);
    tail = result.catch(() => {});
    return result;
  };
}

export function activityPresentation(activity, language = "zh-CN") {
  const labels = {
    connecting: ["正在连接桌面。", "Connecting to the desktop."],
    executing: ["正在执行本次操作。", "Executing this operation."],
    reviewing_before_input: ["正在等待助手核对下一步操作。", "Waiting for the Agent to review the next action."],
    verifying: ["正在等待助手核对这一步的结果。", "Waiting for the Agent to check this step's result."],
    locating: ["正在等待助手确认当前画面的目标。", "Waiting for the Agent to identify the target in the current screen."],
    waiting: ["本次运行已暂停，请查看运行结果和等待原因。", "This run is paused. Check its result and wait reason."],
    result_unknown: ["原操作结果尚未确认，请让助手核对原记录后再继续。", "The original action's result is unconfirmed. Ask the Agent to check its original record before continuing."],
    connection_interrupted: ["桌面连接已中断，请让助手检查原会话。", "The desktop connection was interrupted. Ask the Agent to check the original session."],
  };
  const message = labels[activity?.stage]?.[language === "en" ? 1 : 0] || "";
  // Only active work uses faster receipt reads. Unknown results and review
  // waits stay visible without submitting input or spinning a busy poll loop.
  return {message, pollAfterMs: ["connecting", "executing"].includes(activity?.stage) ? 250 : 1000};
}

export function mergeDraft(local, incoming, {dirty = false, editedSteps = [], removedSteps = []} = {}) {
  if (!dirty || !local || local.draft_id !== incoming?.draft_id) return copy(incoming);
  if (local.draft_edit_token !== incoming.draft_edit_token) return copy(local);
  const edited = new Set(editedSteps), removed = new Set(removedSteps);
  const server = new Map((incoming.steps || []).map(step => [step.step_id, step]));
  const known = new Set((local.steps || []).map(step => step.step_id));
  const steps = (local.steps || []).map(step => {
    const remote = server.get(step.step_id);
    if (!remote) return copy(step);
    // A retake keeps the step ID but changes its source. Old coordinates must
    // never follow the new pixels, including edits in another browser tab.
    if (JSON.stringify(step.source) !== JSON.stringify(remote.source)) return copy(remote);
    if (!edited.has(step.step_id)) return copy(remote);
    const merged = {...copy(remote), ...copy(step), before: copy(remote.before), after: copy(remote.after)};
    merged.preview = JSON.stringify(step.boxes) === JSON.stringify(remote.boxes) && remote.preview
      ? copy(remote.preview) : copy(step.preview);
    return merged;
  });
  steps.push(...(incoming.steps || []).filter(step => !known.has(step.step_id) && !removed.has(step.step_id)).map(copy));
  return {...copy(incoming), title: local.title, goal: local.goal,
    ...(local.generated_title !== undefined ? {generated_title: local.generated_title} : {}),
    ...(local.generated_content !== undefined ? {generated_content: copy(local.generated_content)} : {}),
    agent_prepares: copy(local.agent_prepares), business_checklist: copy(local.business_checklist),
    replace_completion: local.replace_completion === true, steps};
}

export function collectFieldValues(specs, values, language = "zh-CN") {
  const tr = (zh, en) => language === "en" ? en : zh;
  const error = (zh, en) => Object.assign(new Error(tr(zh, en)), {studioTranslations: [zh, en]});
  const result = {};
  for (const spec of specs) {
    const value = values[spec.name] ?? "", label = spec.label || spec.name;
    if (value === "") {
      if (spec.required) throw error(`请填写「${label}」`, `Please fill in “${label}”.`);
      continue;
    }
    if (spec.type === "boolean") {
      if (value !== true && value !== false && value !== "true" && value !== "false") throw error(`请为「${label}」选择是或否`, `Choose Yes or No for “${label}”.`);
      result[spec.name] = value === true || value === "true";
    } else if (spec.type === "integer") {
      if (!/^-?\d+$/.test(String(value)) || !Number.isSafeInteger(Number(value))) throw error(`「${label}」需要填写整数`, `“${label}” needs a whole number.`);
      result[spec.name] = Number(value);
    } else if (spec.type === "string") result[spec.name] = String(value);
    else throw error(`「${label}」的字段类型尚不支持`, `The field type for “${label}” is not supported.`);
  }
  return result;
}

export function teachingPresentation(teaching, language = "zh-CN") {
  const tr = (zh, en) => language === "en" ? en : zh;
  const status = teaching?.status;
  const label = status === "suggested" ? tr("已有教学建议", "Teaching suggestion ready") : status === "needs_review" ? tr("需要核对", "Needs review") : tr("尚未分析", "Not analyzed");
  const reason = typeof teaching?.reason === "string" && (/[\u3400-\u9fff]/.test(teaching.reason) || /\s/.test(teaching.reason))
    ? teaching.reason : status === "suggested" ? tr("已找出这一步可能用到的按钮和结果。检查后保存草稿，再试运行。", "Possible controls and results were identified. Check them, save the draft, then run a trial.")
      : status === "needs_review" ? tr("系统没能从截图中认准这一步。请核对选框，或重新示范。", "The screenshots were not enough to identify this step. Check its regions or demonstrate it again.")
        : tr("结束录制后会自动分析截图。", "Screenshots are analyzed after recording stops.");
  return {label, reason, style: status === "suggested" ? "success" : status === "needs_review" ? "warning" : "neutral"};
}

const resultInstruction = item => typeof item?.result_instruction === "string" && item.result_instruction.trim()
  ? item.result_instruction : null;

function runIsSettled(run) {
  const terminal = ["completed", "failed", "cancelled", "stopped"];
  return Boolean(run && terminal.includes(run.status)
    && (run.runner_state === undefined || terminal.includes(run.runner_state))
    && !run.wait && !run.active_command_id && !run.pending && !run.caller_controls?.continue);
}

export function memoryDiagnosticMessage(run, language = "zh-CN") {
  const tr = (zh, en) => language === "en" ? en : zh;
  const diagnostic = run?.memory_diagnostic;
  const executionId = run?.pending?.execution_request_id || run?.review_packet?.execution_request_id;
  if (!diagnostic || !executionId || !run?.run_id || !run?.current_step_id
      || ["completed", "failed", "cancelled", "stopped"].includes(run.status)
      || !(run.wait || run.wait_reason || run.runner_state === "waiting")
      || diagnostic.run_id !== run.run_id || diagnostic.step_id !== run.current_step_id
      || diagnostic.execution_request_id !== executionId || diagnostic.action_executed !== false
      || (run.review_packet?.execution_request_id && run.review_packet.execution_request_id !== executionId)) return null;
  const viewport = value => Array.isArray(value) && value.length === 2
    && value.every(number => Number.isInteger(number) && number > 0);
  const resized = Array.isArray(diagnostic.details) && diagnostic.details.find(detail =>
    detail && detail.matcher_status === "viewport_changed_relearn_required"
    && viewport(detail.expected_viewport) && viewport(detail.actual_viewport)
    && detail.expected_viewport.some((value, index) => value !== detail.actual_viewport[index]));
  if (resized) return tr(`窗口大小与教学时不同（教学 ${resized.expected_viewport.join("×")}，本次截图 ${resized.actual_viewport.join("×")}）。这一步的定位方式要求相同尺寸，本步未输入。请让原 Agent 根据当前画面确认目标。`,
    `The window size differs from the demonstration (${resized.expected_viewport.join("×")} then, ${resized.actual_viewport.join("×")} now). This step used a locator that requires the original size. No input was sent. Ask the original agent to identify the target in the current window.`);
  if (diagnostic.reason === "context_anchor_miss") return tr("未找到教学时的定位参照，本步未输入。请检查弹窗、菜单和窗口布局，再交给原 Agent 核对原任务。", "The demonstrated anchor was not found. No input was sent for this step. Check dialogs, menus and the window layout, then ask the original Agent to check the task.");
  if (diagnostic.reason === "target_not_found") return tr("未找到本步点击目标，本步未输入。请确认当前界面已准备好，再交给原 Agent 核对原任务。", "The click target was not found. No input was sent for this step. Prepare the application, then ask the original Agent to check the task.");
  if (diagnostic.reason === "button_pair_geometry_changed") return tr("找到了按钮和参照，但它们的相对位置已改变。本步已暂停，等待 Agent 核对。", "The button and its anchor were found, but their relative positions have changed. This step is waiting for Agent review.");
  if (["context_anchor_ambiguous", "target_ambiguous"].includes(diagnostic.reason)) return tr("画面中有多个可能的匹配。本步已暂停，等待 Agent 确认目标。", "Several matches are possible. This step is waiting for the Agent to confirm the target.");
  return null;
}

const LABELS = {target_bbox: "点击目标", anchor_bbox: "定位参照", after_bbox: "完成区域"};
const LABELS_EN = {target_bbox: "Click target", anchor_bbox: "Anchor", after_bbox: "Completion region"};
const COLORS = {target_bbox: "#1977d2", anchor_bbox: "#a46a00", after_bbox: "#087f74"};
const STATE_LABELS = {idle: "尚未开始", ready: "已就绪", connected: "已连接", disconnected: "未连接", read_only: "只读编辑",
  starting: "正在连接", not_started: "尚未启动", host_exited_without_cleanup_proof: "连接中断，需核对原会话",
  recording: "示范中", paused: "已暂停", stopping: "正在结束", stopped: "已结束", running: "运行中",
  pending: "等待处理", dispatching: "正在执行", waiting: "等待确认", blocked: "已暂停",
  completed: "固定流程完成", failed: "执行失败", cancelled: "已取消", cancel_requested: "取消处理中",
  cleanup_pending: "等待资源清理", verification_required: "等待核验", awaiting_pre_action_review: "等待操作前核对",
  awaiting_field_review: "等待结果核对", recovery_paused: "恢复已暂停", interrupted: "已中断", rejected: "已拒绝",
  rejected_before_dispatch: "派发前已拒绝", single_complete: "单步已完成", uncertain: "结果不确定",
  result_unknown: "结果待核对", draft: "草稿", reviewed: "已审核", enabled: "已启用", disabled: "已停用"};
const RESULT_LABELS = {success: "通过", failure: "未通过", uncertain: "不确定", completed: "已完成",
  failed: "失败", unknown: "未知", not_dispatched: "尚未操作", partial: "部分完成", result_unknown: "结果待核对",
  dispatched: "已派发", not_attempted: "尚未尝试", rejected: "已拒绝", interrupted: "已中断", cancelled: "已取消"};
const FLUSH_FIRST = new Set(["preview_step", "save_draft", "review_draft", "trial", "reuse", "enable", "start_recording", "arm_recording_shortcut", "begin_retake", "prepare_recording"]);
const REPLACE_DRAFT = new Set(["new_draft", "open_memory", "open_timeline", "update_draft", "preview_step", "save_draft", "review_draft", "trial", "reuse", "enable", "begin_retake", "confirm_retake", "cancel_retake", "prepare_recording"]);
const DRAFT_ACTIONS = new Set(["update_draft", "preview_step", "save_draft", "review_draft", "trial", "reuse", "enable",
  "start_recording", "arm_recording_shortcut", "pause_recording", "resume_recording", "stop_recording", "begin_retake", "confirm_retake", "cancel_retake", "prepare_recording"]);
const EDIT_ACTIONS = new Set(["update_draft", "save_draft", "preview_step", "review_draft", "trial", "reuse", "enable",
  "begin_retake", "import_runtime_steps", "prepare_recording", "arm_recording_shortcut"]);
const EDIT_CONFLICT = "其他页面已更新此草稿，本地修改已保留。请复制所需内容，再点击“放弃本地修改”读取最新草稿。";
const RECORD_BUTTONS = {
  start_recording: ["开始录制", "Record"], arm_recording_shortcut: ["准备快捷键", "Arm shortcut"],
  disarm_recording_shortcut: ["取消快捷键", "Disarm shortcut"], pause_recording: ["暂停", "Pause"],
  resume_recording: ["继续录制", "Resume"], stop_recording: ["结束录制", "Stop recording"],
  open_timeline: ["打开录制草稿", "Open recording draft"],
};
const OBSERVED_LABELS = {"点击": "Click", "单击": "Click", "双击": "Double-click", "右键单击": "Right-click",
  "拖动": "Drag", "滚动": "Scroll", "输入文字": "Text input", "按键": "Key press", "切换窗口": "Window change", "其他操作": "Other input"};
const SHORTCUT_STATUS_EN = {
  "切换到选定窗口，按 Ctrl+Alt+F8 开始录制。": "Switch to the selected window and press Ctrl+Alt+F8 to record.",
  "切换到要示范的窗口，按 Ctrl+Alt+F8 开始录制。": "Switch to your app and press Ctrl+Alt+F8 to record.",
  "开始请求已提交。在示范结束后再次按 Ctrl+Alt+F8。": "Start requested. Press Ctrl+Alt+F8 again when finished.",
  "按 Ctrl+Alt+F8 结束本次录制。": "Press Ctrl+Alt+F8 to stop recording.",
  "正在结束本次录制。": "Stopping the recording.",
  "结束请求已提交，请回工作台查看记录。": "Stop requested. Return to the workbench to see the recording.",
  "本次录制已结束。": "Recording finished.",
  "已取消录制快捷键。": "Recording shortcut disarmed.",
  "本次快捷键已取消。": "Shortcut cancelled.",
  "草稿、窗口或连接已改变，录制快捷键已取消。": "The draft, window or connection changed. Shortcut cancelled.",
  "选定窗口已改变，录制快捷键已取消。": "The selected window changed. Shortcut cancelled.",
  "请切换到要示范的应用窗口，再按 Ctrl+Alt+F8。": "Switch to your app, then press Ctrl+Alt+F8.",
  "前台窗口已改变，请在要示范的窗口再按一次快捷键。": "The foreground window changed. Press the shortcut in your app again.",
  "本次录制未能启动，请查看工作台消息。": "Recording could not start. See the workbench message.",
};
FLUSH_FIRST.add("import_runtime_steps"); REPLACE_DRAFT.add("import_runtime_steps");
for (const action of ["list_runtime_sessions", "list_runtime_sources", "import_runtime_steps"]) DRAFT_ACTIONS.add(action);

export function mountStudio(doc = document) {
  const $ = id => doc.getElementById(id), queue = createRequestQueue();
  const token = doc.querySelector('meta[name="studio-token"]')?.content || "";
  let displayPreferences = doc.querySelector('meta[name="studio-preferences"]')?.content === "recording-display-v1";
  const displayQueue = createRequestQueue();
  const languageKey = "function-studio-recording-language";
  const languageCookie = "agent_gui_runtime_function_studio_language";
  const supportedLanguage = value => typeof value === "string" && /^en(?:-|$)/i.test(value) ? "en"
    : typeof value === "string" && /^zh(?:-|$)/i.test(value) ? "zh-CN" : null;
  const browserLanguage = () => {
    const preferences = window.navigator?.languages?.length ? window.navigator.languages : [window.navigator?.language];
    return preferences.map(supportedLanguage).find(Boolean) || "zh-CN";
  };
  const loopbackHost = () => {
    try { return ["127.0.0.1", "localhost", "[::1]"].includes(new URL(window.location.href).hostname); } catch { return false; }
  };
  const readLanguageCookie = () => {
    if (!loopbackHost()) return null;
    try {
      const value = String(doc.cookie || "").split(";").map(part => part.trim()).find(part => part.startsWith(languageCookie + "="))?.slice(languageCookie.length + 1);
      return value === "en" || value === "zh-CN" ? value : null;
    } catch { return null; }
  };
  const writeLanguageCookie = value => {
    if (!loopbackHost() || !["en", "zh-CN"].includes(value)) return;
    try { doc.cookie = `${languageCookie}=${value}; Path=/; Max-Age=31536000; SameSite=Strict`; } catch {}
  };
  const readLegacyLanguage = () => {
    try { return supportedLanguage(window.localStorage?.getItem(languageKey)); } catch { return null; }
  };
  // A host cookie follows the user's explicit choice across random local ports.
  // It takes precedence over an older preference stored on one previous origin.
  const launchLanguage = (() => {
    if (!loopbackHost()) return null;
    try {
      const url = new URL(window.location.href);
      const value = url.searchParams.get("lang");
      if (!["en", "zh-CN"].includes(value)) return null;
      url.searchParams.delete("lang");
      window.history?.replaceState(window.history.state, "", url.href);
      return value;
    } catch { return null; }
  })();
  const cookieLanguage = readLanguageCookie(), legacyLanguage = readLegacyLanguage();
  let language = launchLanguage || cookieLanguage || legacyLanguage || browserLanguage();
  if (launchLanguage) {
    writeLanguageCookie(language);
    try { window.localStorage?.setItem(languageKey, language); } catch {}
  } else if (!cookieLanguage && legacyLanguage) writeLanguageCookie(legacyLanguage);
  const clientTranslations = new Map();
  const tr = (zh, en) => {
    clientTranslations.set(zh, [zh, en]); clientTranslations.set(en, [zh, en]);
    return language === "en" ? en : zh;
  };
  const systemText = value => {
    if (typeof value !== "string") return value;
    const known = clientTranslations.get(value);
    if (known) return tr(...known);
    const pair = ["zh-CN", "en"].map(lang => window.StudioMessages?.text(value, lang) ?? value);
    clientTranslations.set(value, pair);
    return tr(...pair);
  };
  const translatedClientText = value => {
    const pair = clientTranslations.get(value);
    return pair ? tr(...pair) : systemText(value);
  };
  const conflictMessage = () => tr(EDIT_CONFLICT, "Another page updated this draft. Your local edits are retained. Copy anything you need, then choose Discard local changes to load the latest draft.");
  const boxLabel = key => tr(LABELS[key], LABELS_EN[key]);
  const stateLabel = value => tr(STATE_LABELS[value] || `状态待核对（${value || "未报告"}）`, ({idle: "Not started", ready: "Ready", connected: "Connected", disconnected: "Disconnected", read_only: "Read-only editing",
    starting: "Connecting", not_started: "Not started", host_exited_without_cleanup_proof: "Connection interrupted; check the original session", recording: "Recording", paused: "Paused", stopping: "Stopping", stopped: "Stopped", running: "Running", pending: "Pending", dispatching: "Executing", waiting: "Awaiting confirmation", blocked: "Paused", completed: "Fixed sequence complete", failed: "Failed", cancelled: "Cancelled", cancel_requested: "Cancellation requested", cleanup_pending: "Awaiting resource cleanup", verification_required: "Awaiting verification", awaiting_pre_action_review: "Awaiting review before input", awaiting_field_review: "Awaiting result review", recovery_paused: "Recovery paused", interrupted: "Interrupted", rejected: "Rejected", rejected_before_dispatch: "Rejected before dispatch", single_complete: "Single step complete", uncertain: "Result uncertain", result_unknown: "Result needs review", draft: "Draft", reviewed: "Reviewed", enabled: "Enabled", disabled: "Disabled"})[value] || `Status needs review (${value || "not reported"})`);
  const resultLabel = value => tr(RESULT_LABELS[value] || `结果待核对（${value || "未报告"}）`, ({success: "Passed", failure: "Failed", uncertain: "Uncertain", completed: "Completed", failed: "Failed", unknown: "Unknown", not_dispatched: "Not executed", partial: "Partly completed", result_unknown: "Result needs review", dispatched: "Dispatched", not_attempted: "Not attempted", rejected: "Rejected", interrupted: "Interrupted", cancelled: "Cancelled"})[value] || `Result needs review (${value || "not reported"})`);
  StudioCopy.applyStatic(doc, language);
  // Native validation normally follows the browser chrome, even after html.lang changes.
  function localizeRequired(control) {
    if (!control?.required || typeof control.setCustomValidity !== "function") return;
    control.setCustomValidity(control.validity.valueMissing
      ? tr("请填写此项后继续。", "Fill in this field to continue.") : "");
  }
  for (const event of ["invalid", "input", "change"]) {
    doc.addEventListener?.(event, e => localizeRequired(e.target), true);
  }
  const model = {state: null, draft: null, localDirty: false, editedSteps: new Set(), removedSteps: new Set(),
    selected: null, box: "target_bbox", busy: false, confirming: false, pollPending: false, invalidBox: false,
    automationPending: null,
    image: null, imageKey: null, imageGeneration: 0, zoom: "fit", drag: null,
    runValues: {inputs: {}, prepared_context: {}}, runFieldsKey: null, clearedRunIds: new Set(), error: null,
    retakeChoice: null, retakeImagesReady: false, retakeImageKey: null, importSelected: new Map()};
  let runtimeOptionsKey = null, runtimeSessionKey = null;
  const memoryVersions = new Map();
  const multilineValues = new WeakMap();
  let retakeOptionsKey = null, retakeImageGeneration = 0, retakeObjectURLs = [];
  let functionImageKey = null, functionImageGeneration = 0, functionObjectURL = null;
  let pollTimer, pollingStopped = false, stateError = null, confirmation = null, newDraftBinding = null;
  const step = () => model.draft?.steps?.find(row => row.step_id === model.selected) || null;
  const generatedCopy = {
    title: ["recording_title", "未命名示范", "Untitled recording"],
    goal: ["recording_goal", "重复示范中的软件操作。", "Repeat the demonstrated steps."],
    agent_prepares: ["prepare_task", "准备本次任务数据并进入该功能的起始界面。", "Prepare the data for this task and open the feature’s starting screen."],
    business_checklist: ["check_task", "核对本次任务的实际数据和结果。", "Check the data and results for this task."],
  };
  const generatedField = (item, field) => {
    const source = item?.generated_content?.[field], pair = generatedCopy[field];
    return source && pair && source.key === pair[0] && pair.slice(1).includes(source.value)
      && (Array.isArray(item[field]) ? Number.isInteger(source.index) && item[field][source.index] === source.value : item[field] === source.value) ? source : null;
  };
  // Function text belongs to its author. Only an exact entry in this memory's
  // display catalog supplies a translation; execution always uses the source.
  const contentText = (memoryId, source) => {
    const catalog = model.state?.content_translations;
    if (!memoryId || typeof source !== "string" || !Object.hasOwn(catalog || {}, memoryId)) return source;
    const entries = catalog[memoryId];
    return Object.hasOwn(entries, source) ? entries[source][language] ?? source : source;
  };
  const fieldDisplay = (item, field) => {
    const raw = item?.[field], source = generatedField(item, field);
    const display = (value, index) => {
      if (source && source.index === index) return tr(...generatedCopy[field].slice(1));
      return contentText(item?.memory_id, value);
    };
    return Array.isArray(raw) ? raw.map(display) : display(raw);
  };
  function renderLines(id, field) {
    const shown = fieldDisplay(model.draft, field) || [], original = model.draft?.[field] || [];
    const previous = multilineValues.get($(id));
    const sameDraft = Boolean(previous && model.draft && previous.draftId === model.draft.draft_id && previous.memoryId === model.draft.memory_id);
    if (sameDraft && previous.blocked && model.localDirty) return;
    $(id).value = shown.join("\n");
    const rows = shown.map((text, index) => ({text, source: original[index]}));
    multilineValues.set($(id), {draftId: model.draft?.draft_id, memoryId: model.draft?.memory_id, language,
      history: sameDraft && previous.language === language ? previous.history : [], value: $(id).value,
      relevant: Boolean(sameDraft && previous.relevant),
      generated: Boolean(sameDraft && previous.generated || generatedField(model.draft, field)), rows});
  }
  const lineHistoryMessage = () => tr(
    "无法确定撤销或重做后的列表原文，尚未提交。请保留所需文字，再放弃本地修改，或选中整个列表重新填写。",
    "The original list text after undo or redo is ambiguous and has not been submitted. Copy any text you need, then discard local changes or select and replace the whole list.");
  const lineHistoryError = () => Object.assign(new Error(lineHistoryMessage()), {studioLineHistory: true});
  const protectedLinePatches = rows => rows.flatMap((row, index) => row.source != null && row.source !== row.text.trim() ? [[index, row.source]] : []);
  const protectedLineSources = rows => rows.filter(row => row.source != null && row.source !== row.text.trim()).map(row => row.source);
  function rememberLineHistory(history, value, rows) {
    // Only source-bearing changes need checkpoints. Keep sparse source patches,
    // share the already-rendered string, and bound retained display history.
    const sources = protectedLinePatches(rows);
    if (!sources.length) return;
    const size = value.length + sources.reduce((total, [, source]) => total + source.length, 0);
    if (size > 65536 || history.some(item => item.value === value && sameLineSources(item.sources, sources))) return;
    history.push({value, sources, size});
    let total = history.reduce((sum, item) => sum + item.size, 0);
    while (history.length > 8 || total > 65536) total -= history.shift().size;
  }
  const sameLineSources = (left, right) => left.length === right.length
    && left.every(([index, source], i) => right[i][0] === index && right[i][1] === source);
  function editedRange(before, after, edit) {
    if (!edit || edit.value !== before || !Number.isInteger(edit.start) || !Number.isInteger(edit.end)) return null;
    let start = edit.start, end = edit.end;
    const suffix = before.length - end;
    if (start === end && /^delete.*Backward$/.test(edit.type)) start = after.length - suffix;
    else if (start === end && /^delete.*Forward$/.test(edit.type)) end = before.length - (after.length - start);
    const insertedEnd = after.length - (before.length - end);
    return start >= 0 && end >= start && insertedEnd >= start
      && before.slice(0, start) === after.slice(0, start) && before.slice(end) === after.slice(insertedEnd)
      ? {start, end, insertedEnd} : null;
  }
  function mapLineInput(control, field, inputType) {
    const previous = multilineValues.get(control);
    const original = model.draft[field] || [], shown = fieldDisplay(model.draft, field) || [];
    const old = previous && model.draft && previous.draftId === model.draft.draft_id && previous.memoryId === model.draft.memory_id ? previous
      : {value: shown.join("\n"), rows: shown.map((text, index) => ({text, source: original[index]}))};
    const value = control.value, type = inputType || old.edit?.type || "";
    const historical = type === "historyUndo" || type === "historyRedo";
    const history = old.language === language ? old.history || [] : [];
    let relevant = Boolean(old.relevant);
    const save = rows => {
      multilineValues.set(control, {draftId: model.draft?.draft_id, memoryId: model.draft?.memory_id, language, value, rows, history,
        relevant,
        generated: Boolean(old.generated || generatedField(model.draft, field))});
      return rows.map(row => row.source).filter(source => source != null && source !== "");
    };
    const block = () => {
      multilineValues.set(control, {...old, history, blocked: true, blockedValue: value});
      return null;
    };
    if (historical) {
      const matches = history.filter(item => item.value === value);
      if (matches.length) {
        if (!matches.every(item => sameLineSources(item.sources, matches[0].sources))) return block();
        const rows = value.split("\n").map(text => ({text, source: text.trim() || null}));
        for (const [index, source] of matches[0].sources) rows[index].source = source;
        if (!old.blocked) rememberLineHistory(history, old.value, old.rows);
        return save(rows);
      }
    }
    if (old.blocked) {
      // A full, explicit replacement supplies new authored text. Partial edits
      // cannot establish the missing identities of an unresolved native undo.
      if (!historical && /^insert/.test(type) && old.edit?.value === old.blockedValue
          && old.edit.start === 0 && old.edit.end === old.blockedValue.length) {
        history.length = 0;
        return save(value.split("\n").map(text => ({text, source: text.trim() || null})));
      }
      return block();
    }
    const range = historical ? null : editedRange(old.value, value, old.edit);
    const withOffsets = rows => {
      let offset = 0;
      return rows.map(row => { const start = offset; offset += row.text.length + 1; return {...row, start, end: offset - 1}; });
    };
    const before = withOffsets(old.rows), after = withOffsets(value.split("\n").map(text => ({text})));
    const used = new Set();
    if (range) {
      const starts = new Map(before.map((row, index) => [row.start, index]));
      const shift = range.insertedEnd - range.end;
      for (const row of after) {
        const offset = row.end <= range.start ? row.start : row.start >= range.insertedEnd ? row.start - shift : null;
        const index = offset === null ? undefined : starts.get(offset);
        if (index !== undefined && before[index].text === row.text) {
          row.source = before[index].source; row.matched = true; used.add(index);
        }
      }
    }
    // Without an identifiable edit range (for example a whole-field paste),
    // consume equal display rows in their previous source order. Unique rows
    // retain their source even when moved. Identical rows have no other identity.
    const buckets = new Map();
    before.forEach((row, index) => {
      if (used.has(index)) return;
      if (!buckets.has(row.text)) buckets.set(row.text, {rows: [], next: 0});
      buckets.get(row.text).rows.push(row);
    });
    for (const row of after) {
      if (row.matched) continue;
      const bucket = buckets.get(row.text);
      if (bucket && bucket.next < bucket.rows.length) {
        row.source = bucket.rows[bucket.next++].source; row.matched = true;
      }
    }
    const rows = after.map(row => ({text: row.text, source: row.matched ? row.source : row.text.trim() || null}));
    const beforeSources = protectedLineSources(before), afterSources = protectedLineSources(rows);
    const changedSources = beforeSources.length !== afterSources.length || beforeSources.some((source, i) => source !== afterSources[i]);
    if (historical) {
      const aliases = new Set();
      for (const [source, languages] of Object.entries(model.state?.content_translations?.[model.draft?.memory_id] || {})) {
        for (const text of Object.values(languages)) if (typeof text === "string" && text.trim() !== source) aliases.add(text);
      }
      if (old.generated) for (const text of generatedCopy[field]?.slice(1) || []) aliases.add(text);
      if (changedSources || old.relevant && after.some(row => !row.matched && aliases.has(row.text))) return block();
    } else if (!sameLineSources(protectedLinePatches(before), protectedLinePatches(rows))) {
      relevant = true;
      rememberLineHistory(history, old.value, old.rows);
      rememberLineHistory(history, value, rows);
    }
    return save(rows);
  }
  const legacyGeneratedTitle = item => item?.generated_title && !Object.hasOwn(item.generated_content || {}, "title")
    && generatedCopy.title.slice(1).includes(item.title);
  const displayTitle = item => generatedField(item, "title") ? fieldDisplay(item, "title")
    : legacyGeneratedTitle(item) ? tr("未命名示范", "Untitled recording") : contentText(item?.memory_id, item?.title);
  const stepLabel = item => item?.label_generated
    ? tr(item.label, OBSERVED_LABELS[item.label] || item.label) : contentText(model.draft?.memory_id, item?.label);
  const displayInstruction = item => contentText(model.draft?.memory_id, resultInstruction(item));
  const supportsRetake = item => {
    const original = model.draft?.definition?.plan?.steps?.find(row => row.step_id === item?.step_id);
    return item?.replay_status !== "needs_agent" && item?.kind === "click" && ["single", "double"].includes(item.click_kind ?? original?.action?.click_kind);
  };
  const allowed = action => Array.isArray(model.state?.actions) && model.state.actions.includes(action);
  const staleDraft = () => Boolean(model.draft && model.state?.draft?.draft_id !== model.draft.draft_id);
  const editConflict = () => Boolean(model.localDirty && model.draft
    && model.draft.draft_edit_token !== model.state?.draft?.draft_edit_token);
  const canEdit = () => Boolean(model.draft && !staleDraft() && allowed("update_draft") && !model.busy && !model.confirming);
  const waitId = () => model.state?.run?.wait?.wait_id || model.state?.run?.caller_controls?.continue?.request?.wait_id;
  const selectedFrame = () => model.box === "after_bbox" ? step()?.after : step()?.before;
  const hasSavedBoxes = item => Boolean(model.draft?.definition && item && Object.keys(LABELS).every(key => {
    const frame = key === "after_bbox" ? item.after : item.before;
    return frame && validBox(item.boxes?.[key], frame.width, frame.height);
  }));
  const stepTeaching = item => item?.replay_status === "needs_agent"
    ? {label: tr("已记录，需助手处理", "Recorded · agent action needed"), reason: [
        !item.before && tr("缺少操作前图。", "Before image unavailable."),
        !item.after && tr("缺少操作后图。", "After image unavailable."),
        tr("此步保留在原位置，需由助手判断如何复用。", "This step stays in order for the agent to handle.")].filter(Boolean).join(" "), style: "warning"}
    : !item?.teaching && hasSavedBoxes(item)
    ? {label: tr("已保存的选框", "Saved regions"), reason: tr("已载入此步骤保存的选框，请核对原图；当前界面仍需试运行核验。", "The saved regions are loaded. Check the original images, then run a trial in the current application."), style: "neutral"}
    : (() => { const value = teachingPresentation(item?.teaching, language); return {...value, reason: systemText(value.reason)}; })();
  const setText = (id, text) => { $(id).textContent = text ?? ""; };
  const empty = node => node.replaceChildren();
  const node = (tag, text, className) => {
    const element = doc.createElement(tag);
    if (text != null) element.textContent = text;
    if (className) element.className = className;
    return element;
  };
  function setError(error, {action = null} = {}) {
    const text = error ? error.studioTranslations ? tr(...error.studioTranslations) : String(error.message || error) : null;
    model.errorSource = error; model.errorAction = action;
    let regionMessage = null;
    const invalidRegion = /function_memory_(target|anchor|after)_bbox_invalid/.exec(text || "");
    if (invalidRegion) {
      const rows = action === "preview_step" ? [step()].filter(Boolean) : model.draft?.steps || [];
      const missing = rows.map(item => ({item, labels: Object.keys(LABELS).filter(key => item.boxes?.[key] == null).map(boxLabel)}))
        .filter(row => row.labels.length);
      if (missing.length) {
        const operation = action === "preview_step" ? tr("预览此步", "preview this step") : action === "save_draft" ? tr("保存草稿", "save the draft") : tr("完成此操作", "complete this action");
        const details = missing.map(({item, labels}) => tr(`「${item.label || item.step_id}」缺少${labels.join("、")}`, `“${item.label || item.step_id}” is missing ${labels.join(", ")}`)).join(tr("；", "; "));
        regionMessage = tr(`暂时无法${operation}：${details}。`, `Cannot ${operation}: ${details}. `)
          + (allowed("prepare_recording") ? tr("请先点击“补齐教学建议”，再核对仍需补充的区域。", "Choose Complete teaching suggestions, then check any regions still missing. ") : tr("请核对教学建议，在原图补齐缺失区域，或重新示范该步骤。", "Check the teaching suggestions, add the missing regions on the original image, or demonstrate this step again. "))
          + tr("若结果位置随本次选区变化，可请原 Agent 设置结果核对指令；完成区域仍需保留示范参照。", "If the result moves with the current selection, ask the original Agent to add a result-check instruction. Keep a demonstrated completion region as a reference.");
      } else {
        regionMessage = tr(`无法使用“${boxLabel(invalidRegion[1] + "_bbox")}”的选框。请在步骤截图中重新框选，确保整个方框都在图内。`, `The “${boxLabel(invalidRegion[1] + "_bbox")}” region is invalid. Draw it again entirely within the step's screenshot.`);
      }
    }
    model.error = text?.includes("studio_draft_edit_conflict") ? conflictMessage() : text && (text.includes("double_click_unverified") || text.includes("double_click_unproven")
      || text.includes("double_click_physical_invalid"))
      ? tr("这次点击未能确认是有效双击，请重新示范该步骤。原失败记录已保留，不会自动重放。", "This click could not be verified as a double-click. Demonstrate the step again. The failed record is retained and will not be replayed automatically.") : regionMessage || translatedClientText(text);
    setText("error-text", model.error);
    $("error-banner").hidden = !model.error;
  }
  function currentDraftBinding() {
    return {draft_id: model.draft?.draft_id ?? null, revision_sha256: model.draft?.revision_sha256 ?? null,
      draft_edit_token: model.draft?.draft_edit_token ?? null};
  }
  function actionDraftBinding(action) {
    const binding = currentDraftBinding();
    if (!EDIT_ACTIONS.has(action)) delete binding.draft_edit_token;
    return binding;
  }
  function sameDraft(binding) {
    const current = currentDraftBinding();
    return current.draft_id === binding.draft_id && current.revision_sha256 === binding.revision_sha256
      && current.draft_edit_token === binding.draft_edit_token && !staleDraft() && !editConflict();
  }
  function settleConfirmation(accepted) {
    if (!confirmation) return;
    const pending = confirmation;
    confirmation = null; model.confirming = false;
    if ($("discard-confirm-dialog").open) $("discard-confirm-dialog").close();
    renderPermissions();
    const returnFocus = pending.focus && !pending.focus.disabled && pending.focus.isConnected !== false
      ? pending.focus : $("workspace");
    returnFocus?.focus?.({preventScroll: true});
    pending.resolve(accepted === true);
  }
  function confirmDiscard(message, acceptLabel, title = tr("放弃未保存的修改？", "Discard unsaved changes?"), cancelLabel = tr("保留修改", "Keep changes")) {
    if (confirmation || model.busy) return Promise.resolve(false);
    const previousFocus = doc.activeElement;
    model.confirming = true;
    setText("discard-confirm-message", message); setText("discard-confirm-accept", acceptLabel);
    setText("discard-confirm-title", title); setText("discard-confirm-cancel", cancelLabel);
    renderPermissions();
    return new Promise(resolve => {
      confirmation = {resolve, focus: previousFocus, message, acceptLabel, title, cancelLabel};
      try { $("discard-confirm-dialog").showModal(); $("discard-confirm-cancel").focus(); }
      catch (error) { settleConfirmation(false); setError(error); }
    });
  }
  async function request(url, options = {}) {
    const response = await fetch(url, {credentials: "same-origin", cache: "no-store", ...options,
      headers: {"X-Studio-Token": token, ...(options.body ? {"Content-Type": "application/json"} : {}), ...options.headers}});
    let value;
    try { value = await response.json(); } catch { throw new Error(tr("没能读到操作结果。请先刷新，查看这一步是否已经执行。", "The action result could not be read. Refresh to check whether the action already ran.")); }
    if (!response.ok) throw new Error(value?.error?.message || value?.message || (typeof value?.detail === "string" ? value.detail : null)
      || (typeof value?.error === "string" ? value.error : tr("操作未完成，请检查当前状态。", "The action did not complete. Check the current status.")));
    return value;
  }
  function applyState(value, {replaceDraft = false} = {}) {
    const incoming = value?.state || value;
    if (!incoming || !incoming.session || !Array.isArray(incoming.actions)) return false;
    const oldId = model.draft?.draft_id;
    const oldSource = JSON.stringify(step()?.source);
    model.state = incoming;
    if (replaceDraft || !model.localDirty || !model.draft) {
      model.draft = copy(incoming.draft);
      if (replaceDraft) {
        model.localDirty = false;
        model.invalidBox = false; setText("box-error", "");
        model.editedSteps.clear(); model.removedSteps.clear();
      }
    } else if (incoming.draft?.draft_id === oldId) {
      model.draft = mergeDraft(model.draft, incoming.draft, {dirty: true,
        editedSteps: [...model.editedSteps], removedSteps: [...model.removedSteps]});
      if (editConflict()) setError(conflictMessage());
    } else {
      setError(tr("其他页面已切换了功能，本地修改已保留。请先保留所需文字，再放弃本地修改以读取当前功能。", "Another page switched functions. Your local changes are retained. Copy anything you need, then discard local changes to load the current function."));
    }
    if (oldId !== model.draft?.draft_id) {
      model.selected = null;
      model.runValues = {inputs: {}, prepared_context: {}};
      model.runFieldsKey = null;
    }
    const run = incoming.run;
    const settled = runIsSettled(run);
    if (typeof run?.run_id === "string" && run.run_id
        && settled
        && !model.clearedRunIds.has(run.run_id)) {
      model.clearedRunIds.add(run.run_id);
      model.runValues = {inputs: {}, prepared_context: {}};
      model.runFieldsKey = null;
      setText("run-values-help", tr("本次运行已结束，输入已清空。下次使用时请重新填写。", "This run has ended and its inputs were cleared. Enter fresh values for the next run."));
    } else if (run && !settled) {
      setText("run-values-help", tr("本次运行尚未完成结算，已填写的内容会保留。", "This run has not settled yet. Your entered values are retained."));
    }
    if (!step()) model.selected = model.draft?.steps?.[0]?.step_id || null;
    const sourceChanged = oldSource !== JSON.stringify(step()?.source);
    if (sourceChanged) {
      model.invalidBox = false; setText("box-error", ""); model.editedSteps.delete(model.selected);
      if (["box-x", "box-y", "box-w", "box-h", "step-label", "parameter-name"].includes(doc.activeElement?.id)) $("workspace").focus();
    }
    renderStatus(); renderChoices(); renderSteps(); renderTeaching(); renderRetake(); renderRuntimeImport(); renderRunFields(); renderRun(); renderFunctionResult();
    if (replaceDraft || !model.localDirty || sourceChanged) renderForm();
    renderBoxFields(); renderPreview(); renderPermissions(); loadFrame();
    const serverError = incoming.error?.message || incoming.error || null;
    if (serverError) setError(serverError);
    else if (stateError && model.errorSource === stateError) setError(null);
    stateError = serverError;
    return true;
  }
  async function readState(options) { return applyState(await request("/api/state"), options); }
  function draftPayload() {
    if (!model.draft) throw new Error(tr("请先新建或打开一个功能。", "Create or open a function first."));
    if (model.invalidBox) throw new Error(tr("请先修正框选坐标。", "Correct the region coordinates first."));
    if (["agent-prepares", "business-checklist"].some(id => {
      const value = multilineValues.get($(id));
      return value && value.draftId === model.draft.draft_id && value.memoryId === model.draft.memory_id && value.blocked;
    })) throw lineHistoryError();
    if (!$("draft-form").reportValidity()) throw new Error(tr("请补全功能说明中的必填内容。", "Complete the required function details."));
    for (const item of model.draft.steps || []) {
      for (const key of ["target_bbox", "anchor_bbox", "after_bbox"]) {
        const frame = key === "after_bbox" ? item.after : item.before, box = item.boxes?.[key];
        if (box != null && (!frame || !validBox(box, frame.width, frame.height))) throw new Error(tr(`「${item.label || item.step_id}」的${LABELS[key]}超出原图，请重新框选。`, `The ${LABELS_EN[key]} for “${item.label || item.step_id}” extends outside the original image. Draw it again.`));
      }
      if (item.boxes?.target_bbox && JSON.stringify(item.boxes.target_bbox) === JSON.stringify(item.boxes.anchor_bbox)) throw new Error(tr("点击目标和定位参照应选择不同区域。", "Choose different regions for the click target and its anchor."));
    }
    return {...currentDraftBinding(), title: model.draft.title, goal: model.draft.goal,
      ...(model.draft.generated_title === false ? {generated_title: false} : {}),
      ...(Object.values(model.draft.generated_content || {}).includes(false)
        ? {authored_fields: Object.keys(model.draft.generated_content).filter(field => model.draft.generated_content[field] === false)} : {}),
      agent_prepares: model.draft.agent_prepares || [], business_checklist: model.draft.business_checklist || [],
      replace_completion: model.draft.replace_completion === true,
      steps: (model.draft.steps || []).map(item => ({step_id: item.step_id, label: item.label,
        ...(item.label_generated === false ? {label_generated: false} : {}),
        boxes: copy(item.boxes), ...(item.parameter_name != null ? {parameter_name: item.parameter_name} : {})}))};
  }
  async function post(action, values = {}) {
    if (!allowed(action)) throw new Error(tr("当前状态不允许此操作，请先查看状态提示。", "This action is unavailable in the current state. Check the status message."));
    if (language === "en" && (action === "new_draft" || !model.draft && ["start_recording", "arm_recording_shortcut"].includes(action))) values = {...values, ui_language: "en"};
    if (["start_recording", "resume_recording", "arm_recording_shortcut", "begin_retake"].includes(action)) values = {...values, ui_language: language};
    if (DRAFT_ACTIONS.has(action)) {
      const createsDraft = ["start_recording", "arm_recording_shortcut"].includes(action);
      if ((!createsDraft && !model.draft) || staleDraft()) throw new Error(tr("当前功能草稿已改变，请保留本地修改后重新打开。", "The current draft has changed. Preserve your local edits, then open it again."));
      values = {...actionDraftBinding(action), ...values};
    }
    if (EDIT_ACTIONS.has(action)) {
      if (editConflict()) throw new Error(conflictMessage());
      values = {draft_edit_token: model.draft?.draft_edit_token ?? null, ...values};
    }
    if (["pause_recording", "resume_recording", "stop_recording"].includes(action) && model.draft?.retake) {
      values = {...values, retake_id: model.draft.retake.retake_id, step_id: model.draft.retake.step_id};
    }
    let result;
    try { result = await request("/api/actions", {method: "POST", body: JSON.stringify({action, ...values})}); }
    catch (error) {
      // Even an already-applied local draft must keep its original baseline
      // when a later save/preview is rejected. A read cannot resolve the edit.
      if (EDIT_ACTIONS.has(action)) model.localDirty = true;
      throw error;
    }
    const replaceDraft = REPLACE_DRAFT.has(action)
      && !(model.localDirty && ["confirm_retake", "cancel_retake"].includes(action));
    const applied = applyState(result, {replaceDraft}) || await readState({replaceDraft});
    if (action === "save_draft" && applied) {
      const draft = model.draft;
      const memory = (model.state?.memories || []).find(row => row.memory_id === draft?.memory_id);
      if (memory?.revisions.some(row => row.revision_sha256 === draft.revision_sha256)) {
        $("memory-select").value = memory.memory_id;
        memoryVersions.set(memory.memory_id, draft.revision_sha256);
        renderMemoryVersions();
      }
    }
  }
  async function act(action, values = {}) {
    if (model.busy || model.confirming) return;
    if (!allowed(action)) { setError(tr("当前状态不允许此操作。", "This action is unavailable in the current state.")); return; }
    let update;
    try {
      if (action === "prepare_recording" && model.invalidBox) throw new Error(tr("请先修正框选坐标。", "Correct the region coordinates first."));
      if (["cancel", "continue"].includes(action)) {
        if (!model.state?.run?.run_id) throw new Error(tr("找不到这次运行的记录，请先刷新状态。", "This run could not be found. Refresh its status first."));
        values = {...values, run_id: model.state.run.run_id};
        if (action === "continue") {
          if (!waitId()) throw new Error(tr("还没取得本次暂停的记录，请先刷新状态。", "The current wait record is unavailable. Refresh its status first."));
          values.wait_id = waitId();
        }
      }
      if (DRAFT_ACTIONS.has(action)) values = {...actionDraftBinding(action), ...values};
      if (action === "update_draft" || model.localDirty && FLUSH_FIRST.has(action)) update = draftPayload();
      if (["trial", "reuse"].includes(action)) {
        if (!runSchemaReady()) throw new Error(tr("本次运行字段尚未准备，请先打开并保存功能。", "The run fields are not ready. Open and save a function first."));
        if (!$("run-form").reportValidity()) return;
        const specs = group => model.state.run_fields[group].map(spec => ({...spec, label: fieldLabel(spec, group)}));
        values = {...values, inputs: collectFieldValues(specs("inputs"), model.runValues.inputs, language),
          prepared_context: collectFieldValues(specs("prepared_context"), model.runValues.prepared_context, language)};
      }
    } catch (error) { setError(error); return; }
    model.busy = true; setError(null); renderPermissions();
    setText("request-status", action === "connect" ? tr("正在连接桌面…", "Connecting to the desktop…") : tr("正在处理…", "Processing…"));
    try {
      await queue(async () => {
        if (update) {
          await post("update_draft", update);
          if (action === "update_draft") return;
          values = {...values, ...actionDraftBinding(action)};
        }
        await post(action, values);
      });
    } catch (error) {
      setError(error, {action});
      // A failed POST may have reached the server. Only read state; never retry
      // the action to extend a wait or turn an unknown input into another input.
      try { await queue(() => readState()); } catch { /* Keep the original error and all local edits. */ }
    } finally {
      model.busy = false; setText("request-status", ""); renderPermissions();
      schedulePoll();
    }
  }
  function renderStatus() {
    const state = model.state, session = state?.session;
    $("recording-language").value = language;
    setText("recording-heading", tr("录制示范", "Record a demonstration"));
    setText("recording-help", tr("示范结束后，可在时间线中查看每一步及其截图。",
      "After recording, select a step in the timeline to inspect its screenshots."));
    setText("saved-timeline-label", tr("录制草稿", "Recording drafts"));
    setText("steps-empty-heading", tr("这里会显示示范步骤", "Your recorded steps will appear here"));
    setText("steps-empty-help", tr("开始录制，或从操作历史导入。", "Start recording or import previous actions."));
    setText("flow-heading", tr("执行顺序", "Step order"));
    setText("flow-empty", tr("添加步骤后自动生成流程图。", "Add steps to see the workflow."));
    for (const button of doc.querySelectorAll("[data-action]")) {
      if (RECORD_BUTTONS[button.dataset.action]) button.textContent = tr(...RECORD_BUTTONS[button.dataset.action]);
    }
    setText("connection-badge", session ? stateLabel(session.status) || tr("状态未报告", "Status not reported") : tr("未取得状态", "Status unavailable"));
    setText("session-message", systemText(session?.message) || tr("连接后可以用快捷键录制前台窗口，也可以在这里先选定窗口。查看或编辑草稿无需连接。", "Connect to record the foreground app with a shortcut, or select a window here first. Viewing and editing drafts needs no desktop connection."));
    const activity = activityPresentation(state?.activity, language);
    setText("activity-status", activity.message);
    $("activity-status").hidden = !activity.message;
    $("input-authorization-choice").hidden = session?.shared_session === true;
    $("connect-session").hidden = session?.shared_session === true;
    setText("input-permission", session?.allow_actions === true ? tr("本次允许操作", "Input allowed for this session") : tr("尚未允许操作", "Input not authorized"));
    $("input-permission").className = `badge ${session?.allow_actions === true ? "success" : "neutral"}`;
    const recording = state?.recording;
    const englishStatus = {idle: "Press Record to start.", recording: "Recording your actions.", paused: "Recording paused.",
      stopped: "Recording finished. Select a step to inspect its evidence.", cleanup_pending: "Finishing the recording."};
    setText("recording-message", systemText(recording?.message) || (language === "en" ? englishStatus[recording?.state || "idle"]
      : recording ? stateLabel(recording.state) : tr("尚未开始示范。", "No demonstration started.")) || stateLabel(recording?.state));
    const shortcut = state?.recording_shortcut;
    const keyLabel = shortcut?.shortcut || "Ctrl+Alt+F8";
    const shortcutHelp = shortcut?.armed
      ? recording?.state === "recording" ? `完成示范后，按 ${keyLabel} 结束录制。`
        : `切到这次要示范的窗口，按 ${keyLabel} 开始录制，再按一次结束。`
      : `点击“准备快捷键”，切到这次要示范的窗口，按 ${keyLabel} 开始录制，再按一次结束。`;
    const shortcutEnglish = shortcut?.armed && recording?.state === "recording" ? `Press ${keyLabel} to stop.` :
      `${shortcut?.armed ? "" : "Arm the shortcut, then "}switch to your app and press ${keyLabel} to start. Press it again to stop.`;
    setText("recording-shortcut-help", tr(shortcutHelp, shortcutEnglish));
    setText("recording-shortcut-status", systemText(tr(shortcut?.message, SHORTCUT_STATUS_EN[shortcut?.message] || shortcut?.message)));
    $("recording-shortcut-status").hidden = !shortcut?.message;
    const eventCount = recording?.event_count ?? 0;
    setText("event-count", tr(`${eventCount} 个操作`, `${eventCount} ${eventCount === 1 ? "action" : "actions"}`));
    setText("draft-title", displayTitle(model.draft) || tr("尚未打开功能", "No recording open"));
    setText("revision-message", systemText(model.state?.revision_message) || tr("历史版本只读；需要修改时请选择最新保存版。", "Historical versions are read-only. Select the latest saved version to edit."));
    $("revision-message").hidden = model.state?.revision_read_only !== true || staleDraft();
    const savedTimeline = timelineSaved();
    $("dirty-badge").hidden = !(model.localDirty || model.draft?.dirty && !savedTimeline);
    setText("save-status", !model.draft ? tr("尚未打开功能", "No draft open") : editConflict() ? tr("这份草稿在别处改过", "Draft changed elsewhere") : model.localDirty ? tr("有待应用的修改", "Changes pending") : savedTimeline ? tr("录制草稿已保存", "Recording draft saved") : model.draft.dirty ? tr("草稿还没保存", "Unsaved draft") : tr("已打开草稿", "Draft open"));
    setText("save-help", editConflict() ? conflictMessage() : model.draft?.timeline_requires_work || model.draft?.steps?.some(item => item.replay_status === "needs_agent")
      ? tr("保存将保留完整操作顺序。仍有步骤需要助手处理，当前流程无法试运行。", "Saving keeps every step. Agent actions must be resolved before a trial run.") : model.localDirty ? tr("选“保存草稿”即可一起保存当前修改。", "Choose Save draft to save your current changes together.") : tr("确认步骤并试运行。通过后就能启用这个版本。", "Review the steps and run a trial. Enable this version after the trial passes."));
  }
  function timelineSaved() {
    return Boolean(model.draft?.timeline_saved_token && model.draft.timeline_saved_token === model.draft.draft_edit_token);
  }
  function replaceOptions(select, items, placeholder, key, label) {
    const previous = select.value;
    empty(select); const option = node("option", placeholder); option.value = ""; select.append(option);
    items.forEach(item => { const option = node("option", label(item)); option.value = key(item); select.append(option); });
    if ([...select.options].some(option => option.value === previous)) select.value = previous;
  }
  let choicesKey = "", learnedRecording = null;
  function renderChoices() {
    const unavailable = model.state?.unavailable_memories || [];
    const timelines = model.state?.working_drafts || [];
    const result = model.state?.learning_result;
    const key = JSON.stringify([model.state?.windows, model.state?.memories, unavailable, timelines, result, model.state?.content_translations, language]);
    if (key === choicesKey) return;
    choicesKey = key;
    $("saved-timelines").hidden = !timelines.length;
    replaceOptions($("timeline-select"), timelines, tr("选择录制草稿", "Choose recording draft"), item => item.draft_id, item => {
      const title = displayTitle(item);
      const time = new Date(item.saved_at_ms).toLocaleString(language, {dateStyle: "short", timeStyle: "short"});
      return `${title} · ${item.step_count} ${tr("步", "steps")} · ${time}`;
    });
    $("catalog-warning").hidden = !unavailable.length;
    setText("catalog-warning", unavailable.length ? tr("以下目录记录不可读，请检查原文件：", "These catalog records cannot be read. Check their original files: ") + unavailable.map(
      item => item.memory_id + (item.revision_sha256 ? " · " + item.revision_sha256.slice(0, 8) : "")).join("、") : "");
    replaceOptions($("window-select"), model.state?.windows || [], tr("选择应用窗口", "Choose an application window"), row => `${row.handle}:${row.process_id}`,
      row => `${row.title || tr("无标题窗口", "Untitled window")}${row.process_name ? ` · ${row.process_name}` : ""}`);
    const memories = model.state?.memories || [];
    const functions = result?.functions || [];
    const order = new Map(functions.map((row, index) => [row.memory_id, index]));
    const count = functions.length;
    const note = count > 1
      ? tr(`这次学到 ${count} 个功能。选择标有“本次”的功能即可查看步骤。`, `Learned ${count} functions. Choose a function marked “This recording” to see its steps.`)
      : result?.status === "live_assistance_required"
        ? tr("本地无法确定如何拆分。已保留示范，工作台未发送画面。可手动编辑，或用另行授权的 GPT Live 客户端分析。", "Local learning could not split these steps. Your recording is intact. The studio sent no images. Edit manually or use a separately authorized GPT Live client.") : "";
    setText("learned-functions", note);
    $("learned-functions").hidden = !note;
    if (count && learnedRecording !== result.recording_id) {
      learnedRecording = result.recording_id;
      for (const row of functions) memoryVersions.set(row.memory_id, row.revision_sha256);
    }
    const choices = count ? [...memories].sort((a, b) =>
      (order.get(a.memory_id) ?? count) - (order.get(b.memory_id) ?? count)) : memories;
    replaceOptions($("memory-select"), choices, tr("选择已有功能", "Choose a saved function"), row => row.memory_id,
      row => (order.has(row.memory_id) ? tr("本次 · ", "This recording · ") : "") + displayTitle(row));
    if (!memories.some(row => row.memory_id === $("memory-select").value)) $("memory-select").value = "";
    renderMemoryVersions();
  }
  function selectedMemoryVersion() {
    const memory = (model.state?.memories || []).find(row => row.memory_id === $("memory-select").value);
    return memory?.revisions.find(row => row.revision_sha256 === $("memory-version").value) || null;
  }
  function renderMemoryVersions() {
    const memory = (model.state?.memories || []).find(row => row.memory_id === $("memory-select").value);
    const revisions = memory?.revisions || [];
    let selected = memoryVersions.get(memory?.memory_id);
    if (selected !== "" && !revisions.some(row => row.revision_sha256 === selected)) {
      selected = revisions.find(row => row.revision_sha256 === row.enabled_revision_sha256)?.revision_sha256
        || revisions.find(row => row.revision_sha256 === row.latest_revision_sha256)?.revision_sha256 || "";
    }
    replaceOptions($("memory-version"), revisions, tr("选择版本", "Choose a version"), row => row.revision_sha256, row => {
      const flags = [];
      if (row.revision_sha256 === row.enabled_revision_sha256) flags.push(tr("正在使用", "In use"));
      if (row.revision_sha256 === row.latest_revision_sha256) flags.push(tr("最新保存", "Latest saved"));
      return `${flags.join(" · ") || tr("历史版本", "Historical version")} · ${stateLabel(row.status)} · ${row.step_count} ${tr("步", "steps")} · ${row.revision_sha256.slice(0, 8)}`;
    });
    $("memory-version").value = selected;
    if (memory && selected) memoryVersions.set(memory.memory_id, selected);
  }
  function renderSteps() {
    const list = $("step-list"), flow = $("flow-list"); empty(list); empty(flow);
    const steps = model.draft?.steps || [];
    $("steps-empty").hidden = steps.length > 0; $("flow-empty").hidden = steps.length > 0;
    steps.forEach((item, index) => {
      const li = node("li"), button = node("button", null, "step-button"); button.type = "button";
      button.setAttribute("aria-current", String(item.step_id === model.selected));
      button.append(node("span", String(index + 1).padStart(2, "0"), "step-number"));
      const description = node("span", null, "step-copy");
      const displayLabel = stepLabel(item);
      description.append(node("strong", displayLabel || tr(`步骤 ${index + 1}`, `Step ${index + 1}`)));
      if (item.observed_action?.kind === "press_key" && item.observed_action.key) description.append(node("small", item.observed_action.key));
      if (item.observed_action?.kind === "text_input") description.append(node("small", tr("复用时提供本次文字", "Supply the text when reusing this step")));
      if (!item.observed_action) description.append(node("small", item.kind === "input_sequence" ? tr("填写本次文字", "Enter text for this run") : item.kind === "click" ? item.click_kind === "double" ? tr("双击操作", "Double-click") : tr("单击操作", "Single click") : tr("示范步骤", "Demonstrated step")));
      const teaching = stepTeaching(item);
      const instruction = displayInstruction(item);
      if (item.teaching || !instruction) description.append(node("span", teaching.label, `badge teaching-badge ${teaching.style}`), node("small", teaching.reason, "teaching-reason"));
      if (instruction) description.append(node("span", tr("复用时由 Agent 核对", "Agent checks when reused"), "badge teaching-badge warning"), node("small", instruction, "teaching-reason"));
      button.append(description); button.addEventListener("click", () => selectStep(item.step_id)); li.append(button); list.append(li);
      const flowItem = node("li"), flowButton = node("button"); flowButton.type = "button";
      flowButton.setAttribute("aria-current", String(item.step_id === model.selected));
      flowButton.dataset.running = String(model.state?.run?.current_step_id === item.step_id
        && !["completed", "failed", "cancelled", "stopped"].includes(model.state.run.status));
      flowButton.append(node("small", tr(`步骤 ${index + 1}`, `Step ${index + 1}`)), node("span", displayLabel));
      flowButton.addEventListener("click", () => selectStep(item.step_id)); flowItem.append(flowButton); flow.append(flowItem);
    });
  }
  function renderTeaching() {
    const steps = model.draft?.steps || [], current = step();
    const observed = steps.filter(item => item.replay_status === "needs_agent").length;
    const suggested = steps.filter(item => item.replay_status !== "needs_agent" && !resultInstruction(item) && item.teaching?.status === "suggested").length;
    const review = steps.filter(item => item.replay_status !== "needs_agent" && !resultInstruction(item) && item.teaching?.status === "needs_review").length;
    const agent = steps.filter(item => resultInstruction(item)).length;
    const saved = steps.filter(item => !resultInstruction(item) && !item.teaching && hasSavedBoxes(item)).length;
    const pending = steps.length - suggested - review - agent - saved - observed;
    setText("teaching-summary", steps.length ? [
      suggested && tr(`${suggested} 步已有建议`, `${suggested} suggested`), review && tr(`${review} 步需核对`, `${review} to review`),
      observed && tr(`${observed} 步已记录，需助手处理`, `${observed} recorded for agent action`),
      agent && tr(`${agent} 步复用时由 Agent 核对`, `${agent} ${agent === 1 ? "agent check" : "agent checks"}`), saved && tr(`${saved} 步已有保存选框`, `${saved} saved ${saved === 1 ? "target" : "targets"}`),
      pending && tr(`${pending} 步待分析`, `${pending} awaiting analysis`)].filter(Boolean).join(" · ") : tr("尚无步骤", "No steps"));
    $("teaching-summary").className = `badge ${review || agent || observed ? "warning" : "neutral"}`;
    const teaching = stepTeaching(current);
    setText("teaching-status", current ? teaching.label : tr("尚未选择步骤", "No step selected"));
    $("teaching-status").className = `badge ${current ? teaching.style : "neutral"}`;
    setText("teaching-reason", current ? teaching.reason : tr("选一个步骤，查看系统识别了什么。", "Select a step to inspect what was identified."));
    const instruction = displayInstruction(current);
    $("teaching-current").hidden = Boolean(instruction && !current.teaching);
    $("agent-result-current").hidden = !instruction;
    setText("agent-result-instruction", instruction || "");
    setText("prepare-recording-help", editConflict() ? conflictMessage()
      : model.localDirty ? tr("补齐前会先应用本地修改；已有手动修正会保留。", "Your local edits are applied first. Existing manual corrections are retained.")
        : allowed("prepare_recording") ? tr("分析旧示范中缺少建议的步骤，保留已有修改。", "Analyze steps missing suggestions in earlier demonstrations and retain existing edits.")
          : steps.length && !pending ? tr("已有步骤可以查看，需要时可调整选框。", "Inspect the recorded steps and adjust their regions as needed.")
          : tr("结束录制后会自动分析截图。", "Screenshots are analyzed after recording stops."));
  }
  function renderForm() {
    const draft = model.draft, current = step();
    $("function-title").value = displayTitle(draft) || "";
    $("function-goal").value = fieldDisplay(draft, "goal") || "";
    renderLines("agent-prepares", "agent_prepares");
    renderLines("business-checklist", "business_checklist");
    $("step-label").value = stepLabel(current) || "";
    $("parameter-name").value = current?.parameter_name || "";
    $("completion-choice").hidden = !draft?.definition;
    $("replace-completion").checked = draft?.replace_completion === true;
  }
  function renderTranslatedFields() {
    for (const [id, field] of [["function-title", "title"], ["function-goal", "goal"], ["agent-prepares", "agent_prepares"], ["business-checklist", "business_checklist"]]) {
      const raw = model.draft?.[field];
      const entries = model.state?.content_translations?.[model.draft?.memory_id];
      if (!generatedField(model.draft, field) && !(field === "title" && legacyGeneratedTitle(model.draft))
          && !(Array.isArray(raw) ? raw : [raw]).some(value => entries && Object.hasOwn(entries, value))) continue;
      const value = field === "title" ? displayTitle(model.draft) : fieldDisplay(model.draft, field);
      if (Array.isArray(value)) renderLines(id, field);
      else $(id).value = value;
    }
    const current = step();
    if (current?.label_generated || (current && Object.hasOwn(model.state?.content_translations?.[model.draft?.memory_id] || {}, current.label))) {
      $("step-label").value = stepLabel(current);
    }
  }
  function renderAutomation() {
    const supported = typeof model.state?.automation?.learning_enabled === "boolean";
    const saving = model.automationPending !== null;
    const enabled = model.automationPending?.learning_enabled ?? (model.state?.automation?.learning_enabled === true);
    $("learning-enabled").checked = enabled;
    $("learning-enabled").disabled = saving || !supported;
    const live = $("live-assistance-enabled");
    live.disabled = saving || !enabled || typeof model.state?.live_assistance_enabled !== "boolean";
    live.checked = enabled && (model.automationPending?.live_assistance_enabled ?? (model.state?.live_assistance_enabled === true));
    setText("learning-status", saving ? tr("正在保存学习设置…", "Saving learning settings…")
      : !supported ? tr("学习设置暂不可用，请刷新。", "Learning settings are unavailable. Refresh to try again.")
        : enabled ? tr("已开启，后续操作将使用此设置。", "Enabled. Subsequent operations will use this setting.")
          : tr("尚未开启。勾选后会保存此设置。", "Off. Selecting this option saves the setting."));
  }
  function renderPermissions() {
    renderAutomation();
    doc.querySelectorAll("[data-action]").forEach(button => {
      const action = button.dataset.action;
      let disabled = model.busy || model.confirming || !allowed(action);
      if (DRAFT_ACTIONS.has(action)) disabled ||= staleDraft();
      if (EDIT_ACTIONS.has(action)) disabled ||= editConflict();
      if (action === "select_window") disabled ||= !$("window-select").value;
      if (action === "open_memory") disabled ||= !selectedMemoryVersion();
      if (action === "open_timeline") disabled ||= !$("timeline-select").value;
      if (action === "preview_step") disabled ||= !step() || step().replay_status === "needs_agent" || model.invalidBox;
      if (action === "begin_retake") disabled ||= !supportsRetake(step()) || model.invalidBox;
      if (action === "confirm_retake") disabled ||= !model.retakeChoice || !model.retakeImagesReady;
      if (action === "arm_recording_shortcut") {
        button.hidden = model.state?.recording_shortcut?.armed === true;
        disabled ||= model.invalidBox;
      }
      if (action === "disarm_recording_shortcut") button.hidden = !model.state?.recording_shortcut?.armed;
      if (action === "list_runtime_sources") disabled ||= !$("runtime-session-select").value;
      if (action === "import_runtime_steps") disabled ||= !model.importSelected.size || !model.state?.runtime_import?.session_id;
      if (["update_draft", "save_draft", "review_draft", "prepare_recording"].includes(action)) disabled ||= !model.draft || model.invalidBox;
      if (["trial", "reuse"].includes(action)) disabled ||= !runSchemaReady();
      if (action === "enable") disabled ||= model.state?.run?.can_enable !== true;
      if (["cancel", "continue"].includes(action)) disabled ||= !model.state?.run?.run_id;
      if (action === "continue") disabled ||= !waitId();
      button.disabled = Boolean(disabled);
    });
    const editable = canEdit(), current = step();
    $("memory-select").disabled = model.busy || model.confirming;
    $("memory-version").disabled = model.busy || model.confirming || !$("memory-select").value;
    setText("retake-step-help", current && !supportsRetake(current)
      ? tr("当前重新示范支持单击和双击。文字输入暂不支持，原步骤及参数会保留。", "Retaking supports single and double clicks. Text input cannot be retaken yet; its original step and parameters are retained.")
      : tr("按原来的方式单击或双击。确认替换后，这一步才会更新。", "Repeat the original single or double click. The step changes only after you confirm its replacement."));
    ["function-title", "function-goal", "agent-prepares", "business-checklist"].forEach(id => { $(id).disabled = !editable; });
    $("step-label").disabled = !editable || !current;
    $("parameter-name").disabled = !editable || current?.kind !== "input_sequence";
    $("parameter-name").required = current?.kind === "input_sequence";
    $("replace-completion").disabled = !editable;
    $("box-fields").disabled = !editable || !selectedFrame();
    const index = model.draft?.steps?.findIndex(row => row.step_id === model.selected) ?? -1;
    $("step-up").disabled = !editable || index <= 0;
    $("step-down").disabled = !editable || index < 0 || index === model.draft.steps.length - 1;
    $("step-remove").disabled = !editable || index < 0;
    $("discard-edits").disabled = !model.localDirty || model.busy || model.confirming;
    $("retake-options").disabled = model.busy || model.confirming || !model.draft?.retake;
    $("runtime-source-options").disabled = model.busy || model.confirming || !allowed("import_runtime_steps") || staleDraft();
    $("runtime-session-select").disabled = model.busy || model.confirming || !allowed("list_runtime_sources") || staleDraft();
    $("close-runtime-import").disabled = model.busy || model.confirming;
    $("cancel-runtime-import").disabled = model.busy || model.confirming;
    doc.querySelectorAll("[data-box]").forEach(button => {
      button.disabled = !current || model.busy || button.dataset.box === "after_bbox" && !current.after;
      button.setAttribute("aria-pressed", String(button.dataset.box === model.box));
    });
    ["zoom-fit", "zoom-actual", "zoom-in", "zoom-out"].forEach(id => { $(id).disabled = !model.image; });
    $("allow-actions").disabled = model.busy;
    $("image-canvas").dataset.editable = String(editable);
    $("run-fields").querySelectorAll("input, select, textarea").forEach(input => {
      input.disabled = model.busy || Boolean(model.state?.run && !runIsSettled(model.state.run));
    });
  }
  function markDirty(currentStep = false) {
    model.localDirty = true;
    if (currentStep && step()) { model.editedSteps.add(model.selected); step().preview = null; }
    renderStatus(); renderTeaching(); renderPermissions();
  }
  function retakeCandidate() {
    return model.draft?.retake?.candidates?.find(row => row.event_id === model.retakeChoice?.event_id
      && row.receipt_sha256 === model.retakeChoice?.receipt_sha256) || null;
  }
  function sourceReason(reason) {
    const code = String(reason || "");
    const explanation = systemText(code);
    if (explanation !== code) return explanation;
    if (code.includes("double_click_unverified") || code.includes("double_click_unproven") || code.includes("double_click_physical_invalid")) return tr("这次点击未能确认是有效双击，请重新示范该步骤。", "This click could not be verified as a double-click. Demonstrate the step again.");
    if (code.includes("awaiting") || code.includes("pending")) return tr("原操作尚未完成，等待原请求结果。", "The original action is unfinished. Wait for its original request result.");
    if (code.includes("input_not_successful") || code.includes("unresolved") || code.includes("rejected")) return tr("原操作未成功完成或输入结果未确认。", "The original action failed or its input result is unconfirmed.");
    if (code.includes("unreadable") || code.includes("missing")) return tr("原回执或前后图缺失、暂不可读。", "The original receipt or before/after images are missing or unreadable.");
    if (code.includes("changed") || code.includes("mismatch")) return tr("原来源、图片或窗口身份已改变。", "The original source, images or window identity have changed.");
    if (code.includes("unsupported")) return tr("这类记录不是当前支持的单击、双击或文字输入步骤。", "This record is not a supported single click, double-click or text input step.");
    return tr("来源证据不完整或不是可导入的操作，请核对原记录。", "The source evidence is incomplete or this action cannot be imported. Check the original record.");
  }
  function sourceTime(row) {
    const value = row.completed_at || row.modified_at;
    if (!value) return tr("时间未记录", "Time not recorded");
    const time = new Date(value);
    return `${row.completed_at ? tr("完成时间", "Completed") : tr("记录更新时间", "Record updated")}：${Number.isNaN(time.getTime()) ? value : time.toLocaleString(language, {hour12: false})}`;
  }
  function renderRuntimeImport() {
    const listing = model.state?.runtime_import || {sessions: [], sources: []};
    const sessionKey = JSON.stringify([listing.sessions || [], language]);
    if (sessionKey !== runtimeSessionKey) {
      runtimeSessionKey = sessionKey;
      replaceOptions($("runtime-session-select"), listing.sessions || [], tr("选择历史会话", "Choose a previous session"), row => row.session_id,
        row => `${row.session_id} · ${row.request_count} ${tr("条记录", "records")} · ${sourceTime(row)}`);
    }
    if (listing.session_id) $("runtime-session-select").value = listing.session_id;
    const key = JSON.stringify([listing.session_id, listing.sources, language]);
    if (key !== runtimeOptionsKey) {
      const oldSession = runtimeOptionsKey === null ? null : JSON.parse(runtimeOptionsKey)[0];
      if (oldSession !== listing.session_id) model.importSelected.clear();
      runtimeOptionsKey = key;
      const rows = listing.sources || [], available = rows.filter(row => row.status === "available"), unavailable = rows.filter(row => row.status !== "available");
      for (const [id, fingerprint] of model.importSelected) {
        if (!available.some(row => row.execution_request_id === id && row.source_fingerprint === fingerprint)) model.importSelected.delete(id);
      }
      empty($("runtime-source-list")); empty($("runtime-unavailable-list"));
      available.forEach((row, index) => {
        const label = node("label", null, "runtime-source-choice"), checkbox = node("input");
        checkbox.type = "checkbox"; checkbox.value = row.execution_request_id;
        checkbox.checked = model.importSelected.get(row.execution_request_id) === row.source_fingerprint;
        const description = node("span", null, "runtime-source-copy");
        const kind = row.kind === "input_sequence" ? tr("填写本次文字", "Enter text for this run") : row.click_kind === "double" ? tr("双击", "Double-click") : tr("单击", "Single click");
        description.append(node("strong", `${index + 1}. ${row.label || tr("已完成操作", "Completed action")}`), node("small", `${kind} · ${sourceTime(row)} · ${row.execution_request_id}`));
        checkbox.addEventListener("change", () => {
          if (model.busy || model.confirming || staleDraft()) return;
          if (checkbox.checked) model.importSelected.set(row.execution_request_id, row.source_fingerprint);
          else model.importSelected.delete(row.execution_request_id);
          renderRuntimeSelection(); renderPermissions();
        });
        label.append(checkbox, description); $("runtime-source-list").append(label);
      });
      if (!available.length) $("runtime-source-list").append(node("p", listing.session_id ? tr("本会话没有可用步骤，可展开下方记录查看原因。", "This session has no available steps. Expand the records below to see why.") : tr("请选择一个历史会话。", "Choose a previous session."), "muted small-text"));
      unavailable.forEach(row => {
        const item = node("div", null, "runtime-source-unavailable");
        item.append(node("strong", row.execution_request_id), node("span", sourceReason(row.reason)), node("span", sourceTime(row)));
        $("runtime-unavailable-list").append(item);
      });
      $("runtime-unavailable").hidden = unavailable.length === 0;
      setText("runtime-unavailable-summary", tr(`查看 ${unavailable.length} 条不可用记录及原因`, `Show ${unavailable.length} unavailable records and reasons`));
      setText("runtime-source-summary", listing.session_id ? tr(`${available.length} 个可用步骤 · ${unavailable.length} 条不可用记录`, `${available.length} available steps · ${unavailable.length} unavailable records`)
        : listing.sessions?.length ? tr("请选择会话，再读取来源。", "Choose a session to read its source records.") : tr("当前数据目录尚无历史运行会话。", "This data directory has no previous run sessions."));
    }
    renderRuntimeSelection();
  }
  function renderRuntimeSelection() {
    setText("runtime-selection-count", model.importSelected.size ? tr(`已勾选 ${model.importSelected.size} 步。按列表显示顺序导入后，请核对并调整执行顺序。`, `${model.importSelected.size} steps selected. They will be imported in list order; check and adjust their execution order afterward.`) : tr("尚未勾选步骤；不会自动选中任何操作。", "No steps selected. Actions are never selected automatically."));
  }
  function renderRetake() {
    const retake = model.draft?.retake;
    $("retake-panel").hidden = !retake;
    const original = model.draft?.steps?.find(row => row.step_id === retake?.step_id);
    setText("retake-heading", original ? tr(`重新示范：${stepLabel(original)}`, `Retake: ${stepLabel(original)}`) : tr("重新示范一步", "Retake a step"));
    setText("retake-message", systemText(retake?.message) || tr("原步骤仍保留，请结束示范后选择一项成功记录。", "The original step is retained. Stop demonstrating, then choose a successful record."));
    setText("retake-skipped", retake?.skipped_count ? tr(`${retake.skipped_count} 项记录不完整或原图不可用，未列为候选。输入未知时请核对原会话，不要重发。`, `${retake.skipped_count} records are incomplete or lack original images and are not candidates. If input results are unknown, inspect the original session without resending.`) : "");
    const key = JSON.stringify([retake?.retake_id, retake?.candidates, language]);
    if (key !== retakeOptionsKey) {
      retakeOptionsKey = key;
      if (!retakeCandidate()) model.retakeChoice = null;
      empty($("retake-candidates"));
      (retake?.candidates || []).forEach((candidate, index) => {
        const label = node("label", null, "retake-choice"), radio = node("input");
        radio.type = "radio"; radio.name = "retake-candidate"; radio.value = candidate.event_id;
        radio.checked = candidate.event_id === model.retakeChoice?.event_id && candidate.receipt_sha256 === model.retakeChoice?.receipt_sha256;
        radio.addEventListener("change", () => {
          if (!radio.checked || model.busy || model.confirming) return;
          model.retakeChoice = {event_id: candidate.event_id, receipt_sha256: candidate.receipt_sha256};
          renderRetake(); renderPermissions();
        });
        label.append(radio, node("span", tr(`成功记录 ${index + 1} · ${candidate.click_kind === "double" ? "双击" : "单击"} · 查看前后图`, `Successful record ${index + 1} · ${candidate.click_kind === "double" ? "Double-click" : "Single click"} · Inspect before/after images`)));
        $("retake-candidates").append(label);
      });
      if (retake && !retake.candidates?.length) $("retake-candidates").append(node("p", tr("本轮尚无完整候选。请只示范需要替换的操作，再结束示范。", "There is no complete candidate yet. Demonstrate only the action to replace, then stop recording."), "muted small-text"));
    }
    loadRetakeImages();
  }
  async function loadRetakeImages() {
    const candidate = retakeCandidate(), key = candidate ? JSON.stringify([model.draft.retake.retake_id, candidate]) : null;
    if (key === model.retakeImageKey) return;
    model.retakeImageKey = key; model.retakeImagesReady = false;
    const generation = ++retakeImageGeneration;
    retakeObjectURLs.forEach(url => URL.revokeObjectURL(url)); retakeObjectURLs = [];
    $("retake-comparison").hidden = true;
    setText("retake-image-status", candidate ? tr("正在读取所选候选的原始前后图…", "Loading the selected candidate's original before/after images…") : tr("不会默认选择第一项；选择候选后可核对前后图。", "No candidate is selected automatically. Select one to inspect its before/after images."));
    if (!candidate) return;
    const objectURLs = [];
    try {
      for (const role of ["before", "after"]) {
        const frame = candidate[role];
        if (!frame?.url || new URL(frame.url, window.location.href).origin !== window.location.origin) throw new Error(tr("候选原图不可用，请保留原步骤。", "The candidate's original images are unavailable. Keep the original step."));
        const blob = await queue(async () => {
          const response = await fetch(frame.url, {credentials: "same-origin", cache: "no-store", headers: {"X-Studio-Token": token}});
          if (!response.ok) throw new Error(tr("候选原图读取失败，原步骤未替换。", "The candidate's images could not be read. The original step was not replaced."));
          return response.blob();
        });
        if (generation !== retakeImageGeneration) return;
        const url = URL.createObjectURL(blob); objectURLs.push(url);
        const image = new Image();
        await new Promise((resolve, reject) => { image.onload = resolve; image.onerror = () => reject(new Error(tr("候选原图无法解码。", "The candidate's original image could not be decoded."))); image.src = url; });
        if (image.naturalWidth !== frame.width || image.naturalHeight !== frame.height) throw new Error(tr("候选原图尺寸已改变，原步骤未替换。", "The candidate's image dimensions changed. The original step was not replaced."));
        if (generation !== retakeImageGeneration) return;
        $("retake-" + role).src = url;
      }
      retakeObjectURLs = objectURLs.splice(0);
      $("retake-comparison").hidden = false; model.retakeImagesReady = true;
      setText("retake-image-status", tr("请核对这项记录确实是要替换的一步。确认后需重新框选、审核和试运行。", "Check that this is the step you want to replace. After confirming, select its regions again, review it and run a trial."));
    } catch (error) {
      if (generation === retakeImageGeneration) setText("retake-image-status", error.message);
    } finally {
      objectURLs.forEach(url => URL.revokeObjectURL(url)); renderPermissions();
    }
  }
  function selectStep(id) {
    if (model.drag) return;
    model.selected = id;
    if (model.box === "after_bbox" && !step()?.after) model.box = "target_bbox";
    model.invalidBox = false; setText("box-error", "");
    renderSteps(); renderTeaching(); renderForm(); renderBoxFields(); renderPreview(); renderPermissions(); loadFrame();
  }
  function moveStep(direction) {
    if (!canEdit()) return;
    const steps = model.draft.steps, index = steps.findIndex(row => row.step_id === model.selected), target = index + direction;
    if (index < 0 || target < 0 || target >= steps.length) return;
    [steps[index], steps[target]] = [steps[target], steps[index]];
    markDirty(); renderSteps();
    setText("request-status", tr("顺序已调整。保存时会核对最后一步的完成条件。", "The order was changed. The final step's completion condition is checked when saving."));
  }
  function renderBoxFields() {
    setText("box-legend", `${boxLabel(model.box)} · ${tr("原图像素", "Original image pixels")}`);
    // Polling may not overwrite a coordinate being typed or an in-progress drag.
    if (model.drag || model.invalidBox || ["box-x", "box-y", "box-w", "box-h"].includes(doc.activeElement?.id)) return;
    const box = step()?.boxes?.[model.box];
    ["box-x", "box-y", "box-w", "box-h"].forEach((id, index) => { $(id).value = box?.[index] ?? ""; });
  }
  function commitBox(box) {
    if (!canEdit() || !step()) return;
    step().boxes ||= {}; step().boxes[model.box] = box;
    model.invalidBox = false; setText("box-error", ""); markDirty(true);
    renderBoxFields(); renderPreview(); draw();
  }
  function renderPreview() {
    const target = $("preview-result"); empty(target);
    const preview = step()?.preview;
    const result = preview?.target_resolution || preview?.preview?.target_resolution || preview?.resolution || preview;
    let label = tr("尚未预览", "Not previewed"), message = tr("预览只检查示范截图。选“试运行”才会操作当前窗口。", "Preview checks only the demonstrated screenshots. Choose Trial run to operate the current window."), style = "neutral";
    if (preview) {
      if (result?.status === "matched") { label = tr("在示范截图中找到了目标", "Target found in the demonstrated image"); style = "success"; message = tr("可以试运行，检查它在当前窗口是否也能找到。", "Run a trial to check whether the target can also be found in the current window."); }
      else if (result?.status === "ambiguous") { label = tr("存在多个候选", "Multiple candidates found"); style = "warning"; message = tr("请选择更有区分度的目标或定位参照，再预览。", "Choose a more distinctive target or anchor, then preview again."); }
      else if (["miss", "not_found"].includes(result?.status)) { label = tr("未找到匹配", "No match found"); style = "warning"; message = tr("当前区域未能匹配原图，请调整框选。", "The selected regions did not match the original image. Adjust them."); }
      else if (result?.status === "unavailable") { label = tr("无法预览", "Preview unavailable"); style = "warning"; message = tr("这条记录缺少检查目标和参照所需的信息。请检查截图，必要时重新示范。", "This record lacks the information needed to check the target and anchor. Inspect its images or demonstrate the step again."); }
      else if (result?.status === "invalid") { label = tr("区域组合未通过", "Region combination failed"); style = "failure"; message = tr("请检查目标与定位参照是否不同，并确认它们来自正确的原图。", "Check that the target and anchor differ and come from the correct original image."); }
      else { label = tr("已返回预览结果", "Preview result received"); message = systemText(preview.message) || tr("请检查原图与所选区域；预览不代表实机已通过。", "Inspect the original image and selected regions. A preview does not verify the live application."); }
      const after = preview?.results?.after || preview?.preview?.results?.after;
      if (after && after.matched === false) { label = tr("完成区域未通过", "Completion region failed"); style = "warning"; message = tr("请调整后图中的稳定完成区域，再预览。", "Select a stable completion region in the after image, then preview again."); }
    }
    target.append(node("span", label, `badge ${style}`), node("p", message));
  }
  async function loadFrame() {
    const frame = selectedFrame(), key = frame ? `${model.selected}:${frame.url}:${frame.width}:${frame.height}` : null;
    const help = {target_bbox: tr("蓝框应圈住要点的按钮或菜单。需要修正时，在截图上重新拖框，或用方向键微调。", "Place the blue region around the button or menu to click. Drag a new region on the screenshot or adjust it with the arrow keys."),
      anchor_bbox: tr("圈出按钮附近固定不变的标记，例如工具栏标题。它能帮助助手下次找到同一个按钮。", "Select a fixed landmark near the button, such as a toolbar heading. It helps the Agent find the same button next time."),
      after_bbox: tr("在操作后的截图里，圈出能说明这一步完成的标记，例如刚展开的菜单。每次会变的数据交给助手检查。", "In the after image, select a sign that this step completed, such as an opened menu. Let the Agent check data that changes each time.")};
    setText("image-help", help[model.box]);
    if (key !== null && key === model.imageKey) {
      if (model.image) setText("image-size", `${model.box === "after_bbox" ? tr("操作后图", "After image") : tr("操作前图", "Before image")} · ${frame.width} × ${frame.height}`);
      draw(); return;
    }
    model.imageKey = key; model.image = null; const generation = ++model.imageGeneration;
    $("image-canvas").hidden = true; $("image-empty").hidden = false;
    setText("image-size", ""); renderPermissions();
    if (!frame?.url) {
      $("image-empty").querySelector("h3").textContent = step() ? tr("此步骤的原图暂不可用", "This step's original image is unavailable") : tr("还没有选中步骤", "No step selected");
      $("image-empty").querySelector("p").textContent = step() ? tr("请保留原步骤，检查示范是否完整。", "Keep the original step and check whether the demonstration is complete.") : tr("选择左侧任一步骤，查看点击前后的画面。", "Select a step on the left to inspect its before/after images.");
      return;
    }
    $("image-empty").querySelector("h3").textContent = tr("正在读取原图…", "Loading original image…");
    $("image-empty").querySelector("p").textContent = tr("正在打开这一步录制的截图。", "Opening this step's recorded screenshot.");
    try {
      if (new URL(frame.url, window.location.href).origin !== window.location.origin) throw new Error(tr("原图必须来自当前学习服务。", "The original image must come from this learning service."));
      const blob = await queue(async () => {
        const response = await fetch(frame.url, {credentials: "same-origin", cache: "no-store", headers: {"X-Studio-Token": token}});
        if (!response.ok) throw new Error(tr("原图读取失败，请检查步骤来源。", "The original image could not be read. Check the step's source."));
        return response.blob();
      });
      if (generation !== model.imageGeneration) return;
      const objectURL = URL.createObjectURL(blob), image = new Image();
      try {
        await new Promise((resolve, reject) => { image.onload = resolve; image.onerror = () => reject(new Error(tr("原图无法解码。", "The original image could not be decoded."))); image.src = objectURL; });
      } finally { URL.revokeObjectURL(objectURL); }
      if (generation !== model.imageGeneration) return;
      if (image.naturalWidth !== frame.width || image.naturalHeight !== frame.height) throw new Error(tr("原图尺寸与步骤记录不一致，已停止框选。", "The image dimensions differ from the step record. Region editing has stopped."));
      model.image = image; model.zoom = "fit";
      const canvas = $("image-canvas"); canvas.width = frame.width; canvas.height = frame.height;
      canvas.hidden = false; $("image-empty").hidden = true;
      setText("image-size", `${model.box === "after_bbox" ? tr("操作后图", "After image") : tr("操作前图", "Before image")} · ${frame.width} × ${frame.height}`);
      draw(); renderPermissions();
    } catch (error) {
      if (generation !== model.imageGeneration) return;
      model.imageKey = null;
      $("image-empty").querySelector("h3").textContent = tr("原图读取未完成", "Original image could not be loaded");
      $("image-empty").querySelector("p").textContent = error.message;
      setError(error);
    }
  }
  function draw() {
    if (!model.image) return;
    const canvas = $("image-canvas"), frame = selectedFrame(); if (!frame) return;
    const width = $("canvas-scroll").clientWidth - 34;
    const scale = model.zoom === "fit" ? Math.min(1, Math.max(.05, width / frame.width)) : model.zoom;
    canvas.style.width = `${frame.width * scale}px`; canvas.style.height = `${frame.height * scale}px`;
    const context = canvas.getContext("2d"); context.clearRect(0, 0, canvas.width, canvas.height); context.drawImage(model.image, 0, 0);
    const keys = model.box === "after_bbox" ? ["after_bbox"] : ["target_bbox", "anchor_bbox"];
    const labels = [];
    keys.forEach(key => {
      const box = model.drag?.box && key === model.box ? model.drag.box : step()?.boxes?.[key];
      if (!validBox(box, frame.width, frame.height)) return;
      const [x, y, w, h] = box; context.strokeStyle = COLORS[key]; context.fillStyle = `${COLORS[key]}18`;
      context.lineWidth = (key === model.box ? 2.5 : 1.5) / scale;
      context.fillRect(x, y, w, h); context.strokeRect(x, y, w, h);
      context.font = `${12 / scale}px "Segoe UI", "Microsoft YaHei", sans-serif`;
      const label = boxLabel(key), padding = 4 / scale, textWidth = context.measureText(label).width + padding * 2;
      const height = 21 / scale, gap = 2 / scale;
      const left = clamp(x, 0, Math.max(0, frame.width - textWidth));
      const positions = [y - height - gap, y + h + gap, ...labels.flatMap(other =>
        [other.top + height + gap, other.top - height - gap])];
      const top = positions.map(pos => clamp(pos, 0, Math.max(0, frame.height - height))).find(pos =>
        labels.every(other => left >= other.left + other.width || left + textWidth <= other.left ||
          pos >= other.top + height || pos + height <= other.top)) ?? 0;
      labels.push({key, label, left, top, width: textWidth});
    });
    for (const {key, label, left, top, width} of labels) {
      context.fillStyle = COLORS[key]; context.fillRect(left, top, width, 21 / scale);
      context.fillStyle = "#fff"; context.fillText(label, left + 4 / scale, top + 15 / scale);
    }
  }
  function runSchemaReady() {
    return Array.isArray(model.state?.run_fields?.inputs) && Array.isArray(model.state?.run_fields?.prepared_context);
  }
  const fieldLabel = (spec, group) => group === "prepared_context" && (spec.label_generated && spec.label_key === "preparation_summary"
      || !Object.hasOwn(spec, "label_generated") && !Object.hasOwn(spec, "label_key")
        && spec.name === "preparation_summary" && spec.label === "本次准备说明")
    ? tr("本次准备说明", "Preparation for this run") : spec.label || spec.name;
  function renderRunFields() {
    const fields = model.state?.run_fields, key = JSON.stringify([model.draft?.draft_id, fields, language]);
    if (key === model.runFieldsKey) return;
    model.runFieldsKey = key; const target = $("run-fields"); empty(target);
    if (!runSchemaReady()) { target.append(node("p", tr("打开并保存功能后，在这里填写本次参数和准备说明。", "Open and save a function to enter this run's parameters and preparation details here."), "muted small-text")); return; }
    for (const [group, title] of [["inputs", tr("这次使用的数据", "Data for this run")], ["prepared_context", tr("运行前准备", "Preparation before running")]]) {
      const specs = fields[group]; if (!specs.length) continue;
      const fieldset = node("fieldset", null, "run-fieldset"); fieldset.append(node("legend", title));
      specs.forEach((spec, index) => {
        const id = `run-${group}-${index}`, label = node("label", `${fieldLabel(spec, group)}${spec.required ? tr("（必填）", " (required)") : ""}`); label.htmlFor = id;
        const multiline = group === "inputs" && spec.type === "string";
        const input = node(spec.type === "boolean" ? "select" : multiline ? "textarea" : "input");
        input.id = id; input.required = spec.required === true;
        if (spec.type === "boolean") {
          for (const [value, text] of [["", tr("请选择", "Choose an option")], ["true", tr("是", "Yes")], ["false", tr("否", "No")]]) { const option = node("option", text); option.value = value; input.append(option); }
        } else if (multiline) input.rows = 4;
        else { input.type = "text"; if (spec.type === "integer") { input.inputMode = "numeric"; input.pattern = "-?[0-9]+"; } }
        input.value = model.runValues[group][spec.name] ?? "";
        input.addEventListener("input", () => { model.runValues[group][spec.name] = input.value; });
        label.append(input); fieldset.append(label);
      });
      target.append(fieldset);
    }
  }
  function renderRun() {
    const run = model.state?.run;
    setText("run-badge", run ? stateLabel(run.status) : tr("尚未运行", "Not run yet"));
    $("run-badge").className = `badge ${run?.status === "completed" ? "success" : ["failed", "result_unknown"].includes(run?.status) ? "warning" : "neutral"}`;
    const current = model.draft?.steps?.find(item => item.step_id === run?.current_step_id);
    setText("run-message", memoryDiagnosticMessage(run, language) || systemText(run?.message) || (run?.wait_reason ? tr("原运行正在等待处理。请让助手核对这一步的截图，再继续本次运行。", "The original run is waiting. Ask the Agent to check this step's screenshots before continuing the run.")
      : current && !["completed", "failed", "cancelled", "stopped"].includes(run.status) ? tr(`当前步骤：${stepLabel(current)}`, `Current step: ${stepLabel(current)}`)
      : tr("保存草稿，确认步骤，然后在所选窗口试运行。", "Save the draft, review its steps, then run a trial in the selected window.")));
    empty($("run-history"));
    for (const row of Array.isArray(run?.history) ? run.history : []) {
      const recordedStep = model.draft?.steps?.find(step => step.step_id === row.step_id);
      const item = node("li"), label = stepLabel(recordedStep) || row.label || row.step_id || tr("步骤", "Step");
      item.append(node("strong", label));
      const result = (RESULT_LABELS[row.verdict] && resultLabel(row.verdict)) || (STATE_LABELS[row.status] && stateLabel(row.status)) || tr("结果未报告", "Result not reported");
      const fact = row.original_input_status ? (RESULT_LABELS[row.original_input_status] && resultLabel(row.original_input_status)) || tr("输入事实待核对", "Input facts need review")
        : row.action_executed === true ? tr("已执行", "Executed") : row.action_executed === false ? tr("未执行", "Not executed") : tr("输入事实未报告", "Input facts not reported");
      item.append(node("span", `${result} · ${fact}`)); $("run-history").append(item);
    }
  }
  function renderFunctionResult() {
    const reported = model.state?.function_result;
    const result = reported && (!model.state?.run?.run_id || reported.run_id === model.state.run.run_id) ? reported : null;
    $("function-result-panel").hidden = !result;
    for (const id of ["function-handoff-flow", "function-result-checklist", "function-result-prepared", "function-next-choices", "function-decision-history"]) empty($(id));
    if (!result) {
      setText("function-result-title", ""); setText("function-evidence-status", "");
      loadFunctionEvidence(null); return;
    }
    const completed = result.fixed_ui_sequence_completed === true;
    const title = result.title_generated === true && result.title_key === "run_function"
      ? tr("本轮固定功能", "Function for this run") : contentText(result.memory_id, result.title) || tr("本轮固定功能", "Function for this run");
    setText("function-result-title", title);
    setText("function-result-identity", tr(`运行：${result.run_id} · 功能：${result.memory_id} · 版本：${String(result.revision_sha256).slice(0, 12)}`, `Run: ${result.run_id} · Function: ${result.memory_id} · Version: ${String(result.revision_sha256).slice(0, 12)}`));
    const sameDefinition = model.draft?.memory_id === result.memory_id && model.draft?.revision_sha256 === result.revision_sha256;
    setText("function-result-context", !sameDefinition ? tr("以下证据与核验清单属于本轮运行，与当前编辑内容分开展示。", "This evidence and checklist belong to this run and are shown separately from your current edits.")
      : model.localDirty || model.draft?.dirty ? tr("以下来自本轮已保存修订，当前草稿修改未包含在该结果中。", "These results come from the saved revision used for this run. Current draft edits are not included.") : tr("以下显示本轮运行冻结的结果与核验清单。", "These are the frozen results and checklist for this run."));
    setText("function-result-badge", completed ? tr("固定流程完成", "Fixed sequence complete") : tr("固定流程尚未确认完成", "Fixed sequence not yet confirmed complete"));
    $("function-result-badge").className = `badge ${completed ? "success" : "warning"}`;
    const sourceStatus = ({completed: tr("运行已结束", "Run ended"), verification_required: tr("等待核验", "Awaiting verification"), not_completed: tr("未完成", "Incomplete")})[result.status] || (STATE_LABELS[result.status] && stateLabel(result.status)) || tr("结果待确认", "Result needs confirmation");
    setText("function-result-message", completed ? tr("操作步骤已完成。助手还需要检查结果是否符合这次任务。", "The steps are complete. The Agent still needs to check that the results meet this task's requirements.")
      : tr(`目前${sourceStatus}。请让助手先检查此轮操作记录。`, `Current status: ${sourceStatus}. Ask the Agent to inspect this run first.`));
    const labels = {next: tr("准备下一功能", "Prepare next function"), wait: tr("等待核验", "Awaiting verification"), stop: tr("结束交接", "End handoff")};
    let handoff = result.handoff, error = result.handoff_error;
    if (error) handoff = null;
    if (handoff && handoff.source_run_id !== result.run_id) { handoff = null; error = tr("交接记录与本轮运行不匹配，请由原 Agent 核对。", "The handoff record does not match this run. Ask the original Agent to check it."); }
    const decisions = handoff?.decision_history || [], lastDecision = decisions[decisions.length - 1];
    if (completed && decisions.length) setText("function-result-message", tr("步骤已完成。助手检查了什么、决定怎么继续，见下方判断记录。", "The steps are complete. See the decision history below for the Agent's checks and next steps."));
    const agentStatus = error ? tr("交接状态不可读", "Handoff status unreadable") : lastDecision
      ? ({next_ready: tr("下一步已准备，尚未执行", "Next step prepared, not executed"), wait: tr("原 Agent 决定等待", "Original Agent chose to wait"), stopped: tr("原 Agent 已结束交接", "Original Agent ended the handoff")})[lastDecision.status] || tr("查看原 Agent 判断记录", "See the original Agent's decisions")
      : completed ? tr("待原 Agent 核验", "Awaiting original Agent verification") : tr("等待原结果明确", "Awaiting the original result");
    for (const [kind, heading, detail, className] of [[tr("固定功能", "Fixed function"), title, completed ? tr("固定界面步骤已完成", "Fixed UI steps complete") : tr("原运行结果尚未完成", "Original run is incomplete"), ""],
        [tr("原 Agent 判断", "Original Agent decision"), agentStatus, tr("业务核验与下一功能选择", "Business verification and next function"), " agent-node"]]) {
      const li = node("li"), card = node("div", null, "function-flow-node" + className);
      card.append(node("small", kind), node("strong", heading), node("span", detail)); li.append(card); $("function-handoff-flow").append(li);
    }
    const checklist = Array.isArray(result.checklist) ? result.checklist : [];
    checklist.forEach(text => $("function-result-checklist").append(node("li", contentText(result.memory_id, text))));
    if (!checklist.length) $("function-result-checklist").append(node("li", tr("本轮未提供核验清单，请由原 Agent 查看原记录。", "No checklist was provided for this run. Ask the original Agent to inspect the record.")));
    const context = result.prepared_context || {};
    Object.entries(context).forEach(([name, value]) => {
      const text = typeof value === "boolean" ? value ? tr("是", "Yes") : tr("否", "No") : value == null ? tr("未提供", "Not provided") : String(value);
      $("function-result-prepared").append(node("dt", name === "preparation_summary" ? tr("运行前准备", "Preparation before running") : name), node("dd", text));
    });
    if (!Object.keys(context).length) $("function-result-prepared").append(node("dd", tr("本轮未提供准备说明。", "No preparation details were provided for this run.")));
    setText("function-agent-message", agentStatus);
    setText("function-handoff-error", systemText(error) || ""); $("function-handoff-error").hidden = !error;
    setText("function-allowed-decisions", handoff ? tr(`原 Agent 当前可记录：${(handoff.allowed_decisions || []).map(value => labels[value] || "查看原交接合同").join("、") || "暂无允许判断"}。`, `The original Agent can record: ${(handoff.allowed_decisions || []).map(value => labels[value] || "See the original handoff contract").join(", ") || "No decisions currently allowed"}.`) : tr("尚无本轮 Agent 判断记录。", "No Agent decisions recorded for this run yet."));
    const choices = handoff?.choices || [];
    $("function-choices-heading").hidden = choices.length === 0;
    choices.forEach(choice => {
      const available = choice.status === "available" ? tr("当前可用", "Available now") : choice.status === "unavailable" ? tr(`暂不可用：${systemText(choice.reason) || "请原 Agent 核对原修订"}`, `Unavailable: ${systemText(choice.reason) || "Ask the original Agent to check the original revision"}`) : tr("状态未报告", "Status not reported");
      const choiceTitle = displayTitle(choice) || choice.memory_id;
      $("function-next-choices").append(node("li", tr(`${choiceTitle} · 版本 ${String(choice.revision_sha256).slice(0, 12)} · 候选 ${choice.choice_id} · ${available}`, `${choiceTitle} · Version ${String(choice.revision_sha256).slice(0, 12)} · Candidate ${choice.choice_id} · ${available}`)));
    });
    decisions.forEach(decision => {
      const li = node("li");
      const state = ({next_ready: tr("下一步已准备，尚未执行", "Next step prepared, not executed"), wait: tr("等待", "Waiting"), stopped: tr("已结束交接", "Handoff ended")})[decision.status] || tr("已记录判断", "Decision recorded");
      li.append(node("strong", `${labels[decision.decision] || tr("原 Agent 判断", "Original Agent decision")} · ${state}`), node("p", decision.reason || tr("原记录未提供原因。", "No reason was provided in the original record.")));
      if (decision.next_request_id) li.append(node("small", tr(`下一步准备标识：${decision.next_request_id}`, `Next preparation ID: ${decision.next_request_id}`)));
      $("function-decision-history").append(li);
    });
    loadFunctionEvidence(result);
  }
  async function loadFunctionEvidence(result) {
    const frame = result?.evidence_status === "available" ? result.after : null;
    const key = result ? JSON.stringify([result.run_id, result.memory_id, result.revision_sha256, result.evidence_status, frame]) : null;
    if (key === functionImageKey) return;
    functionImageKey = key; const generation = ++functionImageGeneration;
    $("function-after-figure").hidden = true; $("function-after-image").removeAttribute("src");
    if (functionObjectURL) { URL.revokeObjectURL(functionObjectURL); functionObjectURL = null; }
    if (!result) return;
    setText("function-evidence-status", systemText(result.evidence_message) || (frame ? tr("正在读取本轮原后图…", "Loading this run's original after image…") : tr("本轮原后图不可用，请由原 Agent 核对原记录。", "This run's original after image is unavailable. Ask the original Agent to inspect the record.")));
    if (!frame) return;
    let objectURL;
    try {
      if (!frame.url || new URL(frame.url, window.location.href).origin !== window.location.origin
          || !Number.isInteger(frame.width) || frame.width <= 0 || !Number.isInteger(frame.height) || frame.height <= 0) throw new Error(tr("本轮原后图来源或尺寸不可用。", "The source or dimensions of this run's original after image are unavailable."));
      const blob = await queue(async () => {
        const response = await fetch(frame.url, {credentials: "same-origin", cache: "no-store", headers: {"X-Studio-Token": token}});
        if (!response.ok) throw new Error(tr("本轮原后图不可读或已改变，请由原 Agent 核对原证据。", "This run's original after image is unreadable or changed. Ask the original Agent to check the evidence."));
        return response.blob();
      });
      if (generation !== functionImageGeneration) return;
      objectURL = URL.createObjectURL(blob); const image = new Image();
      await new Promise((resolve, reject) => { image.onload = resolve; image.onerror = () => reject(new Error(tr("本轮原后图无法解码。", "This run's original after image could not be decoded."))); image.src = objectURL; });
      if (generation !== functionImageGeneration) return;
      if (image.naturalWidth !== frame.width || image.naturalHeight !== frame.height) throw new Error(tr("本轮原后图尺寸与原证据不一致。", "The dimensions of this run's after image differ from the original evidence."));
      $("function-after-image").src = objectURL; functionObjectURL = objectURL; objectURL = null;
      $("function-after-figure").hidden = false;
      setText("function-evidence-status", systemText(result.evidence_message) || tr("已读取本轮原始后图，业务结果仍待原 Agent 核验。", "This run's original after image is loaded. Business results still need the original Agent's verification."));
    } catch (error) {
      if (generation === functionImageGeneration) {
        functionImageKey = null; $("function-after-image").removeAttribute("src"); $("function-after-figure").hidden = true;
        setText("function-evidence-status", error.message);
      }
    } finally { if (objectURL) URL.revokeObjectURL(objectURL); }
  }
  doc.querySelectorAll("[data-action]").forEach(button => button.addEventListener("click", async () => {
    const action = button.dataset.action;
    if (model.busy || model.confirming || !allowed(action)) return;
    if (action === "new_draft") {
      const binding = currentDraftBinding();
      if ((model.localDirty || model.draft?.dirty && !timelineSaved()) && !await confirmDiscard(tr("当前草稿还没保存。放弃这些修改并新建功能吗？", "This draft has unsaved changes. Discard them and create a new function?"), tr("放弃并新建", "Discard and create"))) return;
      if (!sameDraft(binding)) { setError(tr("当前草稿已改变，本地修改已保留。请刷新后重新确认。", "The draft changed. Your local edits are retained. Refresh and confirm again.")); return; }
      newDraftBinding = binding;
      $("new-draft-dialog").showModal(); $("new-title").focus(); return;
    }
    if (action === "list_runtime_sessions") {
      model.importSelected.clear(); runtimeOptionsKey = null;
      const binding = currentDraftBinding();
      await act(action);
      if (sameDraft(binding) && !model.error) { $("runtime-import-dialog").showModal(); $("runtime-session-select").focus(); }
      return;
    }
    let values = {};
    if (action === "connect") values.allow_actions = $("allow-actions").checked;
    if (["start_recording", "arm_recording_shortcut"].includes(action)) values.click_kind = "auto";
    if (action === "resume_recording") values.click_kind = model.draft?.retake?.click_kind || model.state.recording.click_kind || "single";
    if (action === "select_window") {
      const [handle, process_id] = $("window-select").value.split(":").map(Number); values = {handle, process_id};
    }
    if (action === "open_memory" || action === "open_timeline") {
      if (action === "open_timeline") {
        values = {timeline_id: $("timeline-select").value};
        if (!values.timeline_id) return;
      } else {
        const revision = selectedMemoryVersion();
        if (!revision) { setError(tr("请选择功能和具体版本。", "Choose a function and a specific version.")); return; }
        values = {memory_id: revision.memory_id, revision_sha256: revision.revision_sha256};
      }
      const binding = currentDraftBinding();
      if ((model.localDirty || model.draft?.dirty && !timelineSaved()) && !await confirmDiscard(tr("当前草稿还没保存。放弃这些修改并打开所选功能吗？", "This draft has unsaved changes. Discard them and open the selected function?"), tr("放弃并打开", "Discard and open"))) return;
      if (!sameDraft(binding)) { setError(tr("当前草稿已改变，本地修改已保留。请刷新后重新确认。", "The draft changed. Your local edits are retained. Refresh and confirm again.")); return; }
      values.previous_draft = binding;
    }
    if (action === "preview_step") {
      if (!step()) return;
      values = {draft_id: model.draft.draft_id, step_id: model.selected, boxes: copy(step().boxes)};
    }
    if (action === "begin_retake") {
      if (!supportsRetake(step())) return;
      values.step_id = model.selected;
    }
    if (action === "list_runtime_sources") values.session_id = $("runtime-session-select").value;
    if (action === "import_runtime_steps") {
      const binding = currentDraftBinding(), session_id = model.state?.runtime_import?.session_id;
      if (!session_id || !model.importSelected.size) return;
      values = {session_id, sources: [...model.importSelected].map(([execution_request_id, source_fingerprint]) => ({execution_request_id, source_fingerprint}))};
      if (!await confirmDiscard(tr(`将所选 ${values.sources.length} 步按列表显示顺序加入草稿。不会操作应用；导入后需要框选、审核和试运行。`, `Add the ${values.sources.length} selected steps to the draft in list order. This does not operate the application. Select regions, review the steps and run a trial after importing.`), tr("确认导入所选步骤", "Import selected steps"), tr("导入已完成操作？", "Import completed actions?"), tr("返回继续选择", "Back to selection"))) return;
      if (!sameDraft(binding) || session_id !== model.state?.runtime_import?.session_id) { setError(tr("草稿或来源列表已改变，请重新选择。", "The draft or source list changed. Select the steps again.")); return; }
      await act(action, values);
      if (!model.error && model.draft?.draft_id !== binding.draft_id) $("runtime-import-dialog").close();
      return;
    }
    if (["confirm_retake", "cancel_retake"].includes(action)) {
      const retake = model.draft?.retake, binding = currentDraftBinding(), chosen = retakeCandidate();
      if (!retake || action === "confirm_retake" && (!chosen || !model.retakeImagesReady)) return;
      values = {retake_id: retake.retake_id, step_id: retake.step_id};
      if (action === "confirm_retake") {
        values = {...values, event_id: chosen.event_id, receipt_sha256: chosen.receipt_sha256};
        if (!await confirmDiscard(tr("只替换所选一步，保留它的位置和名称。旧框选将清空，保存后需要重新审核和试运行。确认使用所选候选吗？", "Replace only this step, keeping its position and name. Its old regions will be cleared. Review and run a trial again after saving. Use the selected candidate?"), tr("确认替换这一步", "Replace this step"), tr("替换这一步的示范？", "Replace this step's demonstration?"), tr("保留原步骤", "Keep original step"))) return;
        if (!sameDraft(binding) || model.draft?.retake?.retake_id !== retake.retake_id
            || retakeCandidate()?.receipt_sha256 !== chosen.receipt_sha256) { setError(tr("本轮候选或草稿已改变，原步骤未替换。请重新核对。", "The candidate or draft changed. The original step was not replaced. Check again.")); return; }
      }
    }
    if (["save_draft", "review_draft"].includes(action) && model.draft) values.draft_id = model.draft.draft_id;
    act(action, values);
  }));
  $("dismiss-error").addEventListener("click", () => setError(null));
  $("window-select").addEventListener("change", renderPermissions);
  $("timeline-select").addEventListener("change", renderPermissions);
  $("recording-language").addEventListener("change", () => {
    changeLanguage($("recording-language").value);
  });
  function saveLearningSetting(checkbox, field) {
    if (model.automationPending !== null || checkbox.disabled) return;
    const change = {[field]: checkbox.checked};
    model.automationPending = change;
    renderAutomation();
    queue(async () => {
      try {
        const result = await request("/api/automation-settings", {method: "POST", body: JSON.stringify(change)});
        if (typeof result?.automation?.learning_enabled !== "boolean"
            || (field === "live_assistance_enabled" && typeof result.live_assistance_enabled !== "boolean")) {
          throw new Error(tr("学习设置未保存，请刷新后重试。", "Learning settings were not saved. Refresh and try again."));
        }
        model.state.automation = copy(result.automation);
        if (typeof model.state.live_assistance_enabled === "boolean") {
          model.state.live_assistance_enabled = result.automation.learning_enabled && (result.live_assistance_enabled ?? model.state.live_assistance_enabled);
          if (!model.state.live_assistance_enabled && model.state.learning_result?.status === "live_assistance_required") {
            model.state.learning_result = null;
            renderChoices();
          }
        }
      } catch {
        setError(tr("未能确认学习设置是否保存，请刷新核对。", "Could not confirm whether the learning setting was saved. Refresh to check it."));
      }
      finally { model.automationPending = null; renderAutomation(); }
    });
  }
  $("learning-enabled").addEventListener("change", () => saveLearningSetting($("learning-enabled"), "learning_enabled"));
  $("live-assistance-enabled").addEventListener("change", () => saveLearningSetting($("live-assistance-enabled"), "live_assistance_enabled"));
  $("memory-select").addEventListener("change", () => { renderMemoryVersions(); renderPermissions(); });
  $("memory-version").addEventListener("change", () => {
    const revision = selectedMemoryVersion();
    if ($("memory-select").value) memoryVersions.set($("memory-select").value, revision?.revision_sha256 || "");
    renderPermissions();
  });
  $("close-new-draft").addEventListener("click", () => $("new-draft-dialog").close());
  for (const id of ["close-runtime-import", "cancel-runtime-import"]) $(id).addEventListener("click", () => {
    if (!model.busy && !model.confirming) $("runtime-import-dialog").close();
  });
  $("runtime-import-dialog").addEventListener("cancel", event => { if (model.busy || model.confirming) event.preventDefault(); });
  $("runtime-session-select").addEventListener("change", () => {
    model.importSelected.clear(); renderRuntimeSelection(); renderPermissions();
    if ($("runtime-session-select").value && !model.busy && !model.confirming) act("list_runtime_sources", {session_id: $("runtime-session-select").value});
  });
  $("discard-confirm-cancel").addEventListener("click", () => settleConfirmation(false));
  $("discard-confirm-form").addEventListener("submit", event => { event.preventDefault(); settleConfirmation(true); });
  $("discard-confirm-dialog").addEventListener("cancel", event => { event.preventDefault(); settleConfirmation(false); });
  $("discard-confirm-dialog").addEventListener("close", () => {
    if (!$("discard-confirm-dialog").open) settleConfirmation(false);
  });
  $("new-draft-form").addEventListener("submit", event => {
    event.preventDefault(); if (!event.currentTarget.reportValidity()) return;
    if (!newDraftBinding || !sameDraft(newDraftBinding)) { setError(tr("当前草稿已改变，本地修改已保留。请关闭此窗口并重新确认。", "The draft changed. Your local edits are retained. Close this dialog and confirm again.")); return; }
    const values = {title: $("new-title").value, goal: $("new-goal").value, previous_draft: newDraftBinding};
    $("new-draft-dialog").close(); act("new_draft", values);
  });
  $("draft-form").addEventListener("submit", event => event.preventDefault());
  $("run-form").addEventListener("submit", event => event.preventDefault());
  for (const [id, field, lines] of [["function-title", "title"], ["function-goal", "goal"], ["agent-prepares", "agent_prepares", true], ["business-checklist", "business_checklist", true]]) {
    $(id).required = true;
    if (lines) $(id).addEventListener("beforeinput", event => {
      const previous = multilineValues.get($(id));
      if (canEdit() && previous && previous.draftId === model.draft?.draft_id) previous.edit = {value: $(id).value,
        start: $(id).selectionStart, end: $(id).selectionEnd, type: event.inputType || ""};
    });
    $(id).addEventListener("input", event => {
      if (!canEdit()) return;
      if (lines) {
        const values = mapLineInput($(id), field, event.inputType);
        if (values === null) { markDirty(); setError(lineHistoryError()); return; }
        model.draft[field] = values;
        if (model.errorSource?.studioLineHistory) setError(null);
      } else {
        model.draft[field] = $(id).value;
      }
      if (field === "title" && "generated_title" in model.draft) model.draft.generated_title = false;
      if (model.draft.generated_content && field in model.draft.generated_content) model.draft.generated_content[field] = false;
      markDirty();
    });
  }
  $("step-label").addEventListener("input", () => { if (canEdit() && step()) { step().label = $("step-label").value; if ("label_generated" in step()) step().label_generated = false; markDirty(true); renderSteps(); } });
  $("parameter-name").addEventListener("input", () => { if (canEdit() && step()?.kind === "input_sequence") { step().parameter_name = $("parameter-name").value; markDirty(true); } });
  $("replace-completion").addEventListener("change", () => {
    if (!canEdit() || !model.draft.definition) return;
    model.draft.replace_completion = $("replace-completion").checked; markDirty();
  });
  $("step-up").addEventListener("click", () => moveStep(-1)); $("step-down").addEventListener("click", () => moveStep(1));
  $("step-remove").addEventListener("click", () => {
    if (!canEdit() || !step()) return;
    model.removedSteps.add(model.selected); model.draft.steps = model.draft.steps.filter(row => row.step_id !== model.selected);
    model.selected = model.draft.steps[0]?.step_id || null; markDirty(); selectStep(model.selected);
    setText("request-status", tr("已从草稿移除步骤，原操作记录仍保留。保存时会核对完成条件。", "The step was removed from the draft. The original action record is retained. Completion conditions are checked when saving."));
  });
  $("discard-edits").addEventListener("click", async () => {
    if (!model.localDirty || model.busy || model.confirming) return;
    if (!await confirmDiscard(tr("放弃还没应用的修改，恢复工作台当前的草稿吗？", "Discard unapplied changes and restore the workbench's current draft?"), tr("放弃本地修改", "Discard local changes"))) return;
    model.busy = true; renderPermissions();
    try { await queue(() => readState({replaceDraft: true})); setError(null); }
    catch (error) { setError(error); }
    finally { model.busy = false; renderPermissions(); }
  });
  doc.querySelectorAll("[data-box]").forEach(button => button.addEventListener("click", () => {
    model.box = button.dataset.box; model.invalidBox = false; setText("box-error", "");
    renderBoxFields(); renderPermissions(); loadFrame();
  }));
  ["box-x", "box-y", "box-w", "box-h"].forEach(id => $(id).addEventListener("input", () => {
    if (!canEdit() || !selectedFrame()) return;
    const values = ["box-x", "box-y", "box-w", "box-h"].map(id => $(id).value === "" ? NaN : Number($(id).value));
    const frame = selectedFrame(); model.invalidBox = !validBox(values, frame.width, frame.height);
    if (model.invalidBox) { setText("box-error", tr("请填写原图范围内的整数坐标，宽和高至少为 1。", "Enter whole-number coordinates within the original image. Width and height must be at least 1.")); renderPermissions(); }
    else commitBox(values);
  }));
  const canvas = $("image-canvas");
  canvas.addEventListener("pointerdown", event => {
    if (event.button !== 0 || !canEdit() || !model.image) return;
    const frame = selectedFrame(), rect = canvas.getBoundingClientRect();
    model.drag = {start: imagePoint(event.clientX, event.clientY, rect, frame.width, frame.height),
      client: [event.clientX, event.clientY], box: null, pointer: event.pointerId};
    canvas.focus({preventScroll: true});
    canvas.setPointerCapture(event.pointerId); event.preventDefault();
  });
  canvas.addEventListener("pointermove", event => {
    if (!model.drag || event.pointerId !== model.drag.pointer) return;
    const frame = selectedFrame();
    model.drag.box = boxFromPoints(model.drag.start, imagePoint(event.clientX, event.clientY, canvas.getBoundingClientRect(), frame.width, frame.height), frame.width, frame.height);
    draw();
  });
  canvas.addEventListener("pointerup", event => {
    if (!model.drag || event.pointerId !== model.drag.pointer) return;
    const drag = model.drag, frame = selectedFrame();
    const box = boxFromPoints(drag.start, imagePoint(event.clientX, event.clientY, canvas.getBoundingClientRect(), frame.width, frame.height), frame.width, frame.height);
    model.drag = null;
    if (box && Math.hypot(event.clientX - drag.client[0], event.clientY - drag.client[1]) >= 3) commitBox(box);
    else draw();
  });
  canvas.addEventListener("pointercancel", () => { model.drag = null; draw(); });
  canvas.addEventListener("keydown", event => {
    if (event.key === "Escape") { model.drag = null; draw(); return; }
    if (!canEdit() || !selectedFrame()) return;
    const directions = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]};
    if (!directions[event.key]) return;
    event.preventDefault(); const [x, y] = directions[event.key], frame = selectedFrame(), distance = event.shiftKey ? 10 : 1;
    const box = translateBox(step()?.boxes?.[model.box], x * distance, y * distance, frame.width, frame.height);
    if (box) commitBox(box);
  });
  $("zoom-fit").addEventListener("click", () => { model.zoom = "fit"; draw(); });
  $("zoom-actual").addEventListener("click", () => { model.zoom = 1; draw(); });
  function zoomBy(factor) {
    if (!model.image) return;
    const frame = selectedFrame();
    const current = model.zoom === "fit" ? canvas.getBoundingClientRect().width / frame.width : model.zoom;
    model.zoom = clamp(current * factor, .1, 8); draw();
  }
  $("zoom-in").addEventListener("click", () => zoomBy(1.25)); $("zoom-out").addEventListener("click", () => zoomBy(.8));
  window.addEventListener("resize", () => { if (model.zoom === "fit") draw(); });
  window.addEventListener("beforeunload", event => {
    if (!model.localDirty) return;
    event.preventDefault(); event.returnValue = "";
  });
  function syncDisplayLanguage() {
    if (!displayPreferences) return;
    const ui_language = language, recording_id = model.state?.recording?.recording_id ?? null;
    // A separate presentation queue cannot delay or replace an input request.
    // Passive tabs never publish, and an older server is tried at most once.
    displayQueue(async () => {
      if (!displayPreferences) return;
      const response = await fetch("/api/preferences", {method: "POST", credentials: "same-origin", cache: "no-store",
        headers: {"X-Studio-Token": token, "Content-Type": "application/json"},
        body: JSON.stringify({ui_language, recording_id})});
      if (response.status === 404 || response.status === 405) { displayPreferences = false; return; }
      if (!response.ok) throw new Error("studio_display_preferences_unavailable");
    }).catch(() => {
      if (model.state?.recording?.recording_indicator === "visible") {
        setError(tr("录制状态条的语言尚未更新。可重新选择界面语言。", "The recording indicator's language was not updated. Choose the interface language again."));
      }
    });
  }
  function changeLanguage(value, {persist = true} = {}) {
    const messages = ["request-status", "run-values-help", "box-error", "retake-image-status", "function-evidence-status"]
      .map(id => [id, $(id).textContent]).filter(([, text]) => clientTranslations.has(text));
    const imageMessages = ["h3", "p"].map(selector => [selector, $("image-empty").querySelector(selector).textContent])
      .filter(([, text]) => clientTranslations.has(text));
    language = supportedLanguage(value) || browserLanguage();
    if (persist) {
      writeLanguageCookie(language);
      try { window.localStorage?.setItem(languageKey, language); } catch {}
      syncDisplayLanguage();
    }
    StudioCopy.applyStatic(doc, language);
    for (const field of doc.querySelectorAll("[required]")) {
      if (field.validity?.customError) localizeRequired(field);
    }
    // These messages are system presentation only. Draft text, parameter values,
    // selections and in-flight requests remain owned by their existing models.
    for (const [id, text] of messages) setText(id, translatedClientText(text));
    for (const [selector, text] of imageMessages) {
      const element = $("image-empty").querySelector(selector);
      element.textContent = translatedClientText(text);
    }
    if (confirmation) {
      for (const [id, field] of [["discard-confirm-message", "message"], ["discard-confirm-accept", "acceptLabel"], ["discard-confirm-title", "title"], ["discard-confirm-cancel", "cancelLabel"]]) {
        setText(id, translatedClientText(confirmation[field]));
      }
    }
    if (model.errorSource) setError(model.errorSource, {action: model.errorAction});
    renderStatus(); renderChoices(); renderSteps(); renderTeaching(); renderPermissions();
    renderTranslatedFields(); renderBoxFields(); renderPreview(); renderRuntimeImport(); renderRetake(); renderRunFields(); renderRun(); renderFunctionResult(); loadFrame();
  }
  window.addEventListener("storage", event => {
    if (event.key !== languageKey) return;
    const selected = supportedLanguage(event.newValue);
    if (selected) writeLanguageCookie(selected);
    changeLanguage(selected || readLanguageCookie() || browserLanguage(), {persist: false});
  });
  window.addEventListener("focus", () => {
    const selected = readLanguageCookie() || readLegacyLanguage();
    if (selected && selected !== language) changeLanguage(selected, {persist: false});
    schedulePoll(0);
  });
  function schedulePoll(delay = activityPresentation(model.state?.activity).pollAfterMs) {
    clearTimeout(pollTimer);
    if (!pollingStopped) pollTimer = setTimeout(poll, delay);
  }
  async function poll() {
    if (pollingStopped) return;
    if (!model.busy && !model.pollPending) {
      model.pollPending = true;
      try { await queue(() => readState()); }
      catch (error) { setError(error); setText("connection-badge", tr("状态读取中断", "Status reading interrupted")); }
      finally { model.pollPending = false; }
    }
    schedulePoll();
  }
  renderStatus(); renderPermissions(); renderRunFields(); poll();
  if (launchLanguage) syncDisplayLanguage();
  return {model, refresh: () => queue(() => readState()), stopPolling: () => { pollingStopped = true; clearTimeout(pollTimer); }};
}

/* Static interface copy only. User values, draft titles and receipts stay with the renderer. */
export const StudioCopy = (() => {
  const COPY = {
    "page.title": ["操作学习工作台 · Agent GUI Runtime", "Function Learning Studio · Agent GUI Runtime"],
    "page.skip": ["跳到步骤编辑", "Skip to step editor"],
    "page.heading": ["操作学习工作台", "Function Learning Studio"],
    "page.tagline": ["示范一次，下次让助手在新数据上重复这些步骤。", "Demonstrate once, then let your assistant repeat the steps with new data."],
    "page.language": ["界面语言", "Interface language"],
    "automation.optIn": ["自动学习并复用已完成的固定操作", "Automatically learn and reuse completed fixed actions"],
    "automation.liveOptIn": ["本地无法判断时，允许 GPT Live 辅助拆分功能", "Let GPT Live help split recordings when local learning is uncertain"],
    "automation.liveHelp": ["默认仅在本地学习。勾选不会开始录制或发送画面。使用 GPT Live 需要另行接入并授权客户端，发送操作画面可能产生费用。未接入时仍使用本地学习。", "Learning is local by default. This setting does not start recording or send images. GPT Live requires a separately connected and authorized client. Sharing screenshots may incur charges. Without a client, learning stays local."],
    "automation.help": ["任务成功后保存可重复的按钮步骤，下次遇到相同目标时先查找已学功能。每次的数据、选区和结果仍由助手核对。", "After a successful task, save repeatable button steps and look for a learned function when the same target appears again. The assistant still checks each task’s data, selection and result."],
    "connection.loading": ["正在读取状态", "Loading status"],
    "common.refresh": ["刷新", "Refresh"],
    "common.close": ["关闭", "Close"],
    "error.dismiss": ["关闭错误提示", "Dismiss error message"],
    "session.heading": ["要操作哪个窗口？", "Which window should the assistant use?"],
    "session.help": ["连接后可以用快捷键录制前台窗口，也可以在这里先选定窗口。查看或编辑草稿无需连接。", "Connect to record the foreground window with a shortcut, or select a window here first. Viewing and editing drafts does not require a connection."],
    "session.noPermission": ["尚未允许操作", "Actions not authorized"],
    "session.permission": ["允许助手本次操作所选窗口", "Allow the assistant to operate the selected window this session"],
    "session.connect": ["连接桌面", "Connect to desktop"],
    "session.window": ["应用窗口", "Application window"],
    "session.noWindows": ["尚未读取窗口", "Windows not loaded"],
    "session.findWindows": ["查找窗口", "Find windows"],
    "session.selectWindow": ["使用此窗口", "Use this window"],
    "library.heading": ["我的功能", "My functions"],
    "library.new": ["新建功能", "New function"],
    "recording.heading": ["录制示范", "Record a demonstration"],
    "recording.notStarted": ["尚未开始示范。", "No demonstration started."],
    "recording.start": ["开始录制", "Record"],
    "recording.arm": ["准备快捷键", "Arm shortcut"],
    "recording.disarm": ["取消快捷键", "Disarm shortcut"],
    "recording.shortcutHelp": ["准备好后，切到这次要示范的窗口，按 Ctrl+Alt+F8 开始录制，再按一次结束。", "When ready, switch to the window you want to demonstrate. Press Ctrl+Alt+F8 to start recording, then press it again to stop."],
    "recording.emptyCount": ["0 个操作", "0 actions"],
    "recording.pause": ["暂停", "Pause"],
    "recording.resume": ["继续录制", "Resume recording"],
    "recording.stop": ["结束录制", "Stop recording"],
    "recording.help": ["直接示范点击、拖动、滚动、输入或按键。结束后可查看操作顺序和截图。", "Demonstrate clicks, drags, scrolling, typing or key presses. When finished, review the action order and screenshots."],
    "recording.drafts": ["录制草稿", "Recording drafts"],
    "recording.openDraft": ["打开录制草稿", "Open recording draft"],
    "library.saved": ["已保存的功能", "Saved functions"],
    "library.choose": ["选择已有功能", "Choose a saved function"],
    "library.version": ["版本", "Version"],
    "library.chooseVersion": ["选择版本", "Choose a version"],
    "library.open": ["打开所选功能", "Open selected function"],
    "library.import": ["从操作历史导入", "Import from action history"],
    "draft.empty": ["尚未打开功能", "No function open"],
    "draft.unsaved": ["未保存", "Unsaved"],
    "steps.emptyHeading": ["这里会显示示范步骤", "Your demonstration steps appear here"],
    "steps.emptyHelp": ["开始录制，或从操作历史导入。", "Start recording, or import from action history."],
    "steps.orderAria": ["调整所选步骤", "Reorder or remove the selected step"],
    "steps.up": ["上移", "Move up"],
    "steps.down": ["下移", "Move down"],
    "steps.remove": ["移除", "Remove"],
    "retake.start": ["重新示范这一步", "Demonstrate this step again"],
    "retake.help": ["按原来的方式单击或双击。确认替换后，这一步才会更新。", "Use the original single or double click. The step changes only after you confirm the replacement."],
    "teaching.heading": ["系统从示范里学到了什么？", "What did the system learn from your demonstration?"],
    "teaching.empty": ["尚无步骤", "No steps yet"],
    "teaching.help": ["查看每一步识别出的按钮和结果。发现选错了，再到下方截图里改。", "Review the buttons and results identified for each step. Correct any selection in the screenshots below."],
    "teaching.example": ["例如教助手插入折线图，只需记录打开图表菜单、选择折线图。每次要画哪一组数据，由助手在运行前选好。", "For example, to teach line chart insertion, record opening the chart menu and choosing a line chart. The assistant selects the data for each run beforehand."],
    "teaching.notAnalyzed": ["尚未分析", "Not analyzed yet"],
    "teaching.chooseStep": ["选一个步骤，查看系统识别了什么。", "Select a step to see what the system identified."],
    "teaching.agentChecks": ["复用时由 Agent 核对", "Agent checks the result on reuse"],
    "teaching.referenceHelp": ["这里保存的是示范时的截图。再次使用时，助手会按当次选区核对实际结果。", "These screenshots come from the demonstration. On reuse, the assistant checks the actual result against the current selection."],
    "teaching.prepare": ["补齐教学建议", "Generate teaching suggestions"],
    "teaching.prepareHelp": ["旧示范还没分析过时，可以在这里补做分析。", "Use this to analyze an earlier demonstration that has no suggestions yet."],
    "retake.heading": ["重新示范一步", "Demonstrate a step again"],
    "retake.keepOriginal": ["确认前保留原步骤", "Original step kept until confirmation"],
    "retake.candidates": ["本轮成功记录（请选择一项）", "Successful recordings this time (choose one)"],
    "retake.before": ["候选操作前图", "Candidate: before the action"],
    "retake.beforeAlt": ["所选重新示范候选的操作前图", "Screenshot before the selected replacement action"],
    "retake.after": ["候选操作后图", "Candidate: after the action"],
    "retake.afterAlt": ["所选重新示范候选的操作后图", "Screenshot after the selected replacement action"],
    "retake.confirm": ["确认替换这一步", "Confirm step replacement"],
    "retake.cancel": ["放弃本轮，保留原步骤", "Discard this attempt and keep the original step"],
    "image.heading": ["检查步骤截图", "Check step screenshots"],
    "image.regionsAria": ["框选区域", "Region to select"],
    "image.target": ["点击目标", "Click target"],
    "image.anchor": ["定位参照", "Location anchor"],
    "image.after": ["完成区域", "Completion region"],
    "image.fit": ["适应", "Fit"],
    "image.zoomOut": ["缩小原图", "Zoom out of the original image"],
    "image.zoomIn": ["放大原图", "Zoom into the original image"],
    "image.help": ["选框不准时，在截图上重新拖一个框，或调整下方坐标。", "To correct a region, drag a new box on the screenshot or adjust the coordinates below."],
    "image.canvasAria": ["步骤原图框选画布。方向键移动所选框，按住 Shift 每次移动十像素。", "Original step image and region selection canvas. Use arrow keys to move the selected box. Hold Shift to move ten pixels at a time."],
    "image.emptyHeading": ["还没有选中步骤", "No step selected"],
    "image.emptyHelp": ["选择左侧任一步骤，查看点击前后的画面。", "Select a step on the left to view the screenshots before and after the click."],
    "image.boxLegend": ["点击目标 · 原图像素", "Click target · original image pixels"],
    "image.width": ["宽", "Width"],
    "image.height": ["高", "Height"],
    "image.preview": ["在截图中找一次", "Find it in the screenshot"],
    "image.notPreviewed": ["尚未预览", "No preview yet"],
    "image.previewHelp": ["预览只检查示范截图。选“试运行”才会操作当前窗口。", "Preview checks the demonstration screenshot. Choose Trial run to operate the current window."],
    "flow.heading": ["执行顺序", "Execution order"],
    "flow.help": ["按列表顺序执行，遇到未确认的情况会暂停。", "Steps run in list order and pause when something needs confirmation."],
    "flow.empty": ["添加步骤后自动生成流程图。", "A flow diagram appears when you add steps."],
    "result.heading": ["本次运行结果", "Result of this run"],
    "result.flowAria": ["固定功能与原 Agent 交接", "Fixed function and original Agent handoff"],
    "result.screenshot": ["操作后的截图", "Screenshot after the action"],
    "result.screenshotAlt": ["本轮固定功能执行后的原始画面", "Original screenshot after this fixed function ran"],
    "result.screenshotCaption": ["本次运行结束时的画面", "Screen at the end of this run"],
    "result.checklist": ["需要助手核对的内容", "What the assistant needs to check"],
    "result.prepared": ["本次运行前的准备", "Preparation for this run"],
    "result.judgment": ["助手的判断", "Assistant's decision"],
    "result.next": ["接下来可用的功能", "Functions available next"],
    "result.help": ["这里可以查看助手的决定。看到“下一步已准备”时，该步骤还没有开始。", "View the assistant's decisions here. Next step prepared means that step has not started yet."],
    "details.heading": ["功能说明", "Function details"],
    "details.title": ["功能名称", "Function name"],
    "details.titlePlaceholder": ["例如：插入标准折线图", "For example: Insert a standard line chart"],
    "details.goal": ["完成后能看到什么？", "What should be visible when finished?"],
    "details.goalPlaceholder": ["例如：工作表中出现一张折线图", "For example: A line chart appears in the worksheet"],
    "details.prepares": ["每次运行前要准备什么？", "What needs preparing before each run?"],
    "details.preparesPlaceholder": ["每行一项，例如：先选择本次数据", "One item per line. For example: Select the data for this run"],
    "details.checklist": ["完成后还要核对什么？", "What else should be checked when finished?"],
    "details.checklistPlaceholder": ["每行一项，例如：核对图表的数据来源", "One item per line. For example: Check the chart's data source"],
    "details.selectedStep": ["所选步骤", "Selected step"],
    "details.stepName": ["步骤名称", "Step name"],
    "details.stepPlaceholder": ["先选择一个步骤", "Select a step first"],
    "details.parameter": ["本次文字的参数名", "Parameter name for this run's text"],
    "details.parameterPlaceholder": ["此步骤不填写文字", "This step does not enter text"],
    "details.parameterHelp": ["填写步骤使用本次参数，示范文字不会作为默认值。", "Text entry steps use the current run's parameter. Demonstration text is never a default value."],
    "completion.heading": ["原功能完成条件", "Original function completion condition"],
    "completion.replace": ["用最后一步的完成区域替换原完成条件", "Replace the original completion condition with the last step's completion region"],
    "completion.help": ["默认保留原完成条件。只有重排或移除末步，或确实需要更换完成条件时才勾选。", "The original completion condition is kept by default. Select this only if the final step was reordered or removed, or the completion condition needs changing."],
    "run.heading": ["试运行和再次使用", "Trial run and reuse"],
    "run.empty": ["尚未运行", "Not run yet"],
    "run.help": ["保存草稿，确认步骤，然后在所选窗口试运行。", "Save the draft, confirm the steps, then trial the function in the selected window."],
    "run.valuesHelp": ["每次运行前，填写这一次要用的数据和准备情况。", "Before each run, provide the data and preparation details for this run."],
    "run.trial": ["试运行", "Trial run"],
    "run.reuse": ["运行这个功能", "Run this function"],
    "run.cancel": ["取消当前运行", "Cancel current run"],
    "run.continue": ["继续本次运行", "Continue this run"],
    "run.enable": ["启用此版本", "Enable this version"],
    "run.enableHelp": ["试运行成功后即可启用。每次换数据运行，助手还会核对当次结果。", "Enable the version after a successful trial. The assistant checks the results each time you run it with new data."],
    "save.help": ["确认步骤并试运行。通过后就能启用这个版本。", "Confirm the steps and run a trial. Enable this version once the trial passes."],
    "save.discardLocal": ["放弃本地修改", "Discard local edits"],
    "save.apply": ["应用修改", "Apply changes"],
    "save.draft": ["保存草稿", "Save draft"],
    "save.review": ["确认步骤", "Confirm steps"],
    "new.closeAria": ["关闭新建功能", "Close new function dialog"],
    "new.help": ["给一组可重复的操作起个名字，例如「为所选数据插入折线图」。", "Name a repeatable set of actions, for example Insert a line chart for the selected data."],
    "new.titlePlaceholder": ["给这个功能起一个容易找到的名字", "Give this function a name you can easily find"],
    "new.goal": ["完成状态", "Completion state"],
    "new.goalPlaceholder": ["例如：所选数据旁边出现一张折线图", "For example: A line chart appears beside the selected data"],
    "new.create": ["创建并开始编辑", "Create and start editing"],
    "discard.heading": ["放弃未保存的修改？", "Discard unsaved changes?"],
    "discard.keep": ["保留修改", "Keep changes"],
    "discard.accept": ["放弃修改", "Discard changes"],
    "import.heading": ["从操作历史学习", "Learn from action history"],
    "import.intro": ["选出助手已经做过的步骤，加入当前草稿。", "Choose actions the assistant has already completed and add them to this draft."],
    "import.closeAria": ["关闭导入，保留原草稿", "Close import and keep the original draft"],
    "import.help": ["先选一次历史运行，再勾选要保留的步骤。导入后还可以调整顺序。", "Select a previous run, then choose the steps to keep. You can reorder them after importing."],
    "import.session": ["选择一次历史运行", "Choose a previous run"],
    "import.chooseSession": ["请选择会话", "Choose a session"],
    "import.sourceEmpty": ["选择会话后读取已完成操作。", "Select a session to load its completed actions."],
    "import.refresh": ["刷新记录", "Refresh actions"],
    "import.steps": ["可用步骤（勾选要导入的操作）", "Available steps (select actions to import)"],
    "import.unavailable": ["查看不可用记录", "View unavailable actions"],
    "import.selectionEmpty": ["尚未勾选步骤。", "No steps selected."],
    "import.cancel": ["取消，保留原草稿", "Cancel and keep the original draft"],
    "import.confirm": ["导入所选步骤", "Import selected steps"],
    "page.noScript": ["需要启用 JavaScript 才能读取状态和编辑功能；当前没有发出任何操作。", "Enable JavaScript to load status and edit functions. No actions have been sent."]
  };
  const ATTRIBUTES = ["aria-label", "aria-description", "placeholder", "alt", "title"];
  const languageOf = language => language === "en" ? "en" : "zh-CN";
  const read = (element, name) => {
    const attribute = typeof element?.getAttribute === "function" ? element.getAttribute(name) : null;
    if (attribute != null) return attribute;
    const key = name.slice(5).replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
    return element?.dataset?.[key];
  };
  const elements = (doc, selector) => typeof doc?.querySelectorAll === "function"
    ? Array.from(doc.querySelectorAll(selector)) : [];
  function applyStatic(doc, language) {
    const lang = languageOf(language), index = lang === "en" ? 1 : 0;
    if (doc?.documentElement) {
      doc.documentElement.lang = lang;
      if (typeof doc.documentElement.setAttribute === "function") doc.documentElement.setAttribute("lang", lang);
    }
    for (const element of elements(doc, "[data-studio-copy]")) {
      const pair = COPY[read(element, "data-studio-copy")];
      if (pair) element.textContent = pair[index];
    }
    for (const attribute of ATTRIBUTES) {
      const marker = "data-studio-copy-" + attribute;
      for (const element of elements(doc, "[" + marker + "]")) {
        const pair = COPY[read(element, marker)];
        if (!pair) continue;
        if (typeof element.setAttribute === "function") element.setAttribute(attribute, pair[index]);
        else element[attribute] = pair[index];
      }
    }
    if (doc) doc.title = COPY["page.title"][index];
    return lang;
  }
  return Object.freeze({applyStatic});
})();

/* Translate system message fields only. Never walk the DOM or rewrite user data. */
export const StudioMessages = (() => {

  const EN = Object.freeze({
    "学习设置过大。": "The learning settings are too large.",
    "学习设置未保存，请刷新后重试。": "Learning settings were not saved. Refresh and try again.",
    "展示设置过大。": "The display settings are too large.",
    "固定功能使用本地截图匹配；遇到无法确认的结果会交回原 Agent。": "Fixed functions use local screenshot matching. Results that cannot be confirmed are returned to the original Agent for review.",
    "选择应用和单击／双击模式，再开始示范。拖动和其他未支持操作会暂停。": "Choose an application and single-click or double-click mode, then start the demonstration. Dragging and other unsupported actions pause recording.",
    "上次草稿无法恢复，原文件已保留；可以打开已保存的功能。": "The previous draft could not be restored. Its original file has been preserved; you can open a saved function.",
    "请先勾选允许操作，再点「连接桌面」。": "First allow operations, then select “Connect desktop”.",
    "原请求结果尚未确认。请检查原会话；不会自动重发操作。": "The original request's result is still unconfirmed. Check the original session; the operation will not be sent again automatically.",
    "原请求回执暂时无法读取，正在读取同一请求；不会重发操作。": "The original receipt is temporarily unreadable. Reading the same request again; the operation will not be resent.",
    "运行回执不可用，请检查原记录。": "The execution receipt is unavailable. Check the original record.",
    "原示范尚未结算，请先结束示范并确认资源释放。": "The original demonstration is not settled. End it and confirm that its resources have been released first.",
    "原示范记录不完整，请重新核对原证据。": "The original demonstration record is incomplete. Check the original evidence again.",
    "原始操作与本轮时间线不一致。": "The original operation does not match this recording's timeline.",
    "原示范仍有未确认输入或不一致的事件，不能准备教学。": "The original demonstration still has unconfirmed input or inconsistent events, so teaching cannot be prepared.",
    "此步骤不是可核对的原始手动示范。": "This step is not a verifiable original manual demonstration.",
    "此归档步骤缺少完整的原始手动示范证据，请重新示范。": "This archived step lacks complete evidence of the original manual demonstration. Demonstrate it again.",
    "归档步骤的原始前后图绑定已改变。": "The archived step's links to its original before and after images have changed.",
    "归档步骤的单击或双击绑定已改变。": "The archived step's single-click or double-click binding has changed.",
    "原始操作与教学步骤不一致。": "The original operation does not match the teaching step.",
    "原始操作的截图绑定已改变。": "The original operation's screenshot binding has changed.",
    "原示范步骤与结算记录不一致。": "The original demonstration step does not match its settlement record.",
    "原示范图像或物理点击绑定已改变。": "The original demonstration's image or physical-click binding has changed.",
    "原图无法唯一匹配到包含实际点击位置的目标，请由 Agent 核对。": "The original image does not uniquely identify a target containing the actual click position. Ask the Agent to review it.",
    "完成区域无法证明操作后的变化，请由 Agent 核对前后图。": "The completion region does not establish a change after the operation. Ask the Agent to review the before and after images.",
    "请提供目标、定位参照和完成区域三个选框。": "Provide all three regions: click target, context anchor and completion region.",
    "目标选框未包含原示范的物理点击位置。": "The target region does not contain the original demonstration's physical click position.",
    "核对期间原示范证据已改变。": "The original demonstration evidence changed during review.",
    "原示范证据暂不可核对，请由 Agent 检查原始前后图。": "The original demonstration evidence cannot currently be verified. Ask the Agent to inspect the original before and after images.",
    "教学提案不可用，请由 Agent 核对原图。": "The teaching proposal is unavailable. Ask the Agent to review the original images.",
    "原图未通过自动教学核对，请由 Agent 检查原始点击及前后图。": "The original images did not pass automatic teaching checks. Ask the Agent to inspect the original click and before and after images.",
    "步骤来源与本轮原示范不一致，请由 Agent 核对原始记录。": "The step's source does not match this original demonstration. Ask the Agent to review the original records.",
    "所选教学步骤已改变，请重新读取草稿。": "The selected teaching step has changed. Reload the draft.",
    "Agent 已核对原始点击、唯一目标和前后图变化。": "The Agent has verified the original click, unique target and change between the before and after images.",
    "此任务数据步骤位于固定操作之后，不能前移到准备阶段；请先拆分功能并核对中途交接。": "This task-data step follows a fixed operation and cannot be moved into preparation. Split the function and review the handoff between the parts first.",
    "原步骤的单击或双击绑定已改变，请重新打开功能。": "The original step's single-click or double-click binding has changed. Reopen the function.",
    "原示范证据暂不可读；原步骤已保留，不会重发操作。": "The original demonstration evidence cannot currently be read. The original step has been preserved; the operation will not be sent again.",
    "拖动": "Drag",
    "滚动": "Scroll",
    "输入文字": "Text input",
    "按键": "Key press",
    "切换窗口": "Window change",
    "双击": "Double-click",
    "单击": "Click",
    "右键单击": "Right-click",
    "点击": "Click",
    "操作": "Operation",
    "其他操作": "Other input",
    "本次准备说明": "Preparation for this run",
    "本轮固定功能": "Current fixed function",
    "本轮原结果图不可用，请由原 Agent 读取原回执核对。": "This run's original result image is unavailable. Ask the original Agent to review the original receipt.",
    "这是本轮操作保留的原结果图，不代表应用此刻的画面。": "This is the original result image saved from this run, not the application's current screen.",
    "交接记录暂不可读取，请由原 Agent 检查原运行。": "The handoff record cannot currently be read. Ask the original Agent to inspect the original run.",
    "开始录制后，像平常一样操作软件。": "After starting the recording, use the application as usual.",
    "正在记录单击。可以继续示范。": "Recording single clicks. You can continue the demonstration.",
    "正在记录双击。可以继续示范。": "Recording double-clicks. You can continue the demonstration.",
    "正在记录操作。可以继续示范。": "Recording your operations. You can continue the demonstration.",
    "示范已暂停。先看最后一步是否已经完成，再决定是否继续。": "The demonstration is paused. Check whether the last step has completed before deciding whether to continue.",
    "示范已结束。选中一步即可查看当时点了哪里，以及点击后的画面。": "The demonstration has ended. Select a step to see where you clicked and the screen after the click.",
    "正在结束示范，完成后即可开始下一次。": "Finishing the demonstration. You can start another once this is complete.",
    "正在整理刚才的操作。": "Organizing the operations just recorded.",
    "教学建议尚未应用。请核对原示范记录后刷新，系统会继续处理。": "Teaching suggestions are pending. Check the original recording, then refresh to continue.",
    "已连接到助手当前的桌面任务，可以查看同一次操作的结果。": "Connected to the assistant's current desktop task. You can view the results of the same operations.",
    "正在等待助手连接桌面。你可以先编辑已有功能。": "Waiting for the assistant to connect to the desktop. You can edit existing functions in the meantime.",
    "已连接桌面。可以在目标软件中示范，也可以打开已有功能。": "Connected to the desktop. Demonstrate operations in the target application or open an existing function.",
    "已有功能可直接查看。要示范新操作，请先连接桌面。": "You can view existing functions now. Connect to the desktop before demonstrating new operations.",
    "另一学习会话的原示范尚未结算；请在原会话结束示范并确认清理后再编辑。": "Another teaching session's original demonstration is not settled. End it in that session and confirm cleanup before editing.",
    "原示范尚未完成核对。请检查原会话是否已结束录制，并在原始记录完整后继续编辑。": "The recording could not be verified yet. Check that recording has stopped in the original session and its records are complete before editing.",
    "所选版本的目录记录不可读。请恢复原文件，或打开其他可用功能。": "The selected version's catalog record cannot be read. Restore the original file or open another available function.",
    "正在查看历史版本；已启用的版本仍可运行。需要修改时，请选择最新保存的版本。": "You are viewing a historical version; the enabled version can still run. Select the latest saved version to make changes.",
    "正在编辑最新保存的版本；保存修改不会替换正在使用的已启用版本。": "You are editing the latest saved version. Saving changes will not replace the enabled version currently in use.",
    "新功能尚未保存。": "This new function has not been saved.",
    "请选择本轮的一项成功记录，再确认替换。原步骤仍保留。": "Select a successful record from this recording, then confirm replacement. The original step is still preserved.",
    "原步骤仍保留。请先结束本轮示范；输入结果或资源释放未确认时不能替换或开始另一轮。": "The original step is still preserved. End this demonstration first; replacement or another recording cannot begin until input results and resource release are confirmed.",
    "当前状态不能执行此操作，请刷新后检查正在运行的步骤。": "This operation is unavailable in the current state. Refresh and check the running step.",
    "录制模式必须是自动、单击或双击。": "Recording mode must be automatic, single-click or double-click.",
    "未命名示范": "Untitled demonstration",
    "重复示范中的软件操作。": "Repeat the demonstrated application operations.",
    "当前运行已改变，请读取原任务状态。": "The current run has changed. Read the original task's status.",
    "原等待已改变，请重新核对原任务证据。": "The original wait has changed. Review the original task's evidence again.",
    "本次快捷键已取消。": "This shortcut has been cancelled.",
    "已取消录制快捷键。": "The recording shortcut has been disarmed.",
    "原示范会话已改变，请检查原会话；不会新开或重发操作。": "The original demonstration session has changed. Check that session; no new operation will be started or sent again.",
    "原示范会话已改变，请检查原会话。": "The original demonstration session has changed. Check that session.",
    "请选择刚刚发现的窗口。": "Select a window from the latest discovery results.",
    "所选录制草稿不可用，请刷新列表。": "The selected recording draft is unavailable. Refresh the list.",
    "所选功能版本不可用，请检查目录记录。": "The selected function version is unavailable. Check the catalog record.",
    "所选步骤已改变，请重新选择要示范的步骤。": "The selected step has changed. Select the step to demonstrate again.",
    "当前重新示范支持单击和双击步骤；文字输入暂不支持，原步骤及参数已保留。": "Retaking currently supports single-click and double-click steps. Text input is not yet supported; the original step and parameters have been preserved.",
    "请先连接原运行会话。": "Connect to the original execution session first.",
    "请先明确允许本轮目标应用操作。": "Explicitly allow operations in the target application for this session first.",
    "重新示范需保留原步骤的单击或双击模式。": "A retake must preserve the original step's single-click or double-click mode.",
    "本轮输入尚未结算，不能切换单击／双击模式。": "This session's input is not settled, so single-click and double-click modes cannot be switched.",
    "用户在本机学习界面确认固定步骤、截图区域和功能边界。": "The user confirmed the fixed steps, screenshot regions and function boundaries in the local teaching interface.",
    "准备本次任务数据并进入该功能的起始界面。": "Prepare the data for this task and open the function's starting screen.",
    "核对本次任务的实际数据和结果。": "Verify the actual data and results for this task.",
    "当前草稿已改变，请重新读取。": "The current draft has changed. Reload it.",
    "本轮重新示范或原步骤已改变，请重新读取。": "This retake or the original step has changed. Reload it.",
    "原 Runtime 来源绑定缺失，请重新选择来源。": "The original Runtime source binding is missing. Select the source again.",
    "原手工示范回执已改变，请重新核对原始点击证据。": "The original manual demonstration receipt has changed. Review the original click evidence again.",
    "原手工示范尚未完整结算，不能与 Runtime 步骤组合。": "The original manual demonstration is not fully settled and cannot be combined with Runtime steps.",
    "同一来源操作不能重复加入固定步骤。": "The same source operation cannot be added to the fixed steps more than once.",
    "所选来源的应用绑定不同，不能放入同一个固定功能。": "The selected sources belong to different applications and cannot be combined into one fixed function.",
    "所选来源并非同一个原窗口身份，请分别整理功能。": "The selected sources do not share the same original window identity. Organize them as separate functions.",
    "请勾选至少一项可用的已完成操作。": "Select at least one available completed operation.",
    "同一来源操作不能重复导入。": "The same source operation cannot be imported more than once.",
    "来源会话已改变，请先选择会话并读取来源列表。": "The source session has changed. Select the session and load its source list first.",
    "所选来源已不可用，请重新读取操作列表并查看原因。": "The selected source is no longer available. Reload the operation list and check the reason.",
    "所选来源与已显示的记录不一致，请重新读取来源列表。": "The selected source does not match the displayed record. Reload the source list.",
    "请选择本轮的一项成功记录，并重新核对前后图。": "Select a successful record from this recording and review its before and after images again.",
    "原示范证据已改变，原步骤未替换。": "The original demonstration evidence has changed. The original step was not replaced.",
    "所选步骤已改变，原步骤未替换。": "The selected step has changed. The original step was not replaced.",
    "这项来源记录已用于其他步骤，请重新示范。": "This source record is already used by another step. Demonstrate the operation again.",
    "重新示范必须来自原功能的同一应用。": "A retake must come from the same application as the original function.",
    "步骤列表已改变，请重新读取。": "The step list has changed. Reload it.",
    "请填写操作前准备和操作后的核对事项。": "Fill in the preparation needed before execution and the checks required afterwards.",
    "请先示范至少一个步骤。": "Demonstrate at least one step first.",
    "请框选点击目标、定位参照和完成区域。": "Select the click target, context anchor and completion region.",
    "原 Runtime 操作来源已改变，请重新读取；草稿未保存。": "The original Runtime operation source has changed. Reload it; the draft was not saved.",
    "原录制操作在整理期间已改变，请重新读取草稿。": "The original recorded operation changed while it was being organized. Reload the draft.",
    "原步骤的动作类型或单击／双击来源已改变，草稿未保存。": "The original step's action type or single-click/double-click source has changed. The draft was not saved.",
    "来源的应用或原窗口身份已改变，草稿未保存。": "The source application or original window identity has changed. The draft was not saved.",
    "一个固定功能需来自同一应用。": "All steps in a fixed function must come from the same application.",
    "此步骤缺少可保留的原始完成区域证据。": "This step lacks original completion-region evidence that can be retained.",
    "请为每个输入步骤设置不同的参数名。": "Set a different parameter name for each input step.",
    "只有文字输入步骤可以设置输入参数。": "Only text-input steps can have input parameters.",
    "最后一步已改变，请明确勾选替换原完成条件后再保存。": "The final step has changed. Explicitly select replacement of the original completion condition before saving.",
    "点击位于重复表格或单元格区域，需 Agent 确认本次数据与选区，不能按固定功能按钮学习。": "The click is in a repeating table or cell region. The Agent must confirm the task's data and selection; this cannot be learned as a fixed function button.",
    "点击附近图像缺少可唯一定位的稳定细节，需 Agent 判断目标控件。": "The image near the click lacks stable details that uniquely locate it. The Agent must identify the target control.",
    "未找到与目标分离且前后稳定的局部参照，需 Agent 选择功能上下文。": "No separate local anchor remained stable across the before and after images. The Agent must choose the function's context.",
    "未找到目标之外可复用的局部完成证据；悬停高亮或表格变化需 Agent 确认功能效果与完成条件。": "No reusable local completion evidence was found outside the target. The Agent must review hover highlighting or table changes to confirm the function's effect and completion condition.",
    "已找到点击附近的唯一目标、独立稳定参照和局部状态变化；功能含义仍需 Agent 核对。": "A unique target near the click, a separate stable anchor and a local state change were found. The Agent still needs to review the function's meaning.",
    "原始点击记录或前后图像无法核验，需 Agent 检查录制证据。": "The original click record or before and after images could not be verified. The Agent must inspect the recording evidence.",
    "桌面录制快捷键仅适用于 Windows。": "The desktop recording shortcut is available only on Windows.",
    "无法启用 Ctrl+Alt+F8，可能已被其他程序占用。可使用工作台里的录制按钮。": "Ctrl+Alt+F8 could not be registered; another program may be using it. Use the workbench's recording buttons instead.",
    "系统录制快捷键不可用，请使用工作台里的录制按钮。": "The system recording shortcut is unavailable. Use the workbench's recording buttons.",
    "选定的应用窗口已改变，请刷新后再准备录制。": "The selected application window has changed. Refresh before preparing to record.",
    "选定窗口已关闭或无法辨认，请重新选择。": "The selected window has closed or cannot be identified. Select it again.",
    "切换到选定窗口，按 Ctrl+Alt+F8 开始录制。": "Switch to the selected window and press Ctrl+Alt+F8 to start recording.",
    "切换到要示范的窗口，按 Ctrl+Alt+F8 开始录制。": "Switch to the window you want to demonstrate and press Ctrl+Alt+F8 to start recording.",
    "草稿、窗口或连接已改变，录制快捷键已取消。": "The draft, window or connection has changed. The recording shortcut has been disarmed.",
    "选定窗口已改变，录制快捷键已取消。": "The selected window has changed. The recording shortcut has been disarmed.",
    "本次录制未能启动，请查看工作台消息。": "This recording could not start. Check the workbench message.",
    "本次录制已结束。": "This recording has ended.",
    "按 Ctrl+Alt+F8 结束本次录制。": "Press Ctrl+Alt+F8 to end this recording.",
    "前台窗口已改变，录制尚未开始。": "The foreground window has changed. Recording has not started.",
    "窗口操作的结果尚未确认。请回工作台查看原记录。": "The window operation's result is unconfirmed. Return to the workbench and check the original record.",
    "窗口绑定状态尚未确认，请回工作台查看原记录。": "The window binding is unconfirmed. Return to the workbench and check the original record.",
    "正在结束本次录制。": "Ending this recording.",
    "结束请求已提交，请回工作台查看记录。": "The stop request has been submitted. Return to the workbench to view the recording.",
    "请切换到要示范的应用窗口，再按 Ctrl+Alt+F8。": "Switch to the application window you want to demonstrate, then press Ctrl+Alt+F8.",
    "前台窗口已改变，请在要示范的窗口再按一次快捷键。": "The foreground window has changed. Press the shortcut again in the window you want to demonstrate.",
    "无法在可操作的窗口中确认当前应用，请在工作台选择窗口。": "The current application could not be identified among the available windows. Select a window in the workbench.",
    "未能确认前台窗口，录制尚未开始。": "The foreground window could not be confirmed. Recording has not started.",
    "前台窗口或任务状态已改变，录制尚未开始。": "The foreground window or task state has changed. Recording has not started.",
    "开始请求已提交。在示范结束后再次按 Ctrl+Alt+F8。": "The start request has been submitted. Press Ctrl+Alt+F8 again when your demonstration is finished.",
    "录制控制未完成，请回工作台查看。": "The recording control request did not complete. Return to the workbench to check.",
    "原图不可用或已改变，请保留原记录。": "The original image is unavailable or has changed. Preserve the original record.",
    "编辑内容过大。": "The edit is too large.",
    "原图尺寸不可用": "The original image dimensions are unavailable.",
    "原存档图": "Original archived image",
    "原存档来源": "Original archived source",
    "原前图": "Original before image",
    "原存档图引用无效": "The original archived image reference is invalid.",
    "原存档图缺失或越出工作区": "The original archived image is missing or outside the workspace.",
    "原存档来源引用无效": "The original archived source reference is invalid.",
    "原存档来源缺失或越出工作区": "The original archived source is missing or outside the workspace.",
    "原前图引用无效": "The original before-image reference is invalid.",
    "原前图缺失或越出工作区": "The original before image is missing or outside the workspace.",
    "另一桌面审核宿主已占用该工作区；记忆库短事务等待超时": "Another desktop review host is using this workspace. The wait for a memory-library transaction timed out.",
    "桌面审核工作区已关闭": "The desktop review workspace is closed.",
    "不可变审核文件无法读取": "The immutable review file could not be read.",
    "不可变审核文件冲突，拒绝覆盖": "The immutable review file conflicts with existing data and will not be overwritten.",
  });

  // Specific explanations retain the original diagnostic, including any suffix.
  const DIAGNOSTICS = Object.freeze({
    studio_ui_language_invalid: "The display language is unsupported. Choose Chinese or English.",
    studio_display_preferences_invalid: "The display settings are invalid. Choose the language again.",
    awaiting_execution_result: "The original execution result is still pending.",
    runtime_source_unreadable: "The original Runtime source could not be read.",
    runtime_source_invalid: "The original Runtime source could not be validated.",
    studio_draft_edit_conflict: "Another page has updated this draft. Preserve your local edits and reload the latest draft.",
    studio_saved_draft_invalid: "The saved draft could not be validated.",
    studio_saved_draft_missing: "The saved draft could not be found.",
    studio_image_unknown: "The requested original image is not registered in this session.",
    studio_image_changed: "The original image has changed.",
    studio_image_outside_data_root: "The image is outside the permitted data directory.",
    studio_source_outside_data_root: "The source is outside the permitted data directory.",
    studio_source_outside_session: "The source is outside the original session.",
    studio_retake_candidate_incomplete: "The retake candidate lacks complete evidence.",
    studio_retake_candidate_identity_changed: "The retake candidate's application or window identity has changed.",
    studio_retake_candidate_action_unsupported: "The retake candidate's action is not supported.",
    studio_retake_candidate_frame_changed: "The retake candidate's original image has changed.",
    studio_retake_candidate_position_invalid: "The retake candidate's click position is invalid.",
    function_memory_catalog_busy: "The function catalog is busy. Wait for the current update to finish.",
    function_memory_not_found: "The function could not be found.",
    function_memory_revision_not_found: "The selected function version could not be found.",
    function_memory_revision_conflict: "The saved function version has changed. Reload it before editing.",
    function_memory_parent_revision_conflict: "The function's latest saved version has changed. Reload it before saving.",
    function_memory_disabled: "This function is disabled.",
    function_memory_activation_required: "This function version must be enabled before reuse.",
    function_memory_review_required: "Review this function before continuing.",
    function_memory_review_already_recorded: "A review has already been recorded for this version.",
    function_memory_required_input_missing: "A required input value is missing.",
    function_memory_input_type_invalid: "An input value has the wrong type.",
    function_memory_inputs_unknown: "The request contains unknown input parameters.",
    function_memory_prepared_context_unsupported: "This function does not support the supplied preparation context.",
    function_memory_runtime_session_invalid: "The selected Runtime session is invalid or unavailable.",
    function_memory_runtime_responses_invalid: "The Runtime response directory is invalid.",
    function_memory_runtime_source_unavailable: "The selected Runtime source is unavailable.",
    function_memory_runtime_source_changed: "The original Runtime source has changed. Reload the source list.",
    function_memory_original_input_not_successful: "The original input does not have a confirmed successful result.",
    function_memory_original_action_unsupported: "The original operation cannot be imported as a supported fixed step.",
    function_memory_original_double_click_unverified: "The original double-click lacks verified physical or dispatch evidence.",
    function_memory_original_frame_missing: "An original screenshot is missing.",
    function_memory_original_frame_changed: "An original screenshot has changed.",
    function_memory_original_frame_size_changed: "An original screenshot's dimensions have changed.",
    function_memory_original_receipt_changed: "The original execution receipt has changed.",
    function_memory_original_window_identity_mismatch: "The original window identities do not match.",
    function_memory_context_anchor_is_target: "The context anchor must be separate from the click target.",
    function_memory_edit_distinct_target_anchor_required: "Choose separate regions for the click target and context anchor.",
    function_memory_edit_no_changes: "There are no region changes to save.",
    function_memory_edit_original_image_changed: "The archived original image has changed.",
    function_memory_edit_source_head_changed: "The source version has changed. Reopen the function before editing.",
    function_memory_edit_step_not_found: "The step to edit could not be found.",
    function_memory_edit_existing_after_check_required: "The original completion check must be preserved.",
    function_memory_validation_run_not_completed: "The trial run is not complete.",
    function_memory_validation_run_changed: "The trial run has changed. Review the original run again.",
    function_memory_validation_run_unavailable: "The trial run is unavailable.",
    function_memory_validation_goal_not_proven: "The trial evidence does not establish the function's completion condition.",
    function_memory_validation_step_not_successful: "A trial step does not have a verified successful result.",
    function_memory_validation_original_input_unproven: "The trial's original input has not been verified.",
    function_memory_validation_evidence_changed: "The trial's original evidence has changed.",
    function_memory_handoff_not_found: "No handoff record was found for this run.",
    function_memory_handoff_next_not_ready: "The next function is not ready. Review the current result and handoff requirements.",
    function_memory_handoff_basis_changed: "The evidence used for this handoff has changed. Review the current handoff again.",
    function_memory_handoff_source_changed: "The original handoff source has changed. Review it again.",
    function_memory_handoff_source_binding_changed: "The original handoff source binding has changed.",
    function_memory_handoff_closed: "This handoff is already closed.",
    function_memory_handoff_agent_value_missing: "An Agent-provided value required by the next function is missing.",
    function_memory_handoff_choice_unknown: "The selected next function is not in this handoff's choices.",
    function_memory_handoff_mapping_source_missing: "A source value required by the handoff mapping is missing.",
    function_memory_handoff_mapping_type_invalid: "A handoff value has the wrong type for the next function.",
    function_memory_recording_owns_input: "The active recording still owns desktop input. Finish it before starting another operation.",
    function_memory_recording_already_active: "A recording is already active or awaiting cleanup.",
    function_memory_recording_cleanup_pending: "Recording resources have not finished cleaning up.",
    function_memory_recording_indicator_cleanup_pending: "The recording indicator has not finished closing.",
    function_memory_recording_unsettled_intent: "A recorded input is still being settled.",
    function_memory_recording_mode_change_unsettled: "The current recording state does not allow this mode change.",
    function_memory_recording_input_not_authorized_or_idle: "Recording requires authorization and an idle desktop session.",
    function_memory_recording_target_changed: "The recording target has changed. Check the selected application and window.",
    function_memory_recording_foreground_changed: "The foreground window has changed. Check the recording target.",
    function_memory_recording_selected_window_changed: "The selected recording window has changed.",
    function_memory_recording_id_already_used: "This recording ID is already in use. Preserve the original recording.",
    function_observed_click_requires_review: "This observed click requires Agent review before it can become a fixed step.",
    function_demonstration_incomplete: "The demonstration lacks complete evidence for a reusable step.",
    no_eligible_pre_input_frame: "No eligible screenshot was captured before this input.",
    no_eligible_post_input_frame: "No eligible screenshot was captured after this input.",
    awaiting_next_input_boundary: "Waiting for the next input boundary to finish this observation.",
    no_visual_evidence_for_event: "This event has no associated visual evidence.",
    post_input_stability_unconfirmed: "Visual stability after this input has not been confirmed.",
    context_anchor_miss: "The learned context anchor was not found.",
    target_not_found: "The click target was not found.",
    button_pair_geometry_changed: "The button has moved relative to its anchor.",
    viewport_changed_relearn_required: "This locator requires the original window size. Ask the agent to identify the target in the current window.",
    workflow_image_template_low_texture: "The selected image region lacks distinctive detail for reliable matching.",
  });

  const OWN = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
  const DIAGNOSTICS_ZH = Object.freeze({
    studio_ui_language_invalid: "不支持该展示语言，请选择中文或英文。",
    studio_display_preferences_invalid: "展示设置无效，请重新选择语言。",
    awaiting_execution_result: "原执行结果仍在等待中，请读取原请求的结果。",
    runtime_source_unreadable: "原运行来源不可读，请检查原记录。",
    runtime_source_invalid: "原运行来源未通过核对。",
    studio_draft_edit_conflict: "另一页面已更新草稿。请保留本地修改，再重新读取最新草稿。",
    studio_saved_draft_invalid: "已保存的草稿未通过核对。",
    studio_saved_draft_missing: "找不到已保存的草稿。",
    studio_image_unknown: "当前会话中没有登记所请求的原图。",
    studio_image_changed: "原图已改变，请检查原始记录。",
    studio_image_outside_data_root: "图片不在允许的数据目录内。",
    studio_source_outside_data_root: "来源不在允许的数据目录内。",
    studio_source_outside_session: "来源不属于原会话。",
    studio_retake_candidate_incomplete: "本轮重新示范的候选步骤缺少完整证据。",
    studio_retake_candidate_identity_changed: "候选步骤的应用或窗口身份已改变。",
    studio_retake_candidate_action_unsupported: "候选步骤的操作类型暂不支持。",
    studio_retake_candidate_frame_changed: "候选步骤的原图已改变。",
    studio_retake_candidate_position_invalid: "候选步骤的点击位置无效。",
    function_memory_catalog_busy: "功能目录正在更新，请等待当前更新完成。",
    function_memory_not_found: "找不到该功能。",
    function_memory_revision_not_found: "找不到所选功能版本。",
    function_memory_revision_conflict: "保存的功能版本已改变，请重新读取后再编辑。",
    function_memory_parent_revision_conflict: "最新保存版本已改变，请重新读取后再保存。",
    function_memory_disabled: "该功能已停用。",
    function_memory_activation_required: "复用前需要启用该功能版本。",
    function_memory_review_required: "请先核对该功能，再继续操作。",
    function_memory_review_already_recorded: "该版本已有核对记录。",
    function_memory_required_input_missing: "缺少必填的输入值。",
    function_memory_input_type_invalid: "输入值的类型不符合要求。",
    function_memory_inputs_unknown: "请求中包含未定义的输入参数。",
    function_memory_prepared_context_unsupported: "该功能不支持所提供的准备说明。",
    function_memory_runtime_session_invalid: "所选运行会话无效或不可用。",
    function_memory_runtime_responses_invalid: "运行回执目录无效。",
    function_memory_runtime_source_unavailable: "所选运行来源不可用。",
    function_memory_runtime_source_changed: "原运行来源已改变，请重新读取来源列表。",
    function_memory_original_input_not_successful: "原操作未成功完成或输入结果未确认。",
    function_memory_original_action_unsupported: "原操作不能导入为受支持的固定步骤。",
    function_memory_original_double_click_unverified: "原双击缺少已核对的物理点击或派发证据。",
    function_memory_original_frame_missing: "缺少原始截图。",
    function_memory_original_frame_changed: "原始截图已改变。",
    function_memory_original_frame_size_changed: "原始截图尺寸已改变。",
    function_memory_original_receipt_changed: "原始执行回执已改变。",
    function_memory_original_window_identity_mismatch: "原始窗口身份不一致。",
    function_memory_context_anchor_is_target: "定位参照必须与点击目标分开。",
    function_memory_edit_distinct_target_anchor_required: "请分别选择点击目标和定位参照区域。",
    function_memory_edit_no_changes: "没有需要保存的区域修改。",
    function_memory_edit_original_image_changed: "存档中的原图已改变。",
    function_memory_edit_source_head_changed: "来源版本已改变，请重新打开功能后再编辑。",
    function_memory_edit_step_not_found: "找不到要编辑的步骤。",
    function_memory_edit_existing_after_check_required: "需要保留原有的完成检查。",
    function_memory_validation_run_not_completed: "本轮试运行尚未完成。",
    function_memory_validation_run_changed: "试运行记录已改变，请重新核对原运行。",
    function_memory_validation_run_unavailable: "本轮试运行记录不可用。",
    function_memory_validation_goal_not_proven: "试运行证据尚不能证明功能的完成条件。",
    function_memory_validation_step_not_successful: "试运行中有步骤未确认成功。",
    function_memory_validation_original_input_unproven: "试运行的原始输入尚未核实。",
    function_memory_validation_evidence_changed: "试运行的原始证据已改变。",
    function_memory_handoff_not_found: "找不到本轮运行的交接记录。",
    function_memory_handoff_next_not_ready: "下一功能尚未就绪，请核对当前结果及交接要求。",
    function_memory_handoff_basis_changed: "交接依据已改变，请重新核对当前交接。",
    function_memory_handoff_source_changed: "原交接来源已改变，请重新核对。",
    function_memory_handoff_source_binding_changed: "原交接来源的绑定已改变。",
    function_memory_handoff_closed: "本次交接已经结束。",
    function_memory_handoff_agent_value_missing: "缺少下一功能所需的助手提供值。",
    function_memory_handoff_choice_unknown: "所选下一功能不在本次交接的候选项中。",
    function_memory_handoff_mapping_source_missing: "缺少交接映射所需的来源值。",
    function_memory_handoff_mapping_type_invalid: "交接值的类型不符合下一功能的要求。",
    function_memory_recording_owns_input: "当前录制仍占用桌面输入，请结束录制后再开始其他操作。",
    function_memory_recording_already_active: "已有录制正在进行或等待清理。",
    function_memory_recording_cleanup_pending: "录制资源尚未清理完毕。",
    function_memory_recording_indicator_cleanup_pending: "录制指示器尚未关闭。",
    function_memory_recording_unsettled_intent: "一项录制输入尚未结算。",
    function_memory_recording_mode_change_unsettled: "当前录制状态不允许切换模式。",
    function_memory_recording_input_not_authorized_or_idle: "录制需要操作授权且桌面会话处于空闲状态。",
    function_memory_recording_target_changed: "录制目标已改变，请核对所选应用和窗口。",
    function_memory_recording_foreground_changed: "前台窗口已改变，请核对录制目标。",
    function_memory_recording_selected_window_changed: "所选录制窗口已改变。",
    function_memory_recording_id_already_used: "该录制标识已被使用，请保留原录制。",
    function_observed_click_requires_review: "该观察点击需要助手核对，才能成为固定步骤。",
    function_demonstration_incomplete: "示范缺少可复用步骤所需的完整证据。",
    no_eligible_pre_input_frame: "输入前未取得符合要求的截图。",
    no_eligible_post_input_frame: "输入后未取得符合要求的截图。",
    awaiting_next_input_boundary: "正在等待下一次输入边界，以完成本次观察。",
    no_visual_evidence_for_event: "该事件没有关联的图像证据。",
    post_input_stability_unconfirmed: "尚未确认输入后的画面已稳定。",
    context_anchor_miss: "未找到学习时的定位参照。",
    target_not_found: "未找到点击目标。",
    button_pair_geometry_changed: "按钮与定位参照的相对位置已改变。",
    viewport_changed_relearn_required: "这一步的定位方式要求相同尺寸，请让助手根据当前画面确认目标。",
    workflow_image_template_low_texture: "所选区域缺少可可靠匹配的独特图像细节。",
  });
  const RETAKE_MESSAGES = new Set([
    "请选择本轮的一项成功记录，再确认替换。原步骤仍保留。",
    "原步骤仍保留。请先结束本轮示范；输入结果或资源释放未确认时不能替换或开始另一轮。",
  ]);
  const RECORDING_MESSAGES = new Set([
    "开始录制后，像平常一样操作软件。", "正在记录单击。可以继续示范。", "正在记录双击。可以继续示范。",
    "正在记录操作。可以继续示范。", "示范已暂停。先看最后一步是否已经完成，再决定是否继续。",
    "示范已结束。选中一步即可查看当时点了哪里，以及点击后的画面。",
    "正在结束示范，完成后即可开始下一次。", "正在整理刚才的操作。",
    "教学建议尚未应用。请核对原示范记录后刷新，系统会继续处理。",
  ]);
  const ZH = new Map(Object.entries(EN).map(([zh, en]) => [en, zh]));

  function chinese(value) {
    if (ZH.has(value)) return ZH.get(value);
    let match = /^(.*) (\d+) incomplete (?:step has|steps have) been excluded from reusable steps\.$/.exec(value);
    if (match && RECORDING_MESSAGES.has(ZH.get(match[1]))) return `${ZH.get(match[1])} 有 ${match[2]} 步没有记全，已从可重复执行的步骤中排除。`;
    match = /^(.*) Reconnecting only reads and restores the original session; it does not send the demonstration again\.$/.exec(value);
    if (match && RETAKE_MESSAGES.has(ZH.get(match[1]))) return `${ZH.get(match[1])} 重新连接只会读取和恢复原会话，不会重发示范。`;
    match = /^“([\s\S]*)” still needs the assistant's review\. The original operation has been preserved and cannot be replayed directly\.$/.exec(value);
    if (match) return `“${match[1]}”仍需助手处理；已保留原始操作，不能直接回放。`;
    match = /^Operation (\d+)$/.exec(value);
    return match ? `操作 ${match[1]}` : value;
  }

  function english(value) {
    if (OWN(EN, value)) return EN[value];
    let match = /^(.*) 有 (\d+) 步没有记全，已从可重复执行的步骤中排除。$/.exec(value);
    if (match && RECORDING_MESSAGES.has(match[1])) {
      return `${EN[match[1]]} ${match[2]} incomplete ${match[2] === "1" ? "step has" : "steps have"} been excluded from reusable steps.`;
    }
    match = /^(.*) 重新连接只会读取和恢复原会话，不会重发示范。$/.exec(value);
    if (match && RETAKE_MESSAGES.has(match[1])) {
      return `${EN[match[1]]} Reconnecting only reads and restores the original session; it does not send the demonstration again.`;
    }
    // Captured labels are user data: translate only the surrounding system text.
    match = /^“([\s\S]*)”仍需助手处理；已保留原始操作，不能直接回放。$/.exec(value);
    if (match) return `“${match[1]}” still needs the assistant's review. The original operation has been preserved and cannot be replayed directly.`;
    match = /^操作 (\d+)$/.exec(value);
    if (match) return `Operation ${match[1]}`;

    return value;
  }

  function diagnostic(value, en) {
    const code = /^([a-z][a-z0-9_]*)(?::[\s\S]*)?$/.exec(value)?.[1];
    if (!code || !(OWN(DIAGNOSTICS, code) || /^(?:studio_|function_memory_|function_demonstration_|function_observed_|task_plan_|session_input_|recording_|mixed_recording_|memory_|workflow_|capture_)[a-z0-9_]+$/.test(code))) return null;
    const explanation = en ? DIAGNOSTICS[code] || "The request could not be completed. Check the original record and diagnostic details."
      : DIAGNOSTICS_ZH[code] || "请求未能完成，请核对原记录和诊断详情。";
    // The suffix may be a user parameter, path or ID. Retain it byte for byte.
    return `${explanation} ${en ? "Diagnostic: " : "诊断："}${value}`;
  }

  return Object.freeze({
    text(value, lang) {
      if (typeof value !== "string") return value;
      const en = /^en(?:-|$)/i.test(lang || "");
      return diagnostic(value, en) || (en ? english(value) : chinese(value));
    },
  });
})();

if (typeof window !== "undefined") {
  window.StudioCopy = StudioCopy;
  window.StudioMessages = StudioMessages;
}
if (typeof document !== "undefined") {
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => mountStudio(), {once: true});
  else mountStudio();
}
