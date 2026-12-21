"""What the commands of the library share.

    python -m enacit4r_contrib.<command> \\
      --host enacit4r_contrib.github:GitHubRepo \\
      --repo EPFL-ENAC/my-data --base main --number 42

`--host` is a path to import, so no command names a git host. The token of the
host is in the environment variable `CONTRIB_TOKEN`.
"""

import argparse
import importlib
import os

from enacit4r_contrib.repo import Repo

TOKEN = "CONTRIB_TOKEN"


def parser(prog: str, *, number_required: bool = False) -> argparse.ArgumentParser:
    """The options of each command: `host`, `repo`, `base` and `number`."""
    out = argparse.ArgumentParser(prog=prog)
    out.add_argument("--host", required=True, help="module:Class of the git host")
    out.add_argument("--repo", required=True, help="the data repository, owner/name")
    out.add_argument("--base", required=True, help="the base branch")
    out.add_argument(
        "--number",
        type=int if number_required else _number,
        required=number_required,
        help="one pull request",
    )
    return out


def _number(value: str) -> int | None:
    """A workflow gives an empty text when nobody typed a number."""
    return int(value) if value.strip() else None


def load_host(path: str) -> type:
    """The class that `module:Class` names. Exit with 1 when there is none."""
    module, _, name = path.partition(":")
    if not module or not name:
        raise SystemExit(f"--host must be module:Class, got {path!r}")
    try:
        host = getattr(importlib.import_module(module), name)
    except (ImportError, AttributeError) as e:
        raise SystemExit(f"--host {path}: {e}") from None
    if not isinstance(host, type):
        raise SystemExit(f"--host {path} is not a class")
    return host


def open_repo(args: argparse.Namespace) -> Repo:
    """The data repository of the options. Exit with 1 when it can't be made."""
    host = load_host(args.host)
    token = os.environ.get(TOKEN)
    if not token:
        raise SystemExit(f"{TOKEN} is missing")
    try:
        return host(args.repo, token=token)
    except ValueError as e:
        raise SystemExit(f"--repo {args.repo}: {e}") from None
