import json
import os
import subprocess
import sys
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

    @staticmethod
    def record(paper_id, day="2026-12-15", title="Fixture"):
        return {"arxiv_id": paper_id, "date": day, "title": title, "authors": "Example"}

    def render(self, records, save=True):
        previous = Path.cwd()
        try:
            os.chdir(self.root)
            if save:
                save_paper_store("docs/data", {"LLM": records})
            write_monthly_archive("LLM", records, {}, to_web=True, use_title=True)
        finally:
            os.chdir(previous)

    def commit_docs(self):
        self.git("add", "docs")
        self.git("commit", "-qm", "prior published snapshot")
        return self.git("rev-parse", "HEAD").strip()

    def test_nonempty_partial_month_cannot_overwrite_legacy_markdown(self):
        # Same shape as the observed incident: old archive exists, JSON
        # was never tracked; a nonempty newly created shard rewrites it.
        older = {f"2612.{i:05d}": self.record(f"2612.{i:05d}")
                 for i in range(1, 92)}
        self.render(older, save=False)
        self.commit_docs()
        newer = {f"2612.{i:05d}": self.record(f"2612.{i:05d}", "2026-12-27")
                 for i in range(100, 122)}
        self.render(newer)
        self.git("add", "docs")
        errors = validate(self.root)
        self.assertTrue(any("docs/LLM/2026-12.md: archive continuity violation: 91 existing" in e
                            for e in errors), errors)
        # Green path and matching new counts are not evidence of continuity.
        self.assertFalse(any("missing staged" in e for e in errors))

    def test_true_append_and_metadata_enrichment_preserve_records(self):
        older = {"2612.00001": self.record("2612.00001")}
        self.render(older)
        self.commit_docs()
        newer = {
            "2612.00001": {**older["2612.00001"], "title": "Edited title",
                           "code_url": "https://github.com/example/project"},
            "2612.00002": self.record("2612.00002", "2026-12-27"),
            "2701.00001": self.record("2701.00001", "2027-01-01"),
        }
        self.render(newer)
        self.git("add", "docs")
        self.assertEqual(validate(self.root), [])

    def test_shard_topic_membership_removal_blocked_even_if_id_retained_elsewhere(self):
        self.render({"2612.00001": self.record("2612.00001")})
        self.commit_docs()
        self.write("docs/data/2026-12.json",
                   json.dumps({"Other": {"2612.00001": self.record("2612.00001")}}))
        self.git("add", "docs/data/2026-12.json")
        errors = validate(self.root)
        self.assertTrue(any("docs/data/2026-12.json: archive continuity violation: 1 existing" in e
                            for e in errors), errors)

    def test_complete_new_month_does_not_hide_prior_navigable_month(self):
        self.render({"2612.00001": self.record("2612.00001")})
        self.commit_docs()
        # The older target and source remain on disk but its hub link vanishes.
        self.write("docs/LLM.md", "## LLM\n\n## Monthly Archives\n")
        self.git("add", "docs/LLM.md")
        errors = validate(self.root)
        self.assertIn("docs/LLM.md: archive continuity violation: existing navigation month 2026-12 removed", errors)

    def test_deleted_orphan_archive_and_shard_blocked(self):
        self.render({"2612.00001": self.record("2612.00001")})
        self.write("docs/LLM.md", "## LLM\n")  # already orphaned in prior snapshot
        self.commit_docs()
        self.git("rm", "docs/LLM/2026-12.md", "docs/data/2026-12.json")
        errors = validate(self.root)
        self.assertIn("docs/LLM/2026-12.md: archive continuity violation: existing file removed", errors)
        self.assertIn("docs/data/2026-12.json: archive continuity violation: existing file removed", errors)

    def test_invalid_staged_shard_rejected(self):
        self.render({"2612.00001": self.record("2612.00001")})
        self.commit_docs()
        self.write("docs/data/2026-12.json", "[]")
        self.git("add", "docs/data/2026-12.json")
        self.assertTrue(any("cannot validate archive continuity" in e for e in validate(self.root)))

    def test_staged_and_committed_snapshot_guard_not_worktree(self):
        self.render({"2612.00001": self.record("2612.00001")})
        base = self.commit_docs()
        self.render({"2612.00002": self.record("2612.00002")})
        self.git("add", "docs")
        # A clean-looking working tree must not mask the unsafe staged bytes.
        self.render({"2612.00001": self.record("2612.00001"),
                     "2612.00002": self.record("2612.00002")})
        self.assertTrue(any("archive continuity violation" in e for e in validate(self.root)))
        self.git("commit", "-qm", "unsafe candidate")
        self.assertTrue(any("archive continuity violation" in e
                            for e in validate(self.root, base=base, candidate="HEAD")))
        script = Path(__file__).resolve().parents[1] / "scripts" / "validate_archives.py"
        result = subprocess.run([sys.executable, str(script), "--base", base, "--candidate", "HEAD"],
                                cwd=self.root, text=True, capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Publication blocked", result.stdout)

    def test_reordering_versions_and_new_links_allowed(self):
        self.render({"2612.00001": self.record("2612.00001")})
        self.commit_docs()
        # A newer version is the same base ID, not a removal.
        self.render({"2612.00001v2": self.record("2612.00001v2")})
        self.git("add", "docs")
        self.assertEqual(validate(self.root), [])

    def test_legacy_missing_target_link_removal_is_not_record_removal(self):
        self.hub("Legacy")
        self.commit_docs()
        self.write("docs/Legacy.md", "## Legacy\n")
        self.git("add", "docs")
        self.assertEqual(validate(self.root), [])


if __name__ == "__main__":
    unittest.main()
