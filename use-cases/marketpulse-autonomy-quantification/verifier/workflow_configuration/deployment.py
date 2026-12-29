"""Own one workflow's official-image containers and shared network namespace."""

import hashlib
import json
import os
import shlex
import time
from pathlib import Path

import yaml
from util.docker import E2EDockerDeployer
from util.kubernetes import E2EKubernetesDeployer
from verifier.context import VerificationContext


class RuntimeDeployment:
    owner = "sigbot-marketpulse-runtime"

    def __init__(self, context, directory):
        self.context, self.directory = context, Path(directory)
        self.group = (
            "mp-" + hashlib.sha256(str(self.directory).encode()).hexdigest()[:16]
        )
        self.docker = E2EDockerDeployer(context)
        self.kube = E2EKubernetesDeployer(context)
        self.compose = self.directory / "docker-compose.yaml"
        self.data_directory = self.directory / "data"

    @classmethod
    def restore(cls, record):
        context = VerificationContext(
            Path(record["root"]),
            Path(record["directory"]).parent,
            record["run_id"],
            "runtime",
            1,
            record.get("timeout_seconds", 60),
            record["backend"],
            record["case_config"],
            True,
        )
        return cls(context, record["directory"])

    def labels(self):
        return {
            "app.kubernetes.io/part-of": self.owner,
            "sigbot.io/run-id": self.context.run_id,
            "sigbot.io/runtime": self.group,
        }

    def record(self, spec, **identity):
        return {
            "name": spec["name"],
            "module": spec["command"],
            "backend": self.context.deployer,
            "root": str(self.context.root),
            "directory": str(self.directory),
            "case_config": self.context.config,
            "run_id": self.context.run_id,
            "image": os.environ["SIGBOT_IMAGE"],
            "otel_sampler": "always_on",
            "management_port": spec["management_port"],
            "timeout_seconds": self.context.timeout_seconds,
            "log": str(self.directory / (spec["name"] + ".log")),
            **identity,
        }

    def prepare(self, specs):
        if self.context.deployer == "docker":
            return self.prepare_docker(specs)
        return self.prepare_kubernetes(specs)

    def prepare_docker(self, specs):
        self.data_directory.mkdir(mode=0o700, exist_ok=True)
        user = os.getuid() if hasattr(os, "getuid") else 1000
        if user == 0:
            user = 1000
            os.chown(self.data_directory, user, user)
            for spec in specs:
                (self.directory / (spec["name"] + ".yaml")).chmod(0o644)
        services = {}
        for spec in specs:
            name = spec["name"]
            spec["environment"]["SSL_CERT_FILE"] = "/etc/sigbot/market-ca.crt"
            env_file = self.directory / (name + ".env")
            with env_file.open("w") as stream:
                os.chmod(env_file, 0o600)
                stream.write(
                    "\n".join(
                        f"{key}={json.dumps(value)}"
                        for key, value in spec["environment"].items()
                    )
                    + "\n"
                )
            services[name] = {
                "extends": {
                    "file": str(
                        self.context.root / "deploy/sigbot/docker-compose.yaml"
                    ),
                    "service": "sigbot-runtime",
                },
                "image": os.environ["SIGBOT_IMAGE"],
                "platform": "linux/amd64",
                "profiles": [],
                "command": [
                    spec["command"],
                    "--config",
                    str(self.directory / (name + ".yaml")),
                ],
                "env_file": [str(env_file)],
                "labels": self.labels(),
                "user": str(user),
                "volumes": [
                    f"{self.data_directory}:{self.data_directory}",
                    f"{self.directory / (name + '.yaml')}:{self.directory / (name + '.yaml')}:ro",
                    f"{self.context.root / '.runtime/market-tls/ca.crt'}:/etc/sigbot/market-ca.crt:ro",
                ],
                "mem_limit": "512m",
                "cpus": "0.5",
                "pids_limit": 128,
            }
            for variable in (
                "AUTHGUARD__SDK__AUTHN__PRIVATE_KEY_FILE",
                "AUTHGUARD__SDK__AUTHN__TLS_CA_FILE",
            ):
                if variable in spec["environment"]:
                    source = spec["environment"][variable]
                    services[name]["volumes"].append(source + ":" + source + ":ro")
            if name == specs[0]["name"]:
                services[name]["networks"] = {"case": {"aliases": [self.group]}}
            else:
                services[name]["network_mode"] = "service:" + specs[0]["name"]
        document = {
            "services": services,
            "networks": {
                "case": {
                    "external": True,
                    "name": self.context.config["deployment"]["project"] + "_default",
                }
            },
        }
        self.compose.write_text(yaml.safe_dump(document, sort_keys=False))
        return {
            spec["name"]: self.record(
                spec, project=self.group, compose=str(self.compose)
            )
            for spec in specs
        }

    def prepare_kubernetes(self, specs):
        namespace = self.kube.tenant_namespace
        self.kube.ensure_namespace(namespace, self.kube.owner)
        for spec in specs:
            spec["environment"][
                "SIGBOT__SERVICES__PLATFORM__API__INTERNAL__NAMESPACE"
            ] = self.kube.namespace
        return self.prepare_kubernetes_group(specs, namespace, self.group)

    def gateway_address(self):
        services = self.kube.resource("services")["items"]
        return next(
            service["spec"]["clusterIP"]
            for service in services
            if service["metadata"]
            .get("labels", {})
            .get("gateway.envoyproxy.io/owning-gateway-name")
            == "sigbot-gateway"
        )

    def prepare_kubernetes_group(self, specs, namespace, group):
        labels = {**self.labels(), "sigbot.io/runtime-group": group}
        self.kube.apply(
            {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "metadata": {
                    "name": group,
                    "namespace": namespace,
                    "labels": labels,
                },
                "data": {
                    "market-ca.crt": (
                        self.context.root / ".runtime/market-tls/ca.crt"
                    ).read_text(),
                    **{
                        spec["name"]
                        + ".yaml": (
                            self.directory / (spec["name"] + ".yaml")
                        ).read_text()
                        for spec in specs
                    },
                },
            }
        )
        credentials = {}
        gateway_ca = None
        for spec in specs:
            variables = spec["environment"]
            if "AUTHGUARD__SDK__AUTHN__PRIVATE_KEY_FILE" in variables:
                credentials["workload.pem"] = Path(
                    variables["AUTHGUARD__SDK__AUTHN__PRIVATE_KEY_FILE"]
                ).read_text()
                gateway_ca = Path(
                    variables["AUTHGUARD__SDK__AUTHN__TLS_CA_FILE"]
                ).read_text()
                variables[
                    "AUTHGUARD__SDK__AUTHN__PRIVATE_KEY_FILE"
                ] = "/run/e2e/credentials/workload.pem"
                variables[
                    "AUTHGUARD__SDK__AUTHN__TLS_CA_FILE"
                ] = "/run/e2e/config/gateway-ca.crt"
        if gateway_ca:
            self.kube.command(
                self.kube.kubectl()
                + [
                    "-n",
                    namespace,
                    "patch",
                    "configmap",
                    group,
                    "--type=merge",
                    "-p",
                    json.dumps({"data": {"gateway-ca.crt": gateway_ca}}),
                ]
            )
        self.kube.apply(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "metadata": {
                    "name": group,
                    "namespace": namespace,
                    "labels": labels,
                },
                "type": "Opaque",
                "stringData": {
                    **credentials,
                    **{
                        spec["name"] + "__" + key: value
                        for spec in specs
                        for key, value in spec["environment"].items()
                    },
                },
            }
        )
        containers = []
        for spec in specs:
            name = spec["name"]
            script = f"until test -f /run/e2e/start-{name}; do sleep 0.2; done; exec sigbot {shlex.quote(spec['command'])} --config /run/e2e/config/{name}.yaml"
            containers.append(
                {
                    "name": name,
                    "image": os.environ["SIGBOT_IMAGE"],
                    "imagePullPolicy": "IfNotPresent",
                    "command": ["/usr/bin/tini", "-s", "--", "/bin/sh", "-c", script],
                    "env": [
                        {
                            "name": "SSL_CERT_FILE",
                            "value": "/run/e2e/config/market-ca.crt",
                        }
                    ]
                    + [
                        {
                            "name": key,
                            "valueFrom": {
                                "secretKeyRef": {
                                    "name": group,
                                    "key": name + "__" + key,
                                }
                            },
                        }
                        for key in spec["environment"]
                    ],
                    "volumeMounts": [
                        {"name": "control", "mountPath": "/run/e2e"},
                        {
                            "name": "configuration",
                            "mountPath": "/run/e2e/config",
                            "readOnly": True,
                        },
                        {"name": "data", "mountPath": str(self.data_directory)},
                        *(
                            [
                                {
                                    "name": "credentials",
                                    "mountPath": "/run/e2e/credentials",
                                    "readOnly": True,
                                }
                            ]
                            if spec["command"] == "datafeed"
                            else []
                        ),
                    ],
                    "securityContext": {
                        "runAsNonRoot": True,
                        "runAsUser": 1000,
                        "allowPrivilegeEscalation": False,
                        "capabilities": {"drop": ["ALL"]},
                    },
                    "resources": {
                        "requests": {"cpu": "25m", "memory": "48Mi"},
                        "limits": {"cpu": "500m", "memory": "512Mi"},
                    },
                    "readinessProbe": {
                        "tcpSocket": {"port": spec["management_port"]},
                        "periodSeconds": 2,
                    },
                }
            )
        self.kube.apply(
            {
                "apiVersion": "v1",
                "kind": "Pod",
                "metadata": {
                    "name": group,
                    "namespace": namespace,
                    "labels": labels,
                },
                "spec": {
                    "automountServiceAccountToken": False,
                    "securityContext": {"fsGroup": 1000},
                    "restartPolicy": "Always",
                    "hostAliases": [
                        {
                            "ip": self.gateway_address(),
                            "hostnames": [
                                self.context.config["deployment"]["authguard"]["domain"]
                            ],
                        }
                    ],
                    "containers": containers,
                    "volumes": [
                        {"name": "configuration", "configMap": {"name": group}},
                        {"name": "control", "emptyDir": {}},
                        {"name": "data", "emptyDir": {}},
                        *(
                            [
                                {
                                    "name": "credentials",
                                    "secret": {
                                        "secretName": group,
                                        "items": [
                                            {"key": key, "path": key}
                                            for key in credentials
                                        ],
                                    },
                                }
                            ]
                            if credentials
                            else []
                        ),
                    ],
                },
            }
        )
        self.kube.apply(
            {
                "apiVersion": "v1",
                "kind": "Service",
                "metadata": {
                    "name": group,
                    "namespace": namespace,
                    "labels": labels,
                },
                "spec": {
                    "selector": labels,
                    "ports": [
                        *[
                            {
                                "name": "mgmt" + str(index),
                                "port": spec["management_port"],
                                "targetPort": spec["management_port"],
                            }
                            for index, spec in enumerate(specs)
                        ],
                    ],
                },
            }
        )
        deadline = time.monotonic() + self.context.timeout_seconds
        while time.monotonic() < deadline:
            pod = self.kube.resource("pod", group, namespace=namespace)
            if pod.get("status", {}).get("phase") == "Running":
                return {
                    spec["name"]: self.record(
                        spec,
                        pod=group,
                        uid=pod["metadata"]["uid"],
                        namespace=namespace,
                    )
                    for spec in specs
                }
            time.sleep(0.5)
        raise TimeoutError("official-image workflow Pod did not start")

    def start(self, record):
        if record["backend"] == "docker":
            self.docker.command(
                self.docker.prefix(project=self.group, files=[self.compose])
                + [
                    "--profile",
                    "runtime",
                    "up",
                    "-d",
                    "--no-deps",
                    "--no-build",
                    "--pull",
                    "never",
                    record["name"],
                ]
            )
            identifier = self.docker.command(
                self.docker.prefix(project=self.group, files=[self.compose])
                + ["--profile", "runtime", "ps", "-q", record["name"]]
            ).strip()
            record["container"] = identifier
        else:
            self.kube.exec(
                record["pod"],
                ["touch", "/run/e2e/start-" + record["name"]],
                container=record["name"],
                namespace=record["namespace"],
            )

    @classmethod
    def inspect(cls, record):
        deployment = cls.restore(record)
        if record["backend"] == "docker":
            result = deployment.docker.command(
                deployment.docker.engine.arguments()
                + ["inspect", record.get("container", "missing")],
                allow_exit_codes=(0, 1),
            )
            documents = json.loads(result or "[]")
            if not documents:
                return False
            document = documents[0]
            if (
                any(
                    document["Config"].get("Labels", {}).get(key) != value
                    for key, value in deployment.labels().items()
                )
                or document["Config"].get("Image", record["image"]) != record["image"]
            ):
                raise RuntimeError("runtime container ownership changed")
            return document["State"]["Running"]
        result = deployment.kube.command(
            deployment.kube.kubectl()
            + [
                "-n",
                record["namespace"],
                "get",
                "pod",
                record["pod"],
                "--ignore-not-found",
                "-o",
                "json",
            ]
        )
        if not result.strip():
            return False
        pod = json.loads(result)
        if pod["metadata"]["uid"] != record["uid"] or any(
            pod["metadata"]["labels"].get(key) != value
            for key, value in deployment.labels().items()
        ):
            raise RuntimeError("runtime Pod identity changed")
        return any(
            item["name"] == record["name"] and item["state"].get("running")
            for item in pod.get("status", {}).get("containerStatuses", [])
        )

    @classmethod
    def execute(cls, record, arguments):
        deployment = cls.restore(record)
        if not cls.inspect(record):
            raise RuntimeError("runtime workload is not running")
        if record["backend"] == "docker":
            return deployment.docker.command(
                deployment.docker.engine.arguments()
                + ["exec", record["container"], *arguments]
            )
        return deployment.kube.exec(
            record["pod"],
            arguments,
            container=record["name"],
            namespace=record["namespace"],
        )

    @classmethod
    def logs(cls, record):
        cls.inspect(record)
        deployment = cls.restore(record)
        if record["backend"] == "docker":
            return deployment.docker.command(
                deployment.docker.engine.arguments()
                + ["logs", "--tail", "10000", record["container"]],
                include_stderr=True,
            )
        arguments = deployment.kube.kubectl()
        arguments += [
            "-n",
            record["namespace"],
            "logs",
            record["pod"],
            "-c",
            record["name"],
            "--tail=10000",
        ]
        current = deployment.kube.command(arguments)
        pod = deployment.kube.resource(
            "pod", record["pod"], namespace=record["namespace"]
        )
        restarted = any(
            item["name"] == record["name"] and item["restartCount"] > 0
            for item in pod.get("status", {}).get("containerStatuses", [])
        )
        if restarted:
            previous = deployment.kube.command(
                arguments + ["--previous"], allow_exit_codes=(0, 1)
            )
            return previous + "\n" + current
        return current

    @classmethod
    def fault(cls, record):
        deployment = cls.restore(record)
        if not cls.inspect(record):
            raise RuntimeError("cannot fault an absent or unrelated workload")
        if record["backend"] == "docker":
            deployment.docker.command(
                deployment.docker.engine.arguments()
                + ["kill", "--signal", "KILL", record["container"]]
            )
            deployment.docker.command(
                deployment.docker.engine.arguments() + ["start", record["container"]]
            )
        else:
            script = "import os,pathlib,signal; pids=[int(p.name) for p in pathlib.Path('/proc').iterdir() if p.name.isdigit() and p.name!='1' and (p/'comm').exists() and (p/'comm').read_text().strip()=='sigbot']; assert len(pids)==1,pids; os.kill(pids[0],signal.SIGKILL)"
            pod = deployment.kube.resource(
                "pod", record["pod"], namespace=record["namespace"]
            )
            previous = next(
                item["restartCount"]
                for item in pod["status"]["containerStatuses"]
                if item["name"] == record["name"]
            )
            deployment.kube.exec(
                record["pod"],
                ["python3", "-c", script],
                container=record["name"],
                namespace=record["namespace"],
                allow_exit_codes=(0, 137),
            )
            deadline = time.monotonic() + deployment.context.timeout_seconds
            while time.monotonic() < deadline:
                pod = deployment.kube.resource(
                    "pod", record["pod"], namespace=record["namespace"]
                )
                if pod["metadata"]["uid"] != record["uid"]:
                    raise RuntimeError("fault recovery replaced the workload Pod")
                if any(
                    item["name"] == record["name"]
                    and item["restartCount"] > previous
                    and item["state"].get("running")
                    for item in pod["status"].get("containerStatuses", [])
                ):
                    return
                time.sleep(0.5)
            raise TimeoutError("faulted component did not restart in its original Pod")

    @classmethod
    def stop(cls, records):
        if not records:
            return
        deployment = cls.restore(records[0])
        for record in reversed(records):
            cls.inspect(record)  # Fence ownership even for a stopped container.
            if record["backend"] == "docker" and record.get("container"):
                deployment.docker.command(
                    deployment.docker.engine.arguments()
                    + ["rm", "--force", record["container"]],
                    allow_exit_codes=(0, 1),
                )
        if records[0]["backend"] == "kubernetes":
            for namespace, pod in {
                (record["namespace"], record["pod"]) for record in records
            }:
                for kind in ("pod", "service", "secret", "configmap"):
                    deployment.kube.delete(kind, pod, namespace=namespace)

    def cleanup_partial(self):
        if self.context.deployer == "docker":
            identifiers = self.docker.command(
                self.docker.engine.arguments()
                + ["ps", "-aq", "--filter", "label=sigbot.io/runtime=" + self.group]
            ).splitlines()
            for identifier in identifiers:
                documents = json.loads(
                    self.docker.command(
                        self.docker.engine.arguments() + ["inspect", identifier]
                    )
                )
                assert all(
                    documents[0]["Config"].get("Labels", {}).get(key) == value
                    for key, value in self.labels().items()
                ), "partial workload ownership changed"
            if identifiers:
                self.docker.command(
                    self.docker.engine.arguments() + ["rm", "--force", *identifiers]
                )
        else:
            for namespace, group in [
                (self.kube.namespace, self.group + "-api"),
                (self.kube.tenant_namespace, self.group),
            ]:
                for kind in ("pod", "service", "secret", "configmap"):
                    result = self.kube.command(
                        self.kube.kubectl()
                        + [
                            "-n",
                            namespace,
                            "get",
                            kind,
                            group,
                            "--ignore-not-found",
                            "-o",
                            "json",
                        ]
                    )
                    if not result.strip():
                        continue
                    resource = json.loads(result)
                    assert all(
                        resource["metadata"].get("labels", {}).get(key) == value
                        for key, value in self.labels().items()
                    ), "partial resource ownership changed"
                    self.kube.delete(kind, group, namespace=namespace)
