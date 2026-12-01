"""The agent: the loop that sends history to the model, runs tools and reports events.

Modules:
  loop.py     Agent (history, run_turn, stop rules), TurnOutcome, check_history (the invariants)
  events.py   the events the loop emits to the UI, and StopReason
  prompts.py  build_system_prompt (built once per session; <= 350 tokens)

Full guide: occ/agent/README.md. Animated: docs/animations/agent-loop.html.
"""

from __future__ import annotations
