"""Build the language-specific technical workflow SVGs (no desktop input)."""
import argparse
from html import escape
import os
from pathlib import Path

from PIL import ImageFont

ROOT = Path(__file__).resolve().parent
HISTORY_EXEC = "https://github.com/Desolate-Jix/agent-gui-runtime/blob/61bd8dad0e133e19f8c6e0da152b25258bd3954e/README.md#L29-L48"
HISTORY_LAYERS = "https://github.com/Desolate-Jix/agent-gui-runtime/blob/7d5e3773d1f03468393a84c9444c8b4eda6913c0/docs/gui-agent-runtime-layer-map.svg"
COLORS = {
    "agent": ("#edf7f0", "#8cb59d", "#215f42"),
    "runtime": ("#eef5fb", "#9cb6d0", "#315c80"),
    "model": ("#f4effa", "#b7a4cf", "#63458c"),
    "review": ("#fff6e7", "#cda96c", "#88521b"),
    "stop": ("#fff0ed", "#d5a59b", "#923e2c"),
}


class Diagram:
    def __init__(self, mode, language, height, font_path):
        self.mode, self.language, self.height = mode, language, height
        self.lines, self.cards, self.labels = [], [], []
        self.font_path = font_path
        self.fonts = {}

    def t(self, en, zh):
        return en if self.language == "en" else zh

    def font(self, size):
        if size not in self.fonts:
            self.fonts[size] = ImageFont.truetype(str(self.font_path), int(size))
        return self.fonts[size]

    def wrap(self, value, size, width):
        font = self.font(size)
        result = []
        for paragraph in value.split("\n"):
            rest = paragraph
            while rest:
                if font.getlength(rest) <= width:
                    result.append(rest)
                    break
                end = 1
                while end < len(rest) and font.getlength(rest[: end + 1]) <= width:
                    end += 1
                split = rest.rfind(" ", 0, end + 1)
                if split > end // 2:
                    end = split
                result.append(rest[:end].rstrip())
                rest = rest[end:].lstrip()
        return result

    def text(self, x, y, value, size=18, color="#243f4b", weight=400, anchor="start"):
        return f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" font-weight="{weight}" text-anchor="{anchor}">{escape(value)}</text>'

    def section(self, y, en, zh, note_en="", note_zh=""):
        self.labels.append(f'<path d="M44 {y+18} H1756" stroke="#d7e1dc" stroke-width="1.3"/>')
        title=self.t(en,zh)
        width=self.font(25).getlength(title)+14
        self.labels.append(f'<rect x="40" y="{y-29}" width="{width}" height="38" fill="#fafbf8"/>')
        self.labels.append(self.text(44, y, title, 25, "#244a42", 700))
        if note_en:
            self.labels.append(self.text(1756, y, self.t(note_en, note_zh), 17, "#60756e", anchor="end"))

    def card(self, key, x, y, w, h, title, body, kind="runtime", title_size=22, body_size=18):
        title_lines = self.wrap(self.t(*title), title_size, w - 34)
        body_lines = self.wrap(self.t(*body), body_size, w - 34)
        baseline = y + 29
        bottom = baseline + (len(title_lines) - 1) * 27 + 31 + (len(body_lines) - 1) * 24
        if bottom > y + h - 13:
            raise ValueError(f"{self.language}:{key} needs {bottom-y+14}px, has {h}px: {title_lines} {body_lines}")
        fill, stroke, ink = COLORS[kind]
        out = [f'<g id="{key}" data-card="true" data-x="{x}" data-y="{y}" data-w="{w}" data-h="{h}">',
               f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="13" fill="{fill}" stroke="{stroke}" stroke-width="1.7"/>']
        for line in title_lines:
            out.append(self.text(x + 17, baseline, line, title_size, ink, 650))
            baseline += 27
        baseline += 4
        for line in body_lines:
            out.append(self.text(x + 17, baseline, line, body_size))
            baseline += 24
        out.append("</g>")
        self.cards.append("".join(out))

    def edge(self, points, label=None, at=None, kind="normal", dashed=False):
        ink = "#9b6530" if kind == "review" else "#496c73"
        line = "M " + " L ".join(f"{x} {y}" for x, y in points)
        marker = "warn" if kind == "review" else "arrow"
        dash = ' stroke-dasharray="7 5"' if dashed else ""
        self.lines.append(f'<path d="{line}" fill="none" stroke="{ink}" stroke-width="2.4" stroke-linejoin="round" marker-end="url(#{marker})"{dash}/>')
        if label and at:
            value = self.t(*label)
            width = max(50, self.font(17).getlength(value) + 14)
            self.labels.append(f'<rect x="{at[0]-width/2:.1f}" y="{at[1]-18}" width="{width:.1f}" height="24" rx="4" fill="#fafbf8"/>')
            self.labels.append(self.text(at[0], at[1], value, 17, ink, 600, "middle"))

    def finish(self):
        execution = self.mode == "execution"
        title = self.t("Execution · technical flow", "执行模式 · 技术流程") if execution else self.t("Function memory · technical flow", "功能记忆 · 技术流程")
        subtitle = self.t("Maintained execution contracts · use the installed server's actual capabilities", "维护中的执行合同 · 以实际服务端能力与返回字段为准") if execution else self.t("Current experimental source branch · codex/function-memory-capabilities", "当前实验源码分支 · codex/function-memory-capabilities")
        source = self.t("Historical source: README flowchart · 61bd8dad · 2026-10 (read online)", "历史来源：README 执行图 · 61bd8dad · 2026-10（联网查看）") if execution else self.t("Historical source: bilingual layer map · 7d5e3773 · 2026-05-14 (read online)", "历史来源：双语分层图 · 7d5e3773 · 2026-05-14（联网查看）")
        note = self.t("Historical diagrams keep their original scope; they are references, not current acceptance evidence.", "旧图保留原有范围，仅作历史参考，不作为当前版本验收证据。")
        history = HISTORY_EXEC if execution else HISTORY_LAYERS
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="1800" height="{self.height}" viewBox="0 0 1800 {self.height}" lang="{self.language}" role="img" aria-labelledby="title desc">',
               f'<title id="title">{escape(title)}</title><desc id="desc">{escape(subtitle)}</desc>',
               '<defs><marker id="arrow" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto" markerUnits="userSpaceOnUse"><path d="M0 0 L9 5 L0 10Z" fill="#496c73"/></marker><marker id="warn" markerWidth="10" markerHeight="10" refX="8" refY="5" orient="auto" markerUnits="userSpaceOnUse"><path d="M0 0 L9 5 L0 10Z" fill="#9b6530"/></marker></defs>',
               '<style>text{font-family:"Segoe UI","Microsoft YaHei",Arial,sans-serif}a{text-decoration:underline}</style>',
               f'<rect width="1800" height="{self.height}" fill="#fafbf8"/>',
               '<rect width="1800" height="125" fill="#133d3b"/>',
               self.text(44, 45, title, 38, "#fff", 700), self.text(44, 88, subtitle, 21, "#dcefe6"),
               *self.lines, *self.cards, *self.labels,
               f'<a href="{escape(history, quote=True)}" target="_blank" rel="noopener">{self.text(44, self.height-50, source, 18, "#235e4a", 600)}</a>',
               self.text(44, self.height-21, note, 17, "#60756e"), '</svg>']
        (ROOT / f"{self.mode}-detail-{self.language}.svg").write_text("\n".join(out), encoding="utf-8", newline="\n")


