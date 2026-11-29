"""Regression checks for PR verification and merge-only publication boundaries."""

import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import unittest
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import yaml


class WorkflowTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[2]

    @classmethod
    def setUpClass(cls):
        cls.ci = yaml.load(
            (cls.root / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader
        )
        cls.release = yaml.load(
            (cls.root / ".github/workflows/release.yml").read_text(),
            Loader=yaml.BaseLoader,
        )

    def test_pr_runs_full_build_test_and_both_case_matrices_without_publishing(self):
        self.assertEqual(set(self.ci["jobs"]), {"verify", "report"})
        self.assertEqual(
            self.ci["on"]["pull_request"]["types"],
            ["opened", "synchronize", "reopened"],
        )
        self.assertEqual(self.ci["concurrency"]["cancel-in-progress"], "true")
        verify = self.ci["jobs"]["verify"]
        steps = verify["steps"]
        self.assertEqual(
            steps[0]["with"]["ref"], "${{ github.event.pull_request.head.sha }}"
        )
        commands = [step["run"] for step in steps if "run" in step]
        for command in [
            "make build",
            "make fmt lint",
            "make test-rust test-python",
            "make build-rust CARGO_ARGS=--all-targets",
        ]:
            self.assertIn(
                command, [line for script in commands for line in script.splitlines()]
            )
        by_id = {step["id"]: step for step in steps if "id" in step}
        ids = list(by_id)
        self.assertLess(ids.index("test"), ids.index("e2e-build"))
        self.assertLess(ids.index("e2e-build"), ids.index("e2e-docker"))
        self.assertLess(ids.index("e2e-docker"), ids.index("e2e-kubernetes"))
        for name, target in [
            ("e2e-docker", "e2e-docker"),
            ("e2e-kubernetes", "e2e-k8s"),
        ]:
            command = by_id[name]["run"]
            self.assertIn("make " + target, command)
            self.assertIn("--reuse-build", command)
            if name == "e2e-kubernetes":
                self.assertIn("--cleanup-after-run", command)
            self.assertNotIn("--scenario", command)
            self.assertNotIn("continue-on-error", by_id[name])
        self.assertLess(ids.index("e2e-docker"), ids.index("web"))
        self.assertLess(ids.index("web"), ids.index("docker-cleanup"))
        self.assertLess(ids.index("docker-cleanup"), ids.index("k3s"))
        self.assertIn("SIGBOT_WEB_URL", by_id["web"]["run"])
        self.assertIn("make test-web", by_id["web"]["run"])
        self.assertIn("always()", by_id["docker-cleanup"]["if"])
        self.assertIn("--cleanup", by_id["docker-cleanup"]["run"])
        for job in self.ci["jobs"].values():
            self.assertNotEqual(job.get("permissions", {}).get("packages"), "write")
            for step in job["steps"]:
                self.assertFalse(
                    re.search(
                        r"docker/(login|build-push)-action|action-gh-release",
                        step.get("uses", ""),
                    )
                )
                self.assertNotRegex(
                    step.get("run", ""), r"\b(docker|helm) push\b|make release"
                )

    def test_failures_keep_independent_kubernetes_checks_cleanup_and_evidence(self):
        steps = self.ci["jobs"]["verify"]["steps"]
        by_id = {step["id"]: step for step in steps if "id" in step}
        self.assertIn("!cancelled()", by_id["k3s"]["if"])
        self.assertIn("steps.e2e-build.outcome == 'success'", by_id["k3s"]["if"])
        self.assertIn("steps.k3s.outcome == 'success'", by_id["e2e-kubernetes"]["if"])
        cleanup = next(
            step
            for step in steps
            if step.get("name") == "Clean up case-owned resources"
        )
        self.assertIn("always()", cleanup["if"])
        self.assertIn("--cleanup-workers", cleanup["run"])
        upload = next(
            step
            for step in steps
            if step.get("uses", "").startswith("actions/upload-artifact@")
        )
        self.assertEqual(upload["if"], "always()")
        paths = upload["with"]["path"].splitlines()
        self.assertTrue(any("/reports/**/summary.md" in path for path in paths))
        self.assertTrue(any("/reports/**/*.png" in path for path in paths))
        self.assertFalse(
            any(
                path.endswith("/reports/") or "fixture.env" in path or "*.yaml" in path
                for path in paths
            )
        )
        report = self.ci["jobs"]["report"]
        self.assertEqual(report["needs"], "verify")
        self.assertEqual(report["if"], "always()")
        self.assertEqual(
            report["steps"][-1]["env"]["SIGBOT_RESULTS"], "${{ toJSON(needs) }}"
        )

    def test_release_uses_merge_sha_and_waits_for_every_build_before_official_tags(
        self,
    ):
        self.assertEqual(self.release["on"]["pull_request"]["types"], ["closed"])
        self.assertEqual(self.release["concurrency"]["cancel-in-progress"], "false")
        jobs = self.release["jobs"]
        self.assertIn("github.event.pull_request.merged == true", jobs["prepare"]["if"])
        self.assertIn("github.event.repository.default_branch", jobs["prepare"]["if"])
        for job in jobs.values():
            for step in job["steps"]:
                if step.get("uses", "").startswith("actions/checkout@"):
                    self.assertEqual(
                        step["with"]["ref"],
                        "${{ github.event.pull_request.merge_commit_sha }}",
                    )
                self.assertNotRegex(
                    step.get("run", ""), r"\bmake (test|e2e)|\bcargo test"
                )
        architectures = jobs["images"]["strategy"]["matrix"]["include"]
        self.assertEqual({entry["arch"] for entry in architectures}, {"amd64", "arm64"})
        self.assertEqual(len({entry["runner"] for entry in architectures}), 2)
        extraction = next(
            step
            for step in jobs["images"]["steps"]
            if step.get("name") == "Export immutable image digests and binaries"
        )
        self.assertIn(
            "docker run --rm --entrypoint /usr/local/bin/sigbot", extraction["run"]
        )
        self.assertIn("--version", extraction["run"])
        publish = jobs["publish"]
        self.assertEqual(set(publish["needs"]), {"prepare", "images", "chart"})
        self.assertNotIn("always()", publish.get("if", ""))
        steps = publish["steps"]
        names = [step.get("name", "") for step in steps]
        verification = names.index("Pull-verify version and latest images")
        self.assertLess(verification, names.index("Tag the verified merge commit"))
        self.assertLess(
            verification,
            names.index("Upload binaries and Helm archive to GitHub Release"),
        )
        verify = steps[verification]["run"]
        self.assertIn("linux/amd64 linux/arm64", verify)
        self.assertIn("docker pull --platform", verify)
        self.assertIn("cmp ", verify)
        release = steps[-1]["with"]
        self.assertEqual(release["fail_on_unmatched_files"], "true")
        for artifact in ["dist/bin/*", "dist/*.tgz", "dist/SHA256SUMS"]:
            self.assertIn(artifact, release["files"])

    def test_runtime_image_catalog_and_dockerfile_share_the_supported_abi_baseline(
        self,
    ):
        path = self.root / "use-cases/marketpulse-autonomy-quantification/util/images.py"
        spec = importlib.util.spec_from_file_location("sigbot_images", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        dockerfile = (self.root / "deploy/docker/Dockerfile").read_text()
        for source in ["global", "aliyun"]:
            image = module.E2EImagesDefinitions.Catalog(source, overrides={}).environment()[
                "RUNTIME_IMAGE"
            ]
            self.assertTrue(image.endswith("debian:trixie-slim"), image)
        self.assertIn("ARG RUNTIME_IMAGE=debian:trixie-slim", dockerfile)
        self.assertIn("FROM ${RUNTIME_IMAGE}", dockerfile)
        runtime = dockerfile.split("FROM ${RUNTIME_IMAGE}", 1)[1]
        self.assertIn("libssl3t64", runtime)
        self.assertNotRegex(runtime, r"\blibssl3\b|bookworm")

    def test_embedded_shell_scripts_are_valid_bash(self):
        for workflow in [self.ci, self.release]:
            for job in workflow["jobs"].values():
                for step in job["steps"]:
                    if "run" in step:
                        script = re.sub(r"\$\{\{.*?\}\}", "workflow_value", step["run"])
                        result = subprocess.run(
                            ["bash", "-n"], input=script, text=True, capture_output=True
                        )
                        self.assertEqual(
                            result.returncode, 0, f"{step.get('name')}: {result.stderr}"
                        )

    def test_case_structure_and_imports_follow_the_real_service_boundaries(self):
        root = self.root / "use-cases/marketpulse-autonomy-quantification"
        path = root / "verifier/infra/structure_checks.py"
        spec = importlib.util.spec_from_file_location("marketpulse_structure", path)
        module = importlib.util.module_from_spec(spec)
        with patch("sys.path", [str(root), *sys.path]):
            spec.loader.exec_module(module)
            result = module.E2ES00StructureVerifier.verify(SimpleNamespace(root=root))
        self.assertGreater(result["case_imports"], 0)
        self.assertEqual(result["structure"], "valid")


class E2EProxyTests(unittest.TestCase):
    def test_rust_integration_inherits_optional_proxy_without_a_local_default(self):
        root = WorkflowTests.root
        path = root / "use-cases/marketpulse-autonomy-quantification/util/process.py"
        spec = importlib.util.spec_from_file_location("marketpulse_rust", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for environment, ignored in product(
            [
                {},
                {
                    "HTTPS_PROXY": "http://proxy.example.test:3128",
                    "NO_PROXY": "127.0.0.1",
                },
            ],
            [True, False],
        ):
            with (
                self.subTest(environment=environment, ignored=ignored),
                tempfile.TemporaryDirectory() as directory,
            ):
                context = SimpleNamespace(
                    root=Path(directory) / "use-cases/case",
                    skip_build=False,
                    timeout_seconds=10,
                    config={
                        "token_env": "TEST_TOKEN",
                        "database_url_env": "TEST_DATABASE_URL",
                        "log_archive": {
                            "access_key_env": "TEST_ACCESS",
                            "secret_key_env": "TEST_SECRET",
                        },
                        "mqtt": {
                            "password_env": "TEST_PASSWORD",
                            "signing_key_env": "TEST_SIGNING",
                        },
                    },
                    evidence=Mock(return_value=Path(directory) / "evidence.log"),
                )
                completed = subprocess.CompletedProcess(
                    [],
                    0,
                    "test required_check ... ok\ntest result: ok. 1 passed; 0 failed; 0 ignored;\n",
                    "",
                )
                with (
                    patch.dict(os.environ, environment, clear=True),
                    patch.object(
                        module.subprocess, "run", return_value=completed
                    ) as run,
                ):
                    module.E2EProcessHelper.execute(
                        context,
                        "fixture",
                        "contract",
                        ["required_check"],
                        {},
                        ignored=ignored,
                    )
                self.assertEqual("--ignored" in run.call_args.args[0], ignored)
                actual = run.call_args.kwargs["env"]
                self.assertEqual(
                    actual.get("HTTPS_PROXY"), environment.get("HTTPS_PROXY")
                )
                self.assertEqual(actual.get("NO_PROXY"), environment.get("NO_PROXY"))
