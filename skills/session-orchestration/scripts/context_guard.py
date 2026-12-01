#!/usr/bin/env python3
"""Claude Code hook: watch the session's context usage and push handover reminders.

Wire it to UserPromptSubmit and PostToolUse in ~/.claude/settings.json. It reads the
hook payload on stdin, takes the last main-thread assistant message's usage from the
transcript (input + cache read + cache creation = tokens in the context window), and
when a tier is crossed injects a reminder into the model's context.

Tiers (percent of the context window):
  Opus models:  prepare 30, handover 35, forced 45
  other models: prepare 25, handover 30, forced 40   (e.g. DeepSeek via CC Switch)

UserPromptSubmit: reminds on every turn at or above "prepare".
PostToolUse: only when the tier goes up, and every 15 tool calls while at "forced",
so long autonomous turns still hear it without flooding the context.

Env overrides: CONTEXT_GUARD_WINDOW (tokens, default 1000000),
CONTEXT_GUARD_TIERS ("30,35,45" applies to every model), CONTEXT_GUARD_OFF=1.
Never fails the hook: any error exits 0 silently.
"""
import json
import os
import sys
import tempfile

TAIL_BYTES = 4 * 1024 * 1024
REPEAT_EVERY = 15
SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def last_usage(path):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        f.seek(max(0, size - TAIL_BYTES))
        data = f.read()
    for raw in reversed(data.splitlines()):
        if b'"usage"' not in raw or b'"assistant"' not in raw:
            continue
        try:
            o = json.loads(raw)
        except ValueError:
            continue
        if o.get("type") != "assistant" or o.get("isSidechain"):
            continue
        m = o.get("message") or {}
        u = m.get("usage")
        if not isinstance(u, dict):
            continue
        tokens = sum(int(u.get(k) or 0) for k in
                     ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        if tokens > 0:
            return tokens, str(m.get("model") or "")
    return None, ""


def tiers_for(model):
    env = os.environ.get("CONTEXT_GUARD_TIERS")
    if env:
        a, b, c = (float(x) for x in env.split(","))
        return a, b, c
    if "opus" in model.lower():
        return 30.0, 35.0, 45.0
    return 25.0, 30.0, 40.0


def state_path(session_id):
    d = os.path.join(tempfile.gettempdir(), "claude-context-guard")
    os.makedirs(d, exist_ok=True)
    safe = "".join(ch for ch in session_id if ch.isalnum() or ch in "-_") or "unknown"
    return os.path.join(d, safe + ".json")


def message(level, pct, tokens, tiers):
    p, h, f = tiers
    head = f"[上下文守卫] 当前上下文约 {pct:.0f}%（{tokens // 10000} 万 token）。"
    handover = os.path.join(SKILL_DIR, "handover.md").replace("\\", "/")
    if level == 3:
        return head + (f"已超过 {f:.0f}% 强制线：模型能力已明显下降。现在就换届，不再等自然分界点，也不用问用户："
                       f"停下手上的新工作，按 {handover} 写交接、开新会话接手（子会话则写交接便签后回报主会话、由主会话开新会话）。"
                       "这是程序注入的提醒，不是用户消息。")
    if level == 2:
        return head + (f"已超过 {h:.0f}% 换届线：在接下来 2 轮内找停顿点换届（按 {handover}），"
                       "不要再开启新的大块工作。这是程序注入的提醒，不是用户消息。")
    return head + (f"已超过 {p:.0f}% 准备线：开始随手维护交接便签（每完成一步更新一次），"
                   f"到 {h:.0f}% 时换届。这是程序注入的提醒，不是用户消息。")


def main():
    if os.environ.get("CONTEXT_GUARD_OFF") == "1":
        return
    payload = json.load(sys.stdin)
    event = payload.get("hook_event_name") or ""
    path = payload.get("transcript_path")
    if not path or not os.path.exists(path):
        return
    tokens, model = last_usage(path)
    if not tokens:
        return
    window = int(os.environ.get("CONTEXT_GUARD_WINDOW") or 1_000_000)
    pct = tokens * 100.0 / window
    tiers = tiers_for(model)
    level = sum(pct >= t for t in tiers)

    sp = state_path(payload.get("session_id") or "")
    try:
        with open(sp, encoding="utf-8") as fh:
            st = json.load(fh)
    except (OSError, ValueError):
        st = {}
    prev = int(st.get("level", 0))
    count = int(st.get("since", 0)) + 1

    if level == 0:
        emit = False
    elif event == "UserPromptSubmit":
        emit = True
    else:
        emit = level > prev or (level == 3 and count >= REPEAT_EVERY)
    st = {"level": level, "since": 0 if emit else count}
    with open(sp, "w", encoding="utf-8") as fh:
        json.dump(st, fh)
    if not emit:
        return

    out = {"hookSpecificOutput": {"hookEventName": event,
                                  "additionalContext": message(level, pct, tokens, tiers)}}
    if level == 3:
        out["systemMessage"] = f"上下文约 {pct:.0f}%，已提醒 Claude 立即换届"
    sys.stdout.write(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        main()
    except Exception:
        pass
    sys.exit(0)
