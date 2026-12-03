# Desktop 子会话（仅限 Claude Desktop 专属按需）

适用场景：**仅限 Claude Desktop**（Antigravity / Codex 不适用）。常规施工一律经 `dsh-baton` 派 DeepSeek（`$SKILL/reference/dsh-baton.md`）；只有用户明确要求，或在 Claude Desktop 下确需另开并行 Claude 会话做审图、设计定稿、截图验收等视觉判断时才用。视觉类任务只在用户发言的回合把能开的会话一次开齐；用户不在电脑前时不开 Desktop 子会话，改由 `dsh-baton` 派 DeepSeek。主会话能用 `get_usage` 看子会话上下文用量、用 `list_events` 看过程，用户也能打开、查看、插话。Claude 子会话默认用主会话的模型，换渠道由用户决定。

前提（仅当需要把 Desktop 子会话切换到非 Claude 模型时）：用 CC Switch 给 Claude Desktop 配了额外模型（例如 DeepSeek 渠道的 `deepseek-v4.1-flash`）。本机的模型 ID、effort 和实测日期记在 `$AGENT_ORCH_HOME/authorizations.md` 的“Desktop 子会话模型”表里。

## 查当前模型 ID

在 CC Switch 里重建模型后 ID 会变。查法：
- macOS：看 `~/Library/Application Support/Claude-3p/configLibrary/_meta.json` 的 `appliedId`，打开同目录对应 JSON，在 `inferenceModels` 里找。
- Windows：看 `%LOCALAPPDATA%\Claude-3p\configLibrary\_meta.json` 的 `appliedId`，打开同目录 `<appliedId>.json`，在 `inferenceModels` 里找（看 `labelOverride`）。

ID 变了要更新 `$AGENT_ORCH_HOME/authorizations.md` 并请用户重新确认。

## 启动步骤

1. 用 `start_session` 启动 `fresh` 会话。启动时传的 `model` 不生效，第一轮固定用主会话的模型，所以第一轮只发一句很短的话（例如"只回复 ok"），不放真正的任务。
2. 用 `set_session_effort` 设 effort，再用 `set_session_model` 设模型 ID。两项都从下一轮开始生效。
3. 用 `get_session` 确认 `model` 和 `effort` 已经变了（`model` 可能带 `[1m]` 后缀，属正常）。确认后再用 `SendMessage`（`to` 填该会话的 `local_…` id）发真正的任务书。
4. 同一个会话可以中途换模型，重复步骤 2 即可。

## 核实

子会话会照系统提示自称 Claude，它的自我介绍不能当证据。用 CC Switch 时查 `~/.cc-switch/cc-switch.db` 的 `proxy_request_logs` 表，确认 `request_model` 是上面的 ID、`model` 是上游模型、`status_code=200`。

## 限制

- 用 `fork` 启动的会话只能继承主会话的模型。
- 子会话的工具权限和主会话相同，不受 runner 沙箱限制，任务书里要写清范围（套用 `$SKILL/templates/task-brief.md`）。
- 渠道返回 503 时先报告，不要自动换渠道。做完就归档。
- 一个子会话只做一个任务，不往干完活的子会话里接着塞新任务。每次收到回报调一次 `get_usage`，到量（Messages 超过 20 万 token 或 `percentUsed` 超过 40%）就让它写交接便签、开新会话接着做（见 `SKILL.md` 的"会话轮换"）。
- 要让任务在 DeepSeek Harness Desktop 里跑，用 dsh-baton（`$SKILL/reference/dsh-baton.md`），不要让用户手动转贴。
