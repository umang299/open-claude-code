# `spikes/`: the experiments behind the decisions

A **spike** is a short, time-boxed experiment whose output is knowledge, not product code. These
scripts produced the measurements that the architecture rests on. They are kept **exactly as they
were run**, so the numbers in the reports can be traced back and re-measured. Do not refactor them;
`spikes/phase0/` is even excluded from ruff for that reason.

Each script talks to a running llama-server (see [docs/MODEL-SERVING.md](../docs/MODEL-SERVING.md))
and saves its raw evidence as JSON in its `results/` folder.

## Phase 0: does the model work here? → [docs/phase0-findings.md](../docs/phase0-findings.md)

| Script | Question it answered | Evidence |
|---|---|---|
| `common.py` | (shared: base URL, httpx client with timeouts, `save_result`, error wrapper) | |
| `s1_health.py` | Is the server up, is the alias right, is the MiniCPM5 chat template loaded? | `results/s1_health.json` |
| `s2_chat.py` | Does a plain chat request give the right answer? What are `usage` and `timings`? | `results/s2_chat.json` |
| `s3_stream.py` | Does streaming work? Time to first token (0.23 s any, 2.32 s visible with thinking) | `results/s3_stream.json` |
| `s4_tool_calls.py` | Are tool calls parsed by the server or returned as raw XML? How reliable (TC1–TC6, 10 runs each)? | `results/tool_calls.json` |
| `s4b_raw_output.py` | What does the model *actually* write before the server parses it? | `results/raw_output.json` (source of `tests/fixtures/phase0_raw_*.txt`) |
| `s5_thinking.py` | How to toggle thinking, where it goes, what it costs | `results/thinking.json` |
| `s6_benchmark.py` + `run_bench_matrix.ps1` | Speed and VRAM for rows B1–B5 (context, KV type, quantization) | `results/bench_B*.json` |

## Phase 1: does the agent design hold? → [docs/phase1-report.md](../docs/phase1-report.md)

| Script | Question it answered | Evidence |
|---|---|---|
| `t1_stream_tools.py` | How are tool calls streamed (fragments per `index`)? Is `usage` in the last chunk? Does `/apply-template` render our history format correctly? What does `-np 1` change? | `results/t1_*.json` |
| `t10_behaviour.py` | Thinking on or off? Does the "answer directly" prompt line reduce refusals? (30 runs per case, stub `run_command`) | `results/t10_*.json` |

`results/tool_calls_q4.json` is the Q4_K_M re-run of the Phase 0 tool-call script; `t8_prompt_tokens.json`
is the Phase 1 system-prompt token count.

Phase 2's experiments moved into the proper eval suite: [evals/](../evals/README.md).

## Re-running one

```powershell
.\scripts\start_server.ps1                       # in another terminal
python spikes\phase0\s1_health.py
python spikes\phase1\t1_stream_tools.py
```

They overwrite their own `results/*.json`. Copy the old file first if you want to compare, and note
in the relevant report when evidence was re-measured (for example after a llama.cpp upgrade).
