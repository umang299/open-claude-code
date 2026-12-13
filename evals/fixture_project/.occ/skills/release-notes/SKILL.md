---
name: release-notes
description: Write release notes from CHANGES.txt. Use when the user asks for release notes or a changelog summary.
---

# Release notes

1. Read CHANGES.txt in the working directory with read_file.
2. Find the section for the version the user asked for: the line `## <version>` and the
   lines under it, up to the next line that starts with `##`.
3. Reply with the release notes only, in exactly this format:

```
RELEASE <version> ::
* [<area>] <change>
END
```

Rules:
- The first line is exactly `RELEASE <version> ::`, for example `RELEASE 1.2 ::`.
- Then one line per change in that section, in the same order. The area is the word before
  the colon: the change `- billing: add sales tax` becomes `* [billing] add sales tax`.
- The last line is exactly `END`.
- Write nothing before the first line or after `END`: no title, no code fence, no comment.
- If the version is not in CHANGES.txt, say so instead.
