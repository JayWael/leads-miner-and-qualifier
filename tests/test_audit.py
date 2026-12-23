"""tools/audit.py: the parts that decide PASS or FAIL without running another tool.

WHY: the audit is how a reader checks "the repo is clean" for themselves. A check that silently passes would make
that claim false, so the rules it applies (pinned actions, read-only token, private files) are tested here.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import audit  # noqa: E402  pylint: disable=wrong-import-position

PINNED = "actions/checkout@" + "a" * 40
SAFE = "permissions:\n  contents: read\n\njobs:\n  t:\n    steps:\n      - uses: %s  # v7\n" % PINNED


class WorkflowRules(unittest.TestCase):
    def test_a_pinned_read_only_workflow_passes(self):
        self.assertEqual(audit.workflow_problems(SAFE), [])

    def test_an_action_by_tag_fails(self):
        problems = audit.workflow_problems(SAFE.replace(PINNED, "actions/checkout@v7"))
        self.assertEqual(problems, ["not pinned to a full commit: actions/checkout@v7"])

    def test_a_write_permission_fails(self):
        self.assertIn("asks for a write permission",
                      audit.workflow_problems(SAFE + "    permissions:\n      contents: write\n"))

    def test_no_read_only_token_fails(self):
        self.assertIn("no top-level 'permissions: contents: read'",
                      audit.workflow_problems(SAFE.replace("permissions:\n  contents: read\n", "")))

    def test_the_repo_workflows_pass(self):
        self.assertEqual(audit.check_workflows()["status"], "PASS")


class PrivateFiles(unittest.TestCase):
    def test_private_names_are_caught_anywhere(self):
        for name in ("settings.json", "sub/sheet.json", "gemini-key.txt", "apps-script/Code.local.gs", ".env",
                     "data/leads.csv"):
            self.assertEqual(audit.check_private_files([name])["status"], "FAIL", name)

    def test_shipped_examples_are_not_private(self):
        for name in ("settings.example.json", "docs/SETTINGS.md", "apps-script/Code.gs", "leadvark/data_files.py"):
            self.assertEqual(audit.check_private_files([name])["status"], "PASS", name)


class Basics(unittest.TestCase):
    def test_the_version_matches_the_changelog(self):
        self.assertEqual(audit.check_version()["status"], "PASS")

    def test_every_public_file_exists(self):
        self.assertEqual(audit.check_public_files()["status"], "PASS")

    def test_a_failure_sets_the_exit_code(self):
        self.assertIn("FAIL", audit.table([audit.result("x", "FAIL", "broken")]))


if __name__ == "__main__":
    unittest.main()
