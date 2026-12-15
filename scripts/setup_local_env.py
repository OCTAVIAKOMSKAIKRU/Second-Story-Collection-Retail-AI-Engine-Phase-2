"""Create or complete this computer's .env from .env.example, with a freshly generated PII_HASH_KEY.

    python scripts/setup_local_env.py            (Git Bash on Windows: .venv/Scripts/python scripts/setup_local_env.py)

- Never overwrites a value already in .env; only adds settings that are missing or empty.
- Never prints the key. .env is ignored by git (see .gitignore).
- For local development only: a deployed shop gets its key from its host's secret store.
"""
import os
import secrets
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def parse(path):
    values = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    values[k.strip()] = v.strip()
    return values


def main(root=ROOT):
    example, target = os.path.join(root, ".env.example"), os.path.join(root, ".env")
    wanted, have = parse(example), parse(target)
    added = []
    lines = []
    for key, default in wanted.items():
        if have.get(key):
            continue
        value = secrets.token_hex(32) if key == "PII_HASH_KEY" else default
        if not value:
            continue
        lines.append(f"{key}={value}")
        added.append(key)
    if not added:
        print(".env already has every setting from .env.example; nothing changed.")
        return 0
    existed = os.path.exists(target)
    with open(target, "a", encoding="utf-8") as f:
        if existed and os.path.getsize(target):
            f.write("\n")
        f.write("# added by scripts/setup_local_env.py\n" + "\n".join(lines) + "\n")
    if os.name != "nt":
        os.chmod(target, 0o600)  # owner-only on Linux and macOS; Windows keeps your profile's permissions
    shown = [k + (" (generated, not shown)" if k == "PII_HASH_KEY" else "") for k in added]
    print(f"{'Updated' if existed else 'Created'} .env: added {', '.join(shown)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
