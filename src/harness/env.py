"""Read KEY=VALUE lines from the repo's .env into the environment.

A tiny stand-in for python-dotenv: no dependency, and easy to explain.
Values already set in the real environment win, so `GEMINI_API_KEY=... harness`
overrides the file. The file is git-ignored; never print its values.
"""

import os
from pathlib import Path

from harness.personas import REPO_ROOT

ENV_PATH = REPO_ROOT / ".env"


def load_dotenv(path: Path = ENV_PATH) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip().removeprefix("export ").strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]          # allow KEY="value"
        os.environ.setdefault(key, value)
