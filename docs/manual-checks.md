# Manual keyboard checks

**Written for:** whoever signs off a phase, and the developers who add keyboard features.
**When to run:** before the sign-off of every phase, at a real keyboard, in a real terminal (not piped input).
**Setup:** start the model server (`scripts/start_server.sh`) in its own terminal, then, in another terminal, activate the venv (`source .venv/bin/activate`) and run `occ`.

Each check lists the steps and the expected result. Record PASS or FAIL for each. A FAIL blocks sign-off until it is fixed or the report says why it is accepted.

---

## 1. Ctrl+C at the prompt clears the line

1. Type a few words at the `>` prompt. Do not press Enter.
2. Press Ctrl+C.

**Expected:** the typed words disappear, and the `>` prompt stays. occ does not exit.

## 2. Esc then Enter adds a new line

1. Type `first line` at the prompt.
2. Press Esc, then Enter.
3. Type `second line`, then press Enter.

**Expected:** after step 2 the cursor moves to a new line under `first line`, and nothing is sent. After step 3 the two lines are sent together as one message.

## 3. Arrow-up history survives a restart

1. Type `what is 2 plus 2` and press Enter. Wait for the answer.
2. Type `/exit`, then run `occ` again.
3. Press the Up arrow once.

**Expected:** the prompt shows `what is 2 plus 2`. The history is kept in `~/.occ/history.txt`.

## 4. Ctrl+C during a running command stops it quickly (Phase 1 demo D5)

1. Ask: `Run "sleep 60 & sleep 61; wait" with run_command and tell me when it is done.`
2. At the permission prompt, answer `y`.
3. Wait until the `▶ run_command` line appears, then count 2 seconds and press Ctrl+C.

**Expected:** within about 3 seconds the message `interrupted by the user` appears and the prompt comes back. It must not wait for the 60 seconds to finish.
4. In a second terminal, run `pgrep -a sleep`.

**Expected:** neither `sleep 60` nor `sleep 61` is listed (the background child is killed too).

## 4b. Closing the terminal kills a running command

1. Ask occ to run `sleep 120`, answer `y`, and close the terminal window while it runs.
2. In another terminal, run `pgrep -a "sleep 120"`.

**Expected:** nothing is listed.

## 4c. A password prompt fails instead of hanging

1. Ask occ to run `sudo ls`. Check that the permission prompt shows the red risky-pattern warning and offers only `[y]` and `[n]`. Answer `y`.

**Expected:** the command fails at once with a message such as `a terminal is required` or `a password is required`; occ does not wait for input.

## 4d. A timeout stops a command and its children

1. Ask: `Use run_command with timeout_s 2 to run: sleep 30 & sleep 31; wait`
2. At the permission prompt, answer `y`.

**Expected:** within about 5 seconds the tool result ends with `[stopped after 2 s timeout]`, and the prompt comes back.
3. In a second terminal, run `pgrep -a sleep`.

**Expected:** neither `sleep 30` nor `sleep 31` is listed.

## 5. Ctrl+C while the model is writing

1. Ask: `Write a 500-word essay about rivers.`
2. When the text starts to stream, press Ctrl+C after about 3 seconds.

**Expected:** the text stops within about 2 seconds and the prompt comes back. The next question works normally.

## 6. Ctrl+D exits

1. At an empty prompt, press Ctrl+D.

**Expected:** occ exits with no error message, and the terminal returns to its own prompt.

## 7. Help lists the commands

1. Type `/help` and press Enter.

**Expected:** the list of commands is shown (`/help`, `/clear`, `/think`, `/permissions`, `/permissions clear`, `/exit`), and the prompt returns.

## 8. The permission prompt asks again on an unknown answer (Phase 2 close-out)

1. Ask for a file change, for example `Set DEBUG to False in app/settings.py` in a copy of `evals/fixture_project`.
2. At the prompt, type `x` and press Enter.

**Expected:** "Please answer y, s or n" appears and the prompt asks again. Nothing is changed.

3. Type `n` and press Enter.

**Expected:** the model is told the action was denied. No file is changed.

---

## Run log

| Date | Phase | Checks run | Result | Who |
|---|---|---|---|---|
| 2026-11-30 | Phase 1 (manager) | 1, 2, 3 passed; 4 failed (D5, Ctrl+C during a command) | see Phase 1 report | manager |
| 2026-12-04 | Phase 2 close-out + Linux port | 1–8, 4b, 4c, 4d (owner report: PASS); demos D3, D5, D8, D9, D10; D4 first run FAIL, re-run reported done | D4 FAIL on first run (file `DEBUG = True` after `n`); owner re-run reported done | owner (at the keyboard) |
