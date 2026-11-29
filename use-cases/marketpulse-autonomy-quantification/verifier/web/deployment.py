"""Refresh the owned frontends when reusing a built integration fixture."""

import json
import os
import time
from contextlib import contextmanager
from verifier.infra.authguard_identity import GatewayClient


class WebDeployment:
    @staticmethod
    def ensure(context):
        from util.docker import E2EDockerDeployer

        docker = E2EDockerDeployer(context)

        images = []
        for key, service, workload in (
            ("SIGBOT_WEB_IMAGE", "web", "web"),
            ("AUTHGUARD_WEB_IMAGE", "sigbot-authguard-web", "authguard_web"),
        ):
            reference = os.environ[key]
            image = json.loads(
                docker.command(
                    docker.engine.arguments()
                    + ["image", "inspect", "--platform", "linux/amd64", reference]
                )
            )[0]
            expected = image["Id"]
            deployer = context.controller()
            if context.deployer == "docker":
                identifier = deployer.command(
                    deployer.prefix() + ["ps", "-q", service]
                ).strip()
                assert identifier, f"owned frontend container is missing: {service}"
                current = json.loads(
                    deployer.command(
                        deployer.engine.arguments() + ["inspect", identifier]
                    )
                )[0]
                assert (
                    current["Config"]["Labels"]["com.docker.compose.project"]
                    == context.config["deployment"]["project"]
                )
                current_identity = current.get("ImageManifestDescriptor", {}).get(
                    "digest", current["Image"]
                )
                if current_identity != expected:
                    deployer.command(
                        deployer.prefix()
                        + [
                            "up",
                            "-d",
                            "--no-deps",
                            "--no-build",
                            "--pull",
                            "never",
                            service,
                        ]
                    )
            else:
                from util.kubernetes import E2EKubernetesDeployer

                name = context.config["deployment"]["kubernetes"]["workloads"][workload]
                resource = deployer.resource("deployment", name)
                release = next(
                    item["release"]
                    for item in context.config["deployment"]["components"]
                    if item["directory"] == "sigbot"
                )
                assert (
                    resource["metadata"]["annotations"]["meta.helm.sh/release-name"]
                    == release
                )
                annotations = (
                    resource["spec"]["template"]
                    .setdefault("metadata", {})
                    .setdefault("annotations", {})
                )
                if annotations.get("sigbot.io/e2e-web-image") != expected:
                    E2EKubernetesDeployer.ImageLoader(deployer).import_image(reference)
                    resource["spec"]["template"]["spec"]["containers"][0][
                        "image"
                    ] = reference
                    annotations["sigbot.io/e2e-web-image"] = expected
                    deployer.apply(resource)
                    deployer.rollout(name)
            images.append({"image": reference, "image_id": expected})
        from verifier.infra.authguard import AuthguardDeployment

        AuthguardDeployment.record_release(context)
        context.evidence("frontend-images.json", json.dumps(images, indent=2))
        gateway = GatewayClient(context)
        try:
            deadline = time.monotonic() + context.timeout_seconds
            while time.monotonic() < deadline:
                response = gateway.request("GET", "/")
                if response.status_code == 200 and "sigbot" in response.text.lower():
                    return {
                        "frontends": images,
                        "ui_origin": context.endpoint("gateway"),
                    }
                time.sleep(1)
            raise TimeoutError(
                "Sigbot Web did not become reachable through the shared Gateway"
            )
        finally:
            gateway.close()

    @staticmethod
    @contextmanager
    def authguard_web_outage(context):
        """Interrupt only the owned stateless Web service, retaining every database."""
        deployer = context.controller()
        if context.deployer == "docker":
            identifier = deployer.command(
                deployer.prefix() + ["ps", "-q", "sigbot-authguard-web"]
            ).strip()
            current = json.loads(
                deployer.command(deployer.engine.arguments() + ["inspect", identifier])
            )[0]
            assert (
                current["Config"]["Labels"]["com.docker.compose.project"]
                == context.config["deployment"]["project"]
            )
            deployer.command(
                deployer.engine.arguments() + ["stop", "--time", "5", identifier]
            )
            try:
                WebDeployment.wait_remote(context, available=False)
                yield
            finally:
                deployer.command(deployer.engine.arguments() + ["start", identifier])
                WebDeployment.wait_remote(context, available=True)
        else:
            name = context.config["deployment"]["kubernetes"]["workloads"][
                "authguard_web"
            ]
            resource = deployer.resource("deployment", name)
            release = next(
                item["release"]
                for item in context.config["deployment"]["components"]
                if item["directory"] == "sigbot"
            )
            assert (
                resource["metadata"]["annotations"]["meta.helm.sh/release-name"]
                == release
            )
            replicas = resource["spec"].get("replicas", 1)
            command = deployer.kubectl() + [
                "-n",
                deployer.namespace,
                "scale",
                "deployment/" + name,
            ]
            deployer.command(command + ["--replicas=0"])
            try:
                WebDeployment.wait_remote(context, available=False)
                yield
            finally:
                deployer.command(command + ["--replicas=" + str(replicas)])
                deployer.rollout(name)
                WebDeployment.wait_remote(context, available=True)

    @staticmethod
    def wait_remote(context, available):
        gateway = GatewayClient(context)
        try:
            deadline = time.monotonic() + min(120, context.timeout_seconds)
            while time.monotonic() < deadline:
                response = gateway.request(
                    "GET", "/auth/assets/authguard-remoteEntry.js"
                )
                if (available and response.status_code == 200) or (
                    not available and response.status_code in {502, 503, 504}
                ):
                    return
                time.sleep(1)
            raise TimeoutError(
                "Authguard remote availability did not reach the expected state"
            )
        finally:
            gateway.close()
