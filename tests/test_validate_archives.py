import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts.validate_archives import validate
from utils.markdown_renderer import write_monthly_archive
from utils.storage import save_paper_store


class ArchiveValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.write("README.md", "# Test")
        self.git("add", "README.md")
        self.git("commit", "-qm", "initial")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True)

    def write(self, path, content):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def hub(self, topic="LLM", href=None):
        self.write(f"docs/{topic}.md",
                   f"## Monthly Archives\n\n- [2026-12]({href or topic + '/2026-12.md'}) (1 papers)\n")

    def generate(self):
        self.hub()
        self.write("docs/LLM/2026-12.md", "## LLM - 2026-12")
        self.write("docs/data/2026-12.json", "{}")

    def test_fixed_ignore_keeps_local_pdfs_out_and_stages_docs(self):
        self.write(".gitignore", (Path(__file__).resolve().parents[1] / ".gitignore").read_text())
        self.generate()
        self.write("LLM/paper.pdf", "local")
        self.write("data/cache.json", "{}")
        self.git("add", "docs")
        self.assertEqual(validate(self.root), [])
        self.assertEqual(self.git("check-ignore", "LLM/paper.pdf", "data/cache.json"),
                         "LLM/paper.pdf\ndata/cache.json\n")

    def test_actual_renderer_and_store_month_rollover(self):
        self.write(".gitignore", (Path(__file__).resolve().parents[1] / ".gitignore").read_text())
        previous = Path.cwd()
        try:
            os.chdir(self.root)
            records = {
                "2611.00001": {"arxiv_id": "2611.00001", "date": "2026-11-30",
                               "title": "Fixture A", "authors": "Example"},
                "2612.00001": {"arxiv_id": "2612.00001", "date": "2026-12-01",
                               "title": "Fixture B", "authors": "Example"},
            }
            save_paper_store("docs/data", {"LLM": records})
            write_monthly_archive("LLM", records, {}, to_web=True, use_title=True)
        finally:
            os.chdir(previous)
        self.git("add", "docs")
        self.assertEqual(validate(self.root), [])
        indexed = self.git("ls-files")
        for month in ("2026-11", "2026-12"):
            self.assertIn(f"docs/LLM/{month}.md", indexed)
            self.assertIn(f"docs/data/{month}.json", indexed)

    def test_old_ignore_silently_drops_new_files(self):
        self.write(".gitignore", "LLM/\ndata/\n")
        self.generate()
        self.git("add", "docs")
        errors = validate(self.root)
        for path in ("docs/LLM/2026-12.md", "docs/data/2026-12.json"):
            self.assertIn(f"Generated file not staged: {path}", errors)
        self.assertEqual(len(errors), 4)

    def test_unstaged_existing_month_hub_is_not_enough(self):
        self.hub()
        self.git("add", "docs")
        errors = validate(self.root)
        self.assertEqual(len(errors), 2)

    def test_unchanged_legacy_hub_not_global_gate(self):
        self.hub("Legacy")
        self.git("add", "docs")
        self.git("commit", "-qm", "legacy broken archive")
        self.generate()
        self.git("add", "docs")
        self.assertEqual(validate(self.root), [])

    def test_deleted_archive_rejected_even_if_hub_unchanged(self):
        self.generate()
        self.git("add", "docs")
        self.git("commit", "-qm", "complete publication")
        self.git("rm", "docs/LLM/2026-12.md")
        self.assertIn("docs/LLM.md: missing staged archive docs/LLM/2026-12.md",
                      validate(self.root))

    def test_invalid_path_rejected(self):
        self.generate()
        self.hub(href="../LLM/2026-12.md")
        self.git("add", "docs")
        self.assertTrue(any("invalid archive link" in error for error in validate(self.root)))

    def test_ampersand_topic_path(self):
        self.hub("Time_Series_&_Anomaly")
        self.write("docs/Time_Series_&_Anomaly/2026-12.md", "month")
        self.write("docs/data/2026-12.json", "{}")
        self.git("add", "docs")
        self.assertEqual(validate(self.root), [])


if __name__ == "__main__":
    unittest.main()
