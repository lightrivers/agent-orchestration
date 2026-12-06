---
name: subagent-dispatch
description: 多 Agent 协作与外部子代理派遣指南：Claude Code 与 Antigravity（Gemini）定位完全重合，均任主代理（总指挥 / 产品 / 审美 / 写手 / 验收，不做实际施工）；DeepSeek 任主力施工队（默认经 dsh-baton 交给 Harness 桌面端，后备 runner）；Codex 任核心后端工程师与对抗性终审官（Antigravity 优先经 agy-whip-codex MCP，通用与离线自检走 run_worker.py codex）；含 A/B/C 三档流水线、四条协作铁律、会话轮换与验收纪律。需要派活、拆任务、跨模型终审或管理外部子代理时使用。
---

# 子代理调用与多 Agent 协作指南

本文中 `$SKILL` 指本 skill 所在目录（加载时显示的 Base directory；`install.sh` / `install.ps1` 默认装在 `~/.claude/skills/subagent-dispatch`，可选同时装到 `~/.codex/skills`）。本机专属内容不在仓库里，在配置目录 `$AGENT_ORCH_HOME`（默认 `~/.config/agent-orchestration/`）：

- `config.json`：各 CLI 路径、Codex 模型槽位、受保护路径列表。
- `authorizations.md`：本机的有效授权、当前账号/额度备注、Desktop 子会话模型 ID、核实结论。

Claude Code、Antigravity（Gemini）或 Codex 作为主代理时均按本文件执行。**Claude 与 Antigravity（Gemini）的定位和职责完全重合**，以下统称「主代理（Claude / Gemini）」。

## 角色定位与额度原则

核心思路：**把最充裕的 DeepSeek 当主力施工队，把稀缺的主代理（Claude / Gemini）和 Codex 额度用在刀刃上。**

| 角色 | 担当 | 职责边界 | 不做什么 |
|---|---|---|---|
| **老板** | 用户 | 提需求、确认方案拍板、最终验收、管账号和敏感授权 | 不和 Codex 扯皮技术细节 |
| **主代理（总指挥 / 产品 / 审美 / 写手）** | Claude / Antigravity（Gemini） | 沟通理需求、出方案与接口契约、定前端视觉与交互规范、定核心文案口径、写任务书并拆路并行、看 diff/跑测试验收并用大白话汇报、执行 L3 | **不做实际施工**：不手写业务代码、不读大堆老代码摸底、不做批量整理（仅允许写方案/任务书、一两条只读检查，及顺手改 1–3 行配置或规则） |
| **主力施工队** | DeepSeek（默认经 `dsh-baton`） | 摸底老仓库出半页纸《现状简报》、按规范写前端与常规后端、写测试/脚本、按审查单修 Bug、扩写文档与批量处理 | 不擅自改定死的接口、不拍板产品方案 |
| **核心后端工程师 / 终审官** | Codex（ChatGPT） | 写最难的后端核心框架与复杂状态/并发/同步逻辑；做严格的**对抗性终审**（只读，问题只分【挡上线】/【建议】） | 不做日常杂活、不写前端/文案、终审只看不改不擅自重构 |

> **跨模型独立评审与按需外援**：Codex 为按需重装外援；若 Codex 额度未到位或日常无重度需求，主力走「主代理 + DeepSeek（施工与实测拆会话）」闭环，复杂底层架构或高危改动可按需切 Claude 顶上。启用跨模型终审时，Claude 或 Gemini 作主代理找 Codex，Codex 作主代理找 Claude CLI（见 `$SKILL/reference/claude-review.md`）。若需同模型复核，报告中须标明。调用前检查 `$AGENT_ORCH_HOME/authorizations.md` 的当前账号与额度状态。

## 三档流水线（按难度升级，不搞一刀切）

### A 档：轻量快修（日常微调 / 调样式 / 改文案 / 小脚本）
- **路线**：用户提需求 → 主代理出方案与任务书 → DeepSeek 施工并自测 → 主代理核对 diff 与测试结果、大白话汇报。
- **特点**：全程不动用 Codex，极速闭环。

