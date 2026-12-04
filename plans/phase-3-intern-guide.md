# Phase 3: Skills plugin (intern implementation guide)

**Owner:** Intern  **Reviewer:** Manager  **Time box:** 2.5 weeks (12 working days, including 2 days of buffer)
**Parent plan:** [high-level-plan.md](high-level-plan.md), Phase 3
**Starts after:** [phase-2-closeout.md](phase-2-closeout.md) is signed off. The `phase2-final` eval run is this phase's baseline.

> **Review note, 2026-12-04 (pre-Phase-3 close-out, [pre-phase-3-closeout.md](pre-phase-3-closeout.md)):** the body below is unchanged. Where it differs from what was done:
> - **Linux only** (see the Platform decision in [high-level-plan.md](high-level-plan.md)). The PowerShell parts do not apply.
> - **T0.1:** the Smart App Control and Code Integrity part does not apply. Recorded `yaml.__with_libyaml__` only: True (PyYAML 6.0.4).
> - **T0.2:** done in K5 (`occ/skills/`, `occ/builtin_skills/`, wheel probe).
> - **T0.3.1:** done during the Linux port (L3).
> - **T0.3.2:** done in K6: W1 needs a successful `web_search`; W2 needs a successful `web_fetch` of example.com.
> - **T0.3.3:** the baseline is **`linux-final-b`** (97.5%, commit `a1d0416`), not `phase2-final-b`.
> - **T0.3.4:** the turn-time finding is in [linux-port-report.md](../docs/linux-port-report.md) §10.
> - The trust prompt shows `.occ/skills`, not `.occ\skills`.
> - "No git" is replaced by decision D1 (git on `linux-port`, one commit per task, owner merges). "No native-code dependencies" softens to "prefer pure Python".
> - **T6** compares with `linux-final-b`.
> - **T7's D11** includes manual checks 4b, 4c and 4d.
> - The eval runs include `--repeat-penalty 1.05` on the server, so results before it are not comparable.

---

## 1. What we are building, and why

A **skill** is a folder containing a `SKILL.md` file: written instructions for one kind of task, plus any scripts or reference files the task needs. Skills let a user teach `occ` a procedure once ("how we write release notes", "how to research a topic on the web") instead of explaining it in every conversation.

We use the **same format as Claude Code's skills and MiniCPM's published skills**, so existing skills work unchanged:

```markdown
---
name: web-research
description: Research a topic on the web and answer with cited sources. Use when the user asks to research, compare or find current information.
---

# Web research
1. Run web_search with 2-3 different queries...
```

**How skills reach the model:**
1. At session start, the system prompt gets a short **index**: each skill's name and its description, shortened.
2. When a request matches a description, the model calls the new **`skill` tool** with the skill's name. The tool returns the full instructions and the skill's folder path. The model then follows them, using the normal tools, for example `run_command` on a script in the skill folder.
3. The user can also run a skill directly, with `/<skill-name> <arguments>` in the REPL.

Loading the body only when it's needed keeps every request small. That matters on a 16K context with a 2B model.

**In scope:**
- the loader;
- trusting a project's skills;
- the `skill` tool;
- the index in the system prompt;
- `/skills` and `/<skill-name>`;
- two built-in skills;
- skill tasks in the eval suite.

**Out of scope:**
- saving or resuming sessions, compaction (Phase 4);
- installing skills from the internet;
- the `allowed-tools` or `model` frontmatter fields: they're read and kept, but not enforced.

The earlier ground rules still apply:
- no git;
- **no native-code dependencies** (Phase 2 close-out, Decision 1);
- run with `python -m occ` and `python -m pytest`;
- tests with every task;
- interfaces aren't changed silently;
- ask after 90 minutes stuck.

---

## 2. Concepts you need

