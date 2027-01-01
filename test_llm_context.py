import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import llm_context


class PackTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.project = self.base / "project"
        self.project.mkdir()

    def write(self, files):
        for name, text in files.items():
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def pack(self, output=None):
        output = output or self.base / "out.md"
        with contextlib.redirect_stdout(io.StringIO()):
            llm_context.generate_context(str(self.project), str(output))
        return output.read_text(encoding="utf-8")

    def packed_files(self, output=None):
        return set(re.findall(r"^## File: `(.+)`$", self.pack(output), re.M))

    GITIGNORE = (
        "# comment\nsecrets/\n/local.txt\n*.log\n!keep.log\ndocs/*.txt\n"
        "**/cache/**\ndata/**/raw.csv\nfile[0-9].txt\nnote[!a].txt\n"
    )
    TREE = [
        "main.py", "secrets/a.txt", "sub/secrets/deep/b.txt", "local.txt", "sub/local.txt",
        "x.log", "sub/keep.log", "docs/a.txt", "docs/sub/a.txt", "sub/cache/c.txt",
        "data/raw.csv", "data/x/y/raw.csv", "file1.txt", "filex.txt", "notea.txt", "noteb.txt",
    ]
    EXPECTED = {
        ".gitignore", "main.py", "sub/local.txt", "sub/keep.log", "docs/sub/a.txt",
        "filex.txt", "notea.txt",
    }

    def test_gitignore_rules(self):
        self.write({name: "x" for name in self.TREE} | {".gitignore": self.GITIGNORE})
        self.assertEqual(self.packed_files(), self.EXPECTED)

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_expected_files_agree_with_git(self):
        self.write({name: "x" for name in self.TREE} | {".gitignore": self.GITIGNORE})
        git = ["git", "-C", str(self.project)]
        subprocess.run([*git, "init", "-q"], check=True)
        listed = subprocess.run(
            [*git, "ls-files", "-o", "--exclude-per-directory=.gitignore"],
            check=True, capture_output=True, text=True,
        ).stdout.split()
        self.assertEqual(set(listed), self.EXPECTED)

    def test_secret_files_are_skipped_without_gitignore(self):
        self.write({".env": "x", ".env.local": "x", "a/server.key": "x", ".env.example": "x"})
        self.assertEqual(self.packed_files(), {".env.example"})

    def test_output_inside_project_is_not_packed(self):
        self.write({"a.txt": "x"})
        self.assertEqual(self.packed_files(self.project / "out.md"), {"a.txt"})

    def test_fence_is_longer_than_backticks_in_file(self):
        self.write({"a.md": "```py\nx\n```"})
        self.assertIn("````md\n```py\nx\n```\n````\n", self.pack())

    def test_command_line_survives_console_without_emoji(self):
        self.write({"a.txt": "x"})
        script = Path(llm_context.__file__).resolve()
        result = subprocess.run(
            [sys.executable, str(script), str(self.project), "-o", str(self.base / "o.md")],
            capture_output=True, env={**os.environ, "PYTHONIOENCODING": "cp1252"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
