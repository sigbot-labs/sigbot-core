"""Owned Redis infrastructure and real client compatibility acceptance."""

from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from util.docker import E2EDockerDeployer
from util.process import E2EProcessHelper
from verifier.context import BaseVerifier, VerificationContext


class RedisFixture:
    tests = [
        "test_set_and_get",
        "test_keys",
        "test_set_nx",
        "test_hset_and_hget",
        "test_hget_all",
        "test_hkeys",
        "test_hdel",
        "test_expire",
        "test_bit_operations",
        "test_del",
        "unauthenticated_client_is_rejected",
    ]

    def __init__(self, context, nodes, image_key="E2E_REDIS_IMAGE"):
        self.context = replace(context, scenario=f"rust-cache-{nodes}")
        self.nodes = nodes
        self.image_key = image_key
        self.engine = E2EDockerDeployer.Engine("MARKETPULSE_CACHE_COMMAND").arguments()
        self.password = secrets.token_urlsafe(32)
        self.owned = []
        self.deadline = time.monotonic() + context.timeout_seconds
        self.labels = {
            "io.sigbot.case": "marketpulse-autonomy-quantification",
            "io.sigbot.fixture": "redis",
            "io.sigbot.run_id": context.run_id,
        }
        self.kube = None
        self.network = None
        self.log = self.context.evidence("fixture.log", "")

    def command(self, arguments, *, cleanup=False):
        if self.kube:
            if arguments[0] != "exec":
                raise RuntimeError("unsupported Kubernetes Redis fixture operation")
            return self.kube.exec(
                self.pod, arguments[2:], container=arguments[1]
            ).strip()
        result = subprocess.run(
            self.engine + arguments,
            text=True,
            capture_output=True,
            timeout=30 if cleanup else max(1, self.deadline - time.monotonic()),
        )
        with self.log.open("a") as stream:
            stream.write(
                (result.stdout + result.stderr).replace(self.password, "[REDACTED]")
            )
        if result.returncode:
            raise RuntimeError(
                f"owned Redis fixture command failed; inspect {self.log}"
            )
        return result.stdout.strip()

    def cleanup(self):
        if self.kube:
            data = self.kube.command(
                self.kube.kubectl()
                + [
                    "-n",
                    self.kube.namespace,
                    "get",
                    "pod",
                    self.pod,
                    "--ignore-not-found",
                    "-o",
                    "json",
                ]
            )
            if (
                data
                and json.loads(data)["metadata"]["labels"].get("sigbot.io/run-id")
                != self.context.run_id
            ):
                raise RuntimeError("Redis fixture ownership changed")
            for kind in ("pod", "service", "secret"):
                self.kube.delete(kind, self.pod)
            if hasattr(self, "directory"):
                self.directory.cleanup()
            return
        for identifier in reversed(self.owned):
            labels = json.loads(
                self.command(
                    ["inspect", "--format", "{{json .Config.Labels}}", identifier],
                    cleanup=True,
                )
            )
            if any(labels.get(key) != value for key, value in self.labels.items()):
                raise RuntimeError(
                    "refusing to remove a Redis container whose ownership changed"
                )
            self.command(["logs", "--tail", "100", identifier], cleanup=True)
            self.command(["rm", "--force", "--volumes", identifier], cleanup=True)
        self.owned.clear()
        if self.network:
            labels = json.loads(
                self.command(
                    [
                        "network",
                        "inspect",
                        "--format",
                        "{{json .Labels}}",
                        self.network,
                    ],
                    cleanup=True,
                )
            )
            if any(labels.get(key) != value for key, value in self.labels.items()):
                raise RuntimeError("Redis fixture network ownership changed")
            self.command(["network", "rm", self.network], cleanup=True)
            self.network = None
        if hasattr(self, "directory"):
            self.directory.cleanup()

    def deploy(self):
        from util.images import E2EImagesDefinitions

        self.image = os.environ[self.image_key]
        E2EImagesDefinitions.ensure_local(E2EProcessHelper(self.context), [self.image])
        self.ports = (
            [16400] if self.nodes == 1 else [16401 + i for i in range(self.nodes)]
        )
        if self.context.deployer == "kubernetes":
            self.ports = [port + 10000 for port in self.ports]
            self.deploy_kubernetes()
            return
        # VM engines mount the workspace; host temporary directories may differ.
        (self.context.root / ".runtime").mkdir(mode=0o700, exist_ok=True)
        self.directory = tempfile.TemporaryDirectory(
            prefix="sigbot-redis-", dir=self.context.root / ".runtime"
        )
        credentials = Path(self.directory.name) / "client.env"
        credentials.write_text(f"REDISCLI_AUTH={self.password}\n")
        credentials.chmod(0o600)
        self.network = f"sigbot-redis-{self.context.run_id}-{self.context.round_number}-{self.nodes}"
        network_arguments = ["network", "create"]
        for key, value in self.labels.items():
            network_arguments += ["--label", f"{key}={value}"]
        self.command(network_arguments + [self.network])
        for index, port in enumerate(self.ports):
            config = Path(self.directory.name) / f"redis-{index}.conf"
            contents = [
                f"port {port}",
                "bind 0.0.0.0",
                f"requirepass {self.password}",
                'save ""',
                "appendonly no",
                "maxmemory 64mb",
                "maxmemory-policy allkeys-lru",
            ]
            if self.nodes > 1:
                contents += [
                    "cluster-enabled yes",
                    "cluster-config-file /tmp/nodes.conf",
                    "cluster-announce-ip 127.0.0.1",
                    "cluster-node-timeout 5000",
                ]
            config.write_text("\n".join(contents) + "\n")
            config.chmod(
                0o644
            )  # Parent directory is private; the container's unprivileged UID must read the mount.
            arguments = [
                "run",
                "--detach",
                "--platform",
                "linux/amd64",
                "--pull=never",
                "--name",
                f"sigbot-redis-{self.context.run_id}-{self.context.round_number}-{self.nodes}-{index}",
                "--network",
                "container:" + self.owned[0] if self.owned else self.network,
                "--memory",
                "128m",
                "--cpus",
                "0.5",
                "--pids-limit",
                "64",
                "--user",
                "1000:1000",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--tmpfs",
                "/tmp:rw,size=16m",
                "--env-file",
                str(credentials),
                "--mount",
                f"type=bind,source={config},target=/etc/redis/fixture.conf,readonly",
                "--entrypoint",
                "redis-server",
            ]
            for key, value in self.labels.items():
                arguments += ["--label", f"{key}={value}"]
            if not self.owned:
                for published in self.ports:
                    arguments += ["--publish", f"127.0.0.1:{published}:{published}"]
            self.owned.append(
                self.command(arguments + [self.image, "/etc/redis/fixture.conf"])
            )
            while True:
                state = json.loads(
                    self.command(
                        ["inspect", "--format", "{{json .State}}", self.owned[-1]]
                    )
                )
                if state.get("Status") in {"exited", "dead"}:
                    self.command(["logs", "--tail", "80", self.owned[-1]], cleanup=True)
                    raise AssertionError(
                        f"owned Redis fixture exited ({state.get('ExitCode')}); inspect {self.log.name}"
                    )
                try:
                    pong = self.command(
                        ["exec", self.owned[-1], "redis-cli", "-p", str(port), "ping"]
                    )
                    if pong != "PONG":
                        raise RuntimeError("Redis has not answered PING")
                    with socket.create_connection(("127.0.0.1", port), timeout=1):
                        break
                except (OSError, RuntimeError):
                    if time.monotonic() >= self.deadline:
                        raise TimeoutError("owned Redis fixture did not listen")
                    time.sleep(0.1)

    def deploy_kubernetes(self):
        from util.kubernetes import E2EKubernetesDeployer

        self.kube = E2EKubernetesDeployer(self.context)
        self.pod = (
            f"redis-{self.context.run_id}-{self.context.round_number}-{self.nodes}"
        )
        labels = {
            "sigbot.io/run-id": self.context.run_id,
            "sigbot.io/fixture": self.pod,
        }
        configs = {}
        containers = []
        for index, port in enumerate(self.ports):
            name = "redis-" + str(index)
            contents = [
                f"port {port}",
                "bind 127.0.0.1",
                f"requirepass {self.password}",
                'save ""',
                "appendonly no",
                "maxmemory 64mb",
            ]
            if self.nodes > 1:
                contents += [
                    "cluster-enabled yes",
                    f"cluster-config-file /tmp/nodes-{port}.conf",
                    "cluster-announce-ip 127.0.0.1",
                    "cluster-node-timeout 5000",
                ]
            configs[name + ".conf"] = "\n".join(contents) + "\n"
            containers.append(
                {
                    "name": name,
                    "image": self.image,
                    "imagePullPolicy": "IfNotPresent",
                    "command": ["redis-server", "/etc/redis/" + name + ".conf"],
                    "env": [
                        {
                            "name": "REDISCLI_AUTH",
                            "valueFrom": {
                                "secretKeyRef": {"name": self.pod, "key": "password"}
                            },
                        }
                    ],
                    "volumeMounts": [
                        {
                            "name": "configuration",
                            "mountPath": "/etc/redis",
                            "readOnly": True,
                        },
                        {"name": "data", "mountPath": "/tmp"},
                    ],
                    "resources": {
                        "limits": {"cpu": "500m", "memory": "128Mi"},
                        "requests": {"cpu": "25m", "memory": "32Mi"},
                    },
                    "readinessProbe": {
                        "exec": {"command": ["redis-cli", "-p", str(port), "ping"]},
                        "periodSeconds": 1,
                    },
                }
            )
        self.kube.apply(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "metadata": {
                    "name": self.pod,
                    "namespace": self.kube.namespace,
                    "labels": labels,
                },
                "stringData": {**configs, "password": self.password},
            }
        )
        self.kube.apply(
            {
                "apiVersion": "v1",
                "kind": "Pod",
                "metadata": {
                    "name": self.pod,
                    "namespace": self.kube.namespace,
                    "labels": labels,
                },
                "spec": {
                    "restartPolicy": "Never",
                    "automountServiceAccountToken": False,
                    "securityContext": {"runAsUser": 1000, "fsGroup": 1000},
                    "containers": containers,
                    "volumes": [
                        {"name": "configuration", "secret": {"secretName": self.pod}},
                        {"name": "data", "emptyDir": {}},
                    ],
                },
            }
        )
        self.kube.apply(
            {
                "apiVersion": "v1",
                "kind": "Service",
                "metadata": {
                    "name": self.pod,
                    "namespace": self.kube.namespace,
                    "labels": labels,
                },
                "spec": {
                    "selector": labels,
                    "ports": [
                        {"name": "node" + str(index), "port": port, "targetPort": port}
                        for index, port in enumerate(self.ports)
                    ],
                },
            }
        )
        self.owned = [container["name"] for container in containers]
        self.kube.command(
            self.kube.kubectl()
            + [
                "-n",
                self.kube.namespace,
                "wait",
                "--for=condition=Ready",
                "pod/" + self.pod,
                f"--timeout={int(self.context.timeout_seconds)}s",
            ]
        )
        for port in self.ports:
            self.kube.port_forward(
                self.pod,
                port,
                port,
                self.context.root / ".runtime/kube-forwards.json",
                restart=True,
            )

    def init(self):
        if self.nodes > 1:
            self.command(
                [
                    "exec",
                    self.owned[0],
                    "redis-cli",
                    "--cluster",
                    "create",
                    *[f"127.0.0.1:{port}" for port in self.ports],
                    "--cluster-replicas",
                    "0",
                    "--cluster-yes",
                ]
            )
            while "cluster_state:ok" not in self.command(
                [
                    "exec",
                    self.owned[0],
                    "redis-cli",
                    "-p",
                    str(self.ports[0]),
                    "cluster",
                    "info",
                ]
            ):
                if time.monotonic() >= self.deadline:
                    raise TimeoutError("Redis cluster did not become ready")
                time.sleep(0.2)

    def verify(self):
        urls = [f"redis://:{self.password}@127.0.0.1:{port}" for port in self.ports]
        result = E2EProcessHelper.execute(
            self.context,
            "sigbot-core",
            "integration",
            self.tests,
            {
                "MARKETPULSE_REDIS_URL": ",".join(urls),
                "IT_REDIS_NODES": ",".join(urls),
                "IT_REDIS_PASSWORD": self.password,
            },
        )
        result.update(
            nodes=self.nodes,
            image=self.image,
            authenticated=True,
            boundary="real Redis; owned disposable containers; loopback-only",
        )
        result["cleanup_complete"] = True
        return result


class E2ES05ClientVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        fixtures = {
            "single": RedisFixture(context, 1),
            "cluster": RedisFixture(context, 3),
        }
        context.state["fixtures"] = fixtures
        for fixture in fixtures.values():
            context.state["cleanup"].callback(fixture.cleanup)
            fixture.deploy()

    @staticmethod
    def init(context: VerificationContext):
        for fixture in context.state["fixtures"].values():
            fixture.init()

    @staticmethod
    def verify(context: VerificationContext):
        return {
            name: fixture.verify()
            for name, fixture in context.state["fixtures"].items()
        }
