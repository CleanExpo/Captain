import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.check import MODELS

AUDIT = Path(__file__).resolve().parents[1] / "scripts" / "audit.py"


def flagged(text):
    """Run the real audit over a synthetic home holding one Markdown file."""
    with tempfile.TemporaryDirectory() as home:
        root = Path(home) / ".claude"
        root.mkdir()
        (root / "note.md").write_text(text)
        out = subprocess.run(
            [sys.executable, "-B", str(AUDIT)],
            env={**os.environ, "HOME": home},
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    if "'read': 1" not in out:
        raise AssertionError("fixture was not read: " + out)
    return "'older_model_mentions': 1" in out


class OlderModels(unittest.TestCase):
    def test_older_models_are_counted(self):
        for model in [
            "claude-opus-4-6",
            "claude-sonnet-4-6",
            "claude-fable-5-1",
            "gpt-6-astra",
            # Already counted before the pattern was widened.
            "claude-opus-4-5",
            "claude-opus-5-5",
            "claude-sonnet-5-0",
            "gpt-6.2-astra",
        ]:
            with self.subTest(model=model):
                self.assertTrue(flagged(f"Use `{model}` here.\n"))

    def test_current_models_are_not_counted(self):
        for model in MODELS:
            with self.subTest(model=model):
                self.assertFalse(flagged(f"Use `{model}` here.\n"))


if __name__ == "__main__":
    unittest.main()
