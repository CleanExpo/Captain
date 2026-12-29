"""Read local text and Git metadata. Emit counts only. Never remove a checkout."""

from pathlib import Path
import collections
import subprocess
import re
import hashlib

H = Path.home()


def git(root, *args):
    return subprocess.check_output(
        ["git", "-C", str(root), *args], stderr=subprocess.DEVNULL
    ).decode()


def scan(root, paths):
    counts = collections.Counter()
    bodies = set()
    for p in paths:
        try:
            s = p.read_text()
        except (OSError, UnicodeError):
            counts["unreadable"] += 1
            continue
        counts["read"] += 1
        if not s.strip():
            counts["empty"] += 1
        if len(s) > 20000:
            counts["over20k_chars"] += 1
        if "—" in s:
            counts["em_dash"] += 1
        if re.search(
            r"claude-(?:opus|sonnet)-(?:4-\d+|5-[0-5])\b"
            r"|claude-fable-5-[01]\b"
            r"|gpt-6(?:\.[012])?-astra",
            s,
        ):
            counts["older_model_mentions"] += 1
        if re.search(r"firecrawl", s, re.I):
            counts["firecrawl_mentions"] += 1
        if p.name == "SKILL.md":
            counts["skills"] += 1
            if not re.match(r"^---\n(?:.*\n)*?description:", s[:4000]):
                counts["check_description"] += 1
        h = hashlib.sha256(s.strip().encode()).digest()
        if h in bodies:
            counts["exact_repeats"] += 1
        bodies.add(h)
    print(root.name, dict(counts))


for base in [".claude", ".codex", ".agents", ".gemini", ".cursor"]:
    root = H / base
    if root.exists():
        scan(
            root,
            [
                *root.glob("*.md"),
                *(root / "skills").rglob("*.md"),
                *(root / "rules").rglob("*.md"),
                *(root / "commands").rglob("*.md"),
            ],
        )
for name in [
    "CARSI",
    "RestoreAssist",
    "Pi-Dev-Ops",
    "Synthex",
    "Colosseum",
    "Unite-Hub",
    "TradeHall",
]:
    root = H / name
    try:
        paths = git(root, "ls-files", "-z", "*.md").split("\0")
        scan(root, [root / p for p in paths if p and not (root / p).is_symlink()])
        wt = git(root, "worktree", "list", "--porcelain")
        print(
            name,
            "worktrees",
            wt.count("worktree "),
            "prunable",
            len(re.findall("^prunable", wt, re.M)),
            "docs",
            [
                n
                for n in ["PRODUCT", "DESIGN", "SECURITY"]
                if "docs/" + n + ".md" in paths
            ],
        )
    except (OSError, subprocess.CalledProcessError):
        print(name, "unknown at default path")
