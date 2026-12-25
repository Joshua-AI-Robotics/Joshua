import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CHECK = Path(__file__).with_name("contribution_assignment_preview.py")
HEAD = "a" * 40
VERSION = "synthetic-v1"
REPOSITORY = "example/project"
PR = 123


def fixture():
    record = {
        "verified": True,
        "head": HEAD,
        "agreement_version": VERSION,
        "decision": "assignment",
    }
    return {
        "repository": REPOSITORY,
        "pr": PR,
        "head": HEAD,
        "agreement_version": VERSION,
        "inventory_complete": True,
        "participants": ["synthetic-a", "synthetic-b"],
        "decisions": {
            "synthetic-a": dict(record),
            "synthetic-b": dict(record, decision="approved_exception"),
        },
    }


class AssignmentPreviewTest(unittest.TestCase):
    def check(self, snapshot, expected, version=VERSION, raw=False):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.json"
            path.write_text(snapshot if raw else json.dumps(snapshot))
            result = subprocess.run(
                [
                    sys.executable,
                    str(CHECK),
                    "--snapshot",
                    str(path),
                    "--repository",
                    REPOSITORY,
                    "--pr",
                    str(PR),
                    "--head",
                    HEAD,
                    "--version",
                    version,
                ],
                capture_output=True,
                text=True,
            )
        self.assertEqual(expected, result.returncode, result.stdout + result.stderr)
        self.assertNotIn("synthetic-a", result.stdout + result.stderr)
        self.assertNotIn("synthetic-b", result.stdout + result.stderr)

    def test_assignments_and_reviewed_exception(self):
        self.check(fixture(), 0)

    def test_unsigned_or_missing_contributor(self):
        for missing in ("synthetic-a", "synthetic-b"):
            snapshot = fixture()
            del snapshot["decisions"][missing]
            self.check(snapshot, 1)

    def test_unknown_author_or_unverified_exemption(self):
        for field, value in (("decision", "unknown"), ("verified", False)):
            snapshot = fixture()
            snapshot["decisions"]["synthetic-b"][field] = value
            self.check(snapshot, 1)

    def test_changed_scope(self):
        for field, value in (
            ("repository", "elsewhere/project"),
            ("pr", 124),
            ("head", "b" * 40),
            ("agreement_version", "synthetic-v2"),
            ("inventory_complete", False),
        ):
            snapshot = fixture()
            snapshot[field] = value
            self.check(snapshot, 1)

    def test_partial_or_ambiguous_inventory(self):
        for participants in (
            [],
            ["synthetic-a"],
            ["synthetic-a", "synthetic-a"],
            [None],
        ):
            snapshot = fixture()
            snapshot["participants"] = participants
            self.check(snapshot, 1)

    def test_stale_record_for_new_head_or_agreement(self):
        for field, value in (
            ("head", "b" * 40),
            ("agreement_version", "synthetic-v0"),
        ):
            snapshot = fixture()
            snapshot["decisions"]["synthetic-a"][field] = value
            self.check(snapshot, 1)

    def test_new_required_agreement_version(self):
        self.check(fixture(), 1, version="synthetic-v2")

    def test_invalid_records_fail_closed(self):
        for invalid in (None, [], "signed", {"verified": True}):
            snapshot = fixture()
            snapshot["decisions"]["synthetic-a"] = invalid
            self.check(snapshot, 1)

    def test_malformed_or_duplicate_key_snapshot(self):
        for invalid in ("{", '{"head":"a","head":"b"}'):
            self.check(invalid, 2, raw=True)


if __name__ == "__main__":
    unittest.main()
