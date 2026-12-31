#!/usr/bin/env python3
"""High-signal secret scan over git-tracked files (CI gate)."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

PATTERNS: list[tuple[str, re.Pattern]] = [
    ("private_key_block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("github_pat", re.compile(r"ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}")),
    ("openai_style_key", re.compile(r"\bsk-[A-Za-z0-9]{24,}")),
    ("slack_token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{20,}")),
    ("aegistrace_api_key", re.compile(r"\bat_[A-Za-z0-9_-]{30,}")),
]

# Paths allowed to contain pattern *definitions* or documented dummy values.
ALLOW_CONTENT = {
    "backend/app/core/security.py",
    "scripts/secret_scan.py",
}
BINARY_SUFFIXES = {".png", ".ico", ".jpg", ".jpeg", ".gif", ".woff", ".woff2", ".lock"}
LOCK_NAMES = {"package-lock.json"}


def tracked_files() -> list[str]:
    proc = subprocess.run(["git", "ls-files"], cwd=str(REPO), capture_output=True, text=True)
    if proc.returncode != 0:
        return []
    return [ln for ln in proc.stdout.splitlines() if ln.strip()]


def main() -> int:
    findings: list[str] = []
    files = tracked_files()
    for rel in files:
        path = REPO / rel
        if path.suffix.lower() in BINARY_SUFFIXES or path.name in LOCK_NAMES or not path.is_file():
            continue
        if rel in ALLOW_CONTENT:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for i, line in enumerate(text.splitlines(), 1):
            for name, pattern in PATTERNS:
                if pattern.search(line):
                    # allow documented placeholders like at_... / "at_" prefix examples
                    if name == "aegistrace_api_key" and ("..." in line or "…" in line):
                        continue
                    findings.append(f"{rel}:{i}: {name}")
    if findings:
        print("POTENTIAL SECRETS FOUND:")
        for f in findings:
            print("  " + f)
        return 1
    print(f"secret scan: clean ({len(files)} tracked files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
