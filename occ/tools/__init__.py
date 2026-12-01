"""The tools the model can call, and the plumbing behind them.

Modules:
  base.py        the Tool contract (validate, permission hooks, run), ToolContext, ToolResult
  registry.py    default_tools(shell_kind) and ToolRegistry
  shell.py       run_command: runner, PowerShell backend, compound commands, bash fallback
  shell_bash.py  the Git Bash backend (wrapper script in a temp .sh file)
  winjob.py      ProcessJob: a Windows job object so a timeout or Ctrl+C kills every child
  cmdparse.py    command_names(): lists the commands of a compound line by parsing, never running
  files.py       read_file, write_file, edit_file, glob, grep (+ path, encoding, read-before-write)
  web.py         web_search, web_fetch, SSRF address checks, HTML to markdown
  ddg.py         the DuckDuckGo HTML results client behind web_search

Full guide: occ/tools/README.md. Security rules: docs/SECURITY.md.
"""

from __future__ import annotations
