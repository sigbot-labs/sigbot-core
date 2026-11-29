"""Real registry contracts and deployed Controller heartbeat evidence."""

import json
import os
import time

from util.process import E2EProcessHelper
from verifier.context import BaseVerifier
from verifier.workflow_configuration.client_checks import RedisFixture


class E2ES05DiscoveryVerifier(BaseVerifier):
    @staticmethod
    def deploy(context):
        """The checks own isolated fixtures or inspect the case deployment."""

    @staticmethod
    def init(context):
        """Registry namespaces are isolated by each actual Rust contract."""

    @classmethod
    def verify(cls, context):
        return {
            "redis-discovery": context.check("redis-discovery", cls.redis),
            "etcd-discovery": context.check("etcd-discovery", cls.etcd),
            "controller-replicas": context.check(
                "controller-replicas", cls.controllers
            ),
        }

    @staticmethod
    def redis(context):
        # Cluster redirects contain private node addresses. A loopback fixture
        # makes the real Rust client portable on VM engines and CI alike.
        fixture = RedisFixture(context, 3, image_key="REDIS_IMAGE")
        context.state["cleanup"].callback(fixture.cleanup)
        fixture.deploy()
        fixture.init()
        return E2EProcessHelper.execute(
            context,
            "sigbot-discovery",
            "providers_test",
            ["redis_discovery_membership_ownership_ttl_and_cleanup"],
            {
                "SIGBOT_TEST_DISCOVERY_REDIS_NODES": ",".join(
                    f"redis://127.0.0.1:{port}" for port in fixture.ports
                ),
                "SIGBOT_TEST_DISCOVERY_REDIS_PASSWORD": fixture.password,
            },
        )

    @staticmethod
    def etcd(context):
        return E2EProcessHelper.execute(
            context,
            "sigbot-discovery",
            "providers_test",
            ["etcd_discovery_membership_ownership_ttl_and_cleanup"],
            {
                "SIGBOT_TEST_DISCOVERY_ETCD_ENDPOINTS": context.endpoint("etcd"),
                "SIGBOT_TEST_DISCOVERY_ETCD_PASSWORD": os.environ["ETCD_ROOT_PASSWORD"],
            },
        )

    @staticmethod
    def controllers(context):
        deployer = context.controller()
        if context.deployer == "kubernetes":
            pods = deployer.resource("pods")["items"]
            etcd = [
                p["metadata"]["name"]
                for p in pods
                if p["metadata"].get("labels", {}).get("app.kubernetes.io/name")
                == "etcd"
            ]
            if len(etcd) != 1:
                raise AssertionError("expected the owned single-node case etcd")
            command = [
                "sh",
                "-ec",
                "export ETCDCTL_USER=root; "
                'if [ -n "${ETCD_ROOT_PASSWORD_FILE:-}" ]; then '
                'export ETCDCTL_PASSWORD="$(cat "$ETCD_ROOT_PASSWORD_FILE")"; '
                'else export ETCDCTL_PASSWORD="$ETCD_ROOT_PASSWORD"; fi; '
                "etcdctl --endpoints=http://127.0.0.1:2379 "
                'get "sigbot.discovery:{sigbot-controller}:instance:" --prefix --print-value-only',
            ]
            read = lambda: [
                json.loads(line)
                for line in deployer.exec(etcd[0], command).splitlines()
                if line.strip()
            ]
        else:
            command = deployer.prefix() + [
                "exec",
                "-T",
                "redis",
                "sh",
                "-ec",
                'export REDISCLI_AUTH="$REDIS_PASSWORD"; '
                'for id in $(redis-cli --raw -c ZRANGE "sigbot.discovery:{sigbot-controller}:members" 0 -1); do '
                'redis-cli --raw -c GET "sigbot.discovery:{sigbot-controller}:instance:$id"; done',
            ]
            read = lambda: [
                json.loads(line)["instance"]
                for line in deployer.command(command).splitlines()
                if line.strip()
            ]
        before = read()
        time.sleep(8)  # Beyond the case's six-second server lease TTL.
        after = read()
        for members in (before, after):
            ids = {member["instance_id"] for member in members}
            if len(ids) < 2 or len(ids) != len(members):
                raise AssertionError("two distinct live Controller leases required")
        evidence = {
            "provider": "Etcd" if context.deployer == "kubernetes" else "Redis",
            "before": before,
            "after_ttl": after,
            "elapsed_seconds": 8,
        }
        context.evidence("controller-leases.json", json.dumps(evidence, indent=2))
        return evidence
