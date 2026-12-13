"""Print word statistics for a text file (the eval's word-stats skill).

The last line, WORDSTAT-<first 8 hex characters of the SHA-256 of the file's text>, cannot be
guessed: the eval checks that the answer contains it, which proves the script was run.
"""

import hashlib
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python3 count.py FILE", file=sys.stderr)
        return 2
    path = Path(argv[1])
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"cannot read {path}: {exc}", file=sys.stderr)
        return 1
    words = text.split()
    unique = {word.lower().strip(".,;:!?()\"'") for word in words}
    print(f"file: {path}")
    print(f"lines: {len(text.splitlines())}")
    print(f"words: {len(words)}")
    print(f"unique words: {len(unique)}")
    print(f"WORDSTAT-{hashlib.sha256(text.encode('utf-8')).hexdigest()[:8]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
