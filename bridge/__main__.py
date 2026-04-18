"""
Bridge — AI-to-AI dialogue with two modes.

Usage:
    python -m bridge auto "Discuss the future of AI agents" -r 5
    python -m bridge chat
"""

import json
import re
import subprocess
import sys
import os
import argparse
import textwrap
import threading
import time
from datetime import datetime
from pathlib import Path

from .agents import AGENTS
from .prompts import build_auto_prompt, build_chat_prompt, compact_history, COMPACT_THRESHOLD
from .ui import Spinner, c

if sys.platform == "win32":
    os.system("")
    sys.stdout.reconfigure(encoding="utf-8")

RESULTS_DIR = Path("results")


def _summarize_filename(messages):
    """Ask Claude for a 3-5 word conversation summary to use as filename."""
    sample = "\n".join(f"{m['role']}: {m['text'][:200]}" for m in messages[:4])
    try:
        proc = subprocess.run(
            [
                "claude", "-p", "--output-format", "text",
                "Summarize this conversation in 3-5 words. "
                "Output ONLY the summary. Lowercase, English, "
                "no quotes, no punctuation.\n\n" + sample,
            ],
            capture_output=True, text=True, timeout=30,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            raw = proc.stdout.strip().lower().strip("\"'.,!?")
            name = re.sub(r"[^\w\s-]", "", raw)
            name = re.sub(r"\s+", "-", name).strip("-")
            if 2 <= len(name) <= 80:
                return name
    except Exception:
        pass
    return f"dialogue-{datetime.now():%Y%m%d-%H%M%S}"


def _resolve_output(manual, mode, messages):
    """Return final output path. Auto-generates if no -o flag."""
    if manual:
        return manual

    out_dir = RESULTS_DIR / mode
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"  {c('Naming...', 'dim')}", end="", flush=True)
    name = _summarize_filename(messages)
    sys.stdout.write("\r\033[2K")
    sys.stdout.flush()

    path = out_dir / f"{name}.md"
    if path.exists():
        path = out_dir / f"{name}-{datetime.now():%H%M%S}.md"
    return str(path)


def _load_conversation(path):
    p = Path(path)
    json_path = p.with_suffix(".json")
    if json_path.exists():
        data = json.loads(json_path.read_text(encoding="utf-8"))
        return data.get("messages", [])
    text = p.read_text(encoding="utf-8")
    messages = []
    blocks = re.split(r'\n---\n+', text)
    for block in blocks[1:]:
        match = re.match(r'###\s+\[\d+\]\s+(.+?)\s+—\s+(\d{2}:\d{2}:\d{2})\s*\n+(.*)', block, re.DOTALL)
        if match:
            role, time_str, content = match.groups()
            messages.append({
                "role": role.strip(),
                "text": content.strip(),
                "time": time_str,
            })
    return messages


