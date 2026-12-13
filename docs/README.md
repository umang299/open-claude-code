# Documentation map

Start here when you come back to the project. Pick the path that matches why you are here.

## Reading paths

**"I haven't seen this project in months."** (about 45 minutes)
1. [ARCHITECTURE.md](ARCHITECTURE.md): what occ is, the component map, one request end to end, the invariants, the decisions.
2. 🎬 [animations/agent-loop.html](animations/agent-loop.html) and [animations/permissions.html](animations/permissions.html) (open in a browser).
3. [DEVELOPMENT.md](DEVELOPMENT.md): commands, conventions, recipes, process and file gotchas.
4. The README of the package you are about to change (table below).

**"I need to change a tool or add one."**
[occ/tools/README.md](../occ/tools/README.md) → [SECURITY.md](SECURITY.md) →
[DEVELOPMENT.md § Add a tool](DEVELOPMENT.md#add-a-tool) → [evals/README.md](../evals/README.md)

**"The model server won't start, or it's slow."**
[MODEL-SERVING.md](MODEL-SERVING.md) (troubleshooting table in §7) → [scripts/README.md](../scripts/README.md)

**"A run did something odd."**
[DEVELOPMENT.md § Debugging a run](DEVELOPMENT.md#5-debugging-a-run): `~/.occ/logs/occ.log` and `~/.occ/logs/tools.jsonl`.

**"Why is it built like this?"**
[ARCHITECTURE.md § Key decisions](ARCHITECTURE.md#7-key-decisions-and-the-evidence) →
the phase reports below → [plans/high-level-plan.md](../plans/high-level-plan.md)

**"I want to try a different prompt, setting or model."**
[evals/README.md](../evals/README.md): change one thing, run a named variant, compare with `phase2-final`.

## Everything, by type

### Guides (current, maintained)

| Document | What it covers |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | Big picture, request flow, invariants, layering, runtime files, decisions, glossary |
| [DEVELOPMENT.md](DEVELOPMENT.md) | Commands, conventions, testing, recipes, debugging, process and file gotchas |
| [MODEL-SERVING.md](MODEL-SERVING.md) | llama.cpp, the model, quantization, VRAM, server flags, the API, troubleshooting |
| [SECURITY.md](SECURITY.md) | Threat model, the permission pipeline, shell/file/web rules, the API key, private files, audit log |
| [manual-checks.md](manual-checks.md) | Keyboard checks to run by hand before every phase sign-off |
| [animations/](animations/README.md) | 3D explainers: agent loop, prompt cache, permissions, process trees, VRAM |

### Component READMEs

| Folder | README |
|---|---|
| `occ/` (and `cli.py`, `config.py`, `permissions.py`, `audit.py`, `appcontrol.py`) | [occ/README.md](../occ/README.md) |
| `occ/llm/` | [occ/llm/README.md](../occ/llm/README.md) |
| `occ/agent/` | [occ/agent/README.md](../occ/agent/README.md) |
| `occ/tools/` | [occ/tools/README.md](../occ/tools/README.md) |
| `occ/ui/` | [occ/ui/README.md](../occ/ui/README.md) |
| `evals/` | [evals/README.md](../evals/README.md) |
| `scripts/` | [scripts/README.md](../scripts/README.md) |
| `tests/` | [tests/README.md](../tests/README.md) |
| `spikes/` | [spikes/README.md](../spikes/README.md) |
| `plans/` | [plans/README.md](../plans/README.md) |

### Records (historical: what happened and why; not updated after the phase)

| Document | Phase |
|---|---|
| [phase0-findings.md](phase0-findings.md) | 0: model serving spike, benchmarks, tool-call and thinking behaviour |
| [phase1-report.md](phase1-report.md) | 1: core agent, streaming evidence, the thinking experiment, demos |
| [phase2-report.md](phase2-report.md) | 2: file/web tools, eval suite, shell decision, close-out |
| [linux-port-report.md](linux-port-report.md) | Linux port: what changed, the L8 eval (two runs), the new baseline `linux-final-b`, keyboard checks, turn time, known limits |
| [phase2-keyboard-demos.md](phase2-keyboard-demos.md) | 2: the step-by-step keyboard demo script |

## Keeping the docs true

- **Docstrings** in the code are the closest documentation to the truth; every module starts with
  one that explains its role and links here.
- When you change behaviour, update the component README in the same change, and the guide that
  mentions it (search for the function name).
- Measured numbers (speeds, token counts, pass rates) always say where they come from. When you
  re-measure, update the number and its source together.
- The reports and plans are records: add dated notes rather than rewriting them.
