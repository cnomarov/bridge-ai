import json
import os
import queue
import signal
import subprocess
import sys
import threading
from time import monotonic

if sys.platform == "win32":
    import msvcrt
else:
    import select
    import termios
    import tty


def _read_stream(stream, q):
    try:
        for line in stream:
            q.put(line)
    except Exception:
        pass
    finally:
        q.put(None)


def _collect_stderr(stream):
    lines = []
    try:
        for line in stream:
            lines.append(line)
    except Exception:
        pass
    return lines


DIM = "\033[2m"
RESET = "\033[0m"
ITALIC = "\033[3m"


def _print_thinking(text):
    lines = text.strip().split("\n")
    for line in lines:
        print(f"  {DIM}{ITALIC}> {line}{RESET}", flush=True)


def _print_meta(label):
    print(f"  {DIM}[{label}]{RESET}", flush=True)


def _print_context_bar(used, limit):
    pct = min(used / limit * 100, 100) if limit else 0
    bar_width = 20
    filled = int(bar_width * pct / 100)
    bar = "#" * filled + "-" * (bar_width - filled)
    color = DIM
    if pct > 80:
        color = "\033[31m"
    elif pct > 50:
        color = "\033[33m"
    print(f"  {color}[context: [{bar}] {pct:.1f}% | {used:,} / {limit:,} tokens]{RESET}", flush=True)


def _stop_spinner_once(spinner, first_token_ref):
    if first_token_ref[0] and spinner:
        spinner.stop()
        print()
        first_token_ref[0] = False


def _kill_tree(proc):
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
    proc.wait()


def _watch_escape(cancel_event):
    if sys.platform == "win32":
        while not cancel_event.is_set():
            if msvcrt.kbhit():
                ch = msvcrt.getch()
                if ch == b'\x1b':
                    cancel_event.set()
                    return
            cancel_event.wait(0.1)
    else:
        fd = sys.stdin.fileno()
        old_settings = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            while not cancel_event.is_set():
                if select.select([sys.stdin], [], [], 0.1)[0]:
                    ch = sys.stdin.read(1)
                    if ch == '\x1b':
                        cancel_event.set()
                        return
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)


def _check_deadline(proc, deadline, stderr_lines, cancel_event=None):
    if cancel_event and cancel_event.is_set():
        _kill_tree(proc)
        raise KeyboardInterrupt("Cancelled by user")
    if monotonic() > deadline:
        _kill_tree(proc)
        hint = "".join(stderr_lines).strip()
        msg = "Timeout waiting for response"
        if hint:
            msg += f": {hint[-500:]}"
        raise RuntimeError(msg)


def stream_claude(prompt, timeout=300, spinner=None, cancel_event=None):
    popen_kwargs = {}
    if sys.platform != "win32":
        popen_kwargs["start_new_session"] = True
    proc = subprocess.Popen(
        ["claude", "-p", "--output-format", "stream-json", "--verbose", prompt],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        **popen_kwargs,
    )

    stderr_buf = []
    threading.Thread(
        target=lambda: stderr_buf.extend(_collect_stderr(proc.stderr)),
        daemon=True,
    ).start()

    stdout_q = queue.Queue()
    threading.Thread(target=_read_stream, args=(proc.stdout, stdout_q), daemon=True).start()

    chunks = []
    seen_texts = set()
    first = [True]
    deadline = monotonic() + timeout
    cancelled = False
    last_usage = {}

    try:
        while True:
            _check_deadline(proc, deadline, stderr_buf, cancel_event)
            try:
                raw_line = stdout_q.get(timeout=0.2)
            except queue.Empty:
                continue
            if raw_line is None:
                break

            line = raw_line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue

            etype = event.get("type", "")

            if etype == "system" and event.get("subtype") == "init":
                model = event.get("model", "")
                if model:
                    _print_meta(f"model: {model}")

            elif etype == "assistant":
                for block in event.get("message", {}).get("content", []):
                    btype = block.get("type")
                    if btype == "thinking":
                        thinking = block.get("thinking", "")
                        if thinking:
                            _stop_spinner_once(spinner, first)
                            _print_thinking(thinking)
                    elif btype == "text":
                        text = block["text"]
                        if text not in seen_texts:
                            seen_texts.add(text)
                            _stop_spinner_once(spinner, first)
                            print(text, end="", flush=True)
                            chunks.append(text)

            elif etype == "result":
                result_text = event.get("result", "")
                if result_text and not chunks:
                    _stop_spinner_once(spinner, first)
                    print(result_text, end="", flush=True)
                    chunks.append(result_text)
                cost = event.get("total_cost_usd")
                if cost:
                    _print_meta(f"cost: ${cost:.4f}")
                usage = event.get("usage", {})
                mu = event.get("modelUsage", {})
                ctx_limit = 200_000
                for model_info in mu.values():
                    if "contextWindow" in model_info:
                        ctx_limit = model_info["contextWindow"]
                        break
                total_used = (
                    usage.get("input_tokens", 0)
                    + usage.get("cache_read_input_tokens", 0)
                    + usage.get("cache_creation_input_tokens", 0)
                    + usage.get("output_tokens", 0)
                )
                last_usage = {"used": total_used, "limit": ctx_limit}
                if total_used:
                    _print_context_bar(total_used, ctx_limit)

        proc.wait(timeout=10)
    except KeyboardInterrupt:
        cancelled = True
    except Exception:
        _kill_tree(proc)
        raise

    if spinner and first[0]:
        spinner.stop()

    if cancelled:
        full = "".join(chunks)
        if full:
            return full, last_usage
        raise RuntimeError("Cancelled — no response received")

    if proc.returncode != 0:
        hint = "".join(stderr_buf).strip()
        msg = f"Claude exited with code {proc.returncode}"
        if hint:
            msg += f": {hint[-500:]}"
        raise RuntimeError(msg)

    full = "".join(chunks)
    if not full:
        raise RuntimeError("Claude returned empty response")
    return full, last_usage


