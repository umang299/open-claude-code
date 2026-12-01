"""The model client: talks to llama-server and returns AssistantTurn objects.

Modules:
  client.py           ChatModel protocol (what the agent depends on), LLMClient (streaming
                      /v1/chat/completions, tool-call fragments joined per index), LLMError
  toolcall_parser.py  fallback parser for MiniCPM5's <function name=...> XML format
  types.py            ToolCall, Usage, AssistantTurn, ServerInfo

Full guide: occ/llm/README.md. Server side: docs/MODEL-SERVING.md.
"""

from __future__ import annotations
