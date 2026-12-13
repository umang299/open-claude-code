# Built-in skills

One sub-folder per skill, each with a `SKILL.md` file inside it. The skill loader reads these at
start-up (Phase 3). They ship inside the package (`pyproject.toml`: `package-data`,
`builtin_skills/*/*`). See [plans/phase-3-intern-guide.md](../../plans/phase-3-intern-guide.md),
section T5.

| Skill | What it does |
|---|---|
| `web-research` | 2–3 `web_search` queries, `web_fetch` of 2–3 pages from different sites, an answer of at most 8 sentences with a URL after each fact |
| `python-project-scaffold` | writes `pyproject.toml`, the package, a test and a README from templates in the body, then runs `python3 -m pytest -q` |

Rules for a built-in skill (checked by `tests/unit/test_builtin_skills.py`):
- the body is under **2,500 characters**: the model is small, so short numbered steps work
  better than prose;
- it loads with no issues, and its name matches its folder;
- it names only tools occ has.

A user or project skill with the same name hides a built-in one (project beats user beats
built-in).

This folder holds data, not Python code, so it has no `__init__.py`.
