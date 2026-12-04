"""Build and identify the project's official image without a second Rust Dockerfile."""

import json
import os

from util.docker import E2EDockerDeployer
from util.images import E2EImagesDefinitions
from util.kubernetes import E2EKubernetesDeployer


class SigbotImage:
    def __init__(self, context):
        self.context = context

    def prepare(self, deployer, import_to_cluster=False):
        image = os.environ["SIGBOT_IMAGE"]
        engine = E2EDockerDeployer.Engine().arguments(preserve_environment=True)
        if not self.context.skip_build:
            E2EImagesDefinitions.ensure_local(
                deployer,
                [os.environ[key] for key in ("RUST_BUILDER_IMAGE", "RUNTIME_IMAGE")],
            )
            command = engine + [
                "build",
                "--network=host",
                "--platform",
                E2EImagesDefinitions.platform,
                "--tag",
                image,
                "--file",
                str((self.context.root / "deploy/sigbot/Dockerfile").resolve()),
            ]
            for key in (
                "RUST_BUILDER_IMAGE",
                "RUNTIME_IMAGE",
                "HTTPS_PROXY",
                "HTTP_PROXY",
                "NO_PROXY",
            ):
                if os.environ.get(key):
                    command += ["--build-arg", f"{key}={os.environ[key]}"]
            in_cn = E2EImagesDefinitions.source() == "aliyun"
            for key, fallback in (
                (
                    "BUILD_MIRROR_URL",
                    "https://mirrors.aliyun.com" if in_cn else "https://deb.debian.org",
                ),
                (
                    "BUILD_PYPI_INDEX_URL",
                    (
                        "https://mirrors.aliyun.com/pypi/simple"
                        if in_cn
                        else "https://pypi.org/simple"
                    ),
                ),
            ):
                command += ["--build-arg", f"{key}={os.environ.get(key, fallback)}"]
            if os.environ.get("HTTPS_PROXY") and not os.environ.get("HTTP_PROXY"):
                command += ["--build-arg", "HTTP_PROXY=" + os.environ["HTTPS_PROXY"]]
            command += ["--build-arg", "BUILD_TAG=" + image.rsplit(":", 1)[-1]]
            command += [
                "--build-arg",
                "BUILD_COMMIT_ID="
                + deployer.command(["git", "rev-parse", "HEAD"]).strip(),
            ]
            command += [
                "--build-arg",
                "BUILD_JOBS=1",
                str(self.context.root.parents[1]),
            ]
            deployer.command(command)
        document = E2EDockerDeployer.Engine().inspect_image(
            deployer, image, E2EImagesDefinitions.platform, preserve_environment=True
        )
        actual = document["Os"] + "/" + document["Architecture"]
        if actual != E2EImagesDefinitions.platform:
            raise RuntimeError(
                f"official Sigbot image is {actual}; expected {E2EImagesDefinitions.platform}"
            )
        if import_to_cluster:
            E2EKubernetesDeployer.ImageLoader(deployer).import_image(image)
        provenance = {
            "image": image,
            "image_id": document["Id"],
            "platform": actual,
            "repo_digests": document.get("RepoDigests", []),
            "dockerfile": str(
                (self.context.root / "deploy/sigbot/Dockerfile").resolve()
            ),
            "labels": document.get("Config", {}).get("Labels", {}),
        }
        provenance["binary_sha256"] = deployer.command(
            engine
            + [
                "run",
                "--rm",
                "--network=none",
                "--read-only",
                "--entrypoint",
                "sha256sum",
                image,
                "/usr/local/bin/sigbot",
            ]
        ).splitlines()
        self.context.evidence("sigbot-image.json", json.dumps(provenance, indent=2))
        return provenance

    def build_and_import(self, deployer):
        return self.prepare(deployer, import_to_cluster=True)
