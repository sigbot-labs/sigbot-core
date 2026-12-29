"""Owned Kubernetes deployment, ABI carrier and worker acceptance provisioning."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import socket
import subprocess
import time
from pathlib import Path

from util.docker import E2EDockerDeployer
from util.process import E2EProcessHelper


class E2EKubernetesDeployer(E2EProcessHelper):
    class ImageLoader:
        """One runtime selection for builds and the active local cluster's image store."""

        def __init__(self, deployer):
            self.deployer = deployer
            self.engine = E2EDockerDeployer.Engine()
            kubectl = shlex.split(
                os.environ.get("MARKETPULSE_KUBECTL_COMMAND", "kubectl")
            )
            context = deployer.command(kubectl + ["config", "current-context"]).strip()
            nodes = json.loads(
                deployer.command(kubectl + ["get", "nodes", "-o", "json"])
            )["items"]
            if len(nodes) != 1:
                raise RuntimeError(
                    "local E2E image loading requires exactly one Kubernetes node"
                )
            node = nodes[0]
            info = node["status"]["nodeInfo"]
            if info["architecture"] not in {"amd64", "arm64"}:
                raise RuntimeError("local E2E requires an amd64 or arm64 node")
            self.platform = "linux/amd64"
            self.ctr_command = []
            runtime = info["containerRuntimeVersion"]
            requested = os.environ.get("MARKETPULSE_KUBERNETES_IMAGE_LOADER", "auto")
            if context == "colima" or context.startswith("colima-"):
                self.kind = "colima"
                profile = (
                    context.removeprefix("colima-")
                    if context != "colima"
                    else "default"
                )
                vm = ["colima", "-p", profile, "ssh", "--", "sudo", "-n"]
                if runtime.startswith("docker://"):
                    self.select_docker(context)
                    host_id = deployer.command(
                        self.engine.arguments() + ["info", "--format", "{{.ID}}"]
                    ).strip()
                    vm_id = deployer.command(
                        vm + ["docker", "info", "--format", "{{.ID}}"]
                    ).strip()
                    if not host_id or host_id != vm_id:
                        raise RuntimeError(
                            "selected Docker engine does not share the Colima image store"
                        )
                elif runtime.startswith("containerd://"):
                    self.ctr_command = self.detect_ctr(
                        [vm + ["k3s", "ctr"], vm + ["ctr"]]
                    )
                else:
                    raise RuntimeError(f"unsupported Colima runtime: {runtime}")
            elif context == "orbstack":
                self.kind = "orbstack"
                self.select_docker(context)
                deployer.command(
                    self.engine.arguments() + ["info", "--format", "{{.ID}}"]
                )
            else:
                names = {socket.gethostname().lower(), socket.getfqdn().lower()}
                names.update(name.partition(".")[0] for name in tuple(names))
                node_name = node["metadata"]["name"].lower()
                if node_name not in names and node_name.partition(".")[0] not in names:
                    raise RuntimeError(
                        "active Kubernetes node is not local; refusing to import into the host runtime"
                    )
                if runtime.startswith("docker://"):
                    self.kind = "docker"
                    if self.engine.name != "docker":
                        raise RuntimeError(
                            "Docker Kubernetes nodes require the shared Docker engine"
                        )
                    daemon = (
                        deployer.command(
                            self.engine.arguments() + ["info", "--format", "{{.Name}}"]
                        )
                        .strip()
                        .lower()
                    )
                    if daemon not in {node_name, node_name.partition(".")[0]}:
                        raise RuntimeError(
                            "Docker daemon does not belong to the active Kubernetes node"
                        )
                elif runtime.startswith("containerd://"):
                    self.kind = (
                        "k3s" if "k3s" in info["kubeletVersion"] else "containerd"
                    )
                    prefix = [] if os.geteuid() == 0 else ["sudo", "-n"]
                    candidates = (
                        [prefix + ["k3s", "ctr"]]
                        if self.kind == "k3s"
                        else [prefix + ["ctr"]]
                    )
                    self.ctr_command = self.detect_ctr(candidates)
                else:
                    raise RuntimeError(
                        f"unsupported native Kubernetes runtime: {runtime}"
                    )
            if requested not in {"auto", self.kind}:
                raise RuntimeError(
                    f"requested image loader {requested!r} differs from active runtime {self.kind!r}"
                )

        def select_docker(self, context):
            if self.engine.name != "docker":
                raise RuntimeError(
                    f"{context} requires Docker as its shared image store"
                )
            os.environ["DOCKER_CONTEXT"] = context

        def detect_ctr(self, candidates):
            for command in candidates:
                if not shutil.which(command[0]):
                    continue
                try:
                    self.deployer.command(
                        command + ["-n", "k8s.io", "images", "list", "-q"]
                    )
                    return command
                except RuntimeError:
                    continue
            raise RuntimeError(
                "no accessible containerd image store for the active Kubernetes node"
            )

        def import_image(self, image):
            from util.images import E2EImagesDefinitions

            platform = E2EImagesDefinitions.platform_for(image)
            metadata = self.engine.inspect_image(self.deployer, image, platform)
            actual = metadata["Os"] + "/" + metadata["Architecture"]
            if actual != platform:
                raise RuntimeError(
                    f"worker image {image} is {actual}; expected {platform}"
                )
            if self.ctr_command:
                exporter = self.engine.arguments() + ["save", image]
                importer = self.ctr_command + [
                    "-n",
                    "k8s.io",
                    "images",
                    "import",
                    "--platform",
                    platform,
                    "-",
                ]
                self.deployer.command(
                    [
                        "bash",
                        "-o",
                        "pipefail",
                        "-c",
                        shlex.join(exporter) + " | " + shlex.join(importer),
                    ]
                )

    @property
    def namespace(self):
        return self.context.config["deployment"]["namespace"]

    @property
    def tenant_namespace(self):
        prefix = self.context.config["deployment"]["tenant_namespace_prefix"]
        namespace = prefix + str(self.context.config["scope"]["tenant_id"])
        import re

        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,61}[a-z0-9]", namespace):
            raise ValueError("invalid tenant namespace")
        if namespace == self.namespace:
            raise ValueError("tenant and platform/IAM namespaces must be distinct")
        return namespace

    def ensure_namespace(self, namespace, owner):
        existing = self.command(
            self.kubectl()
            + ["get", "namespace", namespace, "--ignore-not-found", "-o", "json"]
        )
        if (
            existing
            and json.loads(existing)["metadata"]
            .get("labels", {})
            .get("app.kubernetes.io/part-of")
            != owner
        ):
            raise RuntimeError("namespace exists outside this case")
        self.apply(
            {
                "apiVersion": "v1",
                "kind": "Namespace",
                "metadata": {
                    "name": namespace,
                    "labels": {"app.kubernetes.io/part-of": owner},
                },
            }
        )

    @property
    def owner(self):
        return self.context.config["deployment"]["owner"]

    @property
    def components(self):
        return [
            component
            for component in self.context.config["deployment"]["components"]
            if self.context.deployer
            in component.get("backends", ("docker", "kubernetes"))
        ]

    def resource(self, kind, name=None, namespace=None):
        return json.loads(
            self.command(
                self.kubectl()
                + [
                    "-n",
                    namespace or self.namespace,
                    "get",
                    kind,
                    *([name] if name else []),
                    "-o",
                    "json",
                ]
            )
        )

    def apply(self, document):
        return self.command(
            self.kubectl() + ["apply", "-f", "-"], input_text=json.dumps(document)
        )

    def exec(
        self, pod, arguments, container=None, namespace=None, allow_exit_codes=(0,)
    ):
        return self.command(
            self.kubectl()
            + [
                "-n",
                namespace or self.namespace,
                "exec",
                pod,
                *(["-c", container] if container else []),
                "--",
                *arguments,
            ],
            allow_exit_codes=allow_exit_codes,
        )

    def delete(self, kind, name, namespace=None):
        return self.command(
            self.kubectl()
            + [
                "-n",
                namespace or self.namespace,
                "delete",
                kind,
                name,
                "--ignore-not-found",
                "--wait=false",
            ]
        )

    def service_name(self, name):
        return (
            self.context.config["deployment"]["kubernetes"]
            .get("services", {})
            .get(name, name)
        )

    def pod_for_service(self, name):
        service = self.resource("service", self.service_name(name))
        selector = ",".join(
            f"{key}={value}"
            for key, value in sorted(service["spec"]["selector"].items())
        )
        pods = json.loads(
            self.command(
                self.kubectl()
                + ["-n", self.namespace, "get", "pods", "-l", selector, "-o", "json"]
            )
        )["items"]
        pods = [pod for pod in pods if not pod["metadata"].get("deletionTimestamp")]
        if not pods:
            raise RuntimeError("middleware service has no active Pod: " + name)
        return sorted(pods, key=lambda pod: pod["metadata"]["name"])[0]["metadata"][
            "name"
        ]

    def restart(self, service):
        service = self.service_name(service)
        pod = self.resource("pod", self.pod_for_service(service))
        before = sum(
            item["restartCount"] for item in pod["status"]["containerStatuses"]
        )
        self.exec(
            pod["metadata"]["name"],
            ["/bin/sh", "-c", "kill -TERM 1"],
            allow_exit_codes=(0, 137, 143),
        )
        deadline = time.monotonic() + self.context.timeout_seconds
        while time.monotonic() < deadline:
            current = self.resource("pod", pod["metadata"]["name"])
            assert (
                current["metadata"]["uid"] == pod["metadata"]["uid"]
            ), "middleware Pod was replaced during restart"
            statuses = current.get("status", {}).get("containerStatuses", [])
            if sum(item["restartCount"] for item in statuses) > before and all(
                item.get("ready") for item in statuses
            ):
                # kubectl's tunnel exits when the selected container restarts.
                for forward in self.context.config["deployment"]["kubernetes"][
                    "port_forwards"
                ]:
                    if forward["service"] == service:
                        self.port_forward(
                            service,
                            forward["port"],
                            forward["remote"],
                            self.context.root / ".runtime/kube-forwards.json",
                            restart=True,
                        )
                return
            time.sleep(0.5)
        raise TimeoutError("middleware did not recover in its original Pod")

    def verify_environment(self):
        namespace = self.resource("namespace", self.namespace)
        if (
            namespace["metadata"].get("labels", {}).get("app.kubernetes.io/part-of")
            != self.owner
        ):
            raise RuntimeError("reuse requires a namespace owned by this case")
        for forward in self.context.config["deployment"]["kubernetes"]["port_forwards"]:
            self.port_forward(
                forward["service"],
                forward["port"],
                forward["remote"],
                self.context.root / ".runtime/kube-forwards.json",
                restart=True,
                selector=forward.get("selector"),
            )

    def migrate(self, script):
        service = self.context.config["deployment"]["kubernetes"]["postgres_service"]
        database = self.context.config["deployment"]["database"]
        self.command(
            self.kubectl()
            + [
                "-n",
                self.namespace,
                "exec",
                "-i",
                self.pod_for_service(service),
                "--",
                "psql",
                "-U",
                database["username"],
                "-d",
                database["database"],
                "-v",
                "ON_ERROR_STOP=1",
                "--no-psqlrc",
                "--quiet",
            ],
            input_text=script,
        )

    def logs(self, selector, namespace=None):
        return self.command(
            self.kubectl()
            + [
                "-n",
                namespace or self.namespace,
                "logs",
                "-l",
                selector,
                "--all-containers=true",
                "--prefix=true",
                "--tail=2000",
            ]
        )

    def rollout(self, name, namespace=None):
        return self.command(
            self.kubectl()
            + [
                "-n",
                namespace or self.namespace,
                "rollout",
                "status",
                "deployment/" + name,
                f"--timeout={int(self.context.timeout_seconds)}s",
            ]
        )

    def kubectl(self):
        return shlex.split(os.environ.get("MARKETPULSE_KUBECTL_COMMAND", "kubectl"))

    @staticmethod
    def merge(target, source):
        for key, value in source.items():
            if isinstance(value, dict) and isinstance(target.get(key), dict):
                E2EKubernetesDeployer.merge(target[key], value)
            else:
                target[key] = value
        return target

    @staticmethod
    def set_value(values, path, value):
        parts = path.split(".")
        for part in parts[:-1]:
            values = values.setdefault(part, {})
        values[parts[-1]] = value

    def prepare_images(self):
        from util.images import E2EImagesDefinitions

        E2EImagesDefinitions.ensure_local(
            self,
            [
                os.environ[key]
                for key in self.context.config["deployment"]["image_keys"]
            ],
        )
        loader = self.ImageLoader(self)
        self.prepare_storage_images(loader)
        references = {
            os.environ[key] for key in self.context.config["deployment"]["local_images"]
        }
        for component in self.components:
            images = {os.environ[key] for key in component["images"].values()}
            references.update(images)
        for image in sorted(references):
            loader.import_image(image)

    def prepare_storage_images(self, loader):
        """Discover the installed local-path provisioner's helper, without changing it."""
        import yaml
        from util.images import E2EImagesDefinitions

        maps = json.loads(
            self.command(
                self.kubectl()
                + [
                    "get",
                    "configmaps",
                    "-A",
                    "--field-selector",
                    "metadata.name=local-path-config",
                    "-o",
                    "json",
                ]
            )
        )["items"]
        for configuration in maps:
            helper = (
                yaml.safe_load(configuration.get("data", {}).get("helperPod.yaml", ""))
                or {}
            )
            spec = helper.get("spec", {})
            for container in spec.get("containers", []) + spec.get(
                "initContainers", []
            ):
                reference = container["image"]
                E2EImagesDefinitions.ensure_local(self, [reference])
                loader.import_image(reference)

    def deploy(self):
        self.prepare_images()
        self.ensure_namespace(self.namespace, self.owner)
        secret = self.context.config["deployment"]["secret"]
        self.apply(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "metadata": {"name": secret["name"], "namespace": self.namespace},
                "type": "Opaque",
                "stringData": {
                    key: os.environ[variable]
                    for key, variable in secret["keys"].items()
                },
            }
        )
        for component in self.components:
            self.deploy_component(component)
        forwards = self.context.root / ".runtime/kube-forwards.json"
        for item in self.context.config["deployment"]["kubernetes"]["port_forwards"]:
            self.port_forward(
                item["service"],
                item["port"],
                item["remote"],
                forwards,
                selector=item.get("selector"),
            )

    def deploy_component(self, component, *, hooks=True):
        import tempfile
        import yaml
        from util.images import E2EImagesDefinitions

        secret = self.context.config["deployment"]["secret"]
        helm = shlex.split(os.environ.get("MARKETPULSE_HELM_COMMAND", "helm"))
        values = (
            E2EImagesDefinitions.catalog().helm_values()
            if component.get("catalog_values")
            else {}
        )
        for path in component.get("values_files", []):
            self.merge(values, yaml.safe_load((self.context.root / path).read_text()))
        if not component.get("catalog_values"):
            values["existingSecret"] = secret["name"]
        for path, key in component["images"].items():
            reference = os.environ[key]
            image = (
                E2EImagesDefinitions.chart_image(path, reference)
                if component.get("catalog_values")
                else reference
            )
            self.set_value(values, path, image)
        for parameter, variable in component.get("parameter_environment", {}).items():
            self.set_value(values, parameter, os.environ.get(variable, ""))
        for generated in component.get("generated_values", []):
            target = values
            for part in generated["path"][:-1]:
                target = target.setdefault(part, {})
            content = (self.context.root / generated["file"]).read_text()
            value = (
                yaml.safe_load(content)
                if generated.get("format") == "yaml"
                else content
            )
            for key in generated.get("select", []):
                value = value[key]
            target[generated["path"][-1]] = value
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".yaml",
            dir=self.context.root / ".runtime",
            delete=False,
        ) as file:
            yaml.safe_dump(values, file)
            path = Path(file.name)
        try:
            from verifier.infra.authguard_certificates import AuthguardCertificates

            chart = (
                self.context.root.parents[1] / "deploy/helm/sigbot"
                if component["directory"] == "sigbot"
                else self.context.root / f"deploy/{component['directory']}/helm"
            )
            AuthguardCertificates.prepare(self, component["release"], chart, values)
            self.command(
                helm
                + [
                    "upgrade",
                    "--install",
                    component["release"],
                    (
                        str(self.context.root.parents[1] / "deploy/helm/sigbot")
                        if component["directory"] == "sigbot"
                        else f"deploy/{component['directory']}/helm"
                    ),
                    *(
                        ["--atomic"]
                        if component["release"] == "sigbot-authguard"
                        else []
                    ),
                    *([] if hooks else ["--no-hooks"]),
                    "--namespace",
                    self.namespace,
                    "--timeout",
                    f"{int(self.context.timeout_seconds)}s",
                    "-f",
                    str(path),
                ]
            )
            self.wait_release(component["release"])
        finally:
            path.unlink(missing_ok=True)

    def wait_release(self, release):
        """Wait after upstream post-install hooks have initialized dependencies."""
        resources = json.loads(
            self.command(
                self.kubectl()
                + [
                    "-n",
                    self.namespace,
                    "get",
                    "deployments,statefulsets,daemonsets",
                    "-o",
                    "json",
                ]
            )
        )["items"]
        for resource in resources:
            if (
                resource["metadata"]
                .get("annotations", {})
                .get("meta.helm.sh/release-name")
                != release
            ):
                continue
            self.command(
                self.kubectl()
                + [
                    "-n",
                    self.namespace,
                    "rollout",
                    "status",
                    resource["kind"].lower() + "/" + resource["metadata"]["name"],
                    f"--timeout={int(self.context.timeout_seconds)}s",
                ]
            )

    def port_forward(
        self, service, local, remote, records_path, *, restart=False, selector=None
    ):
        if selector:
            deadline = time.monotonic() + self.context.timeout_seconds
            while True:
                resources = json.loads(
                    self.command(
                        self.kubectl()
                        + [
                            "-n",
                            self.namespace,
                            "get",
                            "services",
                            "-l",
                            ",".join(
                                f"{key}={value}" for key, value in selector.items()
                            ),
                            "-o",
                            "json",
                        ]
                    )
                )["items"]
                if len(resources) > 1:
                    raise RuntimeError(
                        "port-forward selector matched multiple Services"
                    )
                if resources:
                    service = resources[0]["metadata"]["name"]
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        "port-forward Service selector did not become ready"
                    )
                time.sleep(0.5)
        records = json.loads(records_path.read_text()) if records_path.exists() else []
        for record in records:
            if record["local"] == local and E2EProcessHelper.identity(
                record["pid"]
            ) == tuple(record["identity"]):
                if record["service"] == service and not restart:
                    return
                E2EProcessHelper.terminate(record["pid"], force=True)
        log = records_path.with_name(f"port-forward-{local}.log")
        with log.open("ab") as stream:
            log_offset = stream.tell()
            process = subprocess.Popen(
                self.kubectl()
                + [
                    "-n",
                    self.namespace,
                    "port-forward",
                    "--address=127.0.0.1",
                    "service/" + service,
                    f"{local}:{remote}",
                ],
                cwd=self.context.root,
                stdout=stream,
                stderr=stream,
                start_new_session=True,
            )
        record = {
            "service": service,
            "local": local,
            "pid": process.pid,
            "identity": E2EProcessHelper.identity(process.pid),
        }
        if record["identity"] is None:
            raise RuntimeError(f"port-forward process exited; inspect {log}")
        records = [item for item in records if item["local"] != local] + [record]
        records_path.write_text(json.dumps(records))
        records_path.chmod(0o600)
        deadline = time.monotonic() + self.context.timeout_seconds
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"owned port-forward exited; inspect {log}")
            with log.open("rb") as stream:
                stream.seek(log_offset)
                output = stream.read().decode(errors="replace")
            if f"Forwarding from 127.0.0.1:{local} ->" in output:
                return
            time.sleep(0.2)
        raise TimeoutError(f"port-forward was not ready; inspect {log}")

    def cleanup(self):
        E2EKubernetesCleaner(self.context).cleanup()


