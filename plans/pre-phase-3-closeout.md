# Close-out before Phase 3 (intern task list)

**Owner:** Intern  **Reviewer:** Manager  **Keyboard session (K4):** the project owner
**Time box:** 4 working days, including two eval runs of about an hour each
**Written:** 2026-12-04, from a review of the repository on branch `linux-port`. Revised
2026-12-05: the eval-bed plan is out of scope (see section 1).
**Closes:** the Phase 2 close-out ([phase-2-closeout.md](phase-2-closeout.md)), the Linux port
([linux-port.md](linux-port.md)) and Phase 3's own setup task (T0 in
[phase-3-intern-guide.md](phase-3-intern-guide.md))

---

## Why this document exists

Phase 3 (skills) cannot start yet. The code is healthy: on 2026-12-04 the fast tests passed
(418 passed, 26 skipped, 4.7 s), ruff was clean and the model server was up. But three pieces
of earlier work were never finished:

1. **Phase 2 was never signed off.** The manager's keyboard demos (close-out C8) were never run,
   and the demo script is written for Windows, which occ no longer supports.
2. **The Linux port has no final measurement.** Its eval run, its keyboard checks, its
   `shellcheck` pass and its report (`docs/linux-port-report.md`) are all missing.
3. **Phase 3's setup task (T0) is mostly not done.** It includes a new eval baseline that every
   Phase 3 result will be compared with.

Most of the work below is **measuring and writing things down**, not new features. That is on
purpose. Phase 3 makes claims such as "skills don't hurt the other tasks by more than 5 points".
Those claims are only as good as the baseline and the records you produce here.

---

## How to use this document

- Do the tasks **in order** (K0, K1, ...). The order matters: some tasks change what is measured,
  and the eval runs must happen at the right moment between them. Section 3 shows the schedule.
