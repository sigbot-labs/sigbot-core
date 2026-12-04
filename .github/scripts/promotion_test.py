"""Execute image promotion with registry fixtures and real manifest comparisons."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml


class PromotionTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[2]
    fake_docker = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
root = Path(os.environ["REGISTRY_FIXTURE"])
def path(reference):
    return root / (reference.replace("/", "_").replace(":", "_") + ".json")
if args[:3] == ["buildx", "imagetools", "inspect"]:
    print(path(args[3]).read_text())
elif args[:3] == ["buildx", "imagetools", "create"]:
    source = json.loads(path(args[-1]).read_text())
    mode = os.environ.get("PROMOTION_FAULT")
    if mode != "same_index":
        source["annotations"] = {}
        for index, arg in enumerate(args):
            if arg == "--annotation":
                key, value = args[index + 1].removeprefix("index:").split("=", 1)
                source["annotations"][key] = value
    if mode == "changed_platform":
        source["manifests"][0]["digest"] = "sha256:unexpected"
    for index, arg in enumerate(args):
        if arg == "--tag":
            path(args[index + 1]).write_text(json.dumps(source))
elif args[0] == "pull":
    with (root / "pulls").open("a") as stream:
        stream.write(" ".join(args[1:]) + "\\n")
else:
    raise RuntimeError(args)
"""

    @classmethod
    def setUpClass(cls):
        workflow = yaml.load(
            (cls.root / ".github/workflows/release.yml").read_text(),
            Loader=yaml.BaseLoader,
        )
        cls.command = next(
            step["run"]
            for step in workflow["jobs"]["publish"]["steps"]
            if step.get("name")
            == "Promote the tested platform manifests without rebuilding"
        )

    def promote(self, fault="", published=False):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "docker").write_text(self.fake_docker)
            (root / "docker").chmod(0o755)
            (root / "verify").mkdir()
            sha = "a" * 40
            source = {
                "schemaVersion": 2,
                "manifests": [
                    {
                        "digest": "sha256:amd",
                        "platform": {"os": "linux", "architecture": "amd64"},
                    },
                    {
                        "digest": "sha256:arm",
                        "platform": {"os": "linux", "architecture": "arm64"},
                    },
                ],
            }
            if fault == "same_index":
                source["annotations"] = {
                    "org.opencontainers.image.version": "1.2.3",
                    "org.opencontainers.image.revision": sha,
                }
            for name in ("sigbot-core", "sigbot-core-web"):
                raw = json.dumps(source)
                (root / "verify" / f"{name}-source.json").write_text(raw + "\n")
                filename = f"ghcr.io_sigbot-labs_{name}_dirty-pr42-12345678.json"
                if not published:
                    (root / filename).write_text(raw)
                else:
                    formal = dict(
                        source,
                        annotations={
                            "org.opencontainers.image.version": "1.2.3",
                            "org.opencontainers.image.revision": sha,
                        },
                    )
                    (root / f"ghcr.io_sigbot-labs_{name}_1.2.3.json").write_text(
                        json.dumps(formal)
                    )
            env = dict(
                os.environ,
                PATH=str(root) + os.pathsep + os.environ["PATH"],
                REGISTRY_FIXTURE=str(root),
                REGISTRY="ghcr.io/sigbot-labs",
                IMAGE_NAME="sigbot-core",
                VERSION="1.2.3",
                DIRTY_TAG="dirty-pr42-12345678",
                RELEASE_SHA=sha,
                PUBLISHED=str(published).lower(),
                PROMOTION_FAULT=fault,
            )
            result = subprocess.run(
                ["bash", "-e", "-o", "pipefail", "-c", self.command],
                cwd=root,
                env=env,
                text=True,
                capture_output=True,
            )
            pulls = (
                (root / "pulls").read_text().splitlines()
                if (root / "pulls").exists()
                else []
            )
            return result, pulls

    def test_different_prs_do_not_share_their_dirty_index_version(self):
        workflow = yaml.load(
            (self.root / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader
        )
        command = workflow["jobs"]["publish-dirty"]["steps"][-1]["run"]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "docker").write_text(self.fake_docker)
            (root / "docker").chmod(0o755)
            source = {
                "schemaVersion": 2,
                "mediaType": "application/vnd.oci.image.index.v1+json",
                "manifests": [
                    {
                        "digest": "sha256:shared",
                        "platform": {"os": "linux", "architecture": "arm64"},
                    }
                ],
            }
            images = ("sigbot-core", "sigbot-core-web")
            for image in images:
                (root / f"ghcr.io_sigbot-labs_{image}@sha256_arm.json").write_text(
                    json.dumps(source)
                )
            for number in (42, 43):
                env = dict(
                    os.environ,
                    PATH=str(root) + os.pathsep + os.environ["PATH"],
                    REGISTRY_FIXTURE=str(root),
                    REGISTRY="ghcr.io/sigbot-labs",
                    IMAGE_NAME="sigbot-core",
                    HEAD_SHA="a" * 40,
                    DIRTY_TAG=f"dirty-pr{number}-12345678",
                    RUNTIME_AMD64="sha256:amd",
                    RUNTIME_ARM64="sha256:arm",
                    WEB_AMD64="sha256:amd",
                    WEB_ARM64="sha256:arm",
                    PROMOTION_FAULT="",
                )
                result = subprocess.run(
                    ["bash", "-e", "-o", "pipefail", "-c", command],
                    env=env,
                    text=True,
                    capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
            for image in images:
                first = json.loads(
                    (
                        root / f"ghcr.io_sigbot-labs_{image}_dirty-pr42-12345678.json"
                    ).read_text()
                )
                second = json.loads(
                    (
                        root / f"ghcr.io_sigbot-labs_{image}_dirty-pr43-12345678.json"
                    ).read_text()
                )
                self.assertEqual(first["manifests"], second["manifests"])
                self.assertNotEqual(first, second)

    def test_formal_indexes_preserve_tested_platforms_and_pull_both_images(self):
        result, pulls = self.promote()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(pulls), 4)
        self.assertEqual(sum("linux/arm64" in pull for pull in pulls), 2)

    def test_changed_tested_manifest_or_shared_index_cannot_be_released(self):
        for fault in ("same_index", "changed_platform"):
            with self.subTest(fault=fault):
                result, _ = self.promote(fault)
                self.assertNotEqual(result.returncode, 0)
                if fault == "same_index":
                    self.assertIn("distinct digest", result.stdout)

    def test_release_rerun_uses_formal_artifacts_after_dirty_cleanup(self):
        result, pulls = self.promote(published=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(pulls), 4)