class E2EKubernetesCleaner(E2EKubernetesDeployer):
    def cleanup(self):
        owned = []
        namespaces = {
            self.namespace,
            self.tenant_namespace,
        }
        for namespace in sorted(namespaces):
            data = self.command(
                self.kubectl()
                + ["get", "namespace", namespace, "-o", "json", "--ignore-not-found"]
            )
            if not data.strip():
                continue
            labels = json.loads(data)["metadata"].get("labels", {})
            if labels.get("app.kubernetes.io/part-of") != self.owner:
                raise RuntimeError(
                    "refusing to delete a namespace not owned by this case"
                )
            owned.append(namespace)
        path = self.context.root / ".runtime/kube-forwards.json"
        for record in json.loads(path.read_text()) if path.exists() else []:
            if E2EProcessHelper.identity(record["pid"]) == tuple(record["identity"]):
                E2EProcessHelper.terminate(record["pid"], force=True)
        path.unlink(missing_ok=True)
        if self.namespace in owned:
            helm = shlex.split(os.environ.get("MARKETPULSE_HELM_COMMAND", "helm"))
            for component in reversed(self.components):
                operation = helm + [
                    "uninstall",
                    component["release"],
                    "--namespace",
                    self.namespace,
                    "--ignore-not-found",
                    "--wait",
                    f"--timeout={int(self.context.timeout_seconds)}s",
                ]
                try:
                    self.command(operation)
                except RuntimeError:
                    time.sleep(0.5)
                    self.command(operation)
            from verifier.infra.authguard_certificates import AuthguardCertificates

            AuthguardCertificates.cleanup(self)
        for namespace in owned:
            self.command(
                self.kubectl()
                + [
                    "delete",
                    "namespace",
                    namespace,
                    "--wait=true",
                    f"--timeout={int(self.context.timeout_seconds)}s",
                ]
            )
