import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from agent_handoff_drift.cli import audit, main


def run(command, cwd):
    subprocess.run(command, cwd=cwd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


class HandoffDriftTests(unittest.TestCase):
    def make_repo(self):
        tmp = tempfile.TemporaryDirectory()
        repo = Path(tmp.name)
        run(["git", "init", "-b", "main"], repo)
        run(["git", "config", "user.name", "Test User"], repo)
        run(["git", "config", "user.email", "test@example.com"], repo)
        (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
        (repo / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")
        run(["git", "add", "."], repo)
        run(["git", "commit", "-m", "initial"], repo)
        return tmp, repo

    def test_passes_clean_current_handoff(self):
        tmp, repo = self.make_repo()
        self.addCleanup(tmp.cleanup)
        head = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
        note = repo / "handoff.md"
        note.write_text(
            f"Branch: main\nCurrent HEAD: {head[:12]}\nRead README.md and AGENTS.md.\n"
            "make test passed with exit code 0. Output: 2 tests OK.\n",
            encoding="utf-8",
        )
        result = audit(note, repo)
        self.assertEqual(result.status, "pass")
        self.assertEqual(result.score, 100)

    def test_missing_referenced_file_blocks(self):
        tmp, repo = self.make_repo()
        self.addCleanup(tmp.cleanup)
        note = repo / "handoff.md"
        note.write_text("Continue from docs/missing-runbook.md.\n", encoding="utf-8")
        result = audit(note, repo)
        self.assertEqual(result.status, "blocked")
        self.assertTrue(any(f.code == "missing_referenced_file" for f in result.findings))

    def test_clean_tree_claim_detects_dirty_repo(self):
        tmp, repo = self.make_repo()
        self.addCleanup(tmp.cleanup)
        (repo / "scratch.txt").write_text("dirty\n", encoding="utf-8")
        note = repo / "handoff.md"
        note.write_text("The working tree is clean.\n", encoding="utf-8")
        result = audit(note, repo)
        self.assertEqual(result.status, "blocked")
        self.assertTrue(any(f.code == "clean_tree_claim_false" for f in result.findings))

    def test_branch_mismatch_requires_review(self):
        tmp, repo = self.make_repo()
        self.addCleanup(tmp.cleanup)
        note = repo / "handoff.md"
        note.write_text("Branch: feature/old-branch\n", encoding="utf-8")
        result = audit(note, repo)
        self.assertEqual(result.status, "review")
        self.assertTrue(any(f.code == "branch_claim_mismatch" for f in result.findings))

    def test_head_mismatch_requires_review(self):
        tmp, repo = self.make_repo()
        self.addCleanup(tmp.cleanup)
        note = repo / "handoff.md"
        note.write_text("Current HEAD: deadbeef\n", encoding="utf-8")
        result = audit(note, repo)
        self.assertEqual(result.status, "review")
        self.assertTrue(any(f.code == "head_claim_mismatch" for f in result.findings))

    def test_weak_command_evidence_warns(self):
        tmp, repo = self.make_repo()
        self.addCleanup(tmp.cleanup)
        note = repo / "handoff.md"
        note.write_text("make test passed.\n", encoding="utf-8")
        result = audit(note, repo)
        self.assertEqual(result.status, "warn")
        self.assertTrue(any(f.code == "weak_command_success_evidence" for f in result.findings))

    def test_json_cli_output(self):
        tmp, repo = self.make_repo()
        self.addCleanup(tmp.cleanup)
        note = repo / "handoff.md"
        note.write_text("Read README.md.\n", encoding="utf-8")
        with tempfile.NamedTemporaryFile("w+", delete=False) as out:
            report = Path(out.name)
        self.addCleanup(lambda: report.unlink(missing_ok=True))
        with redirect_stdout(StringIO()):
            code = main([str(note), "--repo", str(repo), "--format", "json", "--write-report", str(report)])
        self.assertEqual(code, 0)
        data = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual(data["status"], "pass")
        self.assertIn("README.md", data["referenced_files"])


if __name__ == "__main__":
    unittest.main()