### B 档：标准全栈（新页面 / 常规全栈功能 / 中等改造）
- **路线**：用户拍板方案 → 主代理落极简《接口与数据契约》+《视觉与交互规范》→ DeepSeek 分路并行施工（前端 + 常规后端，文件不重叠）→ 主代理抽检整合验收。
- **终审策略**：过程中发现的非紧急隐患记入 `work/评审_待审.md`，**攒到里程碑统一请 Codex 审一次**，避免零碎烧额度。紧急风险（丢数据、暴露公网、让在跑任务失败）当场处理，事后补记。

### C 档：重装攻坚（核心后端框架 / 敏感数据操作 / 复杂并发与同步 / 重大上线前）
- **触发红线**（满足任一条即升级 C 档）：
  1. 涉及真实数据删除、覆盖、迁移、加密备份。
  2. 涉及复杂并发、状态机、增量同步协议、跨端缓存一致性。
  3. 大版本里程碑合并或正式发布前。
- **路线**：用户拍板方案 → Codex 搭核心骨架 / 写硬核后端 → DeepSeek 补外围逻辑、前端、单测 → Codex 对抗性终审（只出审查单）→ 主代理过滤无关洁癖项、把真问题派给 DeepSeek 修补 → 主代理验收并用大白话汇报。

## 四条协作铁律

1. **摸底先派 DeepSeek，不烧主代理读大仓库**
   - 改老项目前，先派 DeepSeek 扫仓库输出半页纸《现状简报》，主代理只基于简报和关键文件做架构设计。
2. **审美与文案：只“定调子”，不“搬砖”**
   - 前端：主代理只给精炼设计规范（布局骨架、Design Tokens、交互状态、必要时给 20–30 行样式锚点），拼装与适配全交 DeepSeek；做好后主代理验收挑毛病、再派 DeepSeek 改。
   - 文案：核心标题、口径和语气样本由主代理定调，大段填充和批量改写交 DeepSeek。
3. **先定契约再并行，单会话单任务（施工与实测拆会话）**
   - 前后端并行前先写死接口字段与错误码；已定死的接口，施工方发现问题须停下来指出，不能私自改。
   - 派给 DeepSeek 的每个新任务强制 `new_session: true`；重要功能或涉及真接口/页面验收时，不让干完活的会话自报家门，**新开干净会话（`new_session: true`）按边界清单独立跑实证**（真连接、正逆向按钮、极限数据/字号）并交原始证据。
   - 同一任务返工最多 2 轮，还搞不定就停手重拆或升级 Claude / Codex。
4. **Codex 对抗性终审：只分两级、只看不改**
   - **【挡上线】**：会算错钱、丢数据、越权、发错消息、让发布出事故，且说得清具体怎么发生。
   - **【建议】**：其他所有代码风格、重构偏好，一律不挡上线。
   - 终审闭环：**Codex 查病 → 主代理过筛 → DeepSeek 抓药修补 → 主代理验收汇报**，用户无需直接与 Codex 扯皮。

## 什么时候应该委派

在授权范围内、边界清楚、主代理能快速验收（有测试、diff、清单或可抽查输出）的任务，默认交给 DeepSeek，不需要先问用户：

- 摸底与资料归纳：通读老仓库出《现状简报》、扫描大量文件、资料归纳。
- 常规实现与修补：按规范写前端与常规后端、写脚本、补测试、按审查单修 Bug。
- 批量与文本工作：哈希比对、格式转换、文档扩写、批量改写、结果整理。

下面这些由主代理自己做：

- 一两条只读命令就能完成的检查，或顺手改 1–3 行配置/规则。
- 需求理清、架构与接口契约设计、视觉/文案定调、验收与最终拍板。
- 需要执行 L3 不可逆操作（经用户确认后由主代理执行）。
- 需要把密钥、密码、2FA、cookie 写进任务书或日志的任务（凭据应由脚本从钥匙串等处读取，不经过模型）。

边界清楚但拿不准是否值得委派时，倾向于委派：写任务书本身能帮主代理理清问题，DeepSeek 失败的代价很低。会直接改动正式文件、难以回滚的任务，先让它改副本。

## 任务书要求

DeepSeek 响应快，但质量依赖边界和验收条件是否明确。派发前补齐以下信息；缺项无法从上下文推断时先澄清，不要写“帮我看看”“优化一下”这类许愿式指令。涉及改动真实环境（服务器、配置）的任务，套用 `$SKILL/templates/task-brief.md`（风险级别、变更记录、机械停点）。给 Codex 派单前按 `$SKILL/reference/codex.md` 做 GPT 风格转译。