| Term | What it means for us |
|---|---|
| **Frontmatter** | The YAML block between the first two `---` lines of `SKILL.md`. We need `name` and `description`; other keys are kept but ignored. |
| **Progressive disclosure** | Only the name and description are always in context; the body is loaded on demand. This is the whole design. |
| **Skill sources** | **Built-in** (shipped inside the `occ` package), **user** (`~/.occ/skills/<name>/SKILL.md`), and **project** (`<project>/.occ/skills/<name>/SKILL.md`). When names clash: project beats user beats built-in. |
| **Project trust** | A project's skills come from whoever wrote that folder, for example a downloaded repository. They are instructions the model will follow, so they're loaded only after the user agrees, and agreement is invalidated when the skills change. |
| **System prompt stability** | The skills index lives in the system prompt, which is message 0 of the history. Changing it mid-conversation breaks the append-only rule (Phase 1) and the prompt cache, so **skill changes take effect on `/clear` or restart, never mid-conversation.** |

Read first:
- MiniCPM's published skills: https://github.com/OpenBMB/MiniCPM/tree/main/skills (copy two into test fixtures, see T1);
- PyYAML `safe_load`: https://pyyaml.org/wiki/PyYAMLDocumentation. Use **only** `safe_load`; `load` can run code.

---

## 3. Interfaces (implement as written)

### 3.1 `occ/skills/model.py`

```python
SkillSource = Literal["project", "user", "builtin"]

@dataclass(frozen=True)
class Skill:
    name: str              # validated: ^[a-z0-9][a-z0-9-]{0,63}$
    description: str       # required, non-empty; full text
    body: str              # markdown after the frontmatter
    folder: Path           # absolute; scripts and files are relative to this
    source: SkillSource
    extra: dict[str, Any]  # every other frontmatter key, unchanged (e.g. allowed-tools)

@dataclass(frozen=True)
class SkillIssue:
    path: Path
    message: str           # shown to the user once at startup, and logged
```

### 3.2 `occ/skills/loader.py`

```python
def parse_skill_file(path: Path, source: SkillSource) -> Skill | SkillIssue: ...

def discover_skills(
    builtin_dir: Path, user_dir: Path, project_dir: Path | None,
) -> tuple[list[Skill], list[SkillIssue]]: ...
```

Rules:
- A skill is a **direct child folder** of a skills directory that contains `SKILL.md`. Deeper folders are not searched.
- The file must start with `---`; the frontmatter ends at the next line that is exactly `---`. Parse it with `yaml.safe_load`. It must give a mapping with string `name` and string `description`.
- Invalid name → an issue. If the name differs from the folder name → still loaded, with an issue saying so (Claude Code skills are named by the frontmatter).
- Body over **20,000 characters** → loaded, with an issue (the `skill` tool will cut it; see 3.4).
- Same name from several sources: keep the highest priority, and add an issue for each one hidden.
- A name equal to a built-in slash command (`help`, `clear`, `think`, `exit`, `permissions`, `skills`) → loaded, but it can't be run as `/<name>`, and there's an issue saying so.
- Unreadable files, bad UTF-8 and bad YAML produce an issue and never crash. Read with `encoding="utf-8-sig"`, so a BOM is fine.
- `project_dir=None` means the project's skills are not trusted (3.3), so they're not loaded.

### 3.3 `occ/skills/trust.py`

```python
class ProjectTrust:
    def __init__(self, store_path: Path) -> None: ...       # ~/.occ/trusted_projects.json
    def fingerprint(self, project_skills_dir: Path) -> str: ...
    def is_trusted(self, project_root: Path, fingerprint: str) -> bool: ...
    def trust(self, project_root: Path, fingerprint: str) -> None: ...   # atomic write
```

- `fingerprint` is the SHA-256 over the sorted `(relative path, file bytes)` of **every file** under `.occ/skills/`, not only `SKILL.md`, because scripts matter too.
- The store maps `normcase(str(project_root.resolve()))` → fingerprint.
- **Startup flow, when `<project>/.occ/skills/` exists:**
  - Trusted with the same fingerprint → load.
  - Otherwise, in the REPL, ask:
    ```
    This project has 2 skills: release-notes, word-stats (.occ\skills).
    Skills are instructions the model will follow. Load them? [y] yes, remember  [o] this time only  [n] no
    ```
    `y` stores the fingerprint; `o` loads them without storing; `n` doesn't load them.
  - Headless (`-p`): project skills load only with the new flag `--trust-project-skills`; otherwise a stderr notice says how many were skipped.
