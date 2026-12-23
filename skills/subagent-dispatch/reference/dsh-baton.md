# dsh-baton：经 DeepSeek Harness 桌面端派 DeepSeek

什么时候用：**DeepSeek 启用时的全平台默认通道**。仅当当前工作区总表（`tools/subagents.json`）对应槽位选中 DeepSeek 且未 `paused`，或用户明确指定 DeepSeek 时使用，一律默认经 `dsh-baton` 派发（摸底老仓库出《现状简报》、按规范写前端与常规后端、写测试/脚本、按审查单修 Bug、扩写文档与批量处理等）。Claude Desktop 子会话（`$SKILL/reference/desktop-session.md`）仅限 Claude Desktop 专属按需场景（用户明确要求或确需另开并行 Claude 会话做审图/设计定稿/截图验收）；Antigravity 与 Codex 不适用 Desktop 子会话。

dsh-baton（第三方，JialaoLiu/dsh-baton）是一个 MCP 服务器加一个 Harness 桌面端插件（dsh-baton-host）。主代理用 `dsh_*` 工具把任务交给 Harness，任务在 Harness 窗口里实时运行，用户能看、能插话；做完后返回最终回复、改动文件清单，以及 `checks` 的测试结果。Claude Code、Antigravity（Gemini）、Codex 都用同一套工具。Antigravity 在 Windows 隔离桌面沙箱下起不了 runner（调 `pwsh` 报 `0xC0000142`），只能走这条通道。

## 前提

- 主代理的工具列表里有 `dsh_send` 等 `dsh_*` 工具（Claude Code 登记在 `~/.claude.json`，Codex 登记在 `~/.codex/config.toml`，Antigravity 在其 MCP 配置中挂载 `dsh-baton`）。
- Harness 桌面端开着，dsh-baton-host 插件已加载。工具报连不上 Harness，就是没开：先请用户打开；非隔离桌面且用户不在时可改走 runner。

## 调用

1. 任务书照常写，存到 `work/tasks/<任务名>.md` 留底。`dsh_send` 的 `message` 贴任务书全文：Harness 看不到主代理的对话，内容必须自包含。改老项目前，先派一次摸底任务输出半页纸《现状简报》；前后端并行前，先把定死的《接口与数据契约》和《视觉与交互规范》贴进任务书，并要求发现接口问题先停下指出、不要私自改动。
2. `checks` 只填项目自己的测试命令（如 `python -m pytest`、`npm test`），不要填临时写的检查脚本。
3. 等待：按 `dsh_send` 返回的 hint 做。客户端能在后台命令退出时唤醒自己的（Claude Code 与 Antigravity，需 `dsh-baton >= 0.6.23`），直接把 hint 里的 `wait_command` 放进后台终端运行后结束回合休眠，退出即唤醒（0 额外模型请求，不再调 `dsh_wait` 或 `schedule`；Windows PowerShell 下双引号开头的 `wait_command` 须在前面加 `& `；若因沙箱回退读盘提示缺完整证据，唤醒后再补调一次 `dsh_wait`）。无后台唤醒能力的客户端（如 Codex）用 `dsh_wait`（Antigravity 兜底上限 170s）。不要轮询 `dsh_status`。
4. 并行：没有依赖、文件不重叠的子任务各发一次 `dsh_send`（busy 会话不会被复用，每个子任务各占一个会话）；支持后台唤醒的客户端（Claude Code / Antigravity）每个子任务各挂一条后台 `wait_command`，其余客户端把所有 `run_ids` 一起传给 `dsh_wait`，先结束的先审。
5. 新任务一律传 `new_session: true`：不传就会复用同一文件夹里空闲的旧会话，旧上下文越积越多（曾有一个会话因此累计近 5 亿 token，降智明显）。
6. 续做/返工：传 `session_id` 发到原会话，它保留上下文。但同一任务最多返工 **2 轮**，同一个会话累计 3 条消息以上就不再续派；2 轮还搞不定就停手重拆任务书或升级 Codex，不盲目续派。不要连续给同一个会话发一串消息，也不要用 `mode: followup` 排队多条；要说的事合成一条发。详见 `SKILL.md` 的“会话轮换”。
7. 子代理提问（`needs_input`）：主代理能答的直接用 `dsh_answer` 答；涉及偏好或授权的，问用户。`harness-ui` 表示要在 Harness 窗口里操作，告诉用户。

## 拆分与智能体协作

- 一次派小：派送前按交付物拆开，能独立验收的分别 `dsh_send`；不要把大任务整包丢给一个会话。
- 大任务（多模块、预计一个会话做不完）派送时传 `team: true`，打开智能体协作，让 Harness 自己分派队友并行推进，避免单个上下文爆炸。
- 文件不重叠的并行子任务同时发；有依赖的串行。

## 模型与授权

- 模型由 Harness 决定：插件页的转交默认模型，或会话自己的模型。只有用户点名时才传 `model` / `reasoning_effort`，名字先用 `dsh_list_models` 核对。
- 这条通道没有 runner 那样的渠道白名单。结果里实际用的模型和渠道要在汇报里写明；不在 `authorizations.md` 授权范围内的，先停下问用户。

## 审批与风险级别

- 插件页的"转交审批"默认是 `allow`：Harness 在运行中请求的审批都由 dsh-baton 自动放行，放行过的列在结果的 `approvals_allowed` 里，汇报时用一行说明。
- 因此 L0、L1 直接派。L2 套用 `$SKILL/templates/task-brief.md`（先备份、记 `changes.md`、机械停点），结束后照常用 `check_progress.py` 扫。L3 不经 dsh-baton 派。
- 需要每一步都由人审批时，请用户把插件页改成 `ask`，审批在 Harness 窗口里完成。

## 验收

- 返回的改动清单和 `checks` 退出码只是证据，不代表任务完成。主代理仍要亲自打开文件、看 diff、对照任务书逐条检查。
- 结果里提示同一文件夹还有别的运行（`same_folder_runs`）、有进程留着没退（`left_running`）、改动清单被截断时，先查清再验收。

## 什么时候改用 runner

- Harness 没开，或者用户不在、无人值守（定时任务、夜里的批量活）。
- 需要渠道白名单硬拦截，或需要 `summary.json` 这样完整的运行记录。
- 要求跑完不在 Harness 侧栏留会话。

Antigravity 在 Windows 上用不了 runner（沙箱里起 `pwsh` 会报 `0xC0000142`）。这种情况下 Harness 不可用就请用户打开，不要退回让主代理自己手写。