- **目标**：要实现或回答什么，完成后应看到什么结果。
- **背景与证据**：相关文件、现状、已定死的接口契约/视觉规范、已知约束。
- **范围**：允许改哪些文件、哪些内容不应改；读写、联网和命令权限写清楚。
- **步骤与判断**：需要先检查什么，遇到歧义或与定死接口冲突时如何处理（先停下指出，不自行扩大范围）。
- **验收标准**：可执行的检查（如测试命令）、预期结果和失败条件，不只写“质量好”或“没问题”。
- **交付格式**：改动文件、关键决定、测试结果、未完成项；需要机器处理时再要求 JSON。

## 拆分与并行

- 复杂任务拆成范围不重叠、能独立验收的子任务（常见按模块/前后端拆 2–4 路并行）。
- 有依赖关系的子任务串行执行；没有依赖的并行派发。
- 同一个文件同一时间只给一个子代理写。并行任务不要跑全仓格式化、git 操作或共享构建缓存。
- 对重要文件，先让子代理改副本，主代理验收后再落到正式位置。
- 所有子任务完成后，由主代理整合，再统一验收。

## 派单通道选择

### DeepSeek 通道
- **`dsh-baton`（默认，全平台主通道）**：Claude Code、Antigravity、Codex 均默认经 `dsh-baton` MCP 把任务交给 Harness 桌面端。一次派小、能拆就拆；大任务（多模块、预计一个会话做不完）传 `team: true` 打开智能体协作，避免单个上下文爆炸。用法、审批与风险级别见 `$SKILL/reference/dsh-baton.md`，派前必读。**Antigravity 在 Windows 隔离桌面沙箱下无法跑 runner（调 `pwsh` 报 `0xC0000142`），只能走此通道**；Harness 没开就请用户打开，不改用 runner、不退回手写。
- **Claude Desktop 子会话（仅 Claude Desktop 专属按需）**：仅在 Claude Desktop 中且用户明确要求，或确需另开并行 Claude 会话做审图/设计定稿/截图验收时使用；视觉类任务在用户发言回合一次开齐，用户不在电脑前走 `dsh-baton`。Antigravity / Codex 不适用。详见 `$SKILL/reference/desktop-session.md`。
- **`runner`（后备通道）**：前两条不可用、无人值守（定时任务/夜间）、需要渠道白名单硬拦截或完整 `summary.json` 证据时使用（仅非隔离桌面环境）。

### Codex 通道
- **`agy-whip-codex` MCP（Antigravity 主通道）**：本地插件 **Codex 监工**（`open_codex_monitor` / `codex_dispatch` / `codex_whip` / `codex_status` / `codex_trace` / `codex_abort` 等）直连本机 `codex.exe app-server --stdio`，支持侧边栏实时看日志与 diff、一键中止。做终审时务必显式传 `sandbox: "read-only"`，并沿用 `$SKILL/reference/codex.md` 的 GPT 转译要点与两级终审标准。
- **`run_worker.py codex`（通用 / 后备与自检通道）**：支持 `--check` 零消耗本地自检、`--preset work` / `--preset review` 规则注入与 Windows Store 自动探测；用于 Claude Code 主代理、无 MCP 环境或离线自检。
- **降级人工接力**：额度未到位或通道异常时，由主代理写好任务书并提供极简口令交由用户转发。

## 会话轮换：不要往同一个会话里连续堆活

上下文越长，模型越容易降智（漏看指令、重复劳动、自相矛盾；曾有一个经 `dsh-baton` 反复续派的 DeepSeek 会话累计消耗近 5 亿 token 后明显降智）。

- **一个会话 = 一个任务**。新任务开新会话，不顺手发给刚干完活的会话。`dsh-baton` 新任务一律传 `new_session: true`，否则会自动复用同一文件夹里空闲的旧会话。
- **不连续发一串消息**。相关事项合成一份任务书一次发；互不依赖的拆成几个会话并行发。不要用 `mode: followup` 往同一个会话排队多条消息。
- **续做 / 返工上限**：同一任务在原会话里返工最多 **2 轮**；还搞不定，或要进入下一阶段，就停手重拆任务书（必要时升级 Codex），或让它写交接便签后开新会话接着做。
- **Desktop 子会话按量换**（仅 Claude Desktop）：每次收到回报调 `get_usage`，Messages 超 20 万 token 或 `percentUsed` 超 40% 就换新会话，做完归档。
- **`dsh-baton` 按次数换**：主会话看不到 Harness 上下文用量，同一个 Harness 会话累计收到 3 条以上消息（含返工）就不再续派，改开新会话。

