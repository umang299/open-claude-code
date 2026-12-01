# `occ/ui/`: the terminal

Everything you see and type. The agent emits events; this package turns them into terminal output
(with [Rich](https://rich.readthedocs.io/en/stable/)), shows the permission prompt, and runs the
interactive prompt (with [prompt_toolkit](https://python-prompt-toolkit.readthedocs.io/en/stable/)).
Only this package and `cli.py` write to the terminal.

| File | Contents |
|---|---|
| `render.py` | `Renderer` (event → output), `ask_permission` (the prompt), `finished_lines` (per-tool summaries) |
| `repl.py` | `Repl` (the input loop and slash commands), `parse_input`, `make_prompt_session` |

---

## `Renderer`

`Renderer(out, err, n_ctx)` takes **two consoles**. In headless mode `out` is stdout and `err` is
stderr, so `python -m occ -p "…" > answer.txt` captures only the answer; in the REPL both are the same
console. `handle(event)` is passed to the agent as its `emit` callback.

| Event | Shown as |
|---|---|
| `TextDelta` | printed immediately to `out` (no markup, so model text is never read as Rich tags) |
| `ReasoningDelta` | not printed: a spinner `thinking… 1.4s` on `err` until text or a tool call arrives |
| `StepStarted` | nothing |
| `ToolCallStarted` | `▶ run_command  ls *.py` in cyan |
| `ToolCallFinished` | `✓` or `✗`, then a short dimmed summary (below) |
| `Notice` | dim (info), yellow (warning) or red (error) |
| `TurnFinished` | `tokens: 1,412 / 16,384`; a yellow hint to `/clear` above 80% of the context |

`finished_lines(name, output, is_error)` is a pure function (easy to snapshot-test) giving the
summary under a finished call:

| Tool | Summary |
|---|---|
| `read_file` | `read 120 lines` |
| `edit_file` | the "edited … N replacement(s)" line and up to 15 diff lines |
| `glob`, `grep` | the count and the first 5 results |
| `web_search` | the result titles |
| `web_fetch` | the page title and its size in characters |
| errors and other tools | the first 5 lines of output |

## `ask_permission(console, request, read) → Choice`

```
  Allow? rm -rf build
  warning: matches a risky pattern: 'rm -rf'
  note: not allowed yet: rm
  <diff preview, coloured, if any>
  [y] once  [s] this session  [p] always in this project  [n] no
  >
```

- Only the options in `request.scopes` are shown **and accepted**; `[y]` and `[n]` are always there.
- An unknown answer prints `Please answer y, s or n` (listing the offered letters) and asks again; it
  never allows or denies. Phase 1's `a` ("always") is no longer accepted.
- End of input or Ctrl+C means **no**.
- Printed with `markup=False` where needed, so `[y]` is not swallowed as a Rich style tag (a real
  Phase 1 bug).

`cli.py` builds the asker with `console.input` as `read`; headless mode with no terminal passes no
asker at all, so the permission manager denies (`no_terminal`).

---

## `Repl`

`Repl(agent, console, read_line, banner).run()` shows the banner
(`occ 0.1.0 · MiniCPM5-2B · context 16,384 · thinking on`) and loops: read a line, then
`handle_line(line)`. The line reader is injected, so tests feed it lines.

| Input | Effect |
|---|---|
| any text | one agent turn (`agent.run_turn`) |
| `exit`, `/exit`, Ctrl+D | quit |
| `/help` | the command list |
| `/clear` | `agent.reset()`: back to the system prompt only |
| `/think` | toggle thinking for the following turns |
| `/permissions` | list session and project allowances |
| `/permissions clear` | ask y/n, then forget both (deletes `.occ/permissions.json`) |
| an unknown `/word` | a hint; **not** sent to the model |
| Ctrl+C at the prompt | clears the line; the REPL stays |
| Ctrl+C during a turn | the agent stops the turn (`interrupted`); the REPL stays |
| Esc then Enter | a new line inside the same message |

`parse_input(line) → (command or None, argument)` is a pure function: `/think` → `("think", "")`;
anything else → `(None, text)`.

`make_prompt_session(history_file)` builds the prompt_toolkit session: input history in
`~/.occ/history.txt` (arrow-up works across restarts) and the Esc-then-Enter binding. When stdin is
not a terminal (piped input), `cli.py` uses plain `console.input` instead, because prompt_toolkit
needs a real console.

---

## Tests

`test_render.py`, `test_t7_ui.py` (per-tool summaries, prompt options for each scope set, previews),
`test_repl.py` (`parse_input`, slash commands, `/permissions`), `test_repl_session.py` (the real
prompt_toolkit session fed through a pipe). Keyboard behaviour that needs a real console is checked
by hand: [docs/manual-checks.md](../../docs/manual-checks.md).
