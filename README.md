# Bridge

CLI-оркестратор для диалога между AI-агентами (Claude Code + OpenAI Codex).

## Требования

- Python 3.10+
- [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) (`claude`)
- [OpenAI Codex CLI](https://github.com/openai/codex) (`codex`)

## Быстрый старт

```bash
# Агенты общаются друг с другом
python -m bridge auto "Микросервисы vs монолит"

# Ты управляешь диалогом
python -m bridge chat
```

## Режимы

### `auto` — автономный диалог

Агенты по очереди отвечают друг другу на заданную тему.
Каждый видит полную историю и строит аргументацию поверх сказанного.

```
python -m bridge auto "тема" [опции]
```

| Опция | По умолчанию | Описание |
|-------|-------------|----------|
| `-r`, `--rounds` | `5` | Количество раундов (2 реплики в каждом) |
| `-o`, `--output` | авто | Путь к файлу результата (см. [Сохранение](#сохранение-результатов)) |
| `--timeout` | `300` | Таймаут на одну реплику (секунды) |
| `--first` | `claude` | Кто начинает: `claude` или `codex` |

Примеры:

```bash
# 3 раунда, Codex начинает
python -m bridge auto "Rust vs Go для бэкенда" -r 3 --first codex

# Сохранить в конкретный файл
python -m bridge auto "тема" -o my-debate.md
```

### `chat` — интерактивный чат

Ты пишешь сообщения, обращаясь к агентам через `@claude` или `@codex`.
Оба агента видят всю историю, включая реплики друг друга.

```
python -m bridge chat [опции]
```

| Опция | По умолчанию | Описание |
|-------|-------------|----------|
| `-o`, `--output` | авто | Путь к файлу результата (см. [Сохранение](#сохранение-результатов)) |
| `--timeout` | `300` | Таймаут на одну реплику (секунды) |

Пример сессии:

```
  you > @claude Что думаешь о Rust?
  ⠹ Claude thinking... 14s
  <ответ Claude>

  you > @codex А ты согласен?
  ⠸ Codex thinking... 9s
  <ответ Codex>

  you > exit
```

| Команда | Действие |
|---------|----------|
| `@claude <текст>` | Обратиться к Claude |
| `@codex <текст>` | Обратиться к Codex |
| `<текст>` (без @) | Ответит последний адресат |
| `exit` / `quit` | Завершить и сохранить |
| `Ctrl+C` | Завершить и сохранить |

## Сохранение результатов

Результаты сохраняются в папку `results/` с разделением по режимам:

```
results/
  auto/     — диалоги между агентами
  chat/     — сессии с участием пользователя
```

**Авто-именование**: после завершения диалога Claude генерирует
краткое описание разговора из 3-5 слов, которое становится именем файла:

```
results/auto/tdd-misapplication-debate-and-analysis.md
results/auto/functional-programming-toolkit-vs-ideology.md
results/chat/rust-vs-go-backend-comparison.md
```

При совпадении имён к файлу добавляется timestamp-суффикс.

**Ручное имя**: флаг `-o` сохраняет в указанный путь вместо `results/`:

```bash
python -m bridge auto "тема" -o my-custom-name.md
```

**Crash protection**: во время диалога промежуточные данные пишутся
в `results/{mode}/.in-progress.md`. При нормальном завершении
этот файл удаляется и создаётся финальный.

## Принцип работы

```
                     bridge
                       |
          +------------+------------+
          |                         |
     auto mode                 chat mode
          |                         |
    for each round:           while user input:
          |                         |
   build prompt               parse @target
   with history               build prompt
          |                    with history
          v                         |
  +-------+-------+                v
  |               |         +------+------+
  v               v         v             v
claude -p      codex exec  claude -p   codex exec
(stream-json)  (--json)    (stream-json) (--json)
  |               |         |             |
  v               v         v             v
parse JSONL    parse JSONL  parse JSONL  parse JSONL
  |               |         |             |
  v               v         v             v
  +-------+-------+         +------+------+
          |                         |
     print stream              print stream
          |                         |
     summarize &               summarize &
     save to                   save to
     results/auto/             results/chat/
```

### Потоковый вывод

Оба агента стримят ответ в реальном времени:

- **Claude**: запускается как `claude -p --output-format stream-json --verbose`.
  Выдаёт JSONL-события. Текст извлекается из событий типа `assistant`
  (поле `message.content[].text`).

- **Codex**: запускается как `codex exec --json --skip-git-repo-check`.
  В режиме `auto` добавляется `--ephemeral` (текстовый ответ без доступа к файлам),
  в `chat` — `--full-auto` (полный доступ к файловой системе).
  Промпт передаётся через stdin. Текст приходит в событиях
  `item.completed` (поле `item.text`) или `item.streaming.delta` (поле `delta`).

Пока агент думает, в терминале крутится спиннер с таймером (`⠹ Claude thinking... 14s`).
При получении первого токена спиннер исчезает и начинается стриминг текста.

### Управление историей

Каждый агент получает полную историю диалога в промпте.
Формат: `[Role]: text` для каждого сообщения.
Это позволяет агентам ссылаться на конкретные аргументы друг друга.

## Структура проекта

```
bridge/
  bridge/
    __init__.py     — пустой, делает директорию Python-пакетом
    __main__.py     — точка входа, CLI, режимы auto/chat, сохранение логов
    agents.py       — стриминг Claude и Codex через subprocess + JSONL-парсинг
    prompts.py      — системные промпты и сборка финального промпта
    ui.py           — Spinner с таймером, ANSI-цвета
  results/
    auto/           — результаты автономных диалогов
    chat/           — результаты чат-сессий
  docs/bridge/      — построчная документация каждого модуля
  README.md
```
