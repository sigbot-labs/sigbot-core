"""Verify artifact provenance before any registry mutation."""

import importlib.util
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch


class ReleaseSourceTests(unittest.TestCase):
    sha = "12345678" + "a" * 32

    @classmethod
    def setUpClass(cls):
        path = Path(__file__).with_name("release-source.py")
        spec = importlib.util.spec_from_file_location("release_source", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls.source = module.ReleaseSource

    def run_record(self, number, status="completed", conclusion="success", pr=42, sha=None):
        return {"id": number + 1000, "run_number": number, "status": status,
                "conclusion": conclusion, "pull_requests": [],
                "display_title": f"PR #{pr} @ {sha or self.sha}",
                "head_sha": sha or self.sha}

    def test_dirty_versions_remain_owned_by_pr_after_force_push(self):
        result = self.source.metadata("42", self.sha, "name: sigbot-core-charts\nversion: 1.0.0\n")
        self.assertEqual(result, {"dirty_tag": "dirty-pr42-12345678",
                                  "dirty_chart_version": "1.0.0-dirty.pr42.g12345678"})
        for number, sha in [("0", self.sha), ("42", "abc"), ("42;true", self.sha)]:
            with self.assertRaises(ValueError):
                self.source.metadata(number, sha, "version: 1.0.0")

    def test_latest_failed_cancelled_or_running_ci_cannot_use_an_older_success(self):
        for status, conclusion in [("completed", "failure"), ("completed", "cancelled"),
                                   ("in_progress", None), ("queued", None)]:
            with self.subTest(status=status, conclusion=conclusion), self.assertRaises(ValueError):
                self.source.successful_run([
                    self.run_record(2, status, conclusion), self.run_record(1)
                ], "42", self.sha)
        with self.assertRaises(ValueError):
            self.source.successful_run([], "42", self.sha)

    def test_other_prs_and_commits_do_not_authorize_promotion(self):
        records = [self.run_record(1), self.run_record(2, pr=43),
                   self.run_record(3, sha="b" * 40)]
        self.assertEqual(self.source.successful_run(records, "42", self.sha), 1001)
        with self.assertRaises(ValueError):
            self.source.successful_run(records[1:], "42", self.sha)

    @patch("subprocess.run")
    @patch("subprocess.check_output")
    def test_tree_mismatch_stops_before_looking_up_ci(self, output, run):
        output.side_effect = [self.sha, "merge-tree", "head-tree"]
        with self.assertRaisesRegex(ValueError, "merged tree"):
            self.source.verify("42", self.sha)
        self.assertEqual(output.call_count, 3)

    @patch.dict(os.environ, {"GITHUB_REPOSITORY": "sigbot-labs/sigbot-core"})
    @patch("subprocess.run")
    @patch("subprocess.check_output")
    def test_equal_tree_accepts_latest_success_from_paginated_ci_runs(self, output, run):
        output.side_effect = [self.sha, "tree", "tree", json.dumps([
            {"workflow_runs": [self.run_record(2)]},
            {"workflow_runs": [self.run_record(1)]},
        ])]
        self.source.verify("42", self.sha)
        self.assertIn("--paginate", output.call_args.args[0])
