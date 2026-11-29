"""Run the real workflow in official-image Docker containers or a Kubernetes Pod."""

from __future__ import annotations

import json
import os
import platform
from urllib.parse import urlsplit, urlunsplit
import time
from pathlib import Path

import psycopg
import yaml
from verifier.workflow_configuration.runtime_fixture import RuntimeApiFixture
from verifier.delivery_audit.archive import ArchiveStorage
from verifier.execution_settlement.funding import FundingFixture
from verifier.workflow_configuration.deployment import RuntimeDeployment
from verifier.workflow_configuration.runtime_configuration import RuntimeConfiguration


class ProductServices:
    def __init__(self, context):
        self.context = context
        self.configuration = RuntimeConfiguration(context)
        self.api = RuntimeApiFixture(self.configuration)
        self.repository = context.root.parents[1]
        self.manifest = context.report_root / "runtime/processes.json"
        self.deployment = RuntimeDeployment(context, self.manifest.parent)

    def seed(self):
        scope = self.context.config["scope"]
        if scope["env"] != "e2e":
            raise ValueError(
                "the supplied seed is restricted to the isolated e2e environment"
            )
        with psycopg.connect(
            self.context.secret("database_url_env"), connect_timeout=10
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT env,tenant_id::text,account_id::text,mode FROM ledger_info WHERE id=%s",
                    (self.configuration.wallet_id,),
                )
                existing = cursor.fetchone()
                if existing is not None and existing != (
                    "e2e",
                    scope["tenant_id"],
                    self.configuration.account_id,
                    self.configuration.mode,
                ):
                    raise RuntimeError(
                        "seed wallet ID belongs to another environment; use a dedicated case database"
                    )
                cursor.execute(
                    "SELECT env,tenant_id::text FROM workflow_info WHERE id=%s",
                    (self.configuration.workflow_id,),
                )
                existing = cursor.fetchone()
                if existing is not None and existing != ("e2e", scope["tenant_id"]):
                    raise RuntimeError(
                        "seed workflow ID belongs to another environment; use a dedicated case database"
                    )
                cursor.execute(
                    (
                        self.context.root / "deploy/sigbot/config/init_01.dml.sql"
                    ).read_text()
                )
                cursor.execute(
                    "INSERT INTO wf_run(run_id,workflow_id,env,tenant_id,state,params) VALUES(%s,%s,%s,%s,'running',%s) ON CONFLICT DO NOTHING",
                    (
                        self.configuration.run_id,
                        self.configuration.workflow_id,
                        scope["env"],
                        scope["tenant_id"],
                        json.dumps(self.api.snapshot()),
                    ),
                )
                cursor.execute(
                    "SELECT workflow_id::text,env,tenant_id::text FROM wf_run WHERE run_id=%s",
                    (self.configuration.run_id,),
                )
                if cursor.fetchone() != (
                    self.configuration.workflow_id,
                    scope["env"],
                    scope["tenant_id"],
                ):
                    raise RuntimeError(
                        "run_id already belongs to a different Workflow scope"
                    )
                cursor.execute(
                    "UPDATE wf_run SET state='failed',ended_at=now() WHERE env=%s AND tenant_id=%s AND workflow_id=%s AND run_id<>%s AND state IN ('queued','running')",
                    (
                        scope["env"],
                        scope["tenant_id"],
                        self.configuration.workflow_id,
                        self.configuration.run_id,
                    ),
                )

    def environment(self, index, command):
        internal = self.configuration.context.config["deployment"]["internal"]
        connection = psycopg.conninfo.conninfo_to_dict(
            self.context.secret("database_url_env")
        )
        variables = {
            "SIGBOT__STORAGE__PROVIDER": "Postgres",
            "SIGBOT__STORAGE__POSTGRES__HOST": internal["postgres_host"],
            "SIGBOT__STORAGE__POSTGRES__PORT": "5432",
            "SIGBOT__STORAGE__POSTGRES__DATABASE": connection["dbname"],
            "SIGBOT__STORAGE__POSTGRES__USERNAME": connection["user"],
            "SIGBOT__STORAGE__POSTGRES__PASSWORD": connection["password"],
            "SIGBOT__STORAGE__POSTGRES__MIN_CONNECTIONS": "1",
            "SIGBOT__STORAGE__POSTGRES__MAX_CONNECTIONS": "3",
            "SIGBOT__CACHE__PROVIDER": "Memory",
            "SIGBOT__MGMT__HOST": "0.0.0.0",
            "SIGBOT__MGMT__PORT": str(self.configuration.management_port + index),
            "SIGBOT__MGMT__OTEL__ENABLED": "true",
            "SIGBOT__MGMT__OTEL__ENDPOINT": internal["otlp_endpoint"],
            "OTEL_TRACES_SAMPLER": "always_on",
            "OTEL_TRACES_SAMPLER_ARG": "1.0",
            "SIGBOT__MGMT__TOKIO_CONSOLE__ENABLED": "false",
            "SIGBOT__LOGGING__LEVEL": "INFO",
            "SIGBOT__LOGGING__MODE": "JSON",
            "SIGBOT_CFG_VERBOSE": "false",
            "SIGBOT__AUTHGUARD__SERVICE_TENANT_ID": self.configuration.scope[
                "tenant_id"
            ],
            "SIGBOT__AUTHGUARD__SERVICE_ENV": self.configuration.scope["env"],
            "SIGBOT__AUTHGUARD__SERVICE_PRINCIPAL_ID": "marketpulse-e2e-runtime",
            "SIGBOT__SECRETS__VALUES__MARKETPULSE_API_TOKEN": self.context.secret(
                "token_env"
            ),
            "SIGBOT__SECRETS__VALUES__MINIO_ACCESS_KEY": self.context.secret(
                self.context.config["log_archive"]["access_key_env"]
            ),
            "SIGBOT__SECRETS__VALUES__MINIO_SECRET_KEY": self.context.secret(
                self.context.config["log_archive"]["secret_key_env"]
            ),
            "SIGBOT__SECRETS__VALUES__MQTT_PASSWORD": os.environ[
                self.context.config["mqtt"]["password_env"]
            ],
            **self.api.environment(command),
        }
        for key in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY"):
            if os.environ.get(key):
                value = os.environ[key]
                if key in {"HTTP_PROXY", "HTTPS_PROXY"} and platform.system() in {
                    "Darwin",
                    "Windows",
                }:
                    proxy = urlsplit(value)
                    if proxy.hostname in {"127.0.0.1", "localhost"}:
                        value = urlunsplit(
                            proxy._replace(
                                netloc=proxy.netloc.replace(
                                    proxy.hostname, "host.docker.internal"
                                )
                            )
                        )
                variables[key] = value
        hosts = [
            "mock-market-api",
            "mock-policy-api",
            "localhost",
            "127.0.0.1",
            "postgres",
            "sigbot-postgres",
            "redis",
            "sigbot-redis",
            "sigbot-emqx",
            "sigbot-minio",
            "sigbot-jaeger",
            "sigbot-prometheus",
            "emqx",
            "minio",
            "kafka",
            "jaeger",
            "mock-twitter-api",
            "mock-truthsocial-api",
            "mock-openai-api",
            ".svc",
            ".cluster.local",
        ]
        variables["NO_PROXY"] = ",".join(
            filter(None, [variables.get("NO_PROXY", ""), *hosts])
        )
        return variables

    def specifications(self):
        specs = []
        self.api = RuntimeApiFixture(self.configuration)
        for index, (name, command, argument) in enumerate(
            self.configuration.services()
        ):
            configuration = yaml.safe_load(
                (self.context.root / "deploy/sigbot/config/sigbot.yaml").read_text()
            )
            messager = argument.pop("messager_config")
            messager["provider"] = "MQTT"
            if command == "datafeed":
                component = argument.pop("datafeed_config")
                component["providers"] = argument.pop("providers", [])
            else:
                component = argument
            components = configuration.setdefault("services", {}).setdefault(
                "component", {}
            )
            components["messager"] = messager
            if command != "api":
                defaults = components.get(command) or {}
                components[command] = {**defaults, **component}
            path = self.manifest.parent / (name + ".yaml")
            path.write_text(yaml.safe_dump(configuration))
            path.chmod(0o600)
            specs.append(
                {
                    "name": name,
                    "command": command,
                    "management_port": self.configuration.management_port + index,
                    "environment": self.environment(index, command),
                }
            )
        return specs

    def start(self, initialize=True):
        if self.manifest.exists():
            records = json.loads(self.manifest.read_text())
            if any(record["run_id"] != self.configuration.run_id for record in records):
                raise RuntimeError("workload manifest belongs to another run")
            if all(self.is_running(record) for record in records):
                return {
                    "run_id": self.configuration.run_id,
                    "processes": records,
                    "reused": True,
                }
            raise RuntimeError(
                "owned workflow is incomplete; use the recovery operation or clean it before redeployment"
            )
        if initialize:
            self.seed()
        self.manifest.parent.mkdir(parents=True, exist_ok=True)
        ArchiveStorage(self.context).bootstrap()
        records = []
        try:
            specs = self.specifications()
            prepared = self.deployment.prepare(specs)
            for spec in specs:
                name = spec["name"]
                self.before_start(name)
                record = prepared[name]
                self.deployment.start(record)
                records.append(record)
                self.manifest.write_text(json.dumps(records, indent=2))
                self.ready(name)
            FundingFixture.publish(self.context, self.configuration.run_id)
            os.environ[self.context.config["workflow"]["run_id_env"]] = (
                self.configuration.run_id
            )
            if (
                self.context.deployer == "kubernetes"
                and self.context.scenario == "runtime"
            ):
                self.deployment.kube.port_forward(
                    self.deployment.group + "-api",
                    self.context.config["deployment"]["api_port"],
                    19480,
                    self.context.root / ".runtime/kube-forwards.json",
                )
            return {
                "run_id": self.configuration.run_id,
                "processes": records,
                "mode": self.configuration.mode,
                "execution": "official SIGBOT_IMAGE; isolated component workloads; explicit external Binance API fixture through the production SDK",
            }
        except BaseException:
            self.stop(self.manifest)
            self.deployment.cleanup_partial()
            raise

    def ready(self, name):
        records = json.loads(self.manifest.read_text())
        record = next(item for item in records if item["name"] == name)
        deadline = time.monotonic() + min(self.context.timeout_seconds, 90)
        script = (
            "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:"
            + str(record["management_port"])
            + "/_/healthz',timeout=3).read().decode())"
        )
        while time.monotonic() < deadline:
            try:
                if self.is_running(record):
                    response = json.loads(
                        RuntimeDeployment.execute(record, ["python3", "-c", script])
                    )
                    if response.get("status") == "UP":
                        return {
                            "service": record["module"],
                            "workload": record.get("container", record.get("pod")),
                            "health": response,
                        }
            except (RuntimeError, ValueError):
                pass
            time.sleep(0.5)
        self.context.evidence(name + ".log", RuntimeDeployment.logs(record))
        raise RuntimeError(f"official-image {name} did not become business-ready")

    def before_start(self, name):
        pass

    @staticmethod
    def is_running(record):
        if not record.get("backend"):
            from util.process import E2EProcessHelper

            return E2EProcessHelper.identity(record["pid"]) == (
                record["binary"],
                record["start_ticks"],
            )
        return bool(RuntimeDeployment.inspect(record))

    @staticmethod
    def logs(record):
        return RuntimeDeployment.logs(record)

    def restart(self, names):
        records = json.loads(self.manifest.read_text())
        selected = [record for record in records if record["name"] in names]
        if len(selected) != len(names):
            raise RuntimeError("cannot fault absent component workloads")
        for record in selected:
            RuntimeDeployment.fault(record)
        for record in selected:
            self.ready(record["name"])
        return {"run_id": self.configuration.run_id, "processes": records}

    @staticmethod
    def cleanup(root, backend=None, reports=None):
        for manifest in (reports or root / "reports").glob("**/runtime/processes.json"):
            records = json.loads(manifest.read_text())
            if backend and records and records[0].get("backend", "docker") != backend:
                continue
            ProductServices.stop(manifest)

    @staticmethod
    def stop(manifest, backend=None):
        if not manifest.exists():
            return
        records = json.loads(manifest.read_text())
        if backend and records and records[0].get("backend", "docker") != backend:
            return
        if records and not records[0].get("backend"):
            from util.process import E2EProcessHelper

            for record in records:
                if E2EProcessHelper.identity(record["pid"]) == (
                    record["binary"],
                    record["start_ticks"],
                ):
                    E2EProcessHelper.terminate(record["pid"], force=True)
        else:
            for record in records:
                try:
                    captured = RuntimeDeployment.logs(record)
                except RuntimeError as error:
                    if "ownership changed" in str(error) or "identity changed" in str(
                        error
                    ):
                        raise
                else:
                    log = Path(record["log"])
                    if not log.parent.is_dir():
                        log = manifest.parent / (record["name"] + "-cleanup.log")
                    log.write_text(captured)
            RuntimeDeployment.stop(records)
        manifest.unlink(missing_ok=True)
