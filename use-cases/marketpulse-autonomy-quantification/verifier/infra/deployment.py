"""Case overrides around the immutable official Sigbot deployment assets."""

import json
import os

import yaml
from util.docker import E2EDockerDeployer
from util.images import E2EImagesDefinitions
from verifier.infra.image import SigbotImage
from verifier.workflow_configuration.runtime import RuntimeConfiguration


class ApplicationDeployment:
    @staticmethod
    def configure(context):
        from verifier.infra.authguard import AuthguardDeployment
        from verifier.market_data.deployment import MarketDeployment

        MarketDeployment.configure(context)
        AuthguardDeployment.configure(context)
        root = context.root
        docker = E2EDockerDeployer(context)
        if context.deployer == "kubernetes":
            architecture = context.controller().resource("nodes")["items"][0]["status"][
                "nodeInfo"
            ]["architecture"]
        else:
            architecture = docker.command(
                docker.engine.arguments() + ["info", "--format", "{{.Architecture}}"]
            ).strip()
        arm_engine = architecture in {"arm64", "aarch64"}
        emqx_platform = os.environ.get("EMQX_PLATFORM", E2EImagesDefinitions.platform)
        # Erlang/OTP #10355: user-space amd64 emulation needs single-map JIT.
        os.environ["E2E_EMQX_ERL_AFLAGS"] = (
            "+JMsingle true" if arm_engine and emqx_platform == "linux/amd64" else ""
        )
        # Bitnami's etcd bootstrap identifies its temporary server by argv[0].
        # Rosetta prefixes that process, so run the identical official ARM image
        # on ARM nodes instead of patching startup scripts or disabling RBAC.
        default_etcd = E2EImagesDefinitions.catalog(overrides={}).environment()[
            "ETCD_IMAGE"
        ]
        os.environ.setdefault(
            "ETCD_PLATFORM",
            "linux/arm64" if arm_engine else "linux/amd64",
        )
        if os.environ["ETCD_IMAGE"] == default_etcd:
            os.environ["ETCD_IMAGE"] = E2EImagesDefinitions.catalog(
                overrides={}
            ).environment()["ETCD_IMAGE"]
        environment = {
            "POSTGRES_PASSWORD": os.environ["MARKETPULSE_POSTGRES_PASSWORD"],
            "POSTGRES_ADMIN_PASSWORD": os.environ[
                "MARKETPULSE_POSTGRES_ADMIN_PASSWORD"
            ],
            "PGVECTOR_PASSWORD": os.environ["MARKETPULSE_PGVECTOR_PASSWORD"],
            "TIMESCALEDB_PASSWORD": os.environ["MARKETPULSE_TIMESCALEDB_PASSWORD"],
            "GRAFANA_ADMIN_USER": "marketpulse",
            "GRAFANA_ADMIN_PASSWORD": os.environ["MARKETPULSE_GRAFANA_ADMIN_PASSWORD"],
            "REDIS_PASSWORD": os.environ["MARKETPULSE_REDIS_PASSWORD"],
            "MQTT_PASSWORD": os.environ[context.config["mqtt"]["password_env"]],
            "MQTT_SIGNING_KEY": os.environ["MARKETPULSE_MQTT_SIGNING_KEY"],
            "MINIO_ACCESS_KEY": os.environ["MARKETPULSE_MINIO_ACCESS_KEY"],
            "ETCD_ROOT_PASSWORD": os.environ["ETCD_ROOT_PASSWORD"],
            "ETCD_PLATFORM": os.environ["ETCD_PLATFORM"],
            "MINIO_SECRET_KEY": os.environ["MARKETPULSE_MINIO_SECRET_KEY"],
            "SIGBOT_SERVICE_ENV": context.config["scope"]["env"],
            "SIGBOT_TENANT_ID": context.config["scope"]["tenant_id"],
            "OTEL_TRACES_SAMPLER": "always_on",
            "OTEL_TRACES_SAMPLER_ARG": "1.0",
        }
        os.environ.update(environment)
        os.environ.setdefault("MARKETPULSE_POSTGRES_USER", "sigbot")
        os.environ.setdefault("MARKETPULSE_POSTGRES_DB", "sigbot")
        path = root / ".runtime/platform.env"
        with path.open("w") as stream:
            path.chmod(0o600)
            stream.write(
                "\n".join(
                    f"{key}={json.dumps(value)}" for key, value in environment.items()
                )
                + "\n"
            )
        os.environ["MARKETPULSE_PLATFORM_ENV"] = str(path)
        runtime = RuntimeConfiguration(context)
        baseline = yaml.safe_load(
            (root / "deploy/sigbot/config/sigbot.yaml").read_text()
        )
        baseline["storage"]["provider"] = "Postgres"
        baseline["server"].update(host="0.0.0.0", port=9000)
        baseline["services"]["platform"]["api"]["internal"][
            "endpoint"
        ] = context.endpoint("gateway")
        baseline["logging"].update(mode="JSON", level="INFO")
        baseline["services"]["platform"]["controller"].setdefault("workers", {})[
            "enabled"
        ] = True
        baseline["services"]["platform"]["api"]["internal"][
            "namespace"
        ] = context.config["deployment"]["namespace"]
        baseline["services"]["platform"]["controller"]["workers"][
            "namespace_prefix"
        ] = context.config["deployment"]["tenant_namespace_prefix"]
        baseline["authguard"].update(
            enabled=True,
            service_env=context.config["scope"]["env"],
            service_tenant_id=context.config["scope"]["tenant_id"],
        )
        os.environ["MARKETPULSE_CONTROLLER_ENV"] = (
            context.config["scope"]["env"] + "-platform"
        )
        baseline["mgmt"]["otel"].update(
            enabled=True,
            endpoint=context.config["deployment"]["internal"]["otlp_endpoint"],
        )
        baseline["services"]["component"]["messager"] = runtime.messager("platform-api")
        baseline["services"]["component"]["messager"]["provider"] = "MQTT"
        (root / ".runtime/platform.yaml").write_text(yaml.safe_dump(baseline))
        variables = {
            AuthguardDeployment.signing_key: os.environ[
                AuthguardDeployment.signing_key
            ],
            AuthguardDeployment.public_key: os.environ[AuthguardDeployment.public_key],
            "OTEL_TRACES_SAMPLER": "always_on",
            "OTEL_TRACES_SAMPLER_ARG": "1.0",
        }
        # The formal chart consumes references; secret values never enter its values file.
        name = context.config["deployment"]["secret"]["name"]
        for key, value in variables.items():
            os.environ[key] = value
            if context.deployer != "kubernetes" or key not in {
                AuthguardDeployment.signing_key,
                AuthguardDeployment.public_key,
            }:
                context.config["deployment"]["secret"]["keys"][key] = key
        with path.open("a") as stream:
            stream.write(
                "\n".join(
                    f"{key}={json.dumps(value)}" for key, value in variables.items()
                )
                + "\n"
            )
        values = {
            "secrets": {"existingSecret": name},
            "redis": {"existingSecret": name},
            "etcd": {"auth": {"rbac": {"existingSecret": name}}},
            "sigbot": {
                "sigbot-config": yaml.safe_dump(baseline),
                "controller": {
                    "scope": {"env": os.environ["MARKETPULSE_CONTROLLER_ENV"]}
                },
                "extraEnv": [
                    {
                        "name": key,
                        "valueFrom": {"secretKeyRef": {"name": name, "key": key}},
                    }
                    for key in variables
                    if context.deployer != "kubernetes"
                    or key
                    not in {
                        AuthguardDeployment.signing_key,
                        AuthguardDeployment.public_key,
                    }
                ],
            },
        }
        (root / ".runtime/sigbot-values.yaml").write_text(
            yaml.safe_dump(values, sort_keys=False)
        )

    @staticmethod
    def load_environment(context):
        from verifier.infra.authguard import AuthguardDeployment

        if not AuthguardDeployment.secret_file(context).exists():
            raise RuntimeError(
                "reuse requires initialized Authguard middleware credentials"
            )
        AuthguardDeployment.configure(context, provision=False)
        path = context.root / ".runtime/platform.env"
        if not path.exists():
            raise RuntimeError(
                "reuse requires this case's initialized platform environment"
            )
        os.environ["MARKETPULSE_PLATFORM_ENV"] = str(path)
        for line in path.read_text().splitlines():
            key, _, value = line.partition("=")
            os.environ.setdefault(key, json.loads(value))

    @staticmethod
    def prepare_secrets(context):
        if context.deployer != "kubernetes":
            return
        import shlex
        import shutil
        import tempfile
        from pathlib import Path
        from verifier.infra.authguard import AuthguardDeployment

        deployer = context.controller()
        deployer.ensure_namespace(deployer.namespace, deployer.owner)
        AuthguardDeployment.prepare_secrets(context)
        from verifier.market_data.deployment import MarketDeployment

        MarketDeployment.prepare_secrets(context)
        names = (
            "POSTGRES_PASSWORD",
            "PGVECTOR_PASSWORD",
            "TIMESCALEDB_PASSWORD",
            "REDIS_PASSWORD",
            "ETCD_ROOT_PASSWORD",
            "MQTT_SIGNING_KEY",
            "MQTT_PASSWORD",
            "MINIO_ACCESS_KEY",
            "MINIO_SECRET_KEY",
            "GRAFANA_ADMIN_USER",
            "GRAFANA_ADMIN_PASSWORD",
        )
        values = {name: os.environ[name] for name in names}
        values.update(
            {
                name: os.environ[name]
                for name in (
                    AuthguardDeployment.signing_key,
                    AuthguardDeployment.public_key,
                )
            }
        )
        if os.environ.get("E2E_EMQX_ERL_AFLAGS"):
            values["ERL_AFLAGS"] = os.environ["E2E_EMQX_ERL_AFLAGS"]
        with tempfile.TemporaryDirectory(
            prefix="sigbot-bootstrap-", dir=context.root / ".runtime"
        ) as temporary:
            directory = Path(temporary)
            payload = directory / "secrets.env"
            payload.write_text(
                "\n".join(f"{name}={value}" for name, value in values.items()) + "\n"
            )
            payload.chmod(0o600)
            # The formal bootstrap must use exactly the selected kubectl command.
            command = deployer.kubectl()
            command[0] = shutil.which(command[0]) or command[0]
            wrapper = directory / "kubectl"
            wrapper.write_text("#!/bin/sh\nexec " + shlex.join(command) + ' "$@"\n')
            wrapper.chmod(0o700)
            deployer.command(
                [
                    "env",
                    "PATH=" + str(directory) + os.pathsep + os.environ["PATH"],
                    str(
                        context.root.parents[1]
                        / "deploy/helm/sigbot/bootstrap/setup-secret-k8s.sh"
                    ),
                    "--namespace",
                    deployer.namespace,
                    "--secret-name",
                    context.config["deployment"]["secret"]["name"],
                    "--secret-file",
                    str(payload),
                ]
            )

    @staticmethod
    def prepare_images(context, build_boundaries=None):
        from verifier.infra.authguard import AuthguardDeployment

        AuthguardDeployment.prepare_images(context)
        deployer = context.controller()
        SigbotImage(context).prepare(deployer)
        docker = E2EDockerDeployer(context)
        if not context.skip_build:
            docker.build_image(
                os.environ["SIGBOT_WEB_IMAGE"],
                context.root.parents[1] / "web/deploy/Dockerfile",
                context.root.parents[1],
                {
                    "NODE_IMAGE": os.environ["WEB_NODE_IMAGE"],
                    "WEB_IMAGE": os.environ["WEB_RUNTIME_IMAGE"],
                },
            )
        if build_boundaries is None:
            build_boundaries = not context.skip_build
        for component in context.config["deployment"]["components"]:
            build = component.get("build")
            if not build:
                continue
            images = list(
                dict.fromkeys(os.environ[key] for key in component["images"].values())
            )
            if build_boundaries:
                docker.build_image(
                    images[0],
                    context.root / build["dockerfile"],
                    context.root / build["context"],
                    {
                        argument: os.environ[key]
                        for argument, key in build.get("args", {}).items()
                    },
                )
                for image in images[1:]:
                    docker.command(
                        docker.engine.arguments() + ["tag", images[0], image]
                    )
            for image in images:
                metadata = docker.engine.inspect_image(docker, image, "linux/amd64")
                assert metadata["Os"] + "/" + metadata["Architecture"] == "linux/amd64"

    @staticmethod
    def start_platform(context):
        if context.deployer == "docker":
            docker = E2EDockerDeployer(context)
            docker.command(
                docker.prefix()
                + [
                    "--profile",
                    "platform",
                    "up",
                    "-d",
                    "--no-build",
                    "--pull",
                    "never",
                    "sigbot-api",
                    "sigbot-controller",
                ]
            )