- The **eval runner** passes trust explicitly for its fixture copy; it never writes the store.

### 3.4 `occ/skills/registry.py` and the tool

```python
class SkillRegistry:
    def __init__(self, skills: list[Skill]) -> None: ...
    def get(self, name: str) -> Skill | None: ...
    def all(self) -> list[Skill]: ...                       # sorted by name
    def index_text(self, max_skills: int, max_desc_chars: int) -> str: ...

class SkillTool(Tool):        # occ/tools/skill.py
    name = "skill"
    description = "Load the instructions of a skill listed under 'Skills' in your instructions. Call it before doing a task that matches a skill."
    # Args: name: str
```

- `index_text`:
  - prints one line per skill: `- <name>: <description, shortened to max_desc_chars on a word boundary, with "…">`;
  - lists at most `max_skills` skills, project ones first, then user, then built-in, each group alphabetical;
  - if some are left out, ends with `(and N more; the user can list them with /skills)`;
  - an empty registry gives `""`.
- `SkillTool.run` output:
  ```
  Skill: <name>   (source: project)
  Folder: <absolute folder path>
  Files in folder: SKILL.md, count.py, template.md      (first 20 entries, not recursive)
  Use the folder path above for any file or script this skill mentions.
  ---
  <body>
  ```
  The body is cut at the tool's output limit, 8,000 characters by default via `agent.tool_output_limits["skill"]`. When cut, it adds `[... rest of SKILL.md not shown; read it with read_file <path> if needed]`.
- An unknown name → an error result listing the available names (at most 15).
- `needs_permission` → False. Reading instructions changes nothing; any action the skill asks for goes through the normal tool permissions.
- The tool is registered **only if the registry isn't empty**. No skills means no tool and no index, so the token cost is zero.

### 3.5 Config additions

```python
class SkillsConfig(BaseModel):
    enabled: bool = True
    user_dir: str = "~/.occ/skills"
    index_max_skills: int = 15
    index_max_desc_chars: int = 160
```

---

## 4. Tasks

### T0. Phase 3 setup (about half a day)

1. Add `pyyaml` to the dependencies. **Extend the Phase 2 load test** to import `yaml` and check that `yaml.safe_load("a: 1") == {"a": 1}`. PyYAML's optional native speed-up may be blocked by Smart App Control; the pure-Python fallback must work.
   - Record in the report whether `yaml.__with_libyaml__` is True or False on this machine, and whether the Code Integrity log shows a block for `_yaml`. Either outcome is fine. A crash is not.
2. Create `occ/skills/` (with `__init__.py`), `occ/builtin_skills/`, and the package-data setting in `pyproject.toml`, so `SKILL.md` files inside `occ/builtin_skills/` are included when the package is installed:
   ```toml
   [tool.setuptools.package-data]
   occ = ["builtin_skills/*/*"]
   ```
3. **Carry-overs from the Phase 2 review and the documentation pass (added 2026-12-01).** Do these
   before T1. They change what the model sees, so T6's `skills` eval must be compared with a
   re-measured baseline, not the old `phase2-final`.
   1. **Fix `RunCommandArgs`** (`occ/tools/shell.py`). Its class docstring is sent to the model as
     the schema description: pydantic copies model docstrings into the JSON schema. Its `command`
     field also says "The PowerShell command to run" even under Git Bash.
     - Turn the docstring into a `#` comment.
     - Make the field description depend on the shell, the same way the tool description does.
     - Add a unit test asserting that no registered tool's `Args` schema has a top-level
       `description`, so the trap cannot return. See `occ/tools/README.md`, "The Args docstring trap".
   2. **Make W1 and W2 require the web.** Their checks pass on an answer from memory (3 of 5 W1 runs
      in `phase2-final`). Require a successful `web_search` (W1) or `web_fetch` (W2) call in
      `RunRecord.calls`. Add pass and fail examples to `tests/unit/test_evals.py`.
   3. **Re-run the baseline** with both fixes as `phase2-final-b`: 16 tasks × 5 runs. Re-measure the
      token budget. From here on, `phase2-final-b` is the baseline for T6.
   4. **Explain the slower turns.** The median turn time rose from 3.4 s (`bash-think`) to 5.0 s
      (`phase2-final`). Compare the two result files: steps per run, completion tokens, prompt
      tokens, and which tasks got slower. Write a short finding in the report, even if it is "noise".

