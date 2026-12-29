import importlib.util
import json
import subprocess
import sys

from util.images import E2EImagesDefinitions


class DeploymentVerifier:
    def __init__(self, context):
        self.context = context
        self.repository = context.root.parents[1]
        self.catalog = E2EImagesDefinitions.Catalog

    def command(self, arguments, input_text=None):
        result = subprocess.run(
            arguments,
            cwd=self.repository,
            input=input_text,
            text=True,
            capture_output=True,
            timeout=self.context.timeout_seconds,
            check=False,
        )
        if result.returncode:
            raise AssertionError(
                f"deployment validation failed: {' '.join(arguments)}\n{result.stderr[-2000:]}"
            )
        return result.stdout

    @staticmethod
    def overrides(values, prefix=""):
        result = []
        for key, value in values.items():
            path = f"{prefix}.{key}" if prefix else key
            if isinstance(value, dict):
                result.extend(DeploymentVerifier.overrides(value, path))
            elif isinstance(value, (bool, list, int, float)) or value is None:
                result.extend(["--set-json", f"{path}={json.dumps(value)}"])
            else:
                result.extend(["--set-string", f"{path}={value}"])
        return result

    def run(self):
        import hashlib
        import tarfile
        import yaml

        chart = self.repository / "deploy/helm/sigbot"
        declaration = yaml.safe_load((chart / "Chart.yaml").read_text())
        packages = []
        for dependency in declaration["dependencies"]:
            archive = (
                chart / "charts" / f"{dependency['name']}-{dependency['version']}.tgz"
            )
            assert archive.is_file(), f"missing upstream package: {archive.name}"
            with tarfile.open(archive) as bundle:
                metadata = yaml.safe_load(
                    bundle.extractfile(dependency["name"] + "/Chart.yaml")
                )
            assert str(metadata["version"]) == str(dependency["version"])
            packages.append(
                {
                    "name": dependency["name"],
                    "version": dependency["version"],
                    "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                }
            )
        template_domains = {
            p.name for p in (chart / "templates").iterdir() if p.is_dir()
        }
        assert {
            "api",
            "controller",
        } <= template_domains
        assert not (chart / "templates/std-api").exists()
        assert not (chart / "templates/a2a-api").exists()
        for template in (chart / "templates/api").rglob("*.yaml"):
            assert template.name.startswith(("http-", "a2a-")), template
        assert not (chart / "migration").exists()
        assert not (chart / "charts/middleware").exists()
        self.command(["helm", "lint", str(chart)])
        for source in ("global", "aliyun"):
            images = E2EImagesDefinitions.environment(source, overrides={})
            for key, value in images.items():
                if source == "aliyun" and key.endswith("_IMAGE"):
                    assert (
                        "aliyuncs.com/" in value
                    ), f"foreign image in CN matrix: {key}"
            values = self.catalog(source, overrides={}).helm_values()
            values["authguard"]["server"]["enabled"] = True
            rendered = self.command(
                [
                    "helm",
                    "template",
                    "sigbot",
                    str(chart),
                    "--namespace",
                    "sigbot-system",
                    *self.overrides(values),
                ]
            )
            resources = [r for r in yaml.safe_load_all(rendered) if r]
            actual = []
            for resource in resources:
                spec = resource.get("spec", {}).get("template", {}).get("spec", {})
                if resource.get("kind") == "Pod":
                    spec = resource.get("spec", {})
                actual.extend(
                    c["image"]
                    for c in (spec.get("containers") or [])
                    + (spec.get("initContainers") or [])
                )
            if source == "aliyun":
                assert all(
                    "aliyuncs.com/" in image for image in actual
                ), f"rendered image bypasses CN registry: {actual}"
            assert not any(r["kind"] == "Ingress" for r in resources)
            self.validate_runtime_resources(rendered)
            self.validate_middleware_defaults(rendered)
        api_routes = self.validate_api_routes(chart)
        self.validate_external_middleware()
        return {
            "upstream_charts": packages,
            "image_sources": ["global", "aliyun"],
            "compose": self.validate_compose(),
            "application_templates": sorted(template_domains),
            "api_routes": api_routes,
        }

    def validate_api_routes(self, chart):
        import copy
        import yaml

        baseline = self.catalog("global", overrides={}).helm_values()
        gateway = (
            baseline.setdefault("sigbot", {})
            .setdefault("api", {})
            .setdefault("gateway", {})
        )
        gateway.update(
            enabled=True,
            create=True,
            name="sigbot-route-check",
            className="sigbot-route-check",
            tlsSecretName="sigbot-route-check-tls",
            publicOrigin="https://"
            + self.context.config["deployment"]["authguard"]["domain"],
            hostnames=[self.context.config["deployment"]["authguard"]["domain"]],
        )
        baseline.setdefault("global", {})["pki"] = {
            "issuerRef": {"name": "sigbot-route-check-ca", "kind": "Issuer"}
        }
        baseline["authguard"]["server"].setdefault("envoy_gateway", {}).setdefault(
            "ext_authz", {}
        ).setdefault("gateway", {})["create"] = False
        baseline["authguard"]["integration"] = {
            "enabled": True,
            "issuer": gateway["publicOrigin"],
            "environment": "e2e",
        }
        checked = []
        for http, a2a, create in (
            (True, True, True),
            (True, False, True),
            (False, True, True),
            (True, True, False),
        ):
            values = copy.deepcopy(baseline)
            api = values["sigbot"]["api"]
            api["gateway"]["create"] = create
            api["enabled"] = http
            api.setdefault("protocols", {}).setdefault("a2a", {})["enabled"] = a2a
            rendered = self.command(
                [
                    "helm",
                    "template",
                    "sigbot",
                    str(chart),
                    "--namespace",
                    "sigbot-system",
                    *self.overrides(values),
                ]
            )
            resources = [r for r in yaml.safe_load_all(rendered) if r]
            assert not any(r["kind"] == "Ingress" for r in resources)
            routes = {
                r["metadata"]["name"]: r for r in resources if r["kind"] == "HTTPRoute"
            }
            for name, enabled, path in (
                ("sigbot-api", http, "/api/"),
                ("sigbot-a2a", a2a, "/a2a"),
                ("sigbot-a2a-discovery", a2a, "/.well-known/agent-card.json"),
            ):
                assert (name in routes) == enabled, (name, http, a2a)
                if not enabled:
                    continue
                route = routes[name]
                assert route["spec"]["parentRefs"][0]["sectionName"] == "https"
                assert [
                    match["path"]["value"]
                    for rule in route["spec"]["rules"]
                    for match in rule["matches"]
                ] == ([path, "/internal/"] if name == "sigbot-api" else [path])
                protected = (
                    route["metadata"].get("labels", {}).get("authguard.io/protected")
                )
                assert protected == (None if name.endswith("-discovery") else "true")
            checked.append(
                {"http": http, "a2a": a2a, "gateway": "Envoy", "ingress": False}
            )
        return checked

    @staticmethod
    def validate_middleware_defaults(rendered):
        import yaml

        expected = {
            "sigbot-" + name
            for name in (
                "postgres",
                "timescaledb",
                "pgvector",
                "redis",
                "emqx",
                "minio",
                "jaeger",
                "prometheus",
                "grafana",
                "authguard",
                "authguard-authn",
                "authguard-web",
                "postgresql",
                "redis-cluster",
            )
        }
        deployed = {
            resource["metadata"]["name"]
            for resource in yaml.safe_load_all(rendered)
            if resource and resource.get("kind") in {"Deployment", "StatefulSet"}
        }
        assert (
            expected <= deployed
        ), "default Helm must deploy every independent product middleware"

        redis = next(
            r
            for r in yaml.safe_load_all(rendered)
            if r
            and r.get("kind") == "StatefulSet"
            and r["metadata"]["name"] == "sigbot-redis"
        )
        limits = (
            redis["spec"]["template"]["spec"]["containers"][0]
            .get("resources", {})
            .get("limits", {})
        )
        assert limits.get("cpu") and limits.get(
            "memory"
        ), "standard Redis chart must receive CPU/memory limits"
        statefulsets = {
            r["metadata"]["name"]: r
            for r in yaml.safe_load_all(rendered)
            if r and r.get("kind") == "StatefulSet"
        }
        for name in ("sigbot-redis", "sigbot-redis-cluster"):
            container = statefulsets[name]["spec"]["template"]["spec"]["containers"][0]
            startup = container.get("startupProbe", {})
            command = startup.get("exec", {}).get("command", [])
            assert command and "ping_readiness_local.sh" in command[-1], (
                name,
                "Redis startup must wait for the actual cluster",
            )
            assert startup["periodSeconds"] * startup["failureThreshold"] >= 150
            assert all(
                container[probe].get("timeoutSeconds", 1) >= 5
                for probe in ("startupProbe", "livenessProbe", "readinessProbe")
            ), (name, "Redis probes must permit throttled execution")
        vector = statefulsets["sigbot-pgvector"]["spec"]["template"]["spec"][
            "containers"
        ][0]
        assert vector["startupProbe"]["exec"] == vector["readinessProbe"]["exec"]
        assert all(
            vector[probe].get("timeoutSeconds", 1) >= 5
            for probe in ("startupProbe", "livenessProbe", "readinessProbe")
        ), "pgvector probes must permit throttled execution"

    def validate_external_middleware(self):
        import yaml

        values = self.catalog("global", overrides={}).helm_values()
        values["authguard"]["server"]["enabled"] = False
        middleware = values.setdefault("middleware", {})
        for name in ("postgres", "redis", "emqx", "minio", "jaeger", "prometheus"):
            middleware.setdefault(name, {})["enabled"] = False
        values["timescaledb"]["enabled"] = False
        values["pgvector"]["enabled"] = False
        values["grafana"]["enabled"] = False
        values["pgvector"]["fullnameOverride"] = "vector.external.test"
        middleware["postgres"]["external"] = {"host": "pg.external.test", "port": 15432}
        middleware["redis"]["external"] = {
            "nodes": ["redis://cache.external.test:16379"]
        }
        middleware["emqx"]["external"] = {"host": "mqtt.external.test", "port": 11883}
        middleware["jaeger"]["external"] = {
            "endpoint": "http://trace.external.test:4317"
        }
        rendered = self.command(
            [
                "helm",
                "template",
                "sigbot",
                str(self.repository / "deploy/helm/sigbot"),
                *self.overrides(values),
            ]
        )
        resources = [resource for resource in yaml.safe_load_all(rendered) if resource]
        assert not any(
            resource.get("kind") in {"Deployment", "StatefulSet"}
            and resource["metadata"]["name"]
            in {
                "sigbot-" + name
                for name in (*middleware, "timescaledb", "pgvector", "grafana")
            }
            for resource in resources
        ), "disabled Helm middleware still deploys workloads"
        api = next(
            resource
            for resource in resources
            if resource.get("kind") == "Deployment"
            and resource["metadata"].get("labels", {}).get("sigbot.io/component")
            == "api"
        )
        environment = {
            item["name"]: item.get("value")
            for item in api["spec"]["template"]["spec"]["containers"][0]["env"]
        }
        for key, value in {
            "SIGBOT__STORAGE__POSTGRES__HOST": "pg.external.test",
            "SIGBOT__STORAGE__POSTGRES__PORT": "15432",
            "SIGBOT__LLM__VECDB__PG_VECTOR__HOST": "vector.external.test",
            "SIGBOT__CACHE__REDIS__NODES": "redis://cache.external.test:16379",
            "SIGBOT__SERVICES__COMPONENT__MESSAGER__PROPERTIES__MQTT_SERVER": "mqtt.external.test",
            "SIGBOT__MGMT__OTEL__ENDPOINT": "http://trace.external.test:4317",
        }.items():
            assert (
                environment.get(key) == value
            ), f"external middleware endpoint ignored: {key}"

    def validate_compose(self):
        import json
        import os
        import tempfile
        from pathlib import Path
        from util.docker import E2EDockerDeployer

        from verifier.infra.authguard import AuthguardDeployment

        images = E2EImagesDefinitions.environment("global", overrides={})
        with tempfile.TemporaryDirectory(
            prefix="sigbot-compose-contract-"
        ) as temporary:
            env_file = Path(temporary) / "render.env"
            env_file.write_text(
                (self.repository / "deploy/docker/.env.example").read_text()
                + "\nRENDER_ONLY=true\n"
            )
            environment = {
                **os.environ,
                **images,
                "POSTGRES_PASSWORD": "render-only",
                "POSTGRES_ADMIN_PASSWORD": "render-only",
                "GRAFANA_ADMIN_USER": "render-only",
                "GRAFANA_ADMIN_PASSWORD": "render-only",
                "PGVECTOR_PASSWORD": "render-only",
                "TIMESCALEDB_PASSWORD": "render-only",
                "REDIS_PASSWORD": "render-only",
                "ETCD_ROOT_PASSWORD": "render-only",
                "MQTT_PASSWORD": "render-only",
                "MQTT_SIGNING_KEY": "render-only",
                "MINIO_ACCESS_KEY": "render-only",
                "MINIO_SECRET_KEY": "render-only",
                "MARKETPULSE_POSTGRES_PASSWORD": "render-only",
                "MARKETPULSE_MOCK_TOKEN": "render-only",
                "MARKETPULSE_REDIS_PASSWORD": "render-only",
                "MARKETPULSE_MQTT_SIGNING_KEY": "render-only",
                "MARKETPULSE_MINIO_ACCESS_KEY": "render-only",
                "MARKETPULSE_MINIO_SECRET_KEY": "render-only",
                "SIGBOT_ENV_FILE": str(env_file),
                "MARKETPULSE_PLATFORM_ENV": str(env_file),
                "MARKETPULSE_AUTHGUARD_DIRECTORY": temporary,
                "MARKETPULSE_IAM_ISSUER": AuthguardDeployment.origin(self.context),
                "MARKETPULSE_AUTHGUARD_THEME_DIRECTORY": str(
                    self.repository / "deploy/helm/sigbot/files/authguard-theme"
                ),
                "AUTHGUARD__STORAGE__POSTGRES__PASSWORD": "render-only",
                "AUTHGUARD__CACHE__REDIS__PASSWORD": "render-only",
            }
            environment.pop("COMPOSE_PROFILES", None)
            engine = E2EDockerDeployer.Engine().arguments()

            class Renderer:
                @staticmethod
                def render(files, cwd, overrides=None):
                    result = subprocess.run(
                        engine
                        + [
                            "compose",
                            "--env-file",
                            str(env_file),
                            *[
                                argument
                                for path in files
                                for argument in ("-f", str(path))
                            ],
                            "config",
                            "--format",
                            "json",
                        ],
                        cwd=cwd,
                        env={**environment, **(overrides or {})},
                        text=True,
                        capture_output=True,
                        timeout=self.context.timeout_seconds,
                    )
                    if result.returncode:
                        raise AssertionError(
                            "Compose configuration is invalid: " + result.stderr[-2000:]
                        )
                    return json.loads(result.stdout)

            formal = self.repository / "deploy/docker/docker-compose.yaml"
            defaults = Renderer.render([formal], self.repository)
            expected = {
                "storage",
                "grafana",
                "timescaledb",
                "pgvector",
                "redis-0",
                "redis-1",
                "redis-2",
                "redis-3",
                "redis-4",
                "redis-5",
                "emqx",
                "minio",
                "jaeger",
                "prometheus",
            }
            assert expected <= set(
                defaults["services"]
            ), "default Compose omitted product middleware"
            external = Renderer.render(
                [formal],
                self.repository,
                {
                    "COMPOSE_PROFILES": "",
                    "POSTGRES_HOST": "pg.external.test",
                    "REDIS_URL": "redis://cache.external.test:6379",
                    "MQTT_HOST": "mqtt.external.test",
                    "OTLP_ENDPOINT": "http://trace.external.test:4317",
                },
            )
            assert not expected.intersection(
                external["services"]
            ), "disabled Compose middleware remains active"
            assert (
                external["services"]["api"]["environment"][
                    "SIGBOT__STORAGE__POSTGRES__HOST"
                ]
                == "pg.external.test"
            )
            files = [
                self.context.root / "deploy" / name / "docker-compose.yaml"
                for name in self.context.config["deployment"]["compose"]
            ]
            case = Renderer.render(files, self.context.root)
            pg = case["services"]["postgres"]
            assert not any(
                v["target"].endswith(".sql") for v in pg["volumes"]
            ), "business PostgreSQL must not initialize extension databases"
            for service, extension in (
                ("timescaledb", "timescaledb"),
                ("pgvector", "vector"),
            ):
                database = case["services"][service]
                sql = next(
                    v["source"]
                    for v in database["volumes"]
                    if v["target"].endswith(".sql")
                )
                assert (
                    Path(sql).resolve()
                    == (
                        self.repository
                        / f"migration/20261031000000/postgres/init.{extension}.sql"
                    ).resolve()
                )
                assert (
                    database["image"] != pg["image"]
                ), "database services must use independent official images"
            return {
                "default_middleware": sorted(expected),
                "external_switches": True,
                "case_services": sorted(case["services"]),
            }

    @staticmethod
    def validate_kafka_metadata(rendered, namespace):
        import yaml

        for resource in yaml.safe_load_all(rendered):
            if not resource or resource.get("kind") != "Deployment":
                continue
            for container in resource["spec"]["template"]["spec"]["containers"]:
                environment = {
                    item["name"]: item.get("value") for item in container.get("env", [])
                }
                listeners = environment.get("KAFKA_ADVERTISED_LISTENERS", "")
                expected = f"INTERNAL://{resource['metadata']['name']}.{namespace}.svc.cluster.local:9092"
                assert expected in listeners.split(
                    ","
                ), "Kafka metadata must be reachable from tenant namespaces"

    @staticmethod
    def validate_runtime_resources(rendered):
        import yaml

        for resource in yaml.safe_load_all(rendered):
            if not resource or resource.get("kind") != "Deployment":
                continue
            spec = resource["spec"]["template"]["spec"]
            volumes = {item["name"] for item in (spec.get("volumes") or [])}
            for container in spec.get("containers", []) + spec.get(
                "initContainers", []
            ):
                for variable in container.get("env") or []:
                    assert not variable["name"].startswith(
                        "SIGBOT__SERVICES__CONTROLLER__"
                    ), "controller configuration must live under services.platform"
                if container["name"] == "migrate":
                    assert container["command"] == [
                        "/usr/local/bin/sigbot",
                        "migrate",
                        "--config",
                        "/app/config/sigbot.yaml",
                    ], "migration must use the application command"
                    assert all(
                        not item["name"].startswith("PG")
                        for item in container.get("env", [])
                    ), "migration must use typed storage configuration"
                    assert any(
                        mount["mountPath"] == "/tmp" and mount["name"] in volumes
                        for mount in (container.get("volumeMounts") or [])
                    ), "read-only migration container requires a writable temporary volume"
