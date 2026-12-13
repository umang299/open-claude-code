# `plans/`: what each phase was asked to build

These are the agreed plans, written by the project manager for the intern who builds each phase.
They are **records of intent**: what was asked, the interfaces that were fixed, and the decision
rules agreed *before* experiments ran. What actually happened is in the matching report in `docs/`.
Plans are not reformatted or rewritten after the fact; changes are added as dated review notes.

| File | Phase | What it fixes | Outcome |
|---|---|---|---|
| [high-level-plan.md](high-level-plan.md) | all | The architecture, the decision table, the phase list, risks. **Kept up to date.** | n/a |
| [phase-0-intern-guide.md](phase-0-intern-guide.md) | 0 | Model serving spike: install, benchmark, tool-call and thinking investigation | ✅ [phase0-findings.md](../docs/phase0-findings.md) |
| [phase-1-intern-guide.md](phase-1-intern-guide.md) | 1 | Package layout, layer rules, **the core interfaces** (§6), agent loop, `run_command`, permissions, REPL, the thinking experiment | ✅ [phase1-report.md](../docs/phase1-report.md) |
| [phase-2-intern-guide.md](phase-2-intern-guide.md) | 2 | File and web tools, the eval suite, the shell experiment and its rules, saved permissions, compound commands | ✅ [phase2-report.md](../docs/phase2-report.md) |
| [phase-2-closeout.md](phase-2-closeout.md) | 2 | Smart App Control (no native dependencies), local-address guard, API key, small fixes, eval re-run | ✅ keyboard checks recorded 2026-12-04 (D4 failed first, re-run reported done); sign-off pending manager review |
| [phase-3-intern-guide.md](phase-3-intern-guide.md) | 3 | Skills: loader, project trust, `skill` tool, index, slash skills, built-in skills, skill evals | planned |
| [linux-port.md](linux-port.md) | before 3 | Run occ and llama-server on Linux only (Windows dropped): bash backend, process-tree kill, API key file, Linux safety rules, scripts, tests | ✅ 2026-12-04: done, see [linux-port-report.md](../docs/linux-port-report.md) |
| [eval-bed.md](eval-bed.md) | 3 onward | Eval bed for measuring gains from new capabilities: capability ladder (profiles L0…Ln), tiered tasks T1–T5, token/transcript metrics, statistics and decision rules, leaderboard | planned |
| [pre-phase-3-closeout.md](pre-phase-3-closeout.md) | before 3 | Finish Phase 2 sign-off, the Linux port's eval/keyboard checks/report, and Phase 3 T0 (PyYAML, skeleton, strict W1/W2, new baseline `linux-final-b`); eval-bed out of scope | in progress: K0–K10 done; K11 review and merge pending |

Phases 4 (long conversations and sessions) and 5 (hardening, a larger eval suite) are outlined in the
high-level plan; their guides are written when the previous phase closes.

**How to use these as a developer:** when you need to know *why an interface looks the way it does*,
the "Interfaces" section of the phase that introduced it explains it. When you need the *current*
behaviour, the code, its docstrings and the component READMEs win.