## 调用与验收流程

以下第 1–3 步为 runner 流程，`dsh-baton`、`agy-whip-codex`、Desktop 子会话见各自 reference；第 4、5 步**所有通道通用**。

1. 任务文件落盘到调用方工作区：`work/tasks/<任务名>.md`（runner 常用 `.txt` 或 `.md`）；运行记录放 `work/worker-runs`。runner 给每次运行建独立目录，多主代理并行不冲突。
2. 后台运行 runner（Claude 用 Bash `run_in_background`），不要前台死等。
3. 进程退出后读 `summary.json`。`handoff_ok` 只说明传输层正常，不代表任务完成。
4. **主代理亲自验收**：打开改动文件、看 `git diff`、跑测试，对照任务书逐条核查。不以子代理自称完成代替验收。
5. 调研类结果要抽查来源链接是否存在（子代理曾编造或返回 404 链接）。

任务文件和运行记录（`task.txt`、`request.json`、日志、`summary.json`）都会落盘：禁止把密钥、token、密码或敏感凭据写进任务文件。

## runner 入口（后备 / 通用 CLI）

从调用方工作区根目录运行（Windows PowerShell 7 下把 `python3` 换成 `python`）：

```sh
R=$SKILL/scripts/run_worker.py
mkdir -p work/tasks work/worker-runs
# DeepSeek（后备）
python3 -B $R deepseek --cwd "$PWD" --task-file work/tasks/X.txt --runs-dir work/worker-runs
# Codex 零消耗自检（只跑 --version 和 login status，不发模型请求）
python3 -B $R codex --check
# Codex 派活（注入施工 / 终审规则；review 自动只读）
python3 -B $R codex --cwd work/X --task-file work/tasks/X.txt --runs-dir work/worker-runs --preset work
python3 -B $R codex --cwd work/reviews/X --task-file work/tasks/X.txt --runs-dir work/worker-runs --preset review --ephemeral
# Claude 独立评审（需准备 work/reviews/X/ 专用脱敏目录）
python3 -B $R claude --cwd work/reviews/X --task-file work/tasks/X.txt --runs-dir work/worker-runs
python3 -B $R claude ... --tools Read,Glob,Grep              # 只读专用证据目录
python3 -B $R claude ... --max-budget-usd 1                 # 可选：CLI 估算停止阈值
# 通用选项
python3 -B $R <worker> ... --resume <session_id>            # 续做（Claude 续审需先获授权）
python3 -B $R <worker> ... --schema work/tasks/X.schema.json # 结构化输出（Codex / Claude）
python3 -B $R <worker> ... --cli /path/to/cli               # 临时指定 CLI
python3 -B $R <worker> ... --keep-session                   # 不归档会话记录（DeepSeek / Claude）
```

工作目录与会话记录：
- `--cwd` 用固定目录：DeepSeek 一律用调用方工作区根目录；评审用 `work/reviews/<X>/`。不要用系统临时目录、`C:\Windows\System32` 或家目录，也不要每次新建目录导致侧栏膨胀。
- runner 跑完自动把 DeepSeek / Claude 会话记录归档到 `$AGENT_ORCH_HOME/session-archive/<worker>/` 并清理空工作区目录；`--resume <id>` 时会自动恢复再续做。需要保留在软件侧栏时加 `--keep-session`。
- Codex 的会话状态在其自带 sqlite 里，runner 不动；一次性评审加 `--ephemeral`。

CLI 路径查找顺序：`--cli` → 环境变量 `AGENT_ORCH_{DEEPSEEK,CODEX,CLAUDE}_CLI` → `config.json` 的 `cli.<worker>` → 内置默认（Windows 上 Codex 缺失或商店路径过期时自动探测最新 Microsoft Store 版）。实际路径和来源记在 `request.json` 的 `cli_path` / `cli_source`。

