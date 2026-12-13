"""Download a MiniCPM5-2B GGUF file into .local/models and verify its SHA-256.

What it does:
  1. Downloads the requested file from the public Hugging Face repo
     ``openbmb/MiniCPM5-2B-GGUF`` into ``<repo>/.local/models/``.
  2. Prints the file size and the SHA-256 of the local file.
  3. Asks the Hub for the SHA-256 it recorded for that file and compares the two.
     Exits with code 1 if they differ, so a corrupted download cannot pass silently.

No token is needed (the model is public). Never add one to this file.

Usage (from the repo root):
    python scripts/download_model.py                              # Q8_0 (default)
    python scripts/download_model.py --filename MiniCPM5-2B-Q4_K_M.gguf

Attributes:
    REPO_ID: The Hugging Face repository.
    DEFAULT_FILENAME: The GGUF file downloaded by default.
    REPO_ROOT: The repository root.
    MODELS_DIR: Where models are saved (.local/models).
    HASH_CHUNK_BYTES: Read size while hashing.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path

# Network settings for huggingface_hub. They must be set before the import.
# - Timeouts: a script that hangs forever is a bug.
# - Xet transport off: on the Phase 0 machine the hf-xet accelerated transport stalled at
#   0 bytes while plain HTTPS worked. Set HF_HUB_DISABLE_XET=0 to try Xet again.
os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "60")
os.environ.setdefault("HF_HUB_ETAG_TIMEOUT", "30")
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

from huggingface_hub import HfApi, hf_hub_download

REPO_ID: str = "openbmb/MiniCPM5-2B-GGUF"
DEFAULT_FILENAME: str = "MiniCPM5-2B-Q8_0.gguf"
REPO_ROOT: Path = Path(__file__).resolve().parents[1]
MODELS_DIR: Path = REPO_ROOT / ".local" / "models"
HASH_CHUNK_BYTES: int = 16 * 1024 * 1024


def sha256_of_file(path: Path) -> str:
    """Hash a file, reading it in chunks so large files fit in memory.

    Args:
        path: The file.

    Returns:
        The hex SHA-256.
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def expected_sha256(filename: str) -> str | None:
    """Ask the Hub for the SHA-256 it records for a file. Problems are printed, not raised.

    Args:
        filename: The file name in the repository.

    Returns:
        The recorded hex SHA-256, or None if it cannot be read.
    """
    try:
        infos = HfApi().get_paths_info(REPO_ID, [filename], expand=True)
    except Exception as exc:  # noqa: BLE001 - network/API problems are reported, not fatal
        print(
            f"WARN: could not query the Hub for the expected hash: {exc}",
            file=sys.stderr,
        )
        return None
    for info in infos:
        lfs = getattr(info, "lfs", None)
        if lfs is not None and getattr(lfs, "sha256", None):
            return str(lfs.sha256)
    return None


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments.

    Args:
        argv: The arguments; None means `sys.argv[1:]`.

    Returns:
        The parsed options (`filename`).
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument(
        "--filename",
        default=DEFAULT_FILENAME,
        help=f"GGUF file in {REPO_ID} to download (default: {DEFAULT_FILENAME})",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Download, size-check and hash-verify the model file.

    Args:
        argv: The arguments; None means `sys.argv[1:]`.

    Returns:
        The exit code: 0 on success (or when no expected hash is available), 1 on a download
        failure or a hash mismatch.
    """
    args = parse_args(argv)
    MODELS_DIR.mkdir(parents=True, exist_ok=True)

    print(f"Downloading {args.filename} from {REPO_ID} into {MODELS_DIR} ...")
    try:
        local_path = Path(
            hf_hub_download(
                repo_id=REPO_ID,
                filename=args.filename,
                local_dir=str(MODELS_DIR),
            )
        )
    except Exception as exc:  # noqa: BLE001 - any download failure must print a readable message
        print(f"FAIL: download failed: {exc}", file=sys.stderr)
        print(
            "Check your internet connection and that the filename is correct.",
            file=sys.stderr,
        )
        return 1

    size_gb = local_path.stat().st_size / 1e9
    print(f"Saved to    : {local_path}")
    print(f"File size   : {local_path.stat().st_size:,} bytes ({size_gb:.2f} GB)")

    print("Computing SHA-256 (this takes a little while for 2-3 GB) ...")
    actual = sha256_of_file(local_path)
    print(f"SHA-256     : {actual}")

    expected = expected_sha256(args.filename)
    if expected is None:
        print(
            "WARN: no expected hash from the Hub. Compare the SHA-256 above with the "
            "SHA256 shown on the file's page on huggingface.co, and record the result.",
            file=sys.stderr,
        )
        return 0
    if actual.lower() != expected.lower():
        print("FAIL: SHA-256 mismatch.", file=sys.stderr)
        print(f"  expected (Hub): {expected}", file=sys.stderr)
        print(f"  actual  (local): {actual}", file=sys.stderr)
        print(f"Delete {local_path} and run the script again.", file=sys.stderr)
        return 1

    print("OK: SHA-256 matches the value recorded by the Hub.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        sys.exit(130)
