"""Run the public commands outside the checkout and verify research snapshot contents."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from polya.research.store import engine_files

from tests import ROOT


class SourceCheckout(unittest.TestCase):
    def run_from_elsewhere(self, *args, pythonpath=""):
        with TemporaryDirectory() as directory:
            result = subprocess.run(
                args,
                cwd=directory,
                text=True,
                capture_output=True,
                timeout=30,
                env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=pythonpath, OPENAI_API_KEY=""),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

    def test_public_launchers_and_module_entry_point(self):
        self.assertIn("--no-browser", self.run_from_elsewhere(ROOT / "polya", "--help"))
        self.assertIn("upgrade", self.run_from_elsewhere(sys.executable, ROOT / "polya.py", "research", "--help"))
        self.assertIn(
            "--research", self.run_from_elsewhere(sys.executable, "-m", "polya", "--help", pythonpath=str(ROOT / "src"))
        )

    def test_root_script_does_not_shadow_package_imports(self):
        result = subprocess.run(
            [sys.executable, "-B", "-c", "from polya.core.paths import PACKAGE; print(PACKAGE)"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=15,
            env=dict(os.environ, PYTHONPATH=""),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(Path(result.stdout.strip()).samefile(ROOT / "src/polya"))

    def test_offline_index_resolves_nested_manuscript_inputs(self):
        output = self.run_from_elsewhere(
            sys.executable, ROOT / "review.py", "list", "--json", "--paper", ROOT / "examples/multi-file/main.tex"
        )
        claims = json.loads(output)["claims"]
        self.assertIn("lem:inner-order", claims)
        self.assertTrue(claims["lem:inner-order"]["proofs"])

    def test_research_snapshot_is_self_contained_and_source_only(self):
        files = engine_files()
        code = {p.relative_to(ROOT).as_posix() for p in (ROOT / "src/polya").rglob("*.py") if not p.is_symlink()}
        self.assertEqual(set(files), code | {"polya", "polya.py", "resources/STYLE.md"})
        with TemporaryDirectory() as directory:
            for name, data in files.items():
                destination = Path(directory) / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)
            help_text = self.run_from_elsewhere(sys.executable, Path(directory) / "polya.py", "research", "--help")
            self.assertIn("resume", help_text)
