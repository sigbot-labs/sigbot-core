"""Scrape the real workload namespace, with a run-scoped E2E target label."""

import time

import yaml
from verifier.workflow_configuration.deployment import RuntimeDeployment
from verifier.workflow_configuration.runtime import RuntimeConfiguration


class PrometheusConfiguration:
    @staticmethod
    def prepare(context):
        runtime = RuntimeConfiguration(context)
        deployment = RuntimeDeployment(context, context.report_root / "runtime")
        jobs = [
            {
                "job_name": name,
                "static_configs": [
                    {
                        "targets": [
                            f"{PrometheusConfiguration.host(context, deployment, command)}:{runtime.management_port + index}"
                        ],
                        "labels": {"e2e_run_id": context.run_id},
                    }
                ],
            }
            for index, (name, command, _) in enumerate(runtime.services())
        ]
        path = context.root / ".runtime/prometheus.yaml"
        path.parent.mkdir(mode=0o700, exist_ok=True)
        path.write_text(
            yaml.safe_dump(
                {
                    "global": {"scrape_interval": "2s", "scrape_timeout": "1s"},
                    "scrape_configs": jobs,
                }
            )
        )
        path.chmod(0o644)
        return path

    @staticmethod
    def host(context, deployment, command):
        if context.deployer == "docker":
            return deployment.group + "-api"
        if command == "api":
            return (
                f"{deployment.group}-api.{deployment.kube.namespace}.svc.cluster.local"
            )
        return (
            f"{deployment.group}.{deployment.kube.tenant_namespace}.svc.cluster.local"
        )

    @classmethod
    def reload(cls, context):
        """Bind scrapes to this report's workloads when reusing middleware."""
        path = cls.prepare(context)
        deployer = context.controller()
        if context.deployer == "docker":
            deployer.command(
                deployer.prefix() + ["kill", "--signal", "HUP", "prometheus"]
            )
            return
        configuration = deployer.resource(
            "configmap", deployer.service_name("prometheus")
        )
        assert configuration["metadata"]["annotations"][
            "meta.helm.sh/release-name"
        ] == next(
            item["release"]
            for item in context.config["deployment"]["components"]
            if item["directory"] == "sigbot"
        )
        configuration["data"]["prometheus.yml"] = path.read_text()
        deployer.apply(configuration)
        deadline = time.monotonic() + context.timeout_seconds
        while time.monotonic() < deadline:
            mounted = deployer.exec(
                "deployment/" + deployer.service_name("prometheus"),
                ["cat", "/etc/config/prometheus.yml"],
            )
            if mounted == path.read_text():
                deployer.exec(
                    "deployment/" + deployer.service_name("prometheus"),
                    ["/bin/sh", "-c", "kill -HUP 1"],
                )
                return
            time.sleep(1)
        raise TimeoutError(
            "Prometheus did not mount the current workflow scrape targets"
        )
