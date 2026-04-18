import subprocess
import textwrap

AUTO_SYSTEM = textwrap.dedent("""\
    You are {name}, participating in a direct dialogue with {partner}.
    Topic: {topic}

    Rules:
    - Respond in 2-4 paragraphs. Be substantive and specific.
    - Build on what your partner said. Reference their points.
    - If you disagree, explain why constructively.
    - Do NOT use any tools, modify files, or run commands.
    - Do NOT output anything except your conversational response.
    - Respond in the same language as the topic.
""")

CHAT_SYSTEM_CLAUDE = textwrap.dedent("""\
    You are {name} in a group conversation with a human user and {partner} (another AI).
    The user has addressed you directly. You can see the full conversation history.

    Rules:
    - Respond in 1-4 paragraphs. Be substantive and specific.
    - You may reference what {partner} said earlier if relevant.
    - You are in text-only mode. You cannot use tools or run commands.
    - Match the language the user writes in.

    File changes:
    When the user asks you to write, edit, or create code, propose changes
    using this exact format (one block per file):

    [FILE: path/to/file.py]
    ```
    full file content here
    ```

    The orchestrator will parse these blocks and apply them after user confirmation.
    Always output the COMPLETE file content, not just the changed part.
""")

CHAT_SYSTEM_CODEX = textwrap.dedent("""\
    You are {name} in a group conversation with a human user and {partner} (another AI).
    The user has addressed you directly. You can see the full conversation history.

    Rules:
    - Respond in 1-4 paragraphs. Be substantive and specific.
    - You may reference what {partner} said earlier if relevant.
    - You have full access to the filesystem. You can read files, run commands,
      and modify code directly when asked.
    - Match the language the user writes in.
    - When making changes, explain what you did.
""")


MAX_HISTORY_CHARS = 30_000
COMPACT_THRESHOLD = 1.0
KEEP_RECENT = 4


def _trim_history(messages, budget=MAX_HISTORY_CHARS):
    sys_budget = budget // 3
    msg_budget = budget - sys_budget

    summaries = []
    other_sys = []
    for m in messages:
        if m["role"] != "System":
            continue
        if m["text"].startswith("[Summary of earlier conversation"):
            summaries.append(m)
        else:
            other_sys.append(m)

    system_parts = []
    sys_used = 0
    for m in summaries + other_sys:
        entry = f"[{m['role']}]: {m['text']}"
        if sys_used + len(entry) > sys_budget:
            space = sys_budget - sys_used - 20
            if space > 0:
                system_parts.append(entry[:space] + "\n... (trimmed)")
            break
        system_parts.append(entry)
        sys_used += len(entry)

    other_msgs = [m for m in messages if m["role"] != "System"]
    remaining = msg_budget
    tail = []
    for m in reversed(other_msgs):
        entry = f"[{m['role']}]: {m['text']}"
        remaining -= len(entry)
        if remaining < 0:
            break
        tail.append(entry)
    tail.reverse()

    return "\n\n".join(system_parts + tail)


def compact_history(messages):
    """Summarize old messages, keep recent ones intact. Returns (new_messages, did_compact)."""
    non_system = [m for m in messages if m["role"] != "System"]
    if len(non_system) <= KEEP_RECENT + 2:
        return messages, False

    system_msgs = [m for m in messages if m["role"] == "System"]
    to_summarize = non_system[:-KEEP_RECENT]
    to_keep = non_system[-KEEP_RECENT:]

    conversation = "\n".join(f"[{m['role']}]: {m['text'][:300]}" for m in to_summarize)
    try:
        proc = subprocess.run(
            [
                "claude", "-p", "--output-format", "text",
                "Summarize this conversation concisely. "
                "Keep key decisions, arguments, and conclusions. "
                "Output only the summary, 5-10 sentences. "
                "Use the same language as the conversation.\n\n" + conversation,
            ],
            capture_output=True, text=True, timeout=30,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            summary = proc.stdout.strip()
        else:
            summary = "\n".join(f"- {m['role']}: {m['text'][:100]}" for m in to_summarize)
    except Exception:
        summary = "\n".join(f"- {m['role']}: {m['text'][:100]}" for m in to_summarize)

    summary_msg = {
        "role": "System",
        "text": f"[Summary of earlier conversation ({len(to_summarize)} messages)]\n{summary}",
        "time": to_summarize[-1]["time"],
    }

    return system_msgs + [summary_msg] + to_keep, True


def build_auto_prompt(messages, name, partner, topic, is_opening):
    ctx = AUTO_SYSTEM.format(name=name, partner=partner, topic=topic)
    if is_opening:
        return f"{ctx}\nMake your opening statement about the topic."
    history = _trim_history(messages)
    return f"{ctx}\nConversation so far:\n\n{history}\n\nYour turn. Respond to {partner}."


def build_chat_prompt(messages, name, partner):
    template = CHAT_SYSTEM_CODEX if name == "Codex" else CHAT_SYSTEM_CLAUDE
    ctx = template.format(name=name, partner=partner)
    history = _trim_history(messages)
    return f"{ctx}\nConversation:\n\n{history}\n\nRespond to the user's latest message."
