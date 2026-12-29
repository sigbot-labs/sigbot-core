"""Cold restart verification for official-image Redis Cluster in both backends."""

import ipaddress
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from util.docker import E2EDockerDeployer
from util.process import E2EProcessHelper


class RedisRecovery:
    @classmethod
    def verify(cls, context):
        if context.deployer == "kubernetes":
            production = E2EProcessHelper.execute(
                context,
                "sigbot-controller",
                "redis_recovery",
                ["official_redis_middleware_survives_cluster_wide_address_changes"],
                {
                    "MARKETPULSE_WORKER_CONFIG_PATH": os.environ[
                        "MARKETPULSE_WORKER_CONFIG_PATH"
                    ],
                    "MARKETPULSE_WORKER_NAMESPACE": os.environ[
                        "MARKETPULSE_WORKER_NAMESPACE"
                    ],
                    "MARKETPULSE_REDIS_PASSWORD": os.environ[
                        "MARKETPULSE_REDIS_PASSWORD"
                    ],
                    "MARKETPULSE_REDIS_IMAGE": os.environ["REDIS_IMAGE"],
                },
            )
            platform = PlatformRedisRecovery(context).verify()
            return {"controller": production, "platform": platform}
        return cls(context).docker()

    def __init__(self, context):
        self.context = context
        self.engine = E2EDockerDeployer.Engine().arguments()
        self.project = "sigbot-redis-recovery-" + context.run_id.replace("-", "")[-12:]
        self.services = [f"redis-{i}" for i in range(6)]
        self.environment = {
            **os.environ,
            "COMPOSE_PROFILES": "redis-cluster",
            "SIGBOT_ENV_FILE": str(context.root / ".runtime/platform.env"),
        }
        self.deadline = time.monotonic() + context.timeout_seconds
        self.output = ""

    def run(self, arguments, *, cleanup=False):
        result = subprocess.run(
            self.engine + arguments,
            cwd=self.context.root,
            env=self.environment,
            capture_output=True,
            text=True,
            timeout=60 if cleanup else max(1, self.deadline - time.monotonic()),
        )
        self.output += result.stdout + result.stderr
        self.context.evidence("redis-cluster-recovery.log", self.output)
        if result.returncode:
            raise RuntimeError(
                "owned Redis recovery operation failed; inspect redis-cluster-recovery.log"
            )
        return result.stdout.strip()

    def cli(self, container, *arguments):
        return self.run(["exec", container, "redis-cli", "--raw", "-c", *arguments])

    def ready(self, ids, *command, expected):
        while time.monotonic() < self.deadline:
            states = self.run(["inspect", "--format", "{{.Id}} {{json .State}}", *ids])
            for entry in states.splitlines():
                cid, state_json = entry.split(maxsplit=1)
                state = json.loads(state_json)
                if state.get("Status") in {"exited", "dead"}:
                    self.run(["logs", "--tail", "80", cid], cleanup=True)
                    raise AssertionError(
                        f"owned Redis recovery node exited ({state.get('ExitCode')}); inspect redis-cluster-recovery.log"
                    )
            try:
                if all(expected in self.cli(cid, *command) for cid in ids):
                    return
            except (RuntimeError, subprocess.TimeoutExpired):
                pass
            time.sleep(1)
        raise TimeoutError(f"official Redis nodes did not report {expected}")

    def docker(self):
        # Keep the formal six-node fixture and let Redis CLI form the isolated cluster.
        formal = self.context.root.parents[1] / "deploy/docker/docker-compose.yaml"
        with tempfile.TemporaryDirectory(
            prefix="redis-recovery-", dir=self.context.root / ".runtime"
        ) as directory:
            override = Path(directory) / "compose.yaml"
            lines = ["services:"]
            for name in self.services:
                lines += [
                    f"  {name}:",
                    "    networks: !override [default]",
                    "    mem_limit: 64m",
                    "    healthcheck: {disable: true}",
                    "    labels:",
                    f"      io.sigbot.run_id: {self.context.run_id}",
                ]
                if name == self.services[0]:
                    lines += ["    environment:", "      REDIS_CLUSTER_CREATOR: 'no'"]
            lines += ["networks:", "  worker:", f"    name: {self.project}-unused"]
            override.write_text("\n".join(lines) + "\n")
            prefix = [
                "compose",
                "--project-name",
                self.project,
                "-f",
                str(formal),
                "-f",
                str(override),
            ]
            ids = []
            try:
                self.run(
                    prefix
                    + [
                        "--profile",
                        "redis-cluster",
                        "up",
                        "-d",
                        "--pull",
                        "never",
                        *self.services,
                    ]
                )
                ids = [self.run(prefix + ["ps", "-q", name]) for name in self.services]
                self.ready(ids, "PING", expected="PONG")
                self.run(
                    [
                        "exec",
                        ids[0],
                        "redis-cli",
                        "--cluster",
                        "create",
                        *(f"{name}:6379" for name in self.services),
                        "--cluster-replicas",
                        "1",
                        "--cluster-yes",
                    ]
                )
                self.ready(ids, "CLUSTER", "INFO", expected="cluster_state:ok")
                before = []
                network = self.project + "_default"
                for cid in ids:
                    doc = json.loads(self.run(["inspect", cid]))[0]
                    assert (
                        doc["Config"]["Labels"]["io.sigbot.run_id"]
                        == self.context.run_id
                    )
                    assert (
                        doc["Config"]["Labels"]["com.docker.compose.project"]
                        == self.project
                    )
                    before.append(
                        {
                            "id": self.cli(cid, "CLUSTER", "MYID"),
                            "ip": doc["NetworkSettings"]["Networks"][network][
                                "IPAddress"
                            ],
                        }
                    )
                key = "sigbot:e2e:redis:" + self.context.run_id
                assert self.cli(ids[0], "SET", key, "retained") == "OK"
                for cid in ids:
                    assert self.cli(cid, "SAVE") == "OK"
                self.run(["stop", *ids])
                config = json.loads(self.run(["network", "inspect", network]))[0]
                subnet = next(
                    ipaddress.ip_network(x["Subnet"])
                    for x in config["IPAM"]["Config"]
                    if ":" not in x["Subnet"]
                )
                for cid in ids:
                    self.run(["network", "disconnect", network, cid])
                # Docker requires an explicitly configured subnet for static IPs.
                # Recreate only this now-empty fixture network, retaining the
                # engine-selected subnet and Compose ownership for cleanup.
                self.run(["network", "rm", network])
                self.run(
                    [
                        "network",
                        "create",
                        "--subnet",
                        str(subnet),
                        "--label",
                        f"com.docker.compose.project={self.project}",
                        "--label",
                        "com.docker.compose.network=default",
                        network,
                    ]
                )
                for index, cid in enumerate(ids):
                    address = str(subnet.network_address + 50 + index)
                    self.run(
                        [
                            "network",
                            "connect",
                            "--ip",
                            address,
                            "--alias",
                            self.services[index],
                            network,
                            cid,
                        ]
                    )
                self.run(["start", *ids])
                self.ready(ids, "CLUSTER", "INFO", expected="cluster_state:ok")
                after = []
                for index, cid in enumerate(ids):
                    doc = json.loads(self.run(["inspect", cid]))[0]
                    address = doc["NetworkSettings"]["Networks"][network]["IPAddress"]
                    assert (
                        address != before[index]["ip"]
                    ), "cold restart must change every node address"
                    assert (
                        self.cli(cid, "CLUSTER", "MYID") == before[index]["id"]
                    ), "node identity was reset"
                    after.append(address)
                assert (
                    self.cli(ids[0], "GET", key) == "retained"
                ), "cluster lost persisted data"
                return {
                    "nodes": 6,
                    "complete_stop": True,
                    "old_addresses": [x["ip"] for x in before],
                    "new_addresses": after,
                    "node_ids_preserved": True,
                    "data_preserved": True,
                }
            finally:
                try:
                    for cid in ids:
                        self.run(["logs", "--tail", "30", cid], cleanup=True)
                finally:
                    self.run(
                        prefix + ["down", "--volumes", "--remove-orphans"], cleanup=True
                    )


