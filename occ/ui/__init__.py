"""The terminal: everything the user sees and types. Only this package and cli.py print.

Modules:
  render.py  Renderer (agent events to Rich output), ask_permission (the permission prompt),
             finished_lines (the short summary under each finished tool call)
  repl.py    Repl (input loop and slash commands), parse_input, make_prompt_session

Full guide: occ/ui/README.md.
"""

from __future__ import annotations
