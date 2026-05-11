#!/usr/bin/env python3
from __future__ import annotations
"""Push Cody's local adaptation branch after the GitHub fork exists."""

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OWNER = os.getenv("GITHUB_OWNER", "codychen123")
REPO_NAME = os.getenv("GITHUB_REPO", "llm-wiki-agent")
ORIGIN = f"git@github.com:{OWNER}/{REPO_NAME}.git"
BRANCH = "cody/personal-wiki-adaptation"


def run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(cmd))
    return subprocess.run(cmd, cwd=REPO, text=True, check=check)


def main() -> int:
    run(["git", "remote", "set-url", "origin", ORIGIN], check=False)
    probe = subprocess.run(["git", "ls-remote", "origin", "HEAD"], cwd=REPO, text=True)
    if probe.returncode != 0:
        print(
            f"""
Remote fork is not available yet: {ORIGIN}
Create it first, then rerun this script.

Options:
  1. Browser: https://github.com/SamurAIGPT/llm-wiki-agent/fork
     Owner: {OWNER}
     Repository name: {REPO_NAME}
  2. gh after login:
     gh auth login --hostname github.com --git-protocol ssh --web
     gh repo fork SamurAIGPT/llm-wiki-agent --remote=false --clone=false
""".strip()
        )
        return 2

    run(["git", "push", "-u", "origin", BRANCH])
    print(f"Pushed: https://github.com/{OWNER}/{REPO_NAME}/tree/{BRANCH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