class PlatformRedisRecovery:
    """The upstream chart must recover its retained topology, not just answer PING."""

    def __init__(self, context):
        self.context = context
        self.deployer = context.controller()
        self.name = self.deployer.service_name("redis")
        self.resource = self.deployer.resource("statefulset", self.name)
        assert (
            self.resource["metadata"]["annotations"]["meta.helm.sh/release-name"]
            == "sigbot"
        )
        self.container = self.resource["spec"]["template"]["spec"]["containers"][0][
            "name"
        ]
        self.uid = self.resource["metadata"]["uid"]
        self.replicas = self.resource["spec"]["replicas"]
        self.selector = ",".join(
            f"{key}={value}"
            for key, value in self.resource["spec"]["selector"]["matchLabels"].items()
        )
        self.deadline = time.monotonic() + context.timeout_seconds

    def pods(self):
        return json.loads(
            self.deployer.command(
                self.deployer.kubectl()
                + [
                    "-n",
                    self.deployer.namespace,
                    "get",
                    "pods",
                    "-l",
                    self.selector,
                    "-o",
                    "json",
                ]
            )
        )["items"]

    def cli(self, pod, *arguments):
        return self.deployer.exec(
            pod, ["redis-cli", "--raw", "-c", *arguments], container=self.container
        ).strip()

    def scale(self, count):
        patch = [
            {"op": "test", "path": "/metadata/uid", "value": self.uid},
            {"op": "replace", "path": "/spec/replicas", "value": count},
        ]
        self.deployer.command(
            self.deployer.kubectl()
            + [
                "-n",
                self.deployer.namespace,
                "patch",
                "statefulset",
                self.name,
                "--type=json",
                "-p",
                json.dumps(patch),
            ]
        )

    def healthy(self):
        while time.monotonic() < self.deadline:
            pods = self.pods()
            try:
                if len(pods) == self.replicas and all(
                    "cluster_state:ok"
                    in self.cli(p["metadata"]["name"], "CLUSTER", "INFO")
                    for p in pods
                ):
                    return pods
            except RuntimeError:
                pass
            time.sleep(1)
        raise TimeoutError(
            "upstream Redis cluster failed to recover after complete stop"
        )

    def verify(self):
        pods = self.healthy()
        before = {
            p["metadata"]["name"]: {
                "id": self.cli(p["metadata"]["name"], "CLUSTER", "MYID"),
                "ip": p["status"]["podIP"],
            }
            for p in pods
        }
        key = "sigbot:e2e:platform-redis:" + self.context.run_id
        assert self.cli(pods[0]["metadata"]["name"], "SET", key, "retained") == "OK"
        for p in pods:
            assert self.cli(p["metadata"]["name"], "SAVE") == "OK"
        try:
            self.scale(0)
            while self.pods():
                if time.monotonic() >= self.deadline:
                    raise TimeoutError("upstream Redis cluster did not fully stop")
                time.sleep(1)
            self.scale(self.replicas)
            restored = self.healthy()
            changed = []
            for pod in restored:
                name = pod["metadata"]["name"]
                assert (
                    self.cli(name, "CLUSTER", "MYID") == before[name]["id"]
                ), "upstream chart reset node identity"
                if pod["status"]["podIP"] != before[name]["ip"]:
                    changed.append(name)
            assert changed, "cold restart must change pod addresses"
            assert (
                self.cli(restored[0]["metadata"]["name"], "GET", key) == "retained"
            ), "upstream chart lost data"
            return {
                "nodes": self.replicas,
                "complete_stop": True,
                "changed_addresses": changed,
                "node_ids_preserved": True,
                "data_preserved": True,
            }
        finally:
            self.scale(self.replicas)


from verifier.context import BaseVerifier, VerificationContext


class E2ES61RedisClusterVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        if context.deployer == "kubernetes" and not os.environ.get(
            "MARKETPULSE_WORKER_CONFIG_PATH"
        ):
            from verifier.workflow_configuration.workers import KubernetesWorkers

            KubernetesWorkers(context).deploy()

    @staticmethod
    def init(context: VerificationContext):
        """The owning deployment already initializes the independent Redis topology."""

    @staticmethod
    def verify(context: VerificationContext):
        return RedisRecovery.verify(context)