Windows 注意事项：
- `python3` 换 `python`（或 `py -3`），路径分隔符用 `\`；Git Bash 下照原样。
- CLI 必须指向真正的 `.exe`，`.cmd` / `.bat` 垫片会被拒绝（`cmd.exe` 会截断多行文本）。
- 唯一例外（Windows DeepSeek）：`cli.deepseek` 可填 `dsh.cmd`（即使 Harness 更新后 `dsh.cmd` 缺失或 `resources\runtime` 为空仍兼容）或直指 `DeepSeek Harness.exe`，runner 会绕过 `cmd.exe` 自动查找 `cli.js` 直接启动（`windows_electron_launcher: true`）。
- 超时后 runner 用 `taskkill /T /F` 结束整个进程树。

监督改动真实环境的子代理时，用 `$SKILL/scripts/check_progress.py <任务目录>` 扫 `progress.md` / `changes.md`（退出码 2 = HIGH 报警，1 = MEDIUM）。受保护路径取自 `config.json` 的 `protected_paths` 和 `--protected-path`。

## 失败处理

所有通道均不自动重跑，失败后先查清原因再决定：

- **先看已有结果**：读返回的改动清单 / `summary.json` / 日志，再看工作区 diff。子代理可能已改完，仅退出阶段失败。
- **超时或输出被截断**：DeepSeek 官方渠道单次输出上限 32k token（`scripts/dsh-task.patch.yml` 的 `maxTokens`）。把任务拆小重派，不要原样重跑。
- **只完成一部分**：保留 `session_id` 续做，明确写清“已完成 X，继续未完成的 Y”（注意返工上限）。
- **结果不对**：先查任务书与接口契约是否含糊，修正后再派一次。同一任务返工 2 轮仍搞不定，停手重拆或升级 Codex，不反复死磕，也不退回主代理手写大段业务代码。
- **鉴权失败、要求付费、模型不可用**：停止并报告用户，不自动换模型或供应商。

## DeepSeek runner 配置说明（后备通道）

- **模型跟随 DSH Desktop**：runner 每次读 `$DSH_HOME/profiles/desktop/cordis.patch.yml` 的 `agent-default-model`，叠加到 `scripts/dsh-task.patch.yml` 之上，实际渠道与模型记在 `request.json`。传 `--patch` 时手动覆盖。
- **渠道白名单**：仅允许 `DSH_ALLOWED_PROVIDERS`（`deepseek-official`、`opencode-go`）；插件渠道（如 `dsh-opencode-go`）自动映射到同一网关内置渠道（`opencode-go`），仅支持 DSH 内置目录中的模型。其他渠道直接报错，新增需先取得用户授权。
- **凭据与解析**：优先取环境变量（如 `DEEPSEEK_API_KEY`、`OPENCODE_GO_API_KEY`），否则从 `$DSH_HOME/.credentials.yaml` 仅读取所选渠道的键，运行记录不存密钥。解析 Desktop YAML 需要 `ruby` 或 Python 的 `PyYAML`（Windows 通常无 `ruby`，runner 自动回退到 `PyYAML`）。
- **超时与完成**：默认总时长 600 秒、无输出 300 秒判卡住；完成条件 `turn_end.reason.kind=completed`。

## 参考文档（按需读）

- 派 DeepSeek（默认通道）：`$SKILL/reference/dsh-baton.md`
- 派 Codex（核心后端实现与对抗性终审，含 `agy-whip-codex` 与 `run_worker.py`）：`$SKILL/reference/codex.md`
- Claude Desktop 子会话（仅 Claude Desktop 专属按需）：`$SKILL/reference/desktop-session.md`
- Claude CLI 高级独立评审（Codex 作主代理或按需第二意见）：`$SKILL/reference/claude-review.md`
- 改动真实环境的任务书模板：`$SKILL/templates/task-brief.md`

## 授权与维护

- 授权记录与当前账号状态在 `$AGENT_ORCH_HOME/authorizations.md`。读到有效记录直接调用，不重复询问；用户新给的授权要补写进去。
- 未被授权的新模型、新供应商或可能产生明显费用的调用，先说明 Agent、模型、范围和原因，征得同意后再调。
- `requested_model` 只能证明请求了什么，不能证明服务端实际使用模型或计费方式。
- 修改 runner 或本指南后，运行离线测试 `python -B $SKILL/tests/test_worker.py` 和 `python -B $SKILL/tests/test_check_progress.py`（macOS/Linux 用 `python3`）。通用规则改 skill 仓库并提交，本机专属内容只写进 `$AGENT_ORCH_HOME`。