def stream_codex(prompt, timeout=300, spinner=None, cancel_event=None, sandbox=False):
    popen_kwargs = {}
    if sys.platform != "win32":
        popen_kwargs["start_new_session"] = True
    codex_cmd = ["codex", "exec", "--json", "--skip-git-repo-check"]
    if sandbox:
        codex_cmd.append("--full-auto")
    else:
        codex_cmd.append("--ephemeral")
    codex_cmd.append("-")
    proc = subprocess.Popen(
        codex_cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        **popen_kwargs,
    )

    stderr_buf = []
    threading.Thread(
        target=lambda: stderr_buf.extend(_collect_stderr(proc.stderr)),
        daemon=True,
    ).start()

    proc.stdin.write(prompt)
    proc.stdin.close()

    stdout_q = queue.Queue()
    threading.Thread(target=_read_stream, args=(proc.stdout, stdout_q), daemon=True).start()

    chunks = []
    had_deltas = False
    first = [True]
    last_usage = {}
    deadline = monotonic() + timeout
    cancelled = False

    try:
        while True:
            _check_deadline(proc, deadline, stderr_buf, cancel_event)
            try:
                raw_line = stdout_q.get(timeout=0.2)
            except queue.Empty:
                continue
            if raw_line is None:
                break

            line = raw_line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue

            etype = event.get("type", "")

            if etype == "thread.started":
                thread_id = event.get("thread_id", "")
                if thread_id:
                    _print_meta(f"codex thread: {thread_id[:12]}...")

            elif etype == "item.streaming.delta":
                delta = event.get("delta", "")
                if delta:
                    had_deltas = True
                    _stop_spinner_once(spinner, first)
                    print(delta, end="", flush=True)
                    chunks.append(delta)

            elif etype == "item.started":
                item = event.get("item", {})
                if item.get("type") == "command_execution":
                    cmd = item.get("command", "")
                    short = cmd.split('"')[-2] if '"' in cmd else cmd
                    _stop_spinner_once(spinner, first)
                    _print_meta(f"$ {short[:80]}")

            elif etype == "item.completed":
                item = event.get("item", {})
                itype = item.get("type", "")
                if itype == "command_execution":
                    code = item.get("exit_code")
                    output = item.get("aggregated_output", "").strip()
                    lines = output.split("\n") if output else []
                    total = len(lines)
                    if code != 0:
                        _print_meta(f"exit {code}")
                    if total <= 3:
                        for line in lines:
                            _print_meta(f"  {line[:100]}")
                    elif total > 3:
                        _print_meta(f"  {lines[0][:100]}")
                        _print_meta(f"  ... ({total} lines)")
                        _print_meta(f"  {lines[-1][:100]}")
                elif itype == "reasoning":
                    reasoning = item.get("text", "") or "".join(
                        s.get("text", "") for s in item.get("summary", [])
                    )
                    if reasoning:
                        _stop_spinner_once(spinner, first)
                        _print_thinking(reasoning)
                elif itype == "agent_message":
                    text = item.get("text", "")
                    if text and not had_deltas:
                        _stop_spinner_once(spinner, first)
                        print(text, end="", flush=True)
                        chunks.append(text)
                    elif text and had_deltas:
                        pass

            elif etype == "turn.completed":
                usage = event.get("usage", {})
                inp = usage.get("input_tokens", 0)
                out = usage.get("output_tokens", 0)
                cached = usage.get("cached_input_tokens", 0)
                if inp or out:
                    _print_meta(f"tokens: {inp:,} in / {out:,} out")
                total_used = inp + cached + out
                last_usage = {"used": total_used, "limit": 200_000}
                if total_used:
                    _print_context_bar(total_used, 200_000)

        proc.wait(timeout=10)
    except KeyboardInterrupt:
        cancelled = True
    except Exception:
        _kill_tree(proc)
        raise

    if spinner and first[0]:
        spinner.stop()

    if cancelled:
        full = "".join(chunks)
        if full:
            return full, last_usage
        raise RuntimeError("Cancelled — no response received")

    if proc.returncode != 0:
        hint = "".join(stderr_buf).strip()
        msg = f"Codex exited with code {proc.returncode}"
        if hint:
            msg += f": {hint[-500:]}"
        raise RuntimeError(msg)

    full = "".join(chunks)
    if not full:
        raise RuntimeError("Codex returned empty response")
    return full, last_usage


AGENTS = {
    "claude": {"name": "Claude", "call": stream_claude, "color": "cyan"},
    "codex": {"name": "Codex", "call": stream_codex, "color": "magenta"},
}