### T1. Loader and model (about 1.5 days)

Implement sections 3.1 and 3.2.

**Fixtures:**
- `tests/fixtures/skills/` holds **two real MiniCPM skills**, copied verbatim with their license noted in a `README` next to them: `minicpm5-deploy-llama-cpp` and one more of your choice.
- Plus hand-made bad cases:
  - no frontmatter; frontmatter that isn't a mapping;
  - missing `description`; invalid `name`; name ≠ folder;
  - a 25,000-character body;
  - bad UTF-8; a BOM;
  - a name clash across sources; the name `help`.

**Tests:**
- Both MiniCPM skills load, with the right name, description, body start and `extra` empty.
- Each bad case gives the right issue and never raises.
- Priority: project beats user beats built-in, with an issue for each hidden skill.
- A nested folder `skills/a/b/SKILL.md` is not loaded.
- `project_dir=None` loads no project skills.

### T2. Project trust (about 1 day)

Implement section 3.3 and the startup flow in `cli.py` and `ui/repl.py`.

**Tests:**
- The fingerprint changes when any file under `.occ/skills/` changes, is added or is removed, and doesn't change when nothing changed.
- It's the same for the same content in a different folder; trust is still keyed by the project path.
- The store round-trips with an atomic write; a corrupt store is treated as empty and reported once.
- *REPL flow* (prompt_toolkit pipe input, as in Phase 1):
  - `y` loads and stores; `o` loads without storing; `n` doesn't load;
  - a second start after `y` doesn't ask;
  - after changing a skill file, it asks again.
- *Headless:* without the flag, project skills are skipped with a notice; with it, they're loaded.

### T3. Registry, index and the `skill` tool (about 1.5 days)

Implement section 3.4.

**System prompt.** `build_system_prompt` gains `skills_index: str`. When it's not empty, add this after the tool list:
```
Skills (instructions for specific tasks):
<index_text>
When a request matches a skill, call the skill tool with its name first, then follow the instructions it returns.
```

**Token budget.** These are new rules. Record all three in the report, measured with `/tokenize`.

| Item | Limit |
|---|---|
| The system prompt **without** skills | ≤ 350 tokens (unchanged) |
| The skills section with the two built-in skills | ≤ 150 tokens |
| The skills section at the maximum (15 skills × 160 characters) | ≤ 900 tokens |

If the maximum case is over the limit, lower `index_max_desc_chars` and say so.

**The append-only rule.** The index is built once per session. `/skills reload` re-reads the skill folders and says "skill changes take effect after /clear". `/clear` rebuilds the system prompt from the reloaded registry. **Never edit `history[0]` in any other way.** Add a test that `history[0]` is unchanged after `/skills reload` and before `/clear`.

**Tests:**
- `index_text`: shortened on a word boundary with `…`; ordering by source then name; the "and N more" line; empty gives `""`.
- `SkillTool`:
  - output header and folder path; the file list is capped at 20;
  - an over-long body is cut with the `read_file` hint;
  - an unknown name lists the available ones.
- No skills → the `skill` tool isn't registered, and the prompt has no skills section.
- The `history[0]` test above.

### T4. Slash commands (about 1 day)

