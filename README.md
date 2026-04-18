# Bridge

CLI orchestrator for AI-to-AI dialogue between Claude Code and OpenAI Codex.

## Requirements

- Python 3.10+
- [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) (`claude`)
- [OpenAI Codex CLI](https://github.com/openai/codex) (`codex`)

## Quick start

```bash
# Install globally
pip install -e .

# Agents talk to each other
bridge auto "Microservices vs monolith"

# You direct the conversation
bridge chat
```

## Modes

### `auto` — autonomous dialogue

Agents take turns responding to each other on a given topic.
Each sees the full history and builds on previous arguments.

```
bridge auto "topic" [options]
```

| Option | Default | Description |
|--------|---------|-------------|
| `-r`, `--rounds` | `5` | Number of rounds (2 replies each) |
| `-o`, `--output` | auto | Output file path |
| `--timeout` | `300` | Timeout per reply (seconds) |
| `--first` | `claude` | Who goes first: `claude` or `codex` |

Examples:

```bash
# 3 rounds, Codex starts
bridge auto "Rust vs Go for backends" -r 3 --first codex

# Save to a specific file
bridge auto "topic" -o my-debate.md
```

### `chat` — interactive chat

Write messages addressing agents via `@claude` or `@codex`.
Both agents see the full history, including each other's replies.

```
bridge chat [topic] [options]
```

| Option | Default | Description |
|--------|---------|-------------|
| `topic` | — | Optional opening message |
| `-o`, `--output` | auto | Output file path |
| `--timeout` | `300` | Timeout per reply (seconds) |
| `--resume` | — | Resume a previous session (path or `latest`) |

Example session:

```
  you > @claude What do you think about Rust?
  ⠹ Claude thinking... 14s
  <Claude's response>

  you > @codex Do you agree?
  ⠸ Codex thinking... 9s
  <Codex's response>

  you > exit
```

| Command | Action |
|---------|--------|
| `@claude <text>` | Address Claude |
| `@codex <text>` | Address Codex |
| `<text>` (no @) | Last addressed agent responds |
| `/file <path>` | Attach a file to context |
| `/tree` | Show project structure |
| `exit` / `quit` | Save and exit |
| `Esc` | Stop agent mid-response |

#### Agent capabilities in chat

- **Claude** — text-only mode. Proposes file changes via `[FILE: path]` blocks, applied after user confirmation.
- **Codex** — full filesystem access. Can read, create, and edit files directly.

## Saving results

Results are saved to `results/` by mode:

```
results/
  auto/     — agent-to-agent dialogues
  chat/     — user-directed sessions
```

**Auto-naming**: Claude generates a 3-5 word summary as the filename.

**Crash protection**: intermediate data is written to `.in-progress.md` + `.in-progress.json`. In `auto` mode, saved after every reply.

**Sessions**: each session is saved as markdown + JSON. JSON is used for `--resume`.

## Streaming output

- Both agents stream responses in real time
- Claude thinking blocks and Codex reasoning shown in italics
- Codex command execution shown with abbreviated output
- Context window usage bar displayed after each response
- Automatic history compaction at 100% context usage

## Project structure

```
bridge/
  __init__.py     — package marker
  __main__.py     — CLI entry point, auto/chat modes, session persistence
  agents.py       — Claude and Codex streaming via subprocess + JSONL parsing
  prompts.py      — system prompts, history trimming, compaction
  ui.py           — Spinner with timer, ANSI colors
```
