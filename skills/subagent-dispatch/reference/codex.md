# Codex：高难度实现与对抗性终审

## 角色分工

- **高难度后端核心实现**：DeepSeek 做不了的复杂重构、并发与一致性、性能、协议细节。常规施工（批量扫描、脚本、补测试、按规格改代码、文档整理）仍交 DeepSeek，不要用 Codex 干重复活。
- **对抗性终审**：重要方案或上线前改动，让 Codex 以只读方式独立审。目标是找出会让发布出事故的问题，不是提风格意见。
- **通道选择**：Antigravity 下已安装本地插件 `agy-whip-codex`（MCP 服务 `overseer`）时，优先走该 MCP 派活与看实时 diff（终审务必显式传 `sandbox: "read-only"`）；无 MCP 或需离线自检时走下文的 `run_worker.py codex`。无论哪条通道，下文的 GPT 任务书转译要点与两级终审标准均适用。
- Claude 作为主代理时，Codex 是跨模型评审成员，用 `--sandbox read-only`；评审方式与 Claude 评审相同（见 `claude-review.md` 的"评审方式"）。

## 原有使用约束

- 费用较高时，过程中不拉起：不紧急的风险记进 `work/评审_待审.md`，新方案执行前或全部完成后一次审。紧急风险（丢数据、暴露公网、让在跑的任务失败）当场处理，事后补记。
- 备用执行：DeepSeek 不适合且任务确实需要 Codex 工具链时，用 `workspace-write`（只能写 `--cwd`；runner 显式关闭网络）。`--cwd` 设成最小的必要目录。
- 模型默认 `gpt-6-astra` / `high`；`config.json` 的 `codex` 槽位或 `--model` / `--effort` 可改。
- 子任务控制在 10–20 分钟能完成。runner 默认总超时 3600 秒，连续 900 秒无输出判为卡住（`state=idle_timeout`）。
- 日志里的 `Reconnecting... n/5` 是 CLI 自动重连，不算失败。
- 不要定时发消息"保活"：`codex exec` 每次只有一轮，中途不能插话。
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
- 不传 `--preset` 时行为与以前完全一致。传了会记进 `request.json` / `summary.json` 的 `preset`；运行目录的 `task.txt` 保存实际发送给 Codex 的完整文本。
- `--preset` 只适用于 `codex`；其他 worker 传了直接报错。

## `config.json` 模型槽位

```json
{
  "codex": {
    "work_model": "gpt-6-astra",
    "review_model": "gpt-6-astra",
    "default_model": "gpt-6-astra",
    "effort": "high"
  }
}
```

- 模型优先级：显式 `--model` > `review` 用 `review_model` / `work` 用 `work_model` > `default_model` > 内置 `gpt-6-astra`。
- effort 优先级：显式 `--effort` > `codex.effort` > 内置 `high`。
- 槽位为空或缺失时自动落到下一级，不需要把四个键都写上。

## Windows Store 版自动探测

微软商店升级 Codex 会换版本目录（`WindowsApps\OpenAI.Codex_<版本>_...`）并删掉旧目录，写死在 `config.json` 的路径会失效。Windows 上 runner 会自动处理：

- `cli.codex` 指向 `WindowsApps\OpenAI.Codex_...` 但文件已不存在：自动换成当前最新版，`request.json` 记 `cli_source: "windows-store-auto"`。
- 没配置 `cli.codex` 且 PATH 上找不到真正的 `.exe`（或只找到 `codex.cmd` / `codex.bat`）：同样回退到商店版。
- 只考虑 `OpenAI.Codex_` 前缀（大小写不敏感），自然排除 `OpenAI.CodexPrimaryRuntime.*`；在多个版本中按版本号数字元组取最新，而不是按字符串排序。
- 标准用户通常无权列出 `WindowsApps`（ACL 拒绝）；这时改从当前用户的 AppModel 包仓库读 `PackageRootFolder`，仍是同一批 `OpenAI.Codex_` 目录、同一套版本排序。两处都拿不到才返回 `None`，由 `--check` 报 `CLI missing`。

## 给 Codex 写任务书（GPT 转译要点）

Codex 不会替主代理补需求：任务书里没写清的，它要么按最字面的理解做，要么静默脑补。派发前先把中文需求 / Claude 风格的任务书**转译**成结果、约束、验收和输出契约。

对冲 GPT 5 常见的五类失效模式：

- **过度字面化**：不写"参考 X""类似 Y"，改成具体要复用/照搬的部分；示例只给一个，避免它把示例当唯一答案。
- **模糊词静默脑补**：把"优化一下""合理""尽量""适当"换成可验证的条件，或直接删掉；无法消除的歧义写进 `<uncertainty_and_ambiguity>`，要求先停下说明，不要猜。
- **规则冲突**：同一份任务书不要同时要求"最小改动"和"顺手重构"；确有优先级时写明"冲突时以 X 为准"。
- **长上下文衰减**：关键约束放开头；长任务在**末尾 2–3 行重申目标、完成定义和输出格式**，不要把验收标准埋在中段。
- **自主边界不清**：明确可改的文件/目录、绝对不能动的东西、是否允许跑测试/装依赖/提交；缺省写成"只做任务写明的，不扩大范围"。

推理模型是结果导向的：不写"一步步思考""先想再答"，不写保姆式步骤和重复背景；给出目标、约束、判据，让它自己选路径。删掉客套、"请注意"、与验收无关的背景。

精简骨架（按任务裁剪，不追求填满）：

```markdown
# Role & Objective
一句话说明角色和要交付的结果。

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
只改 <范围>；不装依赖、不提交、不推送；不顺手加功能。
</tool_and_persistence_rules>
```

长上下文（多文件、多轮、带大量日志）在末尾再补 2–3 行：目标、完成定义、输出格式。

终审任务书也用同一骨架：给验收标准、改动范围和可跑的测试，明确"只看不改"；要求结论先写通过/不通过，问题按下面两级列。

## 终审两级标准

- **【挡上线】**：会算错钱、丢数据、越权、发错消息、让发布出事故，并且说得清触发路径和后果。必须修完才能上线。
- **【建议】**：其余问题（风格、可维护性、非阻塞优化、边缘体验）。记录即可，不挡上线。

结论先写"通过"或"不通过"；不通过只列【挡上线】项及证据（文件:行、复现步骤、相关测试），不要把建议混进阻断理由。
