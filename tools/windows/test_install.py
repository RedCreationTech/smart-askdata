"""Check recovery of multi-GB Windows model downloads using a tiny local fixture."""
import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "field/qwen_addon"))
from install import fetch


class ModelDownloadTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "model.gguf"
        self.partial = self.path.with_suffix(".gguf.part")
        self.data = b"complete GGUF test fixture"
        self.record = {"bytes": len(self.data), "sha256": hashlib.sha256(self.data).hexdigest()}

    def get(self):
        fetch("https://example.invalid/model", self.path, self.record)

    def test_resume_then_reuse_without_network(self):
        self.partial.write_bytes(self.data[:3])
        def resume(command):
            self.assertIn("--continue-at", command)
            self.assertEqual(self.partial.read_bytes(), self.data[:3])
            with self.partial.open("ab") as out:
                out.write(self.data[3:])
            return subprocess.CompletedProcess(command, 0)
        with patch("install.sp.run", side_effect=resume) as curl:
            self.get()
            self.get()
            self.assertEqual(curl.call_count, 1)
        self.assertEqual(self.path.read_bytes(), self.data)

    def test_complete_partial_and_corruption(self):
        self.partial.write_bytes(self.data)
        with patch("install.sp.run", side_effect=AssertionError("unnecessary network request")):
            self.get()
        self.path.unlink()
        def corrupt(command):
            self.partial.write_bytes(b"?" * len(self.data))
            return subprocess.CompletedProcess(command, 0)
        with patch("install.sp.run", side_effect=corrupt), self.assertRaises(ValueError):
            self.get()
        self.assertFalse(self.path.exists())
        self.assertFalse(self.partial.exists())


if __name__ == "__main__":
    unittest.main()
