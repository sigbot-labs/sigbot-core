"""Optional verified MinIO binary carrier when the official registry image is unavailable."""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from urllib.request import urlopen

import certifi
from util.images import E2EImagesDefinitions
from util.process import E2EProcessHelper
from pathlib import Path

from util.docker import E2EDockerDeployer


class MinioCarrier:
    @staticmethod
    def prepare(context):
        source = os.environ.get("MARKETPULSE_MINIO_BINARY")
        provenance = E2EImagesDefinitions.minio_binary
        if not source:
            try:
                E2EImagesDefinitions.ensure_local(
                    E2EProcessHelper(context), [os.environ["MARKETPULSE_MINIO_IMAGE"]]
                )
                return
            except RuntimeError:
                cache = context.root / ".runtime/artifacts"
                cache.mkdir(mode=0o700, parents=True, exist_ok=True)
                binary = cache / ("minio-" + provenance["sha256"][:16])
                if not binary.exists():
                    temporary = binary.with_suffix(".download")
                    try:
                        with (
                            urlopen(provenance["source_url"], timeout=60) as response,
                            temporary.open("wb") as stream,
                        ):
                            shutil.copyfileobj(response, stream)
                        temporary.replace(binary)
                    finally:
                        temporary.unlink(missing_ok=True)
                source = str(binary)
        binary = Path(source).resolve(strict=True)
        with binary.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != provenance["sha256"]:
            raise ValueError("MinIO binary differs from its official pinned checksum")
        E2EImagesDefinitions.ensure_local(
            E2EProcessHelper(context), [os.environ["RUNTIME_IMAGE"]]
        )
        dockerfile = context.root.parents[1] / "deploy/docker/Dockerfile.minio"
        certificate = Path(certifi.where())
        inputs = digest.encode() + dockerfile.read_bytes() + certificate.read_bytes()
        image = (
            os.environ["MARKETPULSE_CARRIER_REPOSITORY"]
            + ":minio-"
            + hashlib.sha256(inputs).hexdigest()[:20]
        )
        with tempfile.TemporaryDirectory(prefix="sigbot-minio-carrier-") as directory:
            directory = Path(directory)
            shutil.copy2(binary, directory / "minio")
            (directory / "minio").chmod(0o755)
            shutil.copy2(certificate, directory / "ca-certificates.crt")
            shutil.copy2(dockerfile, directory / "Dockerfile")
            (directory / "data").mkdir()
            command = E2EDockerDeployer.Engine().arguments() + [
                "build",
                "--platform",
                E2EImagesDefinitions.platform,
                "--network=none",
                "--build-arg",
                "RUNTIME_IMAGE=" + os.environ["RUNTIME_IMAGE"],
                "--memory=256m",
                "--cpu-quota=50000",
                "--tag",
                image,
                str(directory),
            ]
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=context.timeout_seconds
            )
            evidence = context.evidence(
                "minio-carrier-build.log", result.stdout + result.stderr
            )
            if result.returncode:
                raise RuntimeError(
                    f"verified MinIO carrier build failed; inspect {evidence}"
                )
        os.environ["MARKETPULSE_MINIO_IMAGE"] = image
        context.evidence(
            "minio-carrier.json",
            json.dumps(
                {
                    "image": image,
                    "binary_sha256": digest,
                    "source_url": provenance["source_url"],
                    "scope": "verified official binary in a local carrier; not an official registry image",
                },
                indent=2,
            ),
        )
