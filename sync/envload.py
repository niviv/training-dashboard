"""Load secrets: environment variables first, then ~/.config/intervals/.env.

Never prints a secret value. The .env file lives outside the repo.
"""
import os
from pathlib import Path

ENV_FILE = Path.home() / ".config" / "intervals" / ".env"


def _read_env_file(path=ENV_FILE):
    values = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def get(name, required=True):
    """Return the secret `name`. Exits with a clear message (no value shown) if missing."""
    val = (os.environ.get(name) or _read_env_file().get(name) or "").strip()
    if not val and required:
        raise SystemExit(
            f"Missing {name}. Set it as an environment variable or in {ENV_FILE}"
        )
    return val
