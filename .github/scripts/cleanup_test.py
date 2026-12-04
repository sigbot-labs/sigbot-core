"""Run GHCR cleanup against paginated GitHub API fixtures without remote writes."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


class CleanupTests(unittest.TestCase):
    script = Path(__file__).with_name("cleanup-ghcr-dirty-images.sh")
    fake_gh = '''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
fixture = json.loads(Path(os.environ["GH_FIXTURE"]).read_text())
endpoint = next(arg for arg in args if arg.startswith("/"))
if endpoint.startswith("/repos/"):
    print(json.dumps({"merged": fixture.get("merged", True)}))
elif endpoint == "/users/sigbot-labs":
    print(fixture.get("owner_type", "User"))
elif "DELETE" in args:
    with Path(os.environ["GH_DELETIONS"]).open("a") as stream:
        stream.write(endpoint + "\\n")
    if endpoint.endswith("/" + str(fixture.get("fail_delete", "none"))):
        sys.exit(1)
elif "/versions?" in endpoint:
    if fixture.get("fail_list"):
        sys.exit(1)
    print(json.dumps(fixture["pages"]))
else:
    raise RuntimeError(endpoint)
'''

    @staticmethod
    def version(number, *tags):
        return {"id": number, "metadata": {"container": {"tags": list(tags)}}}

    def cleanup(self, **fixture):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "gh").write_text(self.fake_gh)
            (root / "gh").chmod(0o755)
            (root / "fixture.json").write_text(json.dumps(fixture))
            env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"],
                       GH_FIXTURE=str(root / "fixture.json"), GH_DELETIONS=str(root / "deleted"))
            result = subprocess.run([
                "bash", str(self.script), "sigbot-labs/sigbot-core", "42", "sigbot-labs",
                "sigbot-core", "sigbot-core-web", "sigbot-core-charts",
            ], env=env, text=True, capture_output=True)
            deleted = (root / "deleted").read_text().splitlines() if (root / "deleted").exists() else []
            return result, deleted

    def test_all_pr_commits_and_charts_are_removed_across_pages_and_owner_types(self):
        pages = [[self.version(1, "dirty-pr42-12345678"), self.version(2, "dirty-pr42-abcdef12")],
                 [self.version(3, "1.0.0-dirty.pr42.gabcdef12"),
                  self.version(4, "1.2.3", "latest"), self.version(5),
                  self.version(6, "dirty-pr43-12345678"),
                  self.version(7, "dirty-pr420-12345678"),
                  self.version(8, "1.0.0-dirty.pr420.gabcdef12")]]
        for owner_type, scope in [("User", "users"), ("Organization", "orgs")]:
            with self.subTest(owner_type=owner_type):
                result, deleted = self.cleanup(pages=pages, owner_type=owner_type)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(len(deleted), 9)
                self.assertEqual({int(path.rsplit("/", 1)[1]) for path in deleted}, {1, 2, 3})
                self.assertTrue(all(path.startswith(f"/{scope}/sigbot-labs/packages/container/") for path in deleted))
                self.assertIn("sigbot-core-charts", "\n".join(deleted))

    def test_versions_sharing_formal_or_other_pr_tags_are_never_deleted(self):
        result, deleted = self.cleanup(pages=[[
            self.version(1, "dirty-pr42-12345678", "1.2.3", "latest"),
            self.version(2, "dirty-pr42-abcdef12", "dirty-pr43-abcdef12"),
            self.version(3, "dirty-pr42-11111111"),
        ]])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(deleted), 3)
        self.assertTrue(all(path.endswith("/3") for path in deleted))
        self.assertIn("Refusing to delete", result.stdout)

    def test_unmerged_pr_is_rejected(self):
        result, deleted = self.cleanup(merged=False, pages=[])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(deleted, [])

    def test_registry_failures_propagate(self):
        pages = [[self.version(1, "dirty-pr42-12345678")]]
        for failure in [{"fail_list": True}, {"fail_delete": 1}]:
            with self.subTest(failure=failure):
                result, _ = self.cleanup(pages=pages, **failure)
                self.assertNotEqual(result.returncode, 0)
