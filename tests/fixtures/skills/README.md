# Skill fixtures

## `minicpm/`: two real MiniCPM skills, copied verbatim

| Folder | SHA-256 of `SKILL.md` |
|---|---|
| `minicpm5-deploy-llama-cpp/` | `0a3eb8d68f97667c8cdd0da2abde42d251939c8e24451e24ac7350d099b7bebe` |
| `minicpm5-deploy-ollama/` | `57a58cfc7f324bbb2709a6f333a21d2d5d413db0cfd0463e124e1af4b233e64d` |

- **Source:** https://github.com/OpenBMB/MiniCPM/tree/main/skills, at commit
  `8f2016e2220fd2c97ac4063d7cf5579dedd69034` (downloaded 2026-12-13).
- **License:** Apache License 2.0, the license of the MiniCPM repository
  (https://github.com/OpenBMB/MiniCPM/blob/main/LICENSE). Copyright OpenBMB. The files are
  unchanged; this README is the only addition.
- **Why they are here:** Phase 3 T1 requires that skills published for MiniCPM load unchanged.
  `tests/unit/test_skills_loader.py` loads them and checks their name, description and body.

**Do not edit these files.** If they ever need updating, copy them again and update the commit
and the hashes above. The test fails if they no longer match the hashes.

## The bad cases

The hand-made bad cases (no frontmatter, bad YAML, bad UTF-8, a BOM, a 25,000-character body,
and so on) are written byte for byte into a temporary folder by `test_skills_loader.py`, not
stored here. The repository normalises text files (`.gitattributes`: `* text=auto eol=lf`),
which could change a byte-order mark or invalid UTF-8 bytes on checkout. That would leave the
test passing without testing anything.
