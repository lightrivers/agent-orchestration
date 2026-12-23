# Codex 派单通道

## 角色分工与触发红线

所有主代理派活前统一读取本机 `$AGENT_ORCH_HOME/config.json` 的 `routing_file` 所指的当前工作区唯一总表，按 `roles` 选择渠道、模型与推理强度，并检查 `paused`，跳过已暂停的选项。规则文档只定义职责，不固定施工厂商或模型。仅当所选槽位的 `provider` 为 `codex` 时使用以下通道。

- `chores` 负责日常杂活与常规施工，包括摸底、脚本、前后端、补测试和文档。
- `heavy` 负责硬核施工，包括核心框架、复杂并发、状态机与增量同步。
- `review` 负责只读对抗性终审与架构方案。只读独立审查，目标是找出挡上线的真问题，不做风格洁癖指摘、不擅自改代码。
- **三档流水线里的用法**：
  - **A 档（轻量快修）**：由 `chores` 施工并自测。
  - **B 档（标准全栈）**：过程中不零碎拉起，非紧急隐患记入 `work/评审_待审.md`，**攒到里程碑统一请 `review` 审一次**；紧急风险（丢数据、暴露公网、让在跑任务失败）当场处理，事后补记。
  - **C 档（重装攻坚）**：触及任一红线即启用 `heavy` 搭核心骨架 + `review` 独立终审——① 真实数据删除、覆盖、迁移、加密备份；② 复杂并发、状态机、增量同步协议、跨端缓存一致性；③ 大版本里程碑合并或正式发布前。

## 通道选择

- **主通道（Antigravity MCP：`agy-whip-codex`）**：已安装本地插件 **Codex 监工**（`open_codex_monitor` / `codex_dispatch` / `codex_whip` / `codex_status` / `codex_trace` / `codex_abort` 等）直连本机 `codex.exe app-server --stdio`，支持侧边栏实时看日志与 diff、一键中止。
  - 每次派单传当前对话的 `session_id`，按总表槽位显式传 `model`、`reasoning_effort`（取槽位的 `effort`）与 `sandbox`，覆盖侧栏默认值。侧栏 `sandbox` 锁仍是安全上限。
  - **默认联网与沙箱口径（2026-12-22 更新）**：施工、采集与识图任务（`chores` / `heavy`）默认传 `sandbox: "danger-full-access"` 在沙箱外拉起并**允许联网**（避免 Windows `workspace-write` 沙箱注入 `127.0.0.1:9` 拦截 `yt-dlp` 等联网命令，也避开目录 Owner `WinError 5` 坑）；允许读写的目录范围、禁碰路径及禁止执行线上写操作由任务书 `<tool_and_persistence_rules>` 硬性限定。
  - 做对抗性终审（`review`）仍务必显式传 `sandbox: "read-only"`，并注明只看不改、只分【挡上线】/【建议】。
  - 施工返工用 `codex_whip`，上限 2–3 轮；仍卡住则停手重拆或报告用户。
