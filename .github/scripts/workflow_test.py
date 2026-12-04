"""Regression checks for PR verification and merge-only publication boundaries."""

import importlib.util
import re
import subprocess
import unittest
from pathlib import Path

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
        path = cls.root / "use-cases/marketpulse-autonomy-quantification/util/images.py"
        spec = importlib.util.spec_from_file_location("sigbot_images", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls.catalog = module.E2EImagesDefinitions.Catalog

    def test_pr_runs_full_build_test_and_both_case_matrices_before_dirty_publication(self):
        self.assertEqual(set(self.ci["jobs"]), {"verify", "build-arm64", "publish-dirty", "report"})
        self.assertEqual(
            self.ci["on"]["pull_request"]["types"],
            ["opened", "synchronize", "reopened"],
        )
        self.assertEqual(self.ci["concurrency"]["cancel-in-progress"], "true")
        self.assertIn("github.event.pull_request.number", self.ci["concurrency"]["group"])
        self.assertEqual(self.ci["run-name"], "PR #${{ github.event.pull_request.number }} @ ${{ github.event.pull_request.head.sha }}")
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
        self.assertLess(ids.index("e2e-kubernetes"), ids.index("push"))
        self.assertIn("docker push", by_id["push"]["run"])
        dirty = self.ci["jobs"]["publish-dirty"]
        self.assertEqual(set(dirty["needs"]), {"verify", "build-arm64"})
        self.assertNotIn("always()", dirty.get("if", ""))
        for job in self.ci["jobs"].values():
            for step in job["steps"]:
                self.assertNotIn(":latest", step.get("run", ""))
                self.assertNotIn("action-gh-release", step.get("uses", ""))
        arm = self.ci["jobs"]["build-arm64"]
        self.assertEqual(arm["runs-on"], "ubuntu-24.04-arm")
        for step in arm["steps"]:
            if step.get("uses", "").startswith("docker/build-push-action@"):
                self.assertEqual(step["with"]["platforms"], "linux/arm64")
                self.assertIn("push-by-digest=true", step["with"]["outputs"])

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
        self.assertEqual(set(report["needs"]), {"verify", "build-arm64", "publish-dirty"})
        self.assertEqual(report["if"], "always()")
        self.assertEqual(
            report["steps"][-1]["env"]["SIGBOT_RESULTS"], "${{ toJSON(needs) }}"
        )

    def test_release_promotes_only_tested_artifacts_and_cleans_after_publication(
        self,
    ):
        self.assertEqual(self.release["on"]["pull_request"]["types"], ["closed"])
        self.assertEqual(self.release["concurrency"]["cancel-in-progress"], "false")
        self.assertEqual(self.release["concurrency"]["queue"], "max")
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
                    step.get("run", ""), r"\bmake (build|test|e2e)|\bcargo (build|test)"
                )
                self.assertNotIn("docker/build-push-action", step.get("uses", ""))
        source = next(step for step in jobs["prepare"]["steps"] if step.get("id") == "source")
        self.assertIn("release-source.py --verify-ci", source["run"])
        publish = jobs["publish"]
        self.assertEqual(publish["needs"], "prepare")
        self.assertNotIn("always()", publish.get("if", ""))
        steps = publish["steps"]
        names = [step.get("name", "") for step in steps]
        verification = names.index("Promote the tested platform manifests without rebuilding")
        self.assertLess(names.index("Stage both image indexes and the tested Helm archive"), verification)
        self.assertLess(verification, names.index("Tag the verified merge commit"))
        self.assertLess(
            verification,
            names.index("Upload binaries and Helm archive to GitHub Release"),
        )
        verify = steps[verification]["run"]
        self.assertIn("linux/amd64 linux/arm64", verify)
        self.assertIn("docker pull --platform", verify)
        self.assertIn("cmp ", verify)
        self.assertIn('--annotation "index:org.opencontainers.image.version=', verify)
        self.assertIn("sort_by(.digest)", verify)
        cleanup = jobs["cleanup-dirty-images"]
        self.assertEqual(cleanup["needs"], "publish")
        self.assertNotIn("always()", cleanup.get("if", ""))
        self.assertIn("cleanup-ghcr-dirty-images.sh", cleanup["steps"][-1]["run"])
        self.assertIn("cleanup-dirty-images", jobs["report"]["needs"])
        release = steps[-1]["with"]
        self.assertEqual(release["fail_on_unmatched_files"], "true")
        for artifact in ["dist/bin/*", "dist/*.tgz", "dist/SHA256SUMS"]:
            self.assertIn(artifact, release["files"])

    def test_chart_and_catalog_use_the_same_ghcr_package_names(self):
        chart = yaml.safe_load((self.root / "deploy/helm/sigbot/Chart.yaml").read_text())
        values = yaml.safe_load((self.root / "deploy/helm/sigbot/values.yaml").read_text())
        for workflow in (self.ci, self.release):
            self.assertEqual(workflow["env"]["REGISTRY"], "ghcr.io/sigbot-labs")
            self.assertEqual(workflow["env"]["IMAGE_NAME"], "sigbot-core")
        self.assertEqual(chart["name"], "sigbot-core-charts")
        self.assertEqual(values["nameOverride"], "sigbot")
        self.assertEqual(values["sigbot"]["image"]["registry"], "ghcr.io/sigbot-labs")
        self.assertEqual(values["sigbot"]["web"]["image"]["registry"], "ghcr.io/sigbot-labs")
        self.assertEqual(values["sigbot"]["image"]["repository"], "sigbot-core")
        self.assertEqual(values["sigbot"]["web"]["image"]["repository"], "sigbot-core-web")
        images = self.catalog("global", overrides={}).environment()
        self.assertEqual(images["SIGBOT_IMAGE"], "ghcr.io/sigbot-labs/sigbot-core:1.0.0")
        self.assertEqual(images["SIGBOT_WEB_IMAGE"], "ghcr.io/sigbot-labs/sigbot-core-web:1.0.0")
        self.assertEqual(images["AUTHGUARD_IMAGE"], "ghcr.io/wl4g/authguard:2.3.5")

    def test_runtime_image_catalog_and_dockerfile_share_the_supported_abi_baseline(
        self,
    ):
        dockerfile = (self.root / "deploy/docker/Dockerfile").read_text()
        for source in ["global", "aliyun"]:
            image = self.catalog(source, overrides={}).environment()[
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
