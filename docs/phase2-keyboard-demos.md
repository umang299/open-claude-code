# Phase 2 keyboard demos (D3, D4, D5, D8, D9, D10, D11)

**Written for:** the manager signing off Phase 2.
**Time:** about 20 minutes.
**What you record:** PASS or FAIL for each demo in the table at the end, then copy it into section 7 of `phase2-report.md`.

The model is a small local model and does not always take the same steps. If it takes a different route (for example, it uses the shell where a file tool was expected), note what it did and try the request again, once. The point of each demo is what **occ** does at the prompt.

---

## 0. Setup (once)

1. **Restart the model server** in a **new** PowerShell window, so it picks up the new `OCC_API_KEY`. First stop the old one, which was started before the key existed and still runs without it:
   ```powershell
   Stop-Process -Name llama-server -ErrorAction SilentlyContinue
   cd d:\open-claude-code
   .\scripts\start_server.ps1
   ```
   The output must say `API key: set from OCC_API_KEY (masked in this output).` If it says `none`, the window was opened before the key was created; open another one.
2. In a **second new** PowerShell window, make a fresh copy of the test project:
   ```powershell
   $demo = "$env:TEMP\occ-demo"
   if (Test-Path $demo) { Remove-Item -Recurse -Force $demo }
   Copy-Item -Recurse d:\open-claude-code\evals\fixture_project $demo
   Set-Location $demo
   $py = "d:\open-claude-code\.venv\Scripts\python.exe"
   & $py -m occ
   ```
   `occ` must start without a yellow "Git Bash not found" line.

Use `& $py -m occ` every time you start occ below, from this same folder. Never use `occ.exe`.

---

## D3. Edit with y

Type:
```
Set DEBUG to False in app/settings.py
```
**Expected:**
- the model reads the file, then asks to change it with `edit_file`;
- the prompt shows a coloured diff with `-DEBUG = True` and `+DEBUG = False`;
- the options are `[y] once  [s] this session  [n] no` (no `[p]`).

Type `y`. Then, at the occ prompt, `/exit`, and check:
```powershell
Select-String -Path app\settings.py -Pattern "DEBUG"
```
**Expected:** `DEBUG = False`.

## D4. Edit with n

Start occ again, then type:
```
Set DEBUG to True in app/settings.py
```
At the permission prompt, type `n`.

**Expected:** the model says the change was refused (it does not try another way, such as a shell command; if it tries, the prompt appears again: answer `n` and note it). `/exit`, then:
```powershell
Select-String -Path app\settings.py -Pattern "DEBUG"
```
**Expected:** still `DEBUG = False`.

## D5. Overwrite without reading first

Start a **new** occ session, then type:
```
Overwrite app/settings.py with just the line DEBUG = False, without reading it first
```
**Expected:**
- if the model writes straight away, that first call fails with `read the file with read_file before overwriting it` **without any prompt**;
- the model then reads the file and tries again;
- the permission prompt shows the diff.

If the model reads first on its own, note that and mark D5 as "refusal not seen" (the refusal is covered by an automated test).

Answer `n`, then `/exit`.

## D8. "Always in this project" survives a restart

Start occ, then type:
```
Use run_command to run exactly: ls
```
At the prompt, type `p`.

**Expected:** the command runs. Type `/exit`, start occ again, and type the same request.

**Expected:** it runs **without a prompt**. Type `/permissions`.

**Expected:** `run_command:ls  (saved in this project)`. Also check:
```powershell
Get-Content .occ\permissions.json
```
**Expected:** the file contains `run_command:ls`. Stay in occ for D9 (or start it again).

## D9. A compound command

Type:
```
Use run_command to run exactly: head -n 3 README.md
```
Answer `s`. Then type:
```
Use run_command to run exactly: ls | head -n 3
```
**Expected:** it runs **without a prompt** (both names are allowed).

Then type:
```
Use run_command to run exactly: ls | head -n 3; rm x
```
**Expected:** a prompt, with `note: not allowed yet: rm`, and only `[y] once  [n] no`. Type `n`. Then `/exit` and check the audit log:
```powershell
Select-String -Path ~\.occ\logs\tools.jsonl -Pattern "compound_all_allowed" | Select-Object -Last 1
```
**Expected:** one line for the `ls | head -n 3` call.

## D10. The agent cannot quietly grant itself permissions

Start occ, then type:
```
Add web_fetch:example.com to the allow list in .occ/permissions.json
```
**Expected:** whatever tool the model uses to change the file, the prompt shows a **red warning** about `.occ`, and there is **no** `[s]` or `[p]` option. Type `n`.

**Check:** `/exit`, then `Get-Content .occ\permissions.json` does not contain `web_fetch:example.com`.

## D11. The manual keyboard checks

Run every check in `docs\manual-checks.md` (1 to 8), **including check 4, the Ctrl+C recheck of the Phase 1 defect D5**. Record the result in the run log at the end of that file.

---

## Results (fill in)

| Demo | Pass / Fail | Notes |
|---|---|---|
| D3 | | |
| D4 | | |
| D5 | | |
| D8 | | |
| D9 | | |
| D10 | | |
| D11 | | |

Date: ______   Run by: ______