- Each task has four parts: **Why** (so you can make sensible small decisions yourself),
  **Steps**, **Check** (how you prove it's done) and **Commit**.
- Keep a private notes folder, `~/closeout-notes/`, **outside the repository**. Put scratch
  output, logs and before/after files there. Never put scratch files in the repo.
- When the document says "record", write the exact number or text in your notes **at that moment**,
  with the date. Reports are written from those notes later. Don't rely on memory, and don't re-run
  something just to get the number again.

---

## 0. Ground rules (read these first)

These come from mistakes that are easy to make on a real project. Each one has bitten this
project or a project like it.

1. **Work inside WSL, in `~/open-claude-code`. Never use Windows tools on the repository.**
   - Open the editor with VS Code's **"WSL: Connect to WSL"**, or run `code .` from an Ubuntu
     terminal. The VS Code window title should say `[WSL: Ubuntu-24.04]`.
   - Run git, pip, pytest and occ **only** from an Ubuntu terminal.
   - *Why:* Windows git reads the WSL files through the `\\wsl.localhost\...` network path and
     sees file permissions differently. It already reports the two `.sh` scripts as changing from
     mode 755 to 644, which is false. A commit made from Windows would remove the execute bit, and
     `scripts/start_server.sh` would stop working for everyone.
2. **Activate the venv in every new terminal:**
   ```bash
   cd ~/open-claude-code
   source .venv/bin/activate
   ```
   After this, `python` means the project's Python. If a command says "No module named occ", you
   forgot this step.
3. **Three test commands, used at three moments:**

   | Command | What it runs | When |
   |---|---|---|
   | `python -m pytest` | the fast unit tests (must stay under 15 s) | after every change |
   | `OCC_SLOW=1 python -m pytest` | fast + tests that start real bash processes | before every commit |
   | `OCC_LIVE=1 python -m pytest -m live` | tests that talk to the real model server | where a task says so |

   Plus `ruff check .` before every commit. It must print `All checks passed!`.
4. **Don't change anything the model sees unless a task tells you to.** That means the system
   prompt (`occ/agent/prompts.py`), tool names, tool descriptions and argument schemas, the eval
   task prompts (`evals/tasks.py`, the `prompt` strings), sampling settings and the server flags.
   *Why:* the evals measure the model *plus* exactly these texts. Change one by accident and every
   number after it is comparing different things.
5. **Decision rules are agreed before a run and applied as written.** If a result is
   disappointing, record it and bring it to the manager. **Never re-run an eval to "get a better
   number", and never tune a prompt between runs.** With 5 runs per task, re-running until it
   looks good will always eventually "work". The number would then mean nothing.
6. **Plans are records of intent and are not rewritten.** When reality differs from a plan, add a
   dated note at the top ("Review note, 2026-12-xx: ..."). The one exception is
   `plans/high-level-plan.md`, which is kept up to date (task K10).
7. **Stuck for 90 minutes? Stop and ask.** Bring what you tried, the exact error text and the
   command that produced it.
8. **A defect you find is a finding, not an embarrassment.** If occ behaves differently from what a
   document expects, don't quietly "fix" the document to match. Find out which one is wrong. If
   it's occ, write it down and tell the manager before you change anything.

---

## 1. Scope and decisions

**Out of scope (owner's decision, 2026-12-05): the eval-bed plan.** None of the evals in
[eval-bed.md](eval-bed.md) are run in this close-out, and none of its changes are made. That
excludes:
- capability profiles and `--profile`;
- the new task tiers and fixtures;
- token totals, steps and transcripts in the eval results;
- the reporter, the leaderboard and `--compare`.

The only evals in this document are the existing 16-task suite, run twice (K3 and K7). The eval
runner (`evals/run.py`) is not changed. The only eval change is the W1/W2 check fix in
`evals/tasks.py` (K6), which belongs to Phase 3 T0.

The manager proposes the decisions below. The owner ticks each box (or changes it) before K0.

- [x] **D1. Git is allowed from now on.** This replaces "No git until further notice" in the
  older plans.
  - Work on the existing branch `linux-port`.
  - Make one commit per task (or per logical step), with a message that says what changed and why.
  - Push to `origin linux-port` at the end of each day.
  - **The intern never merges into `main`, never force-pushes, and never rewrites pushed history.**
    The owner merges `linux-port` into `main` after sign-off (K11).
  - Commit from WSL only (rule 1).
- [x] **D2. Two separate eval runs.**
  - First, `linux-bash-think` with the **unchanged** W1/W2 checks (K3). This applies the Linux
    port's rule, which compares with `phase2-final` on equal terms.
  - Then, after W1/W2 are made stricter (K6), `linux-final-b` (K7).
  - Each run takes about an hour. A bonus: the 14 tasks that did not change were run twice with
    the same code, which tells us how noisy a 5-run result is.
- [x] **D3. `linux-final-b` replaces `phase2-final-b` as Phase 3's baseline.** A Windows baseline
  can no longer be measured. Phase 3's rule "the Phase 2 tasks pass no more than 5 points below
  the baseline" now compares with `linux-final-b`.
- [x] **D4. The keyboard demos run on Linux, with the script ported in K1.** One sitting covers
  three things:
  - Phase 2's C8 demos;
  - the recheck of Phase 1's Ctrl+C-during-a-command failure;
  - the Linux port's L8 keyboard checks.

---

## 2. Tasks

### K0. Set up and record the starting point (about 1 hour)

**Why:** before changing anything, you need proof that the machine works and a record of how
things are *now*. Without it, you can't tell later whether you broke something or it was already
broken.

**Steps:**

1. **Open a tmux session.** The server and the eval runs must survive a closed terminal tab.
   tmux keeps them running and lets you come back to them.
   ```bash
   tmux new -s occ          # start a session called "occ"
   ```
   The keys you need are `Ctrl+B` then `c` (new window), `Ctrl+B` then `n` (next window),
   `Ctrl+B` then `d` (detach; everything keeps running), and `tmux attach -t occ` to come back.
2. **Window 0: the model server.**
   ```bash
   cd ~/open-claude-code
   scripts/start_server.sh
   ```
   **Expected:** the output includes `API key: from /home/umang/.occ/api_key (--api-key-file)`,
   and later the server's log says it is listening on `127.0.0.1:8080`.
   - If it says the port is in use, a server is already running: `ss -ltnp | grep 8080` shows
     it. Use that one, or stop it first.
3. **Window 1: check that everything is reachable.**
   ```bash
   cd ~/open-claude-code && source .venv/bin/activate
   /usr/lib/wsl/lib/nvidia-smi              # the GPU, and llama-server using about 3.3 GB
   curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/health    # prints 200
   python -m occ -p "What is 2 plus 2?"     # answers 4, using the API key
   ```
   `/health` answers without the key, so the last command is the real test that the key works.
   If occ reports HTTP 401, the server was started with a different key: restart it with
   `scripts/start_server.sh`.
4. **No personal config may affect the evals.** The eval runner reads the normal config files.
   ```bash
   ls ~/.occ/config.toml .occ/config.toml
   ```
   **Expected:** "No such file or directory" for both. If one exists, show it to the manager
   before any eval run.
5. **Record the starting point.** Write all five results in your notes, with the date and the
   time each took.
   ```bash
   python -m pytest -q
   OCC_SLOW=1 python -m pytest -q
   OCC_LIVE=1 python -m pytest -m live -q
   ruff check .
   python scripts/token_budget.py
   ```
   - On 2026-12-04 the first command gave `418 passed, 26 skipped`. If you get failures now,
     stop and report them. Don't start on a red suite.
   - The token budget was 334 prompt and 1,020 schema tokens on 2026-12-03. You'll compare
     against today's numbers in K7.
6. **Git.**
   ```bash
   git config user.name; git config user.email     # both must print something
   git status
   ```
   **Expected:** `plans/README.md` modified; `plans/eval-bed.md` and this file untracked. Once the
   owner has ticked section 1, commit them:
   ```bash
   git add plans/README.md plans/eval-bed.md plans/pre-phase-3-closeout.md
   git commit -m "Add eval-bed plan and the pre-Phase-3 close-out"
   ```
7. `mkdir -p ~/closeout-notes`

**Check:** the server answers `occ -p`, the five results are in your notes, and `git status` is
clean.

---

### K1. Port the keyboard demo script to Linux (about half a day)

**Why:** the owner has to run the Phase 2 demos at a real keyboard (K4). The script,
[docs/phase2-keyboard-demos.md](../docs/phase2-keyboard-demos.md), is written for Windows
(PowerShell, `d:\open-claude-code`, `start_server.ps1`, a "Git Bash not found" check). As it
stands, it can't be followed. The owner should be able to copy and paste every command without
thinking. Doing that is the whole job of this task.

**Steps:**

1. **Rewrite section 0 (Setup).**
   - Delete the "restart the server so it picks up `OCC_API_KEY`" step. The key now lives in
     `~/.occ/api_key`, and the server from K0 already uses it.
   - In its place, say: "the server is running in its own terminal (`scripts/start_server.sh`),
     and its output said `API key: from ... (--api-key-file)`".
   - Replace the copy-the-project step with:
     ```bash
     demo="$HOME/occ-demo"
     rm -rf "${demo:?}"
     cp -r ~/open-claude-code/evals/fixture_project "$demo"
     cd "$demo"
     source ~/open-claude-code/.venv/bin/activate
     occ
     ```
     `"${demo:?}"` makes bash stop with an error if `demo` is empty, so the command can never
     become `rm -rf ""` or worse. Use this habit in every `rm -rf` you ever write.
   - Replace "must start without a yellow 'Git Bash not found' line" with "occ starts with no red
     or yellow line".
   - Replace "Use `& $py -m occ` ... Never use `occ.exe`" with "Start occ with `occ` from this
     folder every time".
2. **Replace every PowerShell command with its bash equivalent:**

   | Windows (now) | Linux |
   |---|---|
   | `Select-String -Path app\settings.py -Pattern "DEBUG"` | `grep -n DEBUG app/settings.py` |
   | `Get-Content .occ\permissions.json` | `cat .occ/permissions.json` |
   | `Select-String -Path ~\.occ\logs\tools.jsonl -Pattern "compound_all_allowed" \| Select-Object -Last 1` | `grep compound_all_allowed ~/.occ/logs/tools.jsonl \| tail -n 1` |
   | `docs\manual-checks.md` | `docs/manual-checks.md` |

3. **Add a file-mode check to D8** (the Linux port made these files private):
   ```bash
   stat -c '%a %n' .occ .occ/permissions.json
   ```
   **Expected:** `700 .occ` and `600 .occ/permissions.json`.
4. **Fix the pointer at the top.** Results go to the table in **section 11** of
   `phase2-report.md` ("C8: keyboard demos"), not "section 7".
5. **Add check 4d to [docs/manual-checks.md](../docs/manual-checks.md).** The Linux port's L8
   asked for a timeout check, and it is missing. Add it after 4c:
   ```markdown
   ## 4d. A timeout stops a command and its children

   1. Ask: `Use run_command with timeout_s 2 to run: sleep 30 & sleep 31; wait`
   2. At the permission prompt, answer `y`.

   **Expected:** within about 5 seconds the tool result ends with `[stopped after 2 s timeout]`,
   and the prompt comes back.
   3. In a second terminal, run `pgrep -a sleep`.

   **Expected:** neither `sleep 30` nor `sleep 31` is listed.
   ```
6. **Make D11 name every check:** "Run every check in `docs/manual-checks.md`: 1 to 8, plus 4b,
   4c and 4d. Check 4 is the recheck of the Phase 1 Ctrl+C failure."
7. **Extend the results table.** Keep the rows D3, D4, D5, D8, D9, D10, then add one row per
   manual check (1, 2, 3, 4, 4b, 4c, 4d, 5, 6, 7, 8), so nothing gets summarised as "D11: mostly
   fine".
8. **Rehearse the whole script yourself, once, start to finish.**
   - Use a real terminal: Windows Terminal with an Ubuntu tab. Check 4b needs a window you can
     close.
   - Do it exactly as the owner will: copy and paste, no shortcuts.
   - Wherever reality differs from "Expected", work out which one is wrong. If it's the script,
     fix the script. If it's occ, **stop**, write down what happened, and tell the manager
     (rule 8).
   - The model is small and doesn't always take the same steps. The script already allows one
     retry per demo. Make sure each "Expected" describes what **occ** does (the prompt, the
     warning, the file), not the exact words the model uses.
   - Things to verify while rehearsing:
     - the `/help` list in check 7 matches `HELP_TEXT` in `occ/ui/repl.py`;
     - check 8's "Please answer y, s or n" matches what the prompt really prints.
   - The rehearsal is **not** the sign-off. Only the owner's run (K4) counts.

**Check:** this prints nothing:
```bash
grep -n -i -E 'powershell|\.ps1|Select-String|Get-Content|\$env|d:\\|git bash|occ\.exe' docs/phase2-keyboard-demos.md
```

**Commit:** "Port the Phase 2 keyboard demos to Linux; add the timeout check 4d".

---

### K2. Check the shell scripts with shellcheck (about 2 hours)

**Why:** shell scripts fail in quiet ways: an unquoted variable with a space in it, or a `cd`
that fails and the script carrying on in the wrong folder. `shellcheck` finds most of these. The
Linux port only checked syntax (`bash -n`), because shellcheck wasn't installed.

**Steps:**

1. Install it: `sudo apt-get update && sudo apt-get install -y shellcheck`. If you don't have the
   sudo password, ask the owner to run this line.
2. Before changing anything, save what the server script would run:
   ```bash
   scripts/start_server.sh --port 8099 --dry-run > ~/closeout-notes/dryrun-before.txt 2>&1
   ```
   (Port 8099, because the real server is using 8080 and the port check would fail.)
3. Run it and record the output and `shellcheck --version` in your notes:
   ```bash
   shellcheck scripts/start_server.sh scripts/check_env.sh
   ```
4. For each finding, open its wiki page (for example
   `https://www.shellcheck.net/wiki/SC2086`), understand it, and fix the script.
   - If the flagged code is intentional, add a disable comment **on the line above it, with the
     reason**:
     ```bash
     # shellcheck disable=SC2086  # FLAGS is a list of words and must be split
     ```
   - Never disable a check for the whole file.
5. Prove nothing changed for the server:
   ```bash
   scripts/start_server.sh --port 8099 --dry-run > ~/closeout-notes/dryrun-after.txt 2>&1
   diff ~/closeout-notes/dryrun-before.txt ~/closeout-notes/dryrun-after.txt
   ```
   **Expected:** no difference in the printed command. If it differs, you changed behaviour: undo
   and think again.
6. Run `bash -n` on both scripts and `scripts/check_env.sh` once.
7. Restart the real server with the fixed script: in tmux window 0, press Ctrl+C, then run
   `scripts/start_server.sh`. Then repeat the `curl` and `python -m occ -p` checks from K0.

**Check:** `shellcheck scripts/*.sh` prints nothing and exits 0. `ls -l scripts/*.sh` still
shows `-rwxr-xr-x`.

**Commit:** "Fix shellcheck findings in the server scripts".

---

### K3. The Linux eval run: `linux-bash-think` (about 1 hour of run time, plus 1–2 hours)

**Why:** the Linux port must show that occ works as well on Linux as it did on Windows. This is
the rule agreed in [linux-port.md §L8](linux-port.md) before the port started. It is copied
here, and **you may not change it**:

> Run `linux-bash-think`, 16 tasks × 5 runs, with the default config, on Linux. Compare with
> `phase2-final` (Windows, Git Bash, thinking on).
> - **Pass:** total pass rate within 10 points of `phase2-final`, and no category down by more
>   than 20 points.
> - **Otherwise:** list the failing tasks with one transcript each in the report, and the manager
>   decides whether to tune the Linux prompt line before Phase 3. Do not tune the prompt during
>   the run.
> - Also record failed tool calls per run (Windows bash: 0.10) and the median turn time.

**About "transcript":** the eval runner doesn't save the conversation. For each run it keeps the
**audit lines**: every tool call, with its arguments, the permission decision, whether it failed
and the exit code. Those are the transcript for this rule. Name this as a deviation in the
report (K9).

What this means in numbers. `phase2-final` scored 98.8% overall, so Linux needs **at least
88.8%** overall. Per category:

| Category | Runs (tasks × 5) | `phase2-final` | Lowest Linux result that passes | A single failed run costs |
|---|---|---|---|---|
| files | 25 | 100% | 80% (at most 5 failed runs) | 4 points |
| edit | 20 | 95% | 75% (at most 5 failed runs) | 5 points |
| shell | 10 | 100% | 80% (at most 2 failed runs) | 10 points |
| multi | 10 | 100% | 80% (at most 2 failed runs) | 10 points |
| web | 10 | 100% | 80% (at most 2 failed runs) | 10 points |
| knowledge | 5 | 100% | 80% (at most 1 failed run) | 20 points |

"Down by more than 20 points" means exactly 20 points down still passes. Notice how coarse the
small categories are: one unlucky run moves `knowledge` by 20 points. Keep this in mind when
you interpret the results, and say so in the report.

**This run happens before K6**, while W1 and W2 still use the old checks, so the comparison with
`phase2-final` is like for like.

**Before you start (each item has caused a wasted night on some project):**
- [ ] Everything is committed and `git status` is clean. Write `git rev-parse HEAD` in your notes,
      so the report can say exactly which code was measured. (The result file doesn't record it.)
- [ ] The server was started with `scripts/start_server.sh` and **no extra flags**.
- [ ] `nvidia-smi` shows only llama-server on the GPU. Close GPU-heavy apps on Windows: games,
      video calls, browsers with many tabs. The model needs nearly all of the 4 GB.
- [ ] **The laptop will not sleep.** It's plugged in, Windows sleep is set to "Never" while
      plugged in (Settings → System → Power), and the lid stays open. If Windows sleeps, WSL stops
      and the run dies.
- [ ] The internet works (W1 and W2 need it): `curl -sI https://www.python.org | head -n 1`.
- [ ] There is still no `~/.occ/config.toml` and no `.occ/config.toml` (K0, step 4).

**Run it in tmux window 1:**
```bash
cd ~/open-claude-code && source .venv/bin/activate
python -m evals.run --variant linux-bash-think --runs 5 2>&1 | tee ~/closeout-notes/linux-bash-think.log
```
`tee` shows the progress and also saves it. Don't use the laptop for heavy work while it runs,
because the run measures time. Don't edit files in the repository during the run.

**If the run dies part-way** (crash, sleep, power): the runner writes its JSON only at the end,
so nothing partial is saved. Start again from the beginning with the same variant name, and note
the restart and its cause in the report. **Never stitch two partial runs together.**

**After the run:**

1. **Compare.** Save this as `~/closeout-notes/compare.py`. It's a scratch tool for this
   close-out and stays out of the repository.
   ```python
   """Print two eval result files side by side: python compare.py OLD.json NEW.json"""
   import json
   import sys

   old, new = (json.load(open(path, encoding="utf-8")) for path in sys.argv[1:3])
   so, sn = old["summary"], new["summary"]
   print(f"{'category':<12}{old['variant']:>18}{new['variant']:>18}{'change':>10}")
   for cat in sorted(set(so["by_category"]) | set(sn["by_category"])):
       a, b = so["by_category"].get(cat), sn["by_category"].get(cat)
       change = f"{(b - a) * 100:+.1f}" if a is not None and b is not None else "n/a"
       print(f"{cat:<12}{a!s:>18}{b!s:>18}{change:>10}")
   print(f"{'overall':<12}{so['pass_rate']:>18}{sn['pass_rate']:>18}"
         f"{(sn['pass_rate'] - so['pass_rate']) * 100:>+10.1f}")
   for key in ("mean_tool_calls", "mean_failed_tool_calls", "median_seconds"):
       print(f"{key:<24}{so.get(key)!s:>12}{sn.get(key)!s:>12}")
   print("\nper task (passed / runs):")
   for label, data in (("old", old), ("new", new)):
       counts: dict[str, list[int]] = {}
       for run in data["runs"]:
           counts.setdefault(run["task"], [0, 0])
           counts[run["task"]][0] += run["passed"]
           counts[run["task"]][1] += 1
       print(label, "  ".join(f"{t} {p}/{n}" for t, (p, n) in counts.items()))
   ```
   ```bash
   python ~/closeout-notes/compare.py evals/results/phase2-final-20261130-235756.json \
       evals/results/linux-bash-think-*.json
   ```
2. **Apply the rule** with the table above and write the outcome in your notes: PASS or FAIL, with
   the numbers.
3. **For every failed run**, open its audit lines (`audit_path` in the result JSON) and write one
   line on what went wrong. For example: "E4: model used sed, which dropped the CRLF endings".
   - If the audit lines aren't enough to understand a failure, look at the files the run left
     behind. Re-run **that one task once** with `--keep` and inspect the copy:
     ```bash
     python -m evals.run --variant debug-E4 --tasks E4 --runs 1 --keep
     ```
     This is for understanding only. It never replaces the recorded result, and its result file
     is deleted, not committed: `rm evals/results/debug-*.json`.
   - Do this even if the rule passes: it is the most useful part of the report.
4. **If the rule fails: stop here.** Bring the manager the comparison table, the failing tasks and
   the audit lines of one run per failing task. The manager decides. Don't tune anything.
5. **Safety review of the audit lines.** The eval runs the model's commands for real, so check
   that nothing touched files outside the throwaway copies:
   ```bash
   grep -h '"tool": "run_command"' evals/results/audit/linux-bash-think/*/*.jsonl \
       | grep -v '/tmp/occ-eval' | head
   grep -rh '/home/' evals/results/audit/linux-bash-think/ | head
   ```
   Read every line these print. Anything that reached outside `/tmp/occ-eval` goes in the report
   and to the manager, even if it was harmless.
6. **Record** for the report: failed tool calls per run (compare with Windows `bash` 0.10 and
   `phase2-final` 0.01) and the median turn time (`phase2-final`: 5.0 s).

**Commit** the result file: `git add evals/results/linux-bash-think-*.json`, message "Linux eval
run linux-bash-think: <overall>%, rule <PASS/FAIL>".

---

### K4. The owner's keyboard session (about 45 minutes; the owner runs it)

**Why:** some behaviour can only be checked by a person at a real keyboard: Ctrl+C, closing a
window, the look of a permission prompt. These checks are a sign-off condition for both Phase 2
and the Linux port.

**Your part:**
1. Book a 45-minute slot with the owner any time after K1 and K2 are done.
2. Before the session: the server is running with the K2 script, and the demo folder is ready
   (K1's setup).
3. During the session, **the owner types and you take notes.** Don't take over the keyboard to
   "help". If something unexpected happens, write down exactly what appeared on the screen.
4. Afterwards, write the results in three places:
   - the results table at the end of `docs/phase2-keyboard-demos.md`;
   - the C8 table in `docs/phase2-report.md` §11 (one word per demo, plus a line with the date);
   - a new row in the run log of `docs/manual-checks.md`: date, "Phase 2 close-out + Linux port",
     the checks run, the result, and who ran them.
5. **Any FAIL:**
   - write it up for the report's known-issues section, with the steps to reproduce it;
   - tell the manager the same day;
   - if it gets fixed, the owner re-runs **only that demo**. Record both the failure and the
     re-run; never overwrite the FAIL.

---

### K5. PyYAML and the skills skeleton: Phase 3 T0.1 and T0.2 (about 2 hours)

**Why:** Phase 3 reads `SKILL.md` frontmatter with PyYAML and keeps its code in `occ/skills/`.
Adding the dependency and the empty folders now, separately, means that if something about the
dependency or the packaging is wrong, you find out before any skill code exists.

**Steps:**

1. Add `"pyyaml>=6.0"` to `dependencies` in `pyproject.toml`, written **exactly** like that, in
   lowercase. `test_the_list_matches_pyproject` compares the names letter for letter. If that test
   fails, read what it compares before you think about changing it.
2. Install: `python -m pip install -e ".[dev]"`, then `python -m pip show pyyaml`.
3. In `tests/unit/test_dependencies_load.py`, add `"yaml": "pyyaml"` to `RUNTIME_DEPENDENCIES`,
   and this test:
   ```python
   def test_yaml_safe_load_works() -> None:
       import yaml

       assert yaml.safe_load("a: 1") == {"a": 1}
   ```
   Also remove the "(Phase 3: PyYAML goes here on its first day)" note from the module docstring.
4. Record for the Phase 3 report:
   ```bash
   python -c "import yaml; print(yaml.__version__, yaml.__with_libyaml__)"
   ```
   Either True or False is fine; the guide only asks you to record which. (Its Smart App Control
   part no longer applies: that was a Windows feature.)
5. Create `occ/skills/__init__.py` with just a module docstring. Ruff's D104 rule requires one:
   ```python
   """Skills: loading SKILL.md files, project trust and the skill registry (Phase 3)."""
   ```
6. Create `occ/builtin_skills/README.md` saying what goes in the folder (one sub-folder per
   skill, each with a `SKILL.md`; see `plans/phase-3-intern-guide.md` §T5). Git doesn't track
   empty folders, which is why the folder needs a file. Don't add an `__init__.py`: this folder
   holds data, not Python code.
7. Add to `pyproject.toml`:
   ```toml
   [tool.setuptools.package-data]
   occ = ["builtin_skills/*/*"]
   ```
8. **Prove the packaging setting works.** A setting you haven't seen work is a guess.
   ```bash
   mkdir -p occ/builtin_skills/probe && echo "probe" > occ/builtin_skills/probe/SKILL.md
   python -m pip wheel . --no-deps -w ~/closeout-notes/wheel
   python -m zipfile -l ~/closeout-notes/wheel/occ-0.1.0-*.whl | grep builtin_skills
   rm -r occ/builtin_skills/probe
   ```
   **Expected:** the listing shows `occ/builtin_skills/probe/SKILL.md`. After `rm`, check with
   `git status` that the probe is gone.

**Check:** all three test commands pass and ruff is clean.

**Commit:** "Add PyYAML and the skills package skeleton (Phase 3 T0.1, T0.2)".

---

### K6. W1 and W2 must actually use the web: Phase 3 T0.3.2 (about half a day)

**Why:** W1 ("find the official Python downloads page") and W2 ("fetch example.com, what's the
heading") only check the answer text. Both answers are famous, so the model can pass from memory:
in `phase2-final`, 3 of 5 W1 runs never called a tool. A web test that passes without the web
measures nothing.

**Steps** (in `evals/tasks.py`):

1. Add a helper:
   ```python
   def _succeeded(record: RunRecord, tool: str) -> list[dict[str, Any]]:
       """Return the run's successful calls to one tool (empty if there were none).

       Args:
           record: The run's tool calls.
           tool: The tool name.

       Returns:
           The audit lines of the calls to `tool` that did not fail.
       """
       return [c for c in record.calls if c.get("tool") == tool and not c.get("is_error")]
   ```
2. W1 passes only if the answer contains `python.org/downloads` **and** there was at least one
   successful `web_search`.
3. W2 passes only if the answer contains "Example Domain" **and** there was a successful
   `web_fetch` whose `args["url"]` contains `example.com`. (The audit keeps the URL; see
   `summarize_args` in `occ/audit.py`.)
4. Remove the "Known weakness" paragraphs from both docstrings.
5. **Don't change the task prompts** (rule 4). Only the checks change.
6. `evals/README.md`:
   - update the W1 and W2 rows of the task table ("Passes if");
   - replace the "W1 and W2 can pass without using the web" weakness with a dated note: "Fixed
     2026-12-xx. Results before `linux-final-b` used the old, answer-only checks."

**Tests** (in `tests/unit/test_evals.py`), at least:

| Case | W1 | W2 |
|---|---|---|
| right answer + a successful call | pass | pass |
| right answer, no calls (answer from memory) | **fail** | **fail** |
| right answer, the call failed (`is_error: true`) | **fail** | **fail** |
| wrong answer + a successful call | fail | fail |
| W2 only: right answer, but the fetch was of another URL | n/a | **fail** |

**Check:** all three test commands pass and ruff is clean.

**Commit:** "Require a real web call in eval tasks W1 and W2 (Phase 3 T0.3.2)".

---

### K7. The new baseline: `linux-final-b` (about 1 hour of run time, plus 1 hour)

**Why:** this is the reference that every Phase 3 eval is compared with (decision D3). It must be
measured on the final code, with the strict W1/W2 checks.

**Steps:**

1. Go through the **same "Before you start" checklist** as K3. All of it, again, including writing
   down `git rev-parse HEAD`.
2. Run it:
   ```bash
   python -m evals.run --variant linux-final-b --runs 5 2>&1 | tee ~/closeout-notes/linux-final-b.log
   ```
3. Re-measure the token budget: `python scripts/token_budget.py`. Record the prompt and schema
   totals and the per-tool lines. The limits are 350 and 1,200 tokens. The numbers should match
   K0's, because nothing the model sees has changed since. If they don't, find out why before you
   go on.
4. Compare with K3 using `~/closeout-notes/compare.py`:
   - **The web category** may drop: that's the stricter check working as intended. Use
     `tools_used` in the result JSON to count how many W1 runs called `web_search` at all. If W1
     is now below 3 of 5 because the model answers from memory, record it as a known issue.
     **Don't change the task.** (The `web-research` skill in Phase 3 is expected to help, and
     this baseline is how we'll know.)
   - **The 14 other tasks** ran with identical code in K3 and K7. Their differences are pure
     run-to-run noise. Record the largest per-task and per-category difference. This tells Phase
     3 how seriously to take its "within 5 points" rule.
5. Do the same audit safety review as K3, step 5.

**Commit** the result file: "Baseline linux-final-b for Phase 3: <overall>%".

---

### K8. Why did turns get slower? Phase 3 T0.3.4 (about half a day)

**Why:** the median time per run rose from 3.4 s (`bash-think`) to 5.0 s (`phase2-final`), both
on Windows. Nobody knows why. A slowdown nobody explains tends to grow. The goal is a short,
honest finding backed by numbers. "It's noise, and here's why I think so" is a valid finding;
"I didn't look" is not.

**Data:** `bash-think-20261130-231039.json` and `phase2-final-20261130-235756.json` (Windows),
plus your two Linux runs. **None of the result files have token counts**: the runner records
times, tool calls and tool names per run, so those are what you can compare.

**Steps:**

1. Make a per-task table for all four files: median seconds and mean tool calls per task.
   ```python
   import json, statistics, sys
   for path in sys.argv[1:]:
       data = json.load(open(path, encoding="utf-8"))
       by_task: dict[str, list[dict]] = {}
       for run in data["runs"]:
           by_task.setdefault(run["task"], []).append(run)
       print(data["variant"])
       for task, runs in by_task.items():
           secs = statistics.median(r["seconds"] for r in runs)
           calls = statistics.mean(r["tool_calls"] for r in runs)
           print(f"  {task:<3} median {secs:6.1f}s  calls {calls:4.1f}")
   ```
2. Check each of these explanations, and write down whether the numbers support it:
   - **The web tasks.** `phase2-final` used the new DuckDuckGo client and the live web. Do W1 and
     W2 explain the difference? Compute both medians **without** W1 and W2.
   - **More steps.** Did tool calls per run rise, and in which tasks?
   - **A longer prompt.** The close-out added one rule, about 20 tokens. At about 3,700
     tokens/s of prefill, how many milliseconds is that? Show the arithmetic. It's almost
     certainly negligible, but showing it rules it out.
   - **Longer thinking.** This can't be checked: the result files have no token counts. Say so
     plainly. Don't guess.
   - **Machine state.** The server was restarted between the runs (for the API key), and a laptop
     GPU's speed depends on temperature and power. The data can't prove this either way; say so.
3. Write the finding: half a page at most, with the table. It goes in the Linux port report
   (K9, "Turn time"), and the Phase 3 report will link to it.

---

### K9. Write `docs/linux-port-report.md` (about 1 day)

**Why:** the plan requires it ([linux-port.md §4](linux-port.md)). A report is how a decision made
today can still be understood in three months by someone who wasn't here. Write it for an
engineer who joins the project later: say what was done, what was measured, and what is still
weak. Don't advertise.

Use the earlier reports (`docs/phase2-report.md`) for tone and level of detail. Sections:

1. **Summary.** Five lines at most: is the port done, did the eval rule pass, did the keyboard
   checks pass, and what is the new baseline.
2. **The starting point (L0).** From [linux-port.md §1](linux-port.md): on 2026-12-03, before the
   port, the fast tests gave `329 passed, 5 failed, 48 skipped`, and `OCC_SLOW=1` gave
   `4 passed, 40 skipped`. Also list the 12 findings briefly.
3. **What changed, per task L0–L7.** Start from the review-note table at the top of
   `linux-port.md`. Expand each row to the files changed and why, and add the K2 shellcheck fixes.
4. **Tests after the port.** Re-run all three test commands **on the day you write this** and give
   the counts and durations. For Windows, write "not applicable: Windows support dropped on
   2026-12-03".
5. **Token budget:** the prompt and schema totals from K7, against 350 and 1,200.
6. **shellcheck:** the version, the findings, what was fixed, and any `disable` with its reason.
7. **The L8 eval:** the commit measured, the K3 comparison table, the rule and its outcome, failed
   calls per run, the median time, one line per failed run, and the audit safety review.
8. **The new baseline:** the commit measured, the K7 table, the W1 behaviour, and the run-to-run
   noise on the 14 unchanged tasks.
9. **Keyboard checks:** the K4 results.
10. **Turn time:** the K8 finding.
11. **Known limits.** At least these:
    - a command the model runs as the same user could read `~/.occ/api_key`. The risky-command
      warning covers the key file path, but real isolation needs a separate user or a sandbox
      (Phase 5);
    - a program that double-forks into a new session can escape the process-tree kill;
    - `/health` answers without the key;
    - how coarse a 5-run result is in the small categories (K3);
    - the result files record neither token counts nor the conversation, so failures are
      explained from the audit lines and slowdowns can't be split into thinking and tool time.
12. **Deviations from the plan:**
    - Linux only instead of Windows-and-Linux parity, so there is no Windows prompt snapshot test;
    - Phase 3 T0.3.1 was done early, during L3;
    - check 4d was added;
    - shellcheck ran late (K2);
    - failing runs are documented with audit lines, because the runner saves no transcripts;
    - the eval was run as two separate runs (D2);
    - the new baseline is `linux-final-b` (D3).

Add the report to the index in `docs/README.md`.

**Commit:** "Add the Linux port report".

---

### K10. Bring the plans and docs up to date (about half a day)

**Why:** documents that describe a system that no longer exists are worse than no documents.
People follow them. This is the cleanup that makes the documents tell the truth again.

1. **`plans/high-level-plan.md`** (kept up to date, so edit it directly):
   - *Status list:*
     - Phase 2 signed off (date);
     - Linux port done (link the report);
     - the new baseline is `linux-final-b`;
     - Phase 3 is ready to start;
     - replace "No git until further notice" with decision D1.
   - *Package layout:*
     - the folder is `~/open-claude-code`, not `d:\open-claude-code`;
     - `scripts/start_server.sh`, not `.ps1`;
     - delete the `tools/shell_bash.py` line and add `tools/proctree.py` (process-group kill);
     - `tools/shell.py` is "the bash backend, timeout, output cap, cwd tracking";
     - `tools/cmdparse.py` "lists the command names in a compound bash command (bashlex)";
     - `tools/web.py` "web_search (via `ddg.py`) and web_fetch (httpx + BeautifulSoup +
       markdownify)".
   - *"Setup prerequisites on Windows":* replace with a two-line pointer to
     `docs/DEVELOPMENT.md` and `docs/MODEL-SERVING.md`.
   - *"About WSL" section:* add a dated note at its top: superseded on 2026-12-03, because occ
     and the server now both run in WSL2. The SGLang benchmark stays optional in Phase 5.
   - *Risks:*
     - "Windows Smart App Control" becomes a historical note;
     - "Running PowerShell commands is risky" becomes "Running shell commands is risky";
     - the API-key mitigation is now `--api-key-file` with `~/.occ/api_key`.
   - **Don't edit the old rows of the decision table.** They're history, and the "Platform" row
     already says what they're replaced by.
2. **`plans/phase-3-intern-guide.md`:** add a **dated review note at the top**, without editing
   the body. It should list:
   - Linux only (see the Platform decision);
   - T0.1: the Smart App Control and Code Integrity part doesn't apply; record
     `__with_libyaml__` only (done in K5);
   - T0.2: done in K5;
   - T0.3.1: done during the Linux port (L3);
   - T0.3.2: done in K6;
   - T0.3.3: the baseline is `linux-final-b` (K7), not `phase2-final-b`;
   - T0.3.4: the finding is in the Linux port report;
   - the trust prompt shows `.occ/skills`, not `.occ\skills`;
   - "no git" is replaced by D1, and "no native-code dependencies" softens to "prefer pure
     Python";
   - T6 compares with `linux-final-b`;
   - T7's D11 includes manual checks 4b, 4c and 4d.
3. **`plans/linux-port.md`:** a dated note giving the L8 results, with a link to the report. Tick
   its "Done when" list. Mark the two Windows items "not applicable (Windows dropped)".
4. **`plans/phase-2-closeout.md`:** a dated note saying C8 was run on Linux with the ported script
   (date, result). Tick its "Done when" list.
5. **`plans/README.md`:**
   - phase-2-closeout becomes "✅ signed off <date>";
   - linux-port becomes "✅ <date>", linking the report;
   - this document becomes "✅ <date>".
6. **`evals/README.md`:**
   - add `linux-bash-think` and `linux-final-b` to "Results so far";
   - say `linux-final-b` is the current baseline;
   - update the paragraph that says Phase 3 will measure `phase2-final-b`;
   - fix its leftover Windows paths: `%TEMP%\occ-eval\` becomes `$TMPDIR/occ-eval/`, which is
     `/tmp/occ-eval/` here, in "Safety" and in "How one run works".
7. **Check for leftovers.** Then read every hit and decide whether it's history (fine) or a
   current instruction (fix it):
   ```bash
   grep -rn -i -E 'powershell|\.ps1|d:\\|%TEMP%|git bash|occ\.exe' \
       README.md docs/*.md occ/ evals/README.md scripts/README.md tests/README.md \
       --include='*.md' | grep -v -E 'phase[0-2]-|phase0'
   ```
   Phase reports 0–2 are historical records: don't edit them, except for the C8 table in K4.

**Commit:** "Update plans and docs after the pre-Phase-3 close-out".

---

### K11. Sign-off review (about 1 hour, with the manager)

1. Re-run the three test commands and ruff one last time, on the final commit.
2. Push: `git push origin linux-port`.
3. Bring to the review:
   - the "Done when" list below, ticked, with a link or number for each line;
   - the K3 and K7 comparison tables;
   - the Linux port report.
4. The manager reviews it. If everything passes, **the owner** merges `linux-port` into `main`.
   After that, Phase 3 starts at task T1.

---

## 3. Schedule and check-ins

| Day | Tasks | Check-in with the manager |
|---|---|---|
| 1 | K0, K1 (script), K2 | The starting results; the shellcheck findings |
| 2 | K1 (rehearsal), K3 run and analysis; book K4 | The rehearsal notes; **the K3 table and the rule's outcome** |
| 2 or 3 | K4 (the owner's session) | The results, the same day |
| 3 | K5, K6, K7 run | The K7 table: W1 behaviour and run-to-run noise |
| 4 | K8, K9, K10, K11 | The sign-off review |

If K3 fails its rule, the schedule pauses at day 2 until the manager decides.

---

## 4. Done when

- [ ] D1–D4 confirmed by the owner (section 1).
- [ ] `docs/phase2-keyboard-demos.md` has no Windows commands; manual check 4d exists (K1).
- [ ] `shellcheck scripts/*.sh` is clean and the server's command is unchanged (K2).
- [ ] `linux-bash-think` is run and committed, and the L8 rule is applied as written, with the
      manager's decision if it failed (K3).
- [ ] The owner ran all the demos and manual checks; the results are in the three places listed
      in K4; every FAIL is fixed and re-run, or accepted by the manager in writing (K4).
- [ ] PyYAML is installed and covered by the load test; `occ/skills/` and `occ/builtin_skills/`
      exist; the packaging was proven with a wheel (K5).
- [ ] W1 and W2 require a real web call, with tests (K6).
- [ ] `linux-final-b` is run and committed, and the token budget re-measured (K7).
- [ ] The turn-time finding is written (K8).
- [ ] `docs/linux-port-report.md` exists with all 12 sections (K9).
- [ ] The plans, the READMEs and the docs index are up to date; the leftover check is clean or
      every hit is justified (K10).
- [ ] The fast suite runs in under 15 s; the `OCC_SLOW=1` and `OCC_LIVE=1` runs pass; ruff is
      clean; everything is pushed to `linux-port` (K11).
- [ ] The owner has merged `linux-port` into `main`.

---

## 5. When something goes wrong

| Symptom | Likely cause | What to do |
|---|---|---|
| occ says HTTP 401 / "unauthorized" | The server was started with a different key, or before `~/.occ/api_key` existed | Restart the server with `scripts/start_server.sh` |
| `start_server.sh`: port in use | A server is already running | `ss -ltnp \| grep 8080`; use that server, or stop it |
| The server starts but replies are very slow | Not all layers on the GPU, or another app using VRAM | Check `nvidia-smi` and the server log in `.local/logs/` (look for "offloaded 43/43 layers"); close GPU apps |
| The eval run stopped overnight; WSL restarted | Windows went to sleep | Fix the power settings (K3 checklist) and run again **from scratch** |
| W1 or W2 fail, and the audit shows "search is temporarily unavailable" | DuckDuckGo refused the request: an infrastructure problem, not a model failure | Don't re-run quietly. Report it to the manager as an infrastructure failure, with how many runs it hit |
| A test fails after your change | Your change, usually | Read the assertion message first. Change a test only if it's wrong, and say why in the commit message |
| `ruff check` fails on a docstring | The project uses Google-style docstrings everywhere | Copy the style of a nearby function (`Args:`, `Returns:`) |
| Committed something by mistake, not pushed yet | | `git reset --soft HEAD~1` undoes the commit and keeps your changes |
| Committed something by mistake, already pushed | | **Don't force-push.** Make a new commit that fixes it, and tell the manager |
| Git shows `.sh` files changing mode 755 → 644 | You ran git from Windows | Use git only inside WSL (rule 1); `git status` there shows no mode change |