- **通用 / 后备与自检通道（`run_worker.py codex`）**：Claude Code 主代理、无 MCP 环境或离线自检时使用，支持 `--check` 零消耗自检、`--preset work` / `--preset review` 规则注入与 Windows Store 自动探测（详见下文）。
  - **网页版 Gemini（Gemini Bridge，2026-12-19 实测可用）**：无 `agy-whip-codex` 插件，但运行在普通桌面下（无 `0xC0000142` 隔离桌面限制），可直接后台运行 `run_worker.py codex`（Windows 下加 `-X utf8` 防中文乱码，按角色加 `--preset work` / `--preset work --role heavy` / `--preset review --ephemeral`；注意 runner 默认闭网，若任务需联网改走 `agy-whip-codex` 或直调 `codex exec`）。Codex 单轮常耗时数分钟，**必须后台启动并坚持 0 轮询优先**（启动后直接汇报任务已派发与 `work\worker-runs\` 位置并结束回合，不反复查 `command_status` 耗单轮额度；仅预计 1–2 分钟内结束的极短命令可低频查 1–2 次），等用户回来触发验收后再批量读 `summary.json`（核对 `state=finished`、`handoff_ok=true` 与 `result`）、diff 与测试。
- **降级人工接力**：若账号额度未到位（见 `$AGENT_ORCH_HOME/authorizations.md` 备注）或通道异常，由主代理写好任务书并提供极简口令交由用户转发。

无论走哪条通道，下文的 GPT 任务书转译要点与两级终审标准均适用。

## runner 运行约束

- 备用执行用 `workspace-write`（只能写 `--cwd`；runner 显式关闭网络），`--cwd` 设成最小必要目录；终审用 `--sandbox read-only`（`--preset review` 自动强制只读）。
- 模型与推理强度按下文的角色路由优先级分别解析。
- 子任务控制在 10–20 分钟能完成。runner 默认总超时 3600 秒，连续 900 秒无输出判为卡住（`state=idle_timeout`）。
- 日志里的 `Reconnecting... n/5` 是 CLI 自动重连，不算失败。
- 不要定时发消息“保活”：`codex exec` 每次只有一轮，中途不能插话。
- 走中转站 API key 时，`codex login status` 显示 Not logged in 是正常的。
- 完成条件：有 `turn.completed` 和最终 `agent_message`，没有 `turn.failed` 或非重连类错误。

## 自检：`--check`

派活前先确认 CLI 真的能启动。`--check` 只跑 `codex --version` 和 `codex login status`（各 10 秒超时），**不发模型请求、不产生费用**，也不需要 `--cwd` / `--task-file` / `--runs-dir`。

```sh
python3 -B $R codex --check
python3 -B $R codex --check --cli "/path/to/codex.exe"   # 临时换一个 CLI 验证
```

输出 JSON：`ok`、`provider`、`cli_path`、`cli_source`、`version`、`login_status`、`login_exit_code`、`error`。`ok` 只看 CLI 存在、不是 `.cmd` / `.bat` 垫片且 `--version` 退出码为 0；`login status` 非 0 只如实记录，不判失败。退出码 `0 if ok else 1`。

## 预设：`--preset work` / `--preset review`

规则由 runner 注入，任务文件只写任务本身：

```sh
# 施工：任务末尾追加作业规则
python3 -B $R codex --cwd work/X --task-file work/tasks/X.txt --runs-dir work/worker-runs --preset work

# 终审：任务前加终审规则，默认只读
python3 -B $R codex --cwd work/reviews/X --task-file work/tasks/X.txt \
  --runs-dir work/worker-runs --preset review --ephemeral
