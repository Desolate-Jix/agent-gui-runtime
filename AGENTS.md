## 2026-11-12 功能记忆恢复 / Function-memory recovery

用户已恢复功能记忆开发，当前独立分支为 `codex/function-memory-capabilities`。复用归档中的必要模块和已维护执行代码，不恢复旧学习工作台入口。主 Agent 负责本次任务思考、数据/选区准备及业务核验；记忆仅包含稳定的软件功能步骤。当前计划见 `docs/development/FUNCTION_MEMORY_CAPABILITIES_PLAN_20261112.md`。以下 10 月封存条目是历史记录。

Function-memory development has resumed on an isolated branch. The Agent prepares variable task data and checks business results; memory reuses the fixed UI function. Preserve shared execution code and existing input gates; the retired workbench remains retired.

## 2026-10-18 学习开发暂缓 / Learning development paused

用户明确保留执行模式，只封存并移除学习模式。当前维护分支 `codex/dev-execution-maintained`；学习恢复必须从独立归档分支另开，不把旧学习主树覆盖执行主线。保留执行共享依赖和输入门禁，不因目录含 learn/learning 就整目录删除。详见 `docs/LEARNING_PAUSED.md`。

Keep execution mode; learning entrypoints are retired. Resume learning on a separate branch from the archive. Preserve shared execution dependencies and existing input gates. Earlier learning priorities below are historical.

## 2026-10-05 原生 Computer Use 禁用 / Native Computer Use disabled

- 禁止调用 Codex 原生 Computer Use、computer-use@openai-bundled 或 @oai/sky；不得为项目验收继续排查、复测或绕行使用该组件。项目桌面观察、截图及真实动作优先使用项目正式维护的截图/动作接口，并保留既有输入授权和门禁。浏览器 unified-computer-use 等无关能力不受此禁用影响。 / Do not invoke Codex native Computer Use, computer-use@openai-bundled or @oai/sky, or investigate/retest/work around that component for project acceptance. Use the project's maintained screenshot and action interfaces for project desktop observation and real input, preserving existing authorization and gates. Unrelated browser/unified-computer-use capabilities remain unchanged.

# Execution caller scheduling / 执行调用方调度

These instructions supplement, rather than replace, the user's project instructions. / 本文件补充用户项目规则，不替代其权限、测试顺序和数据完整性要求。

- For live GUI tasks, follow `AGENT_GUIDE.md` → `Caller scheduling`: prepare known independent fields together, keep one input owner and one live MCP connection, and read pending results promptly using the original request ID. / 实机任务遵循调用方调度章节：预先整理已知独立字段，同一时间仅一个输入执行者，保持同一 MCP 连接，及时读取原 ID 的 pending 结果。
- Do not insert code searches, full-log dumps, unrelated documentation work or model research between healthy action batches. Interrupt for genuine failures or missing evidence; never skip result inspection. / 正常批次间不插入代码搜索、完整日志输出、无关文档或模型调研；真实失败或证据不足时中断，不省略结果核对。
- Missing personal data blocks only dependent fields. Reuse confirmed values; do not invent them. Prepare future labels/values, not stale coordinates or speculative actions. / 缺失资料只阻塞依赖字段，复用已确认值但不猜填；提前准备标签和值，不预存过期坐标或猜测后续动作。
- Follow the installed server contract, not unreleased source defaults. Never resend input to extend a receipt wait. / 按实际服务端版本调用，不把未发布源码默认值当已生效；不得为延长等待重新提交输入。
- Report executor time, caller gaps and explicitly measured user-wait time separately. Unknown time is unclassified, not model inference. / 分开报告执行耗时、调用方空档和有记录的用户等待；未分类时间不得写成模型推理时间。

- For Codex agent-gui-runtime delegated vision, read `skills/codex-vision-session/SKILL.md`: reuse the existing visual worker ID and continue with `followup_task`; do not spawn per screenshot. / Codex 使用本项目委派识图时，读取上述项目技能，复用已有视觉子 Agent ID，以 `followup_task` 续接，不逐图新建。此规则仅适配 Codex，其他客户端遵循各自委派机制。