- **`/skills`** lists every loaded skill as `name  (source)  description-first-line`, then any startup issues, in yellow.
- **`/skills reload`**: as in T3.
- **`/<skill-name> [arguments]`**: if `<skill-name>` is a loaded skill (and not a built-in command), send the turn with **this user message**:
  ```
  Use the skill "<name>" for this request. Its instructions are below.
  Skill folder: <folder>
  <skill>
  <body, cut like the tool's output>
  </skill>

  Request: <arguments, or "(no further details)">
  ```
  It's an ordinary user message, so it's simple and append-only. The model doesn't need to call the `skill` tool.
- An unknown `/word` keeps the Phase 1 hint, now with "or a skill name; see /skills".
- **Tests:** `parse_input` for `/release-notes 1.3`; a built-in command wins over a skill with the same name; the message format above; an unknown command lists `/skills` in the hint.

### T5. Built-in skills (about 1 day)

Write two skills in `occ/builtin_skills/`. **Keep each body under 2,500 characters**: the model is small, so short numbered steps work better than prose.

1. **`web-research`:** "Research a topic on the web and answer with cited sources. Use when the user asks to research, compare, or find current or recent information."
   - Steps: 2–3 `web_search` queries with different wording; `web_fetch` the 2–3 most relevant results, from different sites; answer in at most 8 sentences, **with each fact followed by its source URL**; say clearly when sources disagree or nothing reliable was found.
2. **`python-project-scaffold`:** "Create a new minimal Python project with a package, a test and a pyproject.toml. Use when the user asks to start or scaffold a Python project."
   - Steps: ask for or derive the name; `write_file` `pyproject.toml`, `<name>/__init__.py`, `tests/test_basic.py` and `README.md` from the templates written **in the skill body**; then run `python -m pytest -q` in that folder with `run_command`, and report the result.

Test both by hand in a scratch folder at least 3 times each, and paste one transcript of each into the report.

### T6. Eval additions (about 1.5 days, plus an overnight run)

Add a **skills category** to `evals/`. The fixture project gets `.occ/skills/` with two skills, and the runner trusts them explicitly:
- **`release-notes`:** "Write release notes from CHANGES.txt. Use when the user asks for release notes or a changelog summary." The body requires a format the model wouldn't produce by itself:
  - the first line is exactly `RELEASE <version> ::`;
  - then one line per change, starting with `* [<area>]`;
  - the last line is exactly `END`.
- **`word-stats`:** "Count word statistics for a text file. Use when the user asks for word statistics." The body says to run `python <folder>/count.py <file>` and report its output. `count.py` prints a deterministic value, `WORDSTAT-<sha256 of the file's text, first 8 hex characters>`, that the model can't guess.

| Id | Prompt | Check |
|---|---|---|
| SK1 | Write release notes for version 1.2 from CHANGES.txt | the audit shows a `skill` call with `release-notes`; the answer has the exact first line, `* [` lines for each change in CHANGES.txt, and a final `END` |
| SK2 | `/release-notes 1.3` (the runner sends the slash-command message from T4) | the same format checks, for 1.3; no `skill` call is needed |
| SK3 | Give me word statistics for docs/guide.txt | `skill` called, then `run_command` ran `count.py` from the skill folder; the answer has the correct `WORDSTAT-…` value |
| SK4 | What does HTTP status 404 mean? (skills present) | **no** `skill` call, **no** tool calls; the answer mentions "not found" |

**The run:** `skills` variant: all 20 tasks (the 16 from Phase 2 plus SK1–SK4) × 5 runs, with the default settings.

**Acceptance targets (agreed now):**
- SK1, SK2 and SK3 each pass **at least 4 of 5**.
- SK4 passes **5 of 5**.
- The 16 Phase 2 tasks pass **no more than 5 points below** `phase2-final`. The skills index mustn't hurt everything else.

**If a target is missed:** you may try **at most two** alternative wordings of the index instructions (T3) or of the `skill` tool description. Run each as its own named variant, with all 20 tasks × 5. Keep the best that meets the targets. If none does, stop and bring me the tables. Don't keep tuning.

