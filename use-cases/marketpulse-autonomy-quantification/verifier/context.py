from __future__ import annotations

import os
import secrets
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import yaml


@dataclass(frozen=True)
class VerificationContext:
    root: Path
    report_root: Path
    run_id: str
    scenario: str
    round_number: int
    timeout_seconds: float
    deployer: str
    config: dict
    skip_build: bool = False
    state: dict = field(default_factory=dict, compare=False)
    build_timeout_seconds: float = 7200

    @classmethod
    def load_config(cls, path: Path) -> dict:
        config = yaml.safe_load(path.read_text())
        allowed = {
            "endpoints",
            "scope",
            "workflow_id",
            "account_id",
            "wallet_id",
            "token_env",
            "database_url_env",
            "mqtt",
            "workflow",
            "log_archive",
            "deployment",
            "observability",
        }
        unknown = set(config) - allowed
        if unknown:
            raise ValueError(f"unknown configuration keys: {sorted(unknown)}")
        return config

    def secret(self, key: str) -> str:
        name = self.config.get(key, key)
        value = os.environ.get(name)
        if not value:
            raise RuntimeError(f"required environment variable {name} is not set")
        return value

    def endpoint(self, name: str) -> str:
        return self.config["endpoints"][name].rstrip("/")

    def headers(self) -> dict:
        return {
            "authorization": f"Bearer {self.secret('token_env')}",
            "traceparent": "00-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-bbbbbbbbbbbbbbbb-01",
        }

    def evidence(self, name: str, data: str) -> Path:
        from util.report import E2EReportHelper

        path = self.report_root / self.scenario / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(E2EReportHelper.redact(data, self))
        return path

    def timeline(self, provider):
        import importlib.util
        import sys

        if provider not in {"twitter", "truthsocial"}:
            raise ValueError("unknown mock provider")
        path = (
            self.root
            / f"deploy/mock-{provider}-api/source/mock_{provider}_api/service.py"
        )
        spec = importlib.util.spec_from_file_location(f"sigbot_mock_{provider}", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module.TimelineFixtures

    def check(self, name, verifier):
        from contextlib import ExitStack
        from dataclasses import replace
        import json

        with ExitStack() as cleanup:
            child = replace(self, scenario=name, state={"cleanup": cleanup})
            if isinstance(verifier, type):
                child.state["deployment"] = verifier.deploy(child)
                child.state["initialization"] = verifier.init(child)
                evidence = verifier.verify(child)
            else:
                evidence = verifier(child)
        child.evidence(
            f"round-{self.round_number}.json",
            json.dumps(
                {"scenario": name, "status": "PASS", "evidence": evidence},
                indent=2,
                default=str,
            ),
        )
        return evidence

    def controller(self):
        if self.deployer == "docker":
            from util.docker import E2EDockerDeployer

            return E2EDockerDeployer(self)
        from util.kubernetes import E2EKubernetesDeployer

        return E2EKubernetesDeployer(self)


class CaseEnvironment:
    @staticmethod
    def initialize(root, deploy=False, config=None):
        from util.images import E2EImagesDefinitions

        E2EImagesDefinitions.prepare()
        directory = root / ".runtime"
        directory.mkdir(mode=0o700, exist_ok=True)
        path = directory / "fixture.env"
        if path.exists():
            for line in path.read_text().splitlines():
                key, _, value = line.partition("=")
                os.environ.setdefault(key, shlex.split(value)[0])
        config = config or VerificationContext.load_config(
            root / "deploy/sigbot/config/config.yaml"
        )
        port = int(
            os.environ.get(
                "MARKETPULSE_POSTGRES_PORT", config["deployment"]["postgres_port"]
            )
        )
        os.environ["MARKETPULSE_POSTGRES_PORT"] = str(port)
        if os.environ.get("MARKETPULSE_DATABASE_URL"):
            from urllib.parse import urlunsplit

            database = urlsplit(os.environ["MARKETPULSE_DATABASE_URL"])
            if database.hostname == "127.0.0.1" and database.path == "/sigbot":
                credentials = database.netloc.rsplit("@", 1)[0]
                os.environ["MARKETPULSE_DATABASE_URL"] = urlunsplit(
                    database._replace(netloc=credentials + "@127.0.0.1:" + str(port))
                )
        if not deploy:
            return
        if os.environ.get("MARKETPULSE_DATABASE_URL"):
            database = urlsplit(os.environ["MARKETPULSE_DATABASE_URL"])
            if (
                database.hostname != "127.0.0.1"
                or database.path != "/sigbot"
                or database.username != "sigbot"
            ):
                raise ValueError(
                    "deployment requires the isolated loopback sigbot database"
                )
            if database.password:
                password = unquote(database.password)
                if (
                    os.environ.get("MARKETPULSE_POSTGRES_PASSWORD", password)
                    != password
                ):
                    raise ValueError("database URL and PostgreSQL Secret differ")
                os.environ.setdefault("MARKETPULSE_POSTGRES_PASSWORD", password)
        defaults = {
            "MARKETPULSE_MOCK_TOKEN": secrets.token_urlsafe(32),
            "MARKETPULSE_POSTGRES_PASSWORD": secrets.token_urlsafe(32),
            "MARKETPULSE_POSTGRES_ADMIN_PASSWORD": secrets.token_urlsafe(32),
            "MARKETPULSE_GRAFANA_ADMIN_PASSWORD": secrets.token_urlsafe(32),
            "MARKETPULSE_TIMESCALEDB_PASSWORD": secrets.token_urlsafe(32),
            "MARKETPULSE_PGVECTOR_PASSWORD": secrets.token_urlsafe(32),
            "MARKETPULSE_REDIS_PASSWORD": secrets.token_urlsafe(32),
            "MARKETPULSE_MQTT_SIGNING_KEY": secrets.token_urlsafe(48),
            "MARKETPULSE_MQTT_USERNAME": "marketpulse",
            "MARKETPULSE_MINIO_ACCESS_KEY": "marketpulse",
            "MARKETPULSE_MINIO_SECRET_KEY": secrets.token_urlsafe(32),
            "ETCD_ROOT_PASSWORD": secrets.token_urlsafe(32),
        }
        for key, value in defaults.items():
            os.environ.setdefault(key, value)
        os.environ.setdefault(
            "MARKETPULSE_DATABASE_URL",
            "postgresql://sigbot:"
            + quote(os.environ["MARKETPULSE_POSTGRES_PASSWORD"], safe="")
            + f"@127.0.0.1:{port}/sigbot",
        )
        defaults["MARKETPULSE_DATABASE_URL"] = os.environ["MARKETPULSE_DATABASE_URL"]
        if deploy:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "w") as stream:
                stream.write(
                    "\n".join(
                        f"{key}={shlex.quote(os.environ[key])}" for key in defaults
                    )
                    + "\n"
                )

    @staticmethod
    def configure_backend(context):
        from urllib.parse import urlunsplit

        config = context.config
        plan = config["deployment"]
        if context.deployer == "kubernetes":

            def shifted(value):
                url = urlsplit(value if "://" in value else "http://" + value)
                if url.hostname not in {"127.0.0.1", "localhost"} or not url.port:
                    return value
                result = urlunsplit(
                    url._replace(netloc=f"{url.hostname}:{url.port + 10000}")
                )
                return result if "://" in value else result.removeprefix("http://")

            config["endpoints"] = {
                key: shifted(value) for key, value in config["endpoints"].items()
            }
            config["log_archive"]["endpoint"] = shifted(
                config["log_archive"]["endpoint"]
            )
            config["mqtt"]["port"] += 10000
            for key in ("prometheus_url", "jaeger_url", "otlp_endpoint"):
                config["observability"][key] = shifted(config["observability"][key])
            for item in plan["kubernetes"]["port_forwards"]:
                item["port"] += 10000
            services = plan["kubernetes"]["services"]
            namespace = plan["namespace"]
            for item in plan["kubernetes"]["port_forwards"]:
                item["service"] = services.get(item["service"], item["service"])
            for key in ("postgres_host", "mqtt_host"):
                host = plan["internal"][key]
                plan["internal"][key] = (
                    services.get(host, host) + "." + namespace + ".svc.cluster.local"
                )
            for key in ("archive_endpoint", "otlp_endpoint"):
                endpoint = urlsplit(plan["internal"][key])
                host = services.get(endpoint.hostname, endpoint.hostname)
                plan["internal"][key] = urlunsplit(
                    endpoint._replace(
                        netloc=host
                        + "."
                        + namespace
                        + ".svc.cluster.local:"
                        + str(endpoint.port)
                    )
                )
            if os.environ.get(config["database_url_env"]):
                database = urlsplit(os.environ[config["database_url_env"]])
                netloc = (
                    database.netloc.rsplit(":", 1)[0] + ":" + str(database.port + 10000)
                )
                os.environ[config["database_url_env"]] = urlunsplit(
                    database._replace(netloc=netloc)
                )
        plan["api_port"] = urlsplit(config["endpoints"]["api"]).port