```

- `work`：实际发送 `task.rstrip() + '\n\n' + CODEX_WORK_RULES`。规则要求只做任务写明的、接口已定死的不改、事实对不上先停下、不装依赖/不提交/不推送，最后用中文交回改动文件、测法和结果。
- `review`：实际发送 `CODEX_REVIEW_RULES + '\n\n' + task`，并把 `--sandbox` 默认设为 `read-only`；显式传 `--sandbox workspace-write` 会被拒绝。规则要求先看 `git status` / `git diff`（含未跟踪文件），必要时跑测试，结论先写通过/不通过，问题只分【挡上线】和【建议】。
- 不传 `--preset` 时不注入规则。传了会记进 `request.json` / `summary.json` 的 `preset`；运行目录的 `task.txt` 保存实际发送给 Codex 的完整文本。
- `--preset` 只适用于 `codex`；其他 worker 传了直接报错。

## `run_worker.py codex` 角色路由与兼容槽位

`--role` 去掉首尾空白后优先选槽。省略时，`--preset review` 选 `review`，`--preset work` 或无预设选 `chores`。硬核施工用 `--preset work --role heavy`。`--role` 只选槽，终审仍须用 `--preset review` 强制只读。

- 模型依次取 `--model`、总表 `roles[role].model`（非空字符串）、`codex.review_model` 或 `codex.work_model`、`codex.default_model`、内置 `gpt-6-astra`。
- 推理强度依次取 `--effort`、总表 `roles[role].effort`（low / medium / high / xhigh）、`codex.review_effort` 或 `codex.work_effort`、`codex.effort`、内置 `high`。
- 旧配置的 review/work 字段按预设选择，无预设则跳过。总表未配置、不可读、损坏或槽位厂商不匹配时跳过总表。主代理负责检查 `paused`。
- `request.json` 记录 `role`，总表加载成功时另记展开后的 `routing_file`。


## Windows Store 版自动探测

微软商店升级 Codex 会换版本目录（`WindowsApps\OpenAI.Codex_<版本>_...`）并删掉旧目录，写死在 `config.json` 的路径会失效。Windows 上 runner 会自动处理：

- `cli.codex` 指向 `WindowsApps\OpenAI.Codex_...` 但文件已不存在：自动换成当前最新版，`request.json` 记 `cli_source: "windows-store-auto"`。
- 没配置 `cli.codex` 且 PATH 上找不到真正的 `.exe`（或只找到 `codex.cmd` / `codex.bat`）：同样回退到商店版。
- 只考虑 `OpenAI.Codex_` 前缀（大小写不敏感），自然排除 `OpenAI.CodexPrimaryRuntime.*`；在多个版本中按版本号数字元组取最新，而不是按字符串排序。
- 标准用户通常无权列出 `WindowsApps`（ACL 拒绝）；这时改从当前用户的 AppModel 包仓库读 `PackageRootFolder`，仍是同一批 `OpenAI.Codex_` 目录、同一套版本排序。两处都拿不到才返回 `None`，由 `--check` 报 `CLI missing`。

## Windows 沙箱运行边界与派活前置提醒（`agy-whip-codex` 实测）

Windows 下 Codex 配置为 `unelevated` 沙箱时，经 `agy-whip-codex` MCP 派发已验证存在以下固定边界；派活前应把相关注意事项写入任务书（尤其写入型任务），避免 Codex 反复撞墙空转：

- **Shell 与工具链（无隔离桌面限制）**：默认 shell 为 `pwsh.exe`（PowerShell 7），嵌套调用 `pwsh`、`powershell`、`python`、`node`、`git`、`npm`、`pytest` 均正常，不会触发 Antigravity `run_command` 隔离桌面的 `0xC0000142` 报错。具体机器 PATH 缺哪些工具（如 `rg` / `uv`）见 `$AGENT_ORCH_HOME/authorizations.md`，不要在任务书里硬要求调用缺失命令。
- **`workspace-write` 目录 Owner / ACL 红线（最高频坑）**：`unelevated` 沙箱启动 `workspace-write` 时，需要以当前非提权用户身份给 `cwd` 动态写入 Sandbox Capability SID 的 `(OI)(CI)(M)` ACE。若 `cwd` 的 Owner 是 `BUILTIN\Administrators` 且当前用户仅继承 `Authenticated Users:(M)`（无 `WRITE_DAC` / 完全控制），加权会静默失败，导致 Restricted Token 退化为只读（`apply_patch` 与新建目录/文件均报 `WinError 5: 拒绝访问`）。
  - **派活避坑**：尽量将 `cwd` 指向当前用户拥有的具体项目或子目录（或先由当前用户建好工作子目录，或由管理员补齐当前用户完全控制/Owner）；写入型任务书开头须要求 Codex **第一步先验证目标目录是否可写，遇 `WinError 5` 立即停下回报，禁止空转或退回内存模拟**。
- **PowerShell 语言模式与退出码陷阱**：
  - `read-only` 沙箱：`pwsh` 运行在 **`ConstrainedLanguage`** 模式。常规 cmdlet 与外部 CLI 正常，但非核心 .NET 类型方法调用（如 `[System.Diagnostics.Process]::...`）会被拦截；且非终止错误下 `pwsh` 退出码仍可能为 `0`，验收与排错必须同时检查标准错误输出。
  - `workspace-write` 沙箱：`pwsh` 为 **`FullLanguage`**（`RemoteSigned`），可直接执行本地 `.ps1` 脚本与设置 `[Console]::OutputEncoding`。
  - 跨模式建议：复杂文本处理、统计或脚本逻辑优先用 `python` / `node`，少在 PowerShell 里写高级 .NET 调用。
- **中文输出编码**：Windows 管道下 Python 默认 stdout 仍走 `gbk`，`chcp 65001` 无法修复 Python 管道乱码；涉及中文输出的 Python 命令统一加进程级 `$env:PYTHONUTF8='1'`（或 `python -X utf8`）。
- **临时目录、回环服务与网络**：
  - 系统默认 `%TEMP%` 可正常读写与清理；本机回环（`127.0.0.1` 短命 HTTP 服务与集成自测）可用。
  - **沙箱外联网优先（2026-12-22 实测）**：Windows 下 `workspace-write` 沙箱会对部分外部 CLI（如 `yt-dlp`）注入 `127.0.0.1:9` 代理拦截（`WinError 10061`）。自 2026-12-22 起用户已授权施工/采集类 Codex 子代理默认走 `sandbox: "danger-full-access"` 沙箱外联网；若具体任务不需联网或禁装依赖，在任务书 `<tool_and_persistence_rules>` 中显式写明即可。

## 给 Codex 写任务书（GPT 转译要点）

Codex 不会替主代理补需求：任务书里没写清的，它要么按最字面的理解做，要么静默脑补。派发前先把中文需求 / Claude 风格的任务书**转译**成结果、约束、验收和输出契约。

对冲 GPT 系列推理模型常见的五类失效模式：

- **过度字面化**：不写"参考 X""类似 Y"，改成具体要复用/照搬的部分；示例只给一个，避免它把示例当唯一答案。
- **模糊词静默脑补**：把"优化一下""合理""尽量""适当"换成可验证的条件，或直接删掉；无法消除的歧义写进 `<uncertainty_and_ambiguity>`，要求先停下说明，不要猜。
- **规则冲突**：同一份任务书不要同时要求"最小改动"和"顺手重构"；确有优先级时写明"冲突时以 X 为准"。
- **长上下文衰减**：关键约束放开头；长任务在**末尾 2–3 行重申目标、完成定义和输出格式**，不要把验收标准埋在中段。
- **自主边界不清**：明确可改的文件/目录、绝对不能动的东西、是否允许跑测试/装依赖/提交；缺省写成"只做任务写明的，不扩大范围"。
- **过度防御 / 脱离使用场景**：任务书开头必须声明项目真实场景与取舍优先级（例如：“个人局域网自用工具，非公网多租户产品；开箱可用性优先于假想未来场景的理论安全隔离，禁止为此阉割默认体验”），避免它按公网 SaaS 标准强行清空默认值或加多余拦截。

推理模型是结果导向的：不写"一步步思考""先想再答"，不写保姆式步骤和重复背景；给出目标、约束、判据，让它自己选路径。删掉客套、"请注意"、与验收无关的背景。

精简骨架（按任务裁剪，不追求填满）：

```markdown
# Role & Objective
一句话说明角色和要交付的结果。

