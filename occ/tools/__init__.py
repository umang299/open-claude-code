"""The tools the model can call, and the plumbing behind them.

Modules:
  base.py        the Tool contract (validate, permission hooks, run), ToolContext, ToolResult
  registry.py    default_tools() and ToolRegistry
  shell.py       run_command: the bash wrapper, the runner, permission keys for commands
  proctree.py    ProcessTree: kills a command and everything it started (timeout, Ctrl+C, exit)
  cmdparse.py    command_names(): lists the commands of a compound line by parsing, never running
  files.py       read_file, write_file, edit_file, glob, grep (+ path, encoding, read-before-write)
  web.py         web_search, web_fetch, SSRF address checks, HTML to markdown
  ddg.py         the DuckDuckGo HTML results client behind web_search

Full guide: occ/tools/README.md. Security rules: docs/SECURITY.md.
"""

from __future__ import annotations