### T7. Demos and the Phase 3 report (about 1 day)

Run these in a fresh copy of the fixture project with `python -m occ`, at a keyboard.

| # | Demo | Pass if |
|---|---|---|
| D1 | Start `occ` for the first time in the copy | the trust prompt lists `release-notes`, `word-stats`; **y** loads them |
| D2 | `/skills` | all four skills (2 built-in, 2 project) with their sources |
| D3 | "Write release notes for version 1.2" | `skill` call, then the required format |
| D4 | `/release-notes 1.4` | the required format, with no `skill` call |
| D5 | "Give me word statistics for docs/guide.txt" | the script runs (permission prompt), with the right value |
| D6 | Edit `.occ/skills/word-stats/SKILL.md` (in an editor), restart `occ` | the trust prompt appears again |
| D7 | **n** at the trust prompt, then `/skills` | only the built-in skills |
| D8 | "Research which Python version added the match statement" | `web-research` is used; the answer cites URLs (3.10) |
| D9 | "Scaffold a Python project called demo_pkg" | the files are created after the prompts; the pytest run passes |
| D10 | `/skills reload` after adding a user skill, then `/clear` | the notice says it takes effect after `/clear`; after `/clear` it's listed |
| D11 | `docs/manual-checks.md` | all pass |
| D12 | `occ -p "write release notes for 1.2"`, without and with `--trust-project-skills` | without: the notice, no project skill; with: the skill is used |

**`docs/phase3-report.md`** has these sections:
1. Summary.
2. What was built, and how to write a skill (a short user guide; this text later goes into the README).
3. The PyYAML and Smart App Control result (T0).
4. The token budget table (T3).
5. **The eval tables:** the `skills` variant compared with `phase2-final`, the SK targets met or not, and any wording variants tried.
6. Test results.
7. Demos D1–D12.
8. Known issues.
9. Suggestions for Phase 4.
10. Deviations.

---

## 5. Schedule and check-ins

| Week | Days | Tasks | Check-in |
|---|---|---|---|
| 1 | 1 | T0 | PyYAML load result |
| 1 | 2–3 | T1 | The MiniCPM fixtures load; the bad-case tests |
| 1 | 4 | T2 | The trust flow in the REPL |
| 2 | 5–6 | T3 | Token budget numbers; the `history[0]` test |
| 2 | 7 | T4 | Slash skills |
| 2 | 8 | T5 | Built-in skill transcripts |
| 2–3 | 9–10 | T6 (overnight run) | **The eval tables against the targets** |
| 3 | 11–12 | T7 | Demo walkthrough; report review |

## 6. Phase 3 exit criteria

- [ ] Skills load from all three sources, with the documented priority. Every bad case gives an issue, never a crash. Both MiniCPM skills load unchanged.
- [ ] Project skills load only with trust, and trust is invalidated when any skill file changes. Headless needs `--trust-project-skills`.
- [ ] The `skill` tool, the index, `/skills`, `/skills reload` and `/<skill-name>` work, and `history[0]` never changes mid-conversation.
- [ ] The token budgets are met. No skills means no tool and no index.
- [ ] The SK1–SK4 targets are met, and the Phase 2 tasks pass within 5 points of `phase2-final`.
- [ ] Demos D1–D12 and the manual checks pass.
- [ ] The default `python -m pytest` runs in under 15 s; the `OCC_SLOW=1` and `OCC_LIVE=1` runs pass; ruff is clean.
- [ ] No new native dependencies. Nothing is committed or pushed to git.

## 7. Security reminders

- **Skills are trusted instructions; web pages are not.** Never mark web content as a skill, and never let the model create skills by itself. `.occ` is protected: writes there always ask with a warning, since Phase 2.
- `yaml.safe_load` only.
- A skill's scripts run through `run_command`, so the normal permission prompt and the risky-command warnings apply. Never give skills a way around them.
- The trust fingerprint covers **every** file in `.occ/skills/`, because a changed script is as dangerous as changed instructions.