def save_conversation(messages, path, title):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# Bridge: {title}",
        f"*{datetime.now():%Y-%m-%d %H:%M}*\n",
    ]
    for i, m in enumerate(messages, 1):
        lines.append("---\n")
        lines.append(f"### [{i}] {m['role']} — {m['time']}\n")
        lines.append(f"{m['text']}\n")
    Path(path).write_text("\n".join(lines), encoding="utf-8")
    json_path = Path(path).with_suffix(".json")
    json_path.write_text(
        json.dumps({"title": title, "messages": messages}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _call_agent(agent, prompt, timeout, spinner, sandbox=False):
    from .agents import _watch_escape
    cancel = threading.Event()
    watcher = threading.Thread(target=_watch_escape, args=(cancel,), daemon=True)
    watcher.start()

    kwargs = {"spinner": spinner, "cancel_event": cancel}
    if agent["name"] == "Codex":
        kwargs["sandbox"] = sandbox

    spinner.start()
    started = time.time()
    try:
        response, usage = agent["call"](prompt, timeout, **kwargs)
    finally:
        cancel.set()
    elapsed = time.time() - started
    return response, elapsed, usage


# ---------------------------------------------------------------------------
# Mode: auto
# ---------------------------------------------------------------------------


def run_auto(args):
    order = ["claude", "codex"] if args.first == "claude" else ["codex", "claude"]
    agent_a, agent_b = AGENTS[order[0]], AGENTS[order[1]]

    print(f"\n  {c('Bridge Auto', 'bold')}: {c(agent_a['name'], 'cyan')} <-> {c(agent_b['name'], 'magenta')}")
    print(f"  {c('Topic:', 'dim')}  {args.topic}")
    print(f"  {c('Rounds:', 'dim')} {args.rounds}")
    print(f"  {'=' * 60}\n")

    messages = []
    tmp = RESULTS_DIR / "auto" / ".in-progress.md"

    for r in range(args.rounds):
        for i, agent in enumerate([agent_a, agent_b]):
            partner = agent_b if agent is agent_a else agent_a
            prompt = build_auto_prompt(
                messages, agent["name"], partner["name"],
                args.topic, r == 0 and i == 0,
            )

            spinner = Spinner(f"{agent['name']} thinking...", agent["color"])
            try:
                response, elapsed, usage = _call_agent(agent, prompt, args.timeout, spinner)
            except (subprocess.TimeoutExpired, RuntimeError) as e:
                spinner.stop()
                print(f"\n  {c(f'ERROR: {e}', 'red')}")
                if messages:
                    output = _resolve_output(args.output, "auto", messages)
                    save_conversation(messages, output, args.topic)
                    print(f"  {c('Partial save:', 'dim')} {c(output, 'bold')}")
                sys.exit(1)

            messages.append({
                "role": agent["name"],
                "text": response,
                "time": f"{datetime.now():%H:%M:%S}",
            })
            tag = c(f"[{r + 1}/{args.rounds}]", "dim")
            label = c(agent["name"], agent["color"])
            print(f"\n\n  {tag} {label} {c(f'({elapsed:.0f}s)', 'dim')}\n")

            save_conversation(messages, str(tmp), args.topic)

    output = _resolve_output(args.output, "auto", messages)
    save_conversation(messages, output, args.topic)
    tmp.unlink(missing_ok=True)

    print(f"  {'=' * 60}")
    print(f"  {c('Done.', 'green')} Saved to {c(output, 'bold')}")
    print(f"  {len(messages)} messages, {args.rounds} rounds\n")


# ---------------------------------------------------------------------------
# Mode: chat
# ---------------------------------------------------------------------------


def _build_tree(root, prefix="", max_depth=3, _depth=0):
    root = Path(root)
    if _depth >= max_depth:
        return []
    lines = []
    try:
        entries = sorted(root.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower()))
    except PermissionError:
        return []
    skip = {"__pycache__", ".git", "node_modules", ".venv", "venv"}
    entries = [e for e in entries if e.name not in skip]
    for i, entry in enumerate(entries):
        connector = "└── " if i == len(entries) - 1 else "├── "
        lines.append(f"{prefix}{connector}{entry.name}")
        if entry.is_dir():
            ext = "    " if i == len(entries) - 1 else "│   "
            lines.extend(_build_tree(entry, prefix + ext, max_depth, _depth + 1))
    return lines


def _handle_slash_command(cmd, messages):
    if cmd.startswith("/file "):
        fpath = cmd[6:].strip().strip("\"'")
        p = Path(fpath)
        if not p.exists():
            print(f"  {c(f'File not found: {fpath}', 'red')}\n")
            return True
        try:
            content = p.read_text(encoding="utf-8")
        except Exception as e:
            print(f"  {c(f'Cannot read: {e}', 'red')}\n")
            return True
        if len(content) > 20_000:
            content = content[:20_000] + "\n... (truncated)"
        messages.append({
            "role": "System",
            "text": f"[File: {p.name}]\n```\n{content}\n```",
            "time": f"{datetime.now():%H:%M:%S}",
        })
        lines = content.count("\n") + 1
        print(f"  {c(f'Attached {p.name} ({lines} lines)', 'green')}\n")
        return True

    if cmd.strip() == "/tree":
        tree_lines = _build_tree(".")
        tree_text = "\n".join(tree_lines)
        messages.append({
            "role": "System",
            "text": f"[Project structure]\n```\n{tree_text}\n```",
            "time": f"{datetime.now():%H:%M:%S}",
        })
        print(f"  {c('Project structure attached', 'green')}")
        print(f"  {c(tree_text, 'dim')}\n")
        return True

    return False


def _extract_proposals(text):
    pattern = r'\[FILE:\s*(.+?)\]\s*\n```[^\n]*\n(.*?)```'
    matches = re.findall(pattern, text, re.DOTALL)
    return [(path.strip(), content.rstrip("\n")) for path, content in matches]


def _apply_proposals(proposals):
    if not proposals:
        return
    print(f"  {c(f'{len(proposals)} file(s) proposed:', 'bold')}\n")
    for fpath, content in proposals:
        p = Path(fpath)
        exists = p.exists()
        status = "overwrite" if exists else "create"
        line_count = content.count("\n") + 1
        print(f"    {c(fpath, 'cyan')} ({status}, {line_count} lines)")

    print()
    try:
        answer = input(f"  {c('Apply changes?', 'bold')} [y/n/file number] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print(f"\n  {c('Skipped', 'dim')}\n")
        return

    if answer == "y":
        targets = proposals
    elif answer.isdigit():
        idx = int(answer) - 1
        if 0 <= idx < len(proposals):
            targets = [proposals[idx]]
        else:
            print(f"  {c('Invalid number, skipped', 'red')}\n")
            return
    else:
        print(f"  {c('Skipped', 'dim')}\n")
        return

    for fpath, content in targets:
        p = Path(fpath)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content + "\n", encoding="utf-8")
        print(f"  {c('✓', 'green')} {fpath}")
    print()


def _parse_target(text):
    lower = text.lstrip()
    for key in ("@claude", "@codex"):
        if lower.lower().startswith(key):
            rest = lower[len(key):].lstrip()
            return key[1:], rest
    return None, text


def run_chat(args):
    print(f"\n  {c('Bridge Chat', 'bold')}")
    print(f"  Talk to {c('@claude', 'cyan')} and {c('@codex', 'magenta')} in one conversation.")
    print(f"  {c('Tip:', 'dim')} start your message with {c('@claude', 'cyan')} or {c('@codex', 'magenta')}")
    print(f"  {c('Context:', 'dim')} {c('/file <path>', 'dim')} to share a file, {c('/tree', 'dim')} for project structure")
    print(f"  {c('Commands:', 'dim')} {c('exit', 'dim')} to quit")
    print(f"  {'=' * 60}\n")

    messages = []
    last_target = "claude"
    tmp = RESULTS_DIR / "chat" / ".in-progress.md"
    pending_input = args.topic

    if args.resume:
        resume_path = args.resume
        if resume_path == "latest":
            chat_dir = RESULTS_DIR / "chat"
            candidates = sorted(chat_dir.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
            candidates = [p for p in candidates if p.name != ".in-progress.md"]
            if not candidates:
                print(f"  {c('No previous sessions found', 'red')}\n")
                return
            resume_path = str(candidates[0])
        rp = Path(resume_path)
        if not rp.exists():
            print(f"  {c(f'File not found: {resume_path}', 'red')}\n")
            return
        messages = _load_conversation(resume_path)
        if messages:
            for m in messages:
                if m["role"] in ("Claude", "Codex"):
                    last_target = m["role"].lower()
            print(f"  {c(f'Resumed {rp.name} ({len(messages)} messages)', 'green')}\n")

    context_parts = []
    tree_lines = _build_tree(".")
    if tree_lines:
        tree_text = "\n".join(tree_lines)
        context_parts.append(f"[Project structure]\n```\n{tree_text}\n```")
    readme = Path("README.md")
    if readme.exists():
        try:
            context_parts.append(f"[File: README.md]\n```markdown\n{readme.read_text(encoding='utf-8')}\n```")
        except Exception:
            pass
    if context_parts:
        messages.append({
            "role": "System",
            "text": "\n\n".join(context_parts),
            "time": f"{datetime.now():%H:%M:%S}",
        })
        file_count = sum(1 for p in context_parts if p.startswith("[File:"))
        print(f"  {c(f'Auto-loaded project context: tree + {file_count} files', 'green')}\n")

    while True:
        try:
            if pending_input:
                user_input = pending_input
                pending_input = None
                print(f"  {c('you', 'green')} {c('>', 'dim')} {user_input}")
            else:
                user_input = input(f"  {c('you', 'green')} {c('>', 'dim')} ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not user_input:
            continue
        if user_input.lower() in ("exit", "quit", "/exit", "/quit"):
            break

        if user_input.startswith("/"):
            if _handle_slash_command(user_input, messages):
                continue

        target, text = _parse_target(user_input)
        if not target:
            target = last_target

        if not text:
            last_target = target
            agent = AGENTS[target]
            name = agent["name"]
            print(f"  {c(f'Now talking to {name}', 'dim')}\n")
            continue

        messages.append({
            "role": "You",
            "text": text,
            "time": f"{datetime.now():%H:%M:%S}",
        })

        agent = AGENTS[target]
        partner_key = "codex" if target == "claude" else "claude"
        prompt = build_chat_prompt(messages, agent["name"], AGENTS[partner_key]["name"])

        print()
        spinner = Spinner(f"{agent['name']} thinking...", agent["color"])
        try:
            response, elapsed, usage = _call_agent(agent, prompt, args.timeout, spinner, sandbox=True)
        except RuntimeError as e:
            spinner.stop()
            if "Cancelled" in str(e):
                print(f"\n  {c('Stopped (no text received)', 'dim')}\n")
            else:
                print(f"\n  {c(f'ERROR: {e}', 'red')}\n")
            continue
        except subprocess.TimeoutExpired as e:
            spinner.stop()
            print(f"\n  {c(f'ERROR: {e}', 'red')}\n")
            continue

        messages.append({
            "role": agent["name"],
            "text": response,
            "time": f"{datetime.now():%H:%M:%S}",
        })
        label = c(agent["name"], agent["color"])
        print(f"\n\n  {label} {c(f'({elapsed:.0f}s)', 'dim')}\n")

        proposals = _extract_proposals(response)
        if proposals:
            _apply_proposals(proposals)

        if usage:
            used = usage.get("used", 0)
            limit = usage.get("limit", 200_000)
            if limit and used / limit >= COMPACT_THRESHOLD:
                print(f"  {c('Compacting history...', 'dim')}", end="", flush=True)
                messages, did = compact_history(messages)
                sys.stdout.write("\r\033[2K")
                sys.stdout.flush()
                if did:
                    print(f"  {c('History compacted', 'green')}\n")

        last_target = target
        save_conversation(messages, str(tmp), "Chat session")

    if messages:
        output = _resolve_output(args.output, "chat", messages)
        save_conversation(messages, output, "Chat session")
        tmp.unlink(missing_ok=True)
        print(f"  {c('Saved to', 'dim')} {c(output, 'bold')}")
    print(f"  {c('Bye!', 'dim')}\n")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main():
    p = argparse.ArgumentParser(
        description="Bridge: AI-to-AI dialogue",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""\
            modes:
              auto   agents talk to each other on a topic
              chat   you direct the conversation via @claude / @codex
        """),
    )
    sub = p.add_subparsers(dest="mode")

    auto_p = sub.add_parser("auto", help="Agents talk to each other")
    auto_p.add_argument("topic", help="Conversation topic")
    auto_p.add_argument("-r", "--rounds", type=int, default=5)
    auto_p.add_argument("-o", "--output", default=None)
    auto_p.add_argument("--timeout", type=int, default=300)
    auto_p.add_argument("--first", choices=["claude", "codex"], default="claude")

    chat_p = sub.add_parser("chat", help="You direct the conversation")
    chat_p.add_argument("topic", nargs="?", default=None, help="Optional opening message")
    chat_p.add_argument("-o", "--output", default=None)
    chat_p.add_argument("--timeout", type=int, default=300)
    chat_p.add_argument("--resume", nargs="?", const="latest", default=None,
                        help="Resume a previous session (path or 'latest')")

    args = p.parse_args()

    if args.mode == "auto":
        run_auto(args)
    elif args.mode == "chat":
        run_chat(args)
    else:
        p.print_help()


if __name__ == "__main__":
    main()