# Context & Trade-offs
说明真实使用场景与取舍优先级（如个人自用/局域网优先开箱体验，不为假想公网或未来开源阉割默认行为）。

# Success Criteria & Done Definition
- 可执行的验收条件（命令、预期输出、必须覆盖的边界）。
- 什么算完成，什么算没完成。

<instructions>
具体做什么、改哪里、按什么顺序；已知事实和已定死的接口。
</instructions>

<uncertainty_and_ambiguity>
遇到与代码/数据不符、需求歧义或需要扩大范围时，先停下来说明，不要猜。
</uncertainty_and_ambiguity>

<output_contract>
中文；先写结论；列出改动文件、测试命令与结果、未完成项。
</output_contract>

<tool_and_persistence_rules>
只改 <范围>；允许按任务范围联网查资料/拉流（不擅自装无关依赖、不提交、不推送、不碰禁区目录）；不顺手加功能。涉及中文输出的 Python 命令加 PYTHONUTF8=1。若因特殊原因使用 workspace-write 沙箱，第一步先验证目标目录可写，遇 WinError 5 立即停下回报。
</tool_and_persistence_rules>
```

长上下文（多文件、多轮、带大量日志）在末尾再补 2–3 行：目标、完成定义、输出格式。

终审任务书也用同一骨架：给验收标准、改动范围和可跑的测试，明确"只看不改"；要求结论先写通过/不通过，问题按下面两级列。

## 终审两级标准与修补闭环

- **【挡上线】**：会算错钱、丢数据、越权、发错消息、让发布出事故，并且说得清触发路径和后果。必须修完才能上线。
- **【建议】**：其余问题（风格、可维护性、非阻塞优化、边缘体验）。记录即可，不挡上线。

结论先写“通过”或“不通过”；不通过只列【挡上线】项及证据（文件:行、复现步骤、相关测试），不要把建议混进阻断理由。

**终审修补闭环**由 `review` 出审查单，主代理筛选后按难度派给 `chores` 或 `heavy` 修补，再核对 diff 与测试并向用户汇报。
