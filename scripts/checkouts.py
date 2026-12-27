"""Identify possible archive candidates without touching their files or Git index."""

from pathlib import Path
import subprocess
import time


def git(*args):
    return subprocess.check_output(
        ["git", "--no-optional-locks", "-C", str(root), *args],
        stderr=subprocess.DEVNULL,
        text=True,
    )


for name in ["CARSI", "RestoreAssist", "Pi-Dev-Ops", "Synthex", "TradeHall"]:
    root = Path.home() / name
    try:
        base = git("symbolic-ref", "refs/remotes/origin/HEAD").strip()
        landed = set(git("rev-list", base).splitlines())
        trees = git("worktree", "list", "--porcelain", "-z").split("\0\0")[1:]
        eligible = old = matched = unknown = 0
        for tree in trees:
            if not tree:
                continue
            d = dict(s.partition(" ")[::2] for s in tree.split("\0"))
            if "locked" in d or "prunable" in d or d.get("HEAD") not in landed:
                continue
            matched += 1
            p = Path(d["worktree"])
            try:
                if (
                    time.time() - max(p.stat().st_mtime, (p / ".git").stat().st_mtime)
                    < 14 * 86400
                ):
                    continue
                old += 1
                if git(
                    "-C",
                    str(p),
                    "status",
                    "--porcelain",
                    "--untracked-files=normal",
                    "--ignored=matching",
                ).strip():
                    continue
                eligible += 1
            except (OSError, subprocess.CalledProcessError):
                unknown += 1
        print(
            name,
            base,
            "landed",
            matched,
            "older",
            old,
            "clean incl ignored",
            eligible,
            "unreadable",
            unknown,
            flush=True,
        )
    except (OSError, subprocess.CalledProcessError):
        print(name, "unknown")