def execution(language, font_path):
    d = Diagram("execution", language, 2910, font_path)
    c, e = d.card, d.edge
    d.section(165, "1  Connect, authorize and bind", "1  接入、授权与绑定")
    c("task",44,205,385,150,("Main defines this task","Main 定义本次任务"),("Goal, app, data and next action.\nMain keeps business decisions.","明确目标、应用、数据与下一步动作。\n业务判断由 Main 负责。"),"agent")
    c("transport",486,205,385,150,("Caller → MCP transport","调用方 → MCP 接入"),("stdio or authenticated local HTTP.\nPersistent JSONL client wraps MCP;\nit is not itself an MCP server.","stdio 或鉴权的本机 HTTP。\n持久 JSONL 客户端包装 MCP；\n它自身不是 MCP 服务端。"))
    c("host",928,205,385,150,("One live Runtime session","同一活跃 Runtime 会话"),("One connection and one input owner.\nBind real window handle/process.\nKeep original command identities.","保持一个连接和一个输入执行者。\n绑定真实窗口句柄与进程。\n保留原命令身份。"))
    c("config",1370,205,385,150,("Explicit source + permission","明确来源与输入权限"),("Select source/profile and capabilities.\nImage support does not grant input.\nUnknown support: stop, no fallback.","明确视觉来源、配置与客户端能力。\n支持读图不等于获得输入授权。\n能力未知就停止，不静默换路线。"))
    for x in [429,871,1313]: e([(x,280),(x+55,280)])
    d.section(405,"2  Fresh evidence → one selected vision route","2  新鲜证据 → 明确选择的一种视觉路线")
    source=[(44,"current",("agent_current","agent_current"),("Current Agent reads original image.\nReturn a bound candidate; continue\nthe original command. Managed alias\nhas its own supported click contract.","当前 Agent 读取原始截图，\n回传绑定候选并续接原命令。\n高层适配入口的基础点击\n另有明确支持范围。")),
            (486,"delegate",("agent_delegate","agent_delegate"),("Client uses its selected visual worker.\nReuse that worker in this GUI task.\nResolve pending_grounding's ID;\nno per-image model/session switch.","客户端使用已选定的视觉工作者。\n连续任务复用该工作者。\n回传 pending_grounding 的原 ID；\n不逐图更换模型或会话。")),
            (928,"api",("external_api","external_api"),("Explicit image endpoint and profile.\nValidate grounding.v1, image binding,\ngeometry and returned coordinates.\nNo local model is started.","显式图像端点与配置。\n校验 grounding.v1、截图绑定、\n几何范围和返回坐标。\n不启动本地模型。")),
            (1370,"local",("local","local"),("Prepared local model + dependencies.\nUse the selected locator contract.\nNative/UIA evidence only through\nits explicitly supported route.","已准备的本地模型与依赖。\n按所选定位合同执行。\n原生／UIA 证据仅沿\n明确支持的路线使用。"))]
    for x,key,title,body in source:
        c(key,x,465,385,180,title,body,"model" if key in {"delegate","api"} else "agent" if key=="current" else "runtime")
        e([(1562,355),(1562,435),(x+192,435),(x+192,465)])
        e([(x+192,645),(x+192,685),(900,685),(900,770)])
    c("bound",690,770,420,105,("Bound target proof","绑定的目标证明"),("Original image/hash, window and candidate.\nUse this source's supported proof route.","原图／摘要、窗口与候选绑定。\n按本来源支持的核验路线处理。"))
    d.section(925,"3  Pre-action check and explicit Main recovery","3  输入前核验与 Main 明确恢复","Model pass never grants input permission","模型通过不产生输入授权")
    xs=[44,390,736,1082,1428]
    c("pre_decision",xs[0],980,310,180,("Decision · target","Decision · 目标"),("Only if explicitly configured\nand eligible for this route.\nAsk one target-match question.\nPass skips ordinary review.","仅在显式配置且本路线\n满足条件时调用。\n只判断当前目标。\n通过则跳过普通复核。"),"model")
    c("pre_ordinary",xs[1],980,310,180,("One ordinary review","一次普通复核"),("On valid nonpass only.\nSame images and question;\nno new capture or grounding.\nDefault role: ordinary Luna.","仅对有效未通过触发。\n使用同一组图和问题；\n不重新截图或定位。\n默认角色为普通 Luna。"),"model")
    c("pre_main",xs[2],980,310,180,("Original Main · before","原 Main · 输入前"),("Eligible authenticated nonpass:\nread original candidate/image\nand returned review controls.\nNo click during review.","符合条件的已认证未通过：\n查看原候选、原图与\n实际返回的审核控制。\n审核本身不点击。"),"review")
    c("pre_continue",xs[3],980,310,180,("Review → continue","审核 → 单独继续"),("Review original packet first.\nThen continue original wait.\nFresh capture checks the same\ncandidate; one-use approval.","先审核原包，\n再显式继续原等待。\n新截图核对同一候选；\n批准能力仅用一次。"),"review")
    c("gates",xs[4],980,310,180,("Existing input gates","原有输入门禁"),("Permission, owner, window,\nfreshness, geometry, visibility,\ncancel state and deadline.\nChanged/stale: no input.","权限、执行者、窗口、\n新鲜度、几何、可见性、\n取消状态与截止时间。\n变化或失效时不输入。"))
    e([(900,875),(900,890),(34,890),(34,1067),(44,1067)],("Configured Decision route","已配置 Decision 的路线"),(430,884))
    e([(1110,823),(1765,823),(1765,1067),(1738,1067)],("Supported current / native / memory proof","支持的当前 Agent／原生／记忆证明"),(1435,815))
    for i,label in [(0,("Nonpass","未通过")),(1,("Still nonpass","仍未通过")),(2,("Approve","审核通过")),(3,("Explicit","显式续行"))]:e([(xs[i]+310,1067),(xs[i+1],1067)],label,(xs[i]+328,965),"review")
    e([(199,1160),(199,1200),(1583,1200),(1583,1160)],("Pass","通过"),(530,1194))
    e([(545,1160),(545,1225),(1583,1225),(1583,1160)],("Pass","通过"),(1110,1219))
    c("pre_stop",736,1270,656,75,("Reject / invalid evidence → stop before input","拒绝／证据无效 → 输入前停止"),("Keep the no-input receipt; no invented continuation ticket.","保留未输入回执；不补造续行票据。"),"stop",20,17)
    e([(891,1160),(891,1270)],("Reject","拒绝"),(926,1248),"review")
    e([(1237,1160),(1237,1270)],("Stale / cancel","失效／取消"),(1290,1248),"review")
    e([(44,1130),(20,1130),(20,1310),(736,1310)],("Protocol / proof error: no ticket","协议／证明错误：无续行票据"),(385,1302),"review",True)
    d.section(1400,"4  One dispatch → original after-evidence","4  一次派发 → 原始后图证据")
    c("dispatch",1240,1455,480,135,("Dispatch original action once","原动作只派发一次"),("Record click/type/submit phases separately.\nNever resend input just to extend a wait.","区分点击、键入、提交的实际阶段。\n不得为延长等待重新提交输入。"))
    c("after",660,1455,480,135,("Read original receipt + after image","读取原回执与操作后原图"),("Completed input has authenticated after-evidence.\nInflight input has no completed after-image yet.","已完成输入具有认证后的原始后图。\n正在派发不能冒充已有完成后图。"))
    c("result_proof",80,1455,480,135,("Check the requested step result","核对本步规定结果"),("Use the applicable result proof.\nText entry success is not a whole-task result.","使用本路线适用的结果证明。\n文字输入成功不等于整个任务成功。"))
    e([(1583,1160),(1755,1160),(1755,1425),(1480,1425),(1480,1455)])
    e([(1240,1523),(1140,1523)]);e([(660,1523),(560,1523)])
    d.section(1660,"5  Post-action check, review and next-step decision","5  输入后核验、审核与后续步骤")
    c("post_decision",xs[0],1715,310,180,("Decision · result","Decision · 结果"),("One current-step condition.\nFor visual replacement:\ncheck requested text before\nany pending Enter suffix.","只判断本步条件。\n视觉替换输入时，\n先核对规定文字，\n再处理待执行的回车后缀。"),"model")
    c("post_ordinary",xs[1],1715,310,180,("One ordinary review","一次普通复核"),("Only on valid nonpass.\nSame original result evidence.\nA pass adopts this check;\notherwise hand back to Main.","仅对有效未通过触发。\n仍用同一份原结果证据。\n通过后采用本次核验；\n否则交回原 Main。"),"model")
    c("post_main",xs[2],1715,310,180,("Original Main · after","原 Main · 输入后"),("Only an eligible live wait\nwith settled input and\noriginal bound after-image.\nUnknown input is ineligible.","仅限符合条件的活跃等待，\n原输入已结算且\n具有绑定的原后图。\n输入未知不能进入此通道。"),"review")
    c("post_continue",xs[3],1715,310,180,("Review → continue","审核 → 单独继续"),("Use returned original IDs.\nNo retyping or click replay.\nGate any unfinished suffix;\nthen check its actual result.","使用实际返回的原 ID。\n不重复键入或点击。\n未执行后缀仍须过门禁，\n再核对其实际结果。"),"review")
    c("step_settled",xs[4],1715,310,180,("Step outcome settled","本步结果已结算"),("Keep actual input facts\nand separate model/Main facts.\nA failed/unknown receipt\nis never relabeled as success.","保留真实输入事实，\n分开记录模型与 Main 结论。\n失败或未知回执\n不能改标为成功。"))
    e([(320,1590),(320,1630),(34,1630),(34,1802),(44,1802)])
    e([(500,1590),(500,1645),(1583,1645),(1583,1715)],("Supported Agent / native / local proof","支持的 Agent／原生／本地证明"),(1280,1637))
    for i,label in [(0,("Nonpass","未通过")),(1,("Still nonpass","仍未通过")),(2,("Approve","审核通过")),(3,("Explicit","显式续行"))]:e([(xs[i]+310,1802),(xs[i+1],1802)],label,(xs[i]+328,1700),"review")
    e([(199,1895),(199,1935),(1583,1935),(1583,1895)],("Pass","通过"),(530,1929))
    e([(545,1895),(545,1960),(1583,1960),(1583,1895)],("Pass","通过"),(1110,1954))
    c("post_stop",736,2005,656,75,("Reject / protocol error → stop, no replay","拒绝／协议错误 → 停止且不重放"),("Retain original facts and use only an actual available recovery contract.","保留原事实，仅使用实际可用的恢复合同。"),"stop",20,17)
    e([(891,1895),(891,2005)],("Reject","拒绝"),(929,1986),"review")
    c("next",1428,2030,310,105,("More steps?","还有后续步骤？"),("Yes → fresh evidence.\nNo → Main checks task goal.","有 → 读取新证据。\n无 → Main 核对任务目标。"),"agent",21,18)
    e([(1583,1895),(1583,2030)])
    e([(1738,2075),(1780,2075),(1780,725),(900,725),(900,770)],("Yes","有"),(1755,2020))
    c("business",1428,2180,310,115,("Main verifies task result","Main 核验业务结果"),("Inspect original final evidence.\nTask result ≠ cleanup result.","查看最终原始证据。\n分开报告任务结果与清理。"),"agent",20,17)
    e([(1583,2135),(1583,2180)],("No","无"),(1620,2160))
    d.section(2350,"6  Original receipt lifecycle — every command","6  每条原命令的回执生命周期")
    c("receipt",740,2400,320,100,("Original command status","读取原命令状态"),("New status ID; original command ID.","查询用新外层 ID；原命令 ID 不变。"),"runtime",20,17)
    e([(1480,1590),(1480,1610),(20,1610),(20,2368),(900,2368),(900,2400)],("Each submitted command","每条已提交命令"),(345,2385),dashed=True)
    e([(1064,1345),(1064,1365),(10,1365),(10,2450),(740,2450)],kind="review",dashed=True)
    e([(1064,2080),(1064,2160),(1200,2160),(1200,2380),(900,2380),(900,2400)],kind="review",dashed=True)
    e([(1583,2295),(1583,2320),(1090,2320),(1090,2450),(1060,2450)])
    states=[(44,"pending",("Running / pending","运行中／pending"),("Poll original status/result promptly.\nRead pending evidence and controls.\nNever resubmit to wait longer.","及时回读原状态与结果。\n查看等待证据和实际控制。\n不为多等一会重新提交输入。"),"runtime"),
            (485,"unknown",("Unknown / partial input","未知／部分输入"),("Keep original phase facts; no replay.\nRead back the original receipt.\nLost connection: operator recovery.","保留原阶段事实，不重放。\n回读原票据查明实际结果。\n原连接丢失时需操作员恢复。"),"stop"),
            (926,"cancel",("Cancellation requested","已请求取消"),("Use original cancel control.\nPoll until a real terminal state.\nCancellation cannot roll back input.","使用原取消控制。\n轮询至真实终态。\n取消不能撤回已发生的输入。"),"review"),
            (1367,"terminal",("Confirmed terminal state","已确认真实终态"),("completed / failed / cancelled.\nInspect result and owned resources.\nThen perform session cleanup.","completed／failed／cancelled。\n核对结果及本任务自有资源。\n随后执行会话清理。"),"runtime")]
    for x,key,title,body,kind in states:
        c(key,x,2570,389,150,title,body,kind,21,18)
        e([(900,2500),(900,2530),(x+194,2530),(x+194,2570)])
    # A pending read, unknown readback and cancellation poll all retain this receipt owner.
    e([(44,2645),(28,2645),(28,2450),(740,2450)],("Read back, never replay","回读，不重放"),(375,2440),dashed=True)
    e([(485,2670),(460,2670),(460,2515),(700,2515),(700,2480),(740,2480)],("If connected: read back","原连接可用时回读"),(570,2508),dashed=True)
    e([(1315,2670),(1340,2670),(1340,2515),(1100,2515),(1100,2480),(1060,2480)],("Poll to terminal","轮询至终态"),(1220,2508),dashed=True)
    c("cleanup",44,2750,1712,90,("Close owned windows → stop → verify cleanup → release owner","关闭自有窗口 → 停止 → 核对清理 → 释放执行者"),("host_alive=false · pending_ids=[] · cleanup_verified=true (or proven never-started HTTP exception)","host_alive=false · pending_ids=[] · cleanup_verified=true（或已证明从未启动的 HTTP 例外）"),"runtime",20,18)
    e([(1561,2720),(1561,2750)])
    d.finish()


