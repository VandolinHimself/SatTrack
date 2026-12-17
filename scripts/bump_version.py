"""Bump SatTrack once per change set, or check its release files."""

import argparse
import re
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEVELS = ("major", "minor", "patch")
VERSION = r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}"


def release(root, level=None, summary=None):
    version_file = root / "VERSION"
    readme = root / "README.md"
    changes = root / "CHANGELOG.md"
    current = version_file.read_text(encoding="utf-8").strip()
    if not re.fullmatch(VERSION, current):
        raise ValueError("Expected MAJOR.MINOR.PATCH in VERSION")
    intro = readme.read_text(encoding="utf-8")
    title = f"# SatTrack v{current}"
    if not intro.startswith(title + "\n"):
        raise ValueError("README title does not match VERSION")
    log = changes.read_text(encoding="utf-8")
    entries = list(re.finditer(rf"^## v({VERSION}) — (\d{{4}}-\d{{2}}-\d{{2}})$", log, re.M))
    if not entries or entries[0][1] != current:
        raise ValueError("Newest changelog entry does not match VERSION")
    if not log[entries[0].end():].lstrip().startswith("- "):
        raise ValueError("Missing changelog summary")
    if level is None:
        return current
    if not summary or not summary.strip() or len(summary.splitlines()) != 1:
        raise ValueError("Provide a one-line summary")
    numbers = list(map(int, current.split(".")))
    index = LEVELS.index(level)
    numbers[index] += 1
    numbers[index + 1:] = [0] * (2 - index)
    new = ".".join(map(str, numbers))
    entry = f"## v{new} — {date.today().isoformat()}\n\n- {summary.strip()}\n\n"
    offset = entries[0].start()
    changes.write_bytes((log[:offset] + entry + log[offset:]).encode("utf-8"))
    readme.write_bytes(intro.replace(title, f"# SatTrack v{new}", 1).encode("utf-8"))
    version_file.write_bytes((new + "\n").encode("ascii"))
    return new


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify release files without editing")
    parser.add_argument("level", nargs="?", choices=LEVELS)
    parser.add_argument("summary", nargs="?")
    args = parser.parse_args()
    if args.check and args.level or not args.check and not args.level:
        parser.error("Choose --check or a version level and summary")
    try:
        print("SatTrack v" + release(ROOT, args.level, args.summary))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
