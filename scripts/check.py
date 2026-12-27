"""Check the shape and consistency of a release record. Never authorise release."""

import json
import re
import sys

MODELS = {
    "claude-opus-5-6": "anthropic",
    "claude-sonnet-5-6": "anthropic",
    "claude-fable-5-2": "anthropic",
    "gpt-6.3-astra": "openai",
    "composer-2.5": "cursor",
    "gemini-4-carbon": "google",
    "gemini-4-neon": "google",
}
STEPS = "ci regression claude_review codex_review merge deploy journey observation linear".split()


def gaps(d):
    if type(d) != dict:
        return ["invalid record"]
    rev = d.get("revision")
    if type(rev) != str or not re.fullmatch("[a-f0-9]{40}", rev):
        return ["revision"]
    issues = []
    family = MODELS.get(str(d.get("builder")))
    if not family:
        issues.append("unknown builder")
    seen = set()
    for key in STEPS:
        a = d.get(key)
        if type(a) != dict or a.get("revision") != rev or a.get("pass") is not True:
            issues.append(key)
            continue
        ref = a.get("evidence")
        if (
            type(ref) != str
            or not re.fullmatch(
                r"https://linear[.]app/[A-Za-z0-9_-]+/issue/[A-Z]+-[0-9]+(?:/[A-Za-z0-9_-]+)?"
                if key == "linear"
                else r"https://github[.]com/CleanExpo/[A-Za-z0-9_.-]+/blob/[0-9a-f]{40}/evidence/"
                + rev
                + r"/"
                + key
                + r"/[A-Za-z0-9_-]+[.]json",
                ref,
            )
            or ref.strip() in seen
        ):
            issues.append(key + " evidence")
        else:
            seen.add(ref.strip())
        if key.endswith("_review"):
            expected = "anthropic" if key == "claude_review" else "openai"
            if MODELS.get(str(a.get("model"))) != expected:
                issues.append(key + " model")
        if key in ("deploy", "journey") and a.get("environment") != "production":
            issues.append(key + " environment")
    return issues


if __name__ == "__main__":
    errors = gaps(json.load(sys.stdin))
    print(
        json.dumps(
            dict(status="HOLD" if errors else "INSPECT ORIGINALS", missing=errors)
        )
    )
    sys.exit(1 if errors else 0)