def learning(language, font_path):
    d=Diagram("learning",language,2580,font_path)
    c=lambda *args, **kwargs: d.card(*args, title_size=21, body_size=17, **kwargs)
    e=d.edge
    d.section(170,"1  Teach from real evidence, not a guessed action list","1  从真实证据教学，而非猜测动作列表")
    c("human",120,225,650,170,("Human demonstration","真人示范"),("Use the existing desktop permission and recording path.\nKeep original before/after images and actual action phases.\nTyping/paste becomes a parameter slot, not a captured default.","使用原有桌面授权与录制入口。\n保留前后原图和真实动作阶段。\n键入／粘贴成为参数位，不读取为参数默认值。"),"agent")
    c("agent_source",1030,225,650,170,("Agent's completed Runtime operation","Agent 已完成的 Runtime 操作"),("Import successful, settled steps with bound original images.\nKeep original session/window/receipt provenance.\nMissing, changed, failed, pending or unknown evidence is ineligible.","导入已成功结算且绑定原图的操作。\n保留原会话、窗口和回执来源。\n缺图、变化、失败、pending 或未知证据不得冒充成功。"),"agent")
    c("evidence",600,460,600,110,("Read and classify the actual demonstration","读取并解释真实示范"),("Agent interprets original images against the function goal.\nAsk the user only when evidence cannot distinguish intent.","Agent 结合原图与功能目标解释有歧义的步骤。\n仅在证据无法区分意图时向用户确认。"),"agent")
    e([(445,395),(445,425),(900,425),(900,460)]);e([(1355,395),(1355,425),(900,425),(900,460)])
    d.section(635,"2  Separate variable task preparation from stable software steps","2  区分可变任务准备与固定软件步骤")
    c("variable",80,700,480,170,("Variable data / selection → Agent","变化数据／选区 → Agent"),("Choose this task's table, range, values or path.\nDescribe preparation; do not memorize training coordinates.\nParameter values are supplied on each run.","决定本次表格、选区、文字或路径。\n说明准备要求，不记死训练数据坐标。\n每次运行另行提供参数值。"),"agent")
    c("fixed",660,700,480,170,("Stable UI function → memory","稳定 UI 功能 → 记忆"),("Named, ordered software operations.\nDefine the target, anchor and local step result.\nKeep the supported app/context and start state.","有名称、有顺序的软件操作。\n定义目标、参照与本步局部结果。\n保留支持的应用、上下文与起始状态。"))
    c("unresolved",1240,700,480,170,("Mixed / unresolved → interpret first","混合／待判断 → 先解释"),("Inspect the original before/after evidence.\nSplit around intervening variable preparation.\nUnresolved middle steps block whole-function replay.","查看原始前后证据。\n在中途可变准备处拆开固定功能。\n未解释的中间步骤阻止整段直接回放。"),"review")
    for center in [320,900,1480]:e([(900,570),(900,665),(center,665),(center,700)])
    e([(1480,870),(1480,920),(900,920),(900,870)],("Resolved fixed steps","已解释的固定步骤"),(1195,914))
    d.section(980,"3  Save → review → real trial → explicit enable","3  保存 → 审核 → 真实试跑 → 显式启用","Editing a revision restarts these gates","新修订重新走这些门禁")
    c("draft",80,1040,480,180,("Save an immutable draft revision","保存不可变草稿修订"),("Store definitions, templates and source-image bindings.\nKeep inputs separate from prepared_context.\nA preview uses archived pixels only; it grants no input.","保存定义、模板及来源截图绑定。\ninputs 与 prepared_context 分开。\n预览仅使用存档像素，不授予真实输入。"))
    c("revision",660,1040,480,180,("Check the selected revision","核对所选修订"),("New edits require the current parent revision hash.\nA new revision does not inherit review or enablement.\nThe prior enabled revision stays separately available.","编辑需提供当前父修订摘要。\n新修订不继承审核或启用状态。\n原已启用修订仍单独保留。"))
    c("review",1240,1040,480,180,("Explicit review → reviewed","明确审核 → reviewed"),("Review the goal, evidence and fixed steps.\nConfirm preparation and completion rules.\nRecord the actual reviewer. Review sends no input.","审核目标、来源证据与可执行步骤。\n确认准备要求及完成规则。\n按真实审核者留痕；审核不操作软件。"),"review")
    e([(900,870),(900,945),(320,945),(320,1040)])
    e([(560,1130),(660,1130)]);e([(1140,1130),(1240,1130)])
    c("trial_prepare",1240,1320,480,180,("Prepare and compile a trial","准备并编译试运行"),("Prepare a fresh real app start state and task data.\nCompile this reviewed revision in mode=trial.\nCompilation alone sends no desktop input.","准备真实软件的新起始状态与任务数据。\n以 mode=trial 编译这个已审核修订。\n编译自身不发送桌面输入。"),"agent")
    c("trial",660,1320,480,180,("Run the real trial in the original session","在原会话真实试跑"),("Submit returned start_command through instant_run.\nUse existing window/input/cancel gates and receipts.\nMatch target+anchor, execute and check original after-images.","把返回的 start_command 交给 instant_run。\n沿用窗口、输入、取消门禁与回执。\n匹配目标与参照，执行并核对原后图。"))
    c("trial_proof",80,1320,480,180,("Authenticate completed trial evidence","认证已完成试跑证据"),("Same host session, exact revision and frozen plan.\nAll input settled; every step and final goal proved.\nCaller success=true or a preview cannot substitute.","同一宿主会话、确切修订与冻结计划。\n输入均已结算，全部步骤和最终目标有证明。\n调用方 success=true 或预览不能替代。"))
    e([(1480,1220),(1480,1320)]);e([(1240,1410),(1140,1410)]);e([(660,1410),(560,1410)])
    c("enable",80,1610,480,180,("Explicit enable → enabled revision","显式启用 → enabled 修订"),("Enable validates the real completed trial ID.\nReuse compiles only an eligible enabled revision.\nDisable blocks future admission; it does not undo active input.","启用时校验真实完成的试跑 ID。\n复用只编译符合条件的已启用修订。\n停用阻止后续准入，不撤回进行中的输入。"),"review")
    c("reuse",660,1610,480,180,("Next task: prepare + compile reuse","后续任务：准备并编译复用"),("Agent supplies fresh data, range and parameter values.\nQuery an explicit enabled revision; compile mode=reuse.\nprepared_context is a declaration, not verified task truth.","Agent 提供新的数据、选区和参数值。\n选定已启用修订，以 mode=reuse 编译。\nprepared_context 是声明，不是任务已核验结论。"),"agent")
    c("run",1240,1610,480,180,("Execute fixed UI steps continuously","连续执行固定 UI 步骤"),("Fresh target+anchor proof before input.\nVerify each local result and the plan completion condition.\nNormal image matches need no extra ordinary-model check.","输入前用新图证明目标与参照。\n逐步核验局部结果和整体完成条件。\n正常图像命中不额外加普通模型复核。"))
    e([(320,1500),(320,1610)]);e([(560,1700),(660,1700)]);e([(1140,1700),(1240,1700)])
    e([(80,785),(30,785),(30,1840),(900,1840),(900,1790)],("Agent preparation remains outside the memory","Agent 的任务准备始终在记忆之外"),(540,1833),dashed=True)
    d.section(1900,"4  Return the business decision to the original Agent","4  将业务判断交回原 Agent")
    c("outcome",1240,1960,480,180,("Return original function_outcome","返回 function_outcome 与原证据"),("Fixed UI completion is the function result.\nRead the original receipt and final after-image.\nAgent must still verify this task's data.","固定 UI 序列完成只代表功能结果。\n读取原 outcome、回执与最终后图。\n它不证明本次任务数据正确。"))
    c("business",660,1960,480,180,("Main checks this task's business result","Main 核验本次业务结果"),("Check the chart/range/value against the current goal.\nThen choose another enabled function, revise the task or stop.\nOptional handoff records this decision; it performs no input.","按当前目标核对图表、选区与实际值。\n再选另一个已启用功能、修改任务或停止。\n可选 handoff 记录此判断；它本身不输入。"),"agent")
    c("finish",80,1960,480,180,("Next function or complete the task","继续下个功能或完成任务"),("Next function needs its own fresh preparation and gates.\nFor completion, report business result separately.\nSettle original input and verify owned-session cleanup.","下个功能仍需新的任务准备与门禁。\n结束时单独报告业务核验结果。\n结算原输入并核对自有会话清理。"),"agent")
    e([(1480,1790),(1480,1960)]);e([(1240,2050),(1140,2050)]);e([(660,2050),(560,2050)])
    e([(80,2050),(50,2050),(50,1870),(900,1870),(900,1790)],("Next enabled function","下个已启用功能"),(465,1864),dashed=True)
    d.section(2220,"5  Failure and review keep the original execution facts","5  异常与审核保留原始执行事实")
    c("failure",1240,2280,480,180,("No match / ambiguity / result unproved","未命中／歧义／结果未证明"),("Stop; retain original IDs and evidence.\nSeparate no-input rejection from partial/unknown.\nPending: read original receipts, never resend.","停止固定序列，保留原 ID 与证据。\n输入前拒绝与输入未知／部分输入须区分。\npending 仅回读原票据，不重发输入。"),"stop")
    c("main_recovery",660,2280,480,180,("Original Main: inspect and decide","原 Main：核图并判断"),("Valid original packet → review → explicit continue.\nUnknown input cannot be approved as success.\nCancel original job; confirm a real terminal state.","使用有效原审核包并显式继续原等待。\n输入未知不能靠审核标签变成成功事实。\n经原控制取消，并确认真实终态。"),"review")
    c("repair",80,2280,480,180,("New revision to repair, or stop","新建修订修复，或停止"),("Changes need save → review → trial → enable.\nNo default model fallback or input replay.\nStop: close owned windows and verify cleanup.","功能变化后重新保存、审核、试跑、启用。\n不默认调用模型兜底，不自动重放输入。\n停止时关闭自有窗口、停宿主并核对清理。"),"review")
    e([(900,1500),(900,1540),(1760,1540),(1760,2370),(1720,2370)],("Trial / run failure","试跑／运行异常"),(1510,2190),"review",True)
    e([(1720,1700),(1760,1700),(1760,2370),(1720,2370)],kind="review",dashed=True)
    e([(1240,2370),(1140,2370)],kind="review");e([(660,2370),(560,2370)],kind="review")
    e([(80,2370),(18,2370),(18,1010),(320,1010),(320,1040)],("New draft","新草稿"),(305,1004),"review",True)
    d.labels.append(d.text(44,2502,d.t("Current: function-only memory. Historical full learning workbench / PathGraph entrypoints remain retired.","目前：仅记忆固定软件功能。历史完整学习工作台与 PathGraph 入口仍封存。"),19,"#5c6d65",600))
    d.finish()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--font", type=Path,
        default=Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc",
        help="Installed Latin/CJK font file; defaults to Windows Microsoft YaHei.",
    )
    args = parser.parse_args()
    if not args.font.is_file():
        parser.error("A Latin/Simplified Chinese font is required. Pass its file with --font.")
    for language in ("en", "zh-CN"):
        execution(language, args.font)
        learning(language, args.font)
    print("Built four technical workflow SVGs.")