class BaseVerifier:
    """Shared middleware access; assertions remain with their owning scenario."""

    @staticmethod
    def postgres(context):
        from util.postgres import E2EPostgresChecker

        return E2EPostgresChecker(context.secret("database_url_env"))

    @staticmethod
    def sqlite(path):
        from util.sqlite import E2ESQLiteChecker

        return E2ESQLiteChecker(path)

    @staticmethod
    def kubernetes(context):
        from util.kubernetes import E2EKubernetesDeployer

        return E2EKubernetesDeployer(context)

    @staticmethod
    def middleware_exec(context, service, arguments, allow_exit_codes=(0,)):
        if context.deployer == "kubernetes":
            deployer = BaseVerifier.kubernetes(context)
            return deployer.exec(
                deployer.pod_for_service(service),
                arguments,
                allow_exit_codes=allow_exit_codes,
            )
        from util.docker import E2EDockerDeployer

        docker = E2EDockerDeployer(context)
        return docker.command(
            docker.prefix() + ["exec", "-T", service, *arguments],
            allow_exit_codes=allow_exit_codes,
        )

    @staticmethod
    def require(context, scenario):
        path = context.report_root / scenario / f"round-{context.round_number}.json"
        import json

        if not path.exists():
            raise AssertionError(
                f"run prerequisite scenario {scenario} in the same round first"
            )
        result = json.loads(path.read_text())
        if result.get("status") != "PASS":
            raise AssertionError(f"prerequisite scenario {scenario} failed")
        return result["evidence"]
