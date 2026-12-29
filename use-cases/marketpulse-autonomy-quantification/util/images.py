"""Use the repository image catalog for every case deployment mode."""

import hashlib
import argparse
import shlex
import json
import os
import platform
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


class E2EImagesDefinitions:
    minio_binary = {
        "release": "RELEASE.2025-04-22T22-12-26Z",
        "source_url": "https://github.com/minio/minio/releases/download/RELEASE.2025-04-22T22-12-26Z/minio.linux-amd64.RELEASE.2025-04-22T22-12-26Z",
        "checksum_url": "https://github.com/minio/minio/releases/download/RELEASE.2025-04-22T22-12-26Z/minio.linux-amd64.RELEASE.2025-04-22T22-12-26Z.sha256sum",
        "sha256": "53e2a2cb16c5366ea6fbbc479c19ddb4c6a0948273e752f740fb1fbf27bb817c",
        "retrieved_at": "2026-10-28T10:11:23.681778+00:00",
        "official_checksum_verified": True,
        "local_execution": "checksum-verified linux/amd64 official binary used in a local container carrier when public registries deny image access",
    }

    platform = "linux/amd64"

    @classmethod
    def platform_for(cls, reference):
        if reference == os.environ.get("ETCD_IMAGE"):
            return os.environ.get("ETCD_PLATFORM", cls.platform)
        if reference == os.environ.get("MARKETPULSE_EMQX_IMAGE"):
            return os.environ.get("EMQX_PLATFORM", cls.platform)
        if reference == os.environ.get("MARKETPULSE_KAFKA_IMAGE"):
            return os.environ.get("KAFKA_PLATFORM", cls.platform)
        if (
            reference == os.environ.get("SOLANA_IMAGE")
            and platform.system() == "Darwin"
        ):
            return "linux/arm64"
        return cls.platform

    @classmethod
    def source(cls):
        explicit = os.environ.get("IMAGE_SOURCE")
        if explicit:
            if explicit not in {"aliyun", "global"}:
                raise ValueError("IMAGE_SOURCE must be aliyun or global")
            return explicit
        flag = os.environ.get("IN_GFW", os.environ.get("IN_CN_GFW"))
        if flag is not None:
            if flag.lower() not in {"true", "false", "1", "0"}:
                raise ValueError("IN_GFW/IN_CN_GFW must be true or false")
            return "aliyun" if flag.lower() in {"true", "1"} else "global"
        try:
            with urlopen("https://registry-1.docker.io/v2/", timeout=5) as response:
                accessible = response.status in {200, 401}
        except HTTPError as error:
            accessible = error.code in {200, 401}
        except (URLError, TimeoutError, OSError):
            accessible = False
        return "global" if accessible else "aliyun"

    @classmethod
    def catalog(cls, source=None, overrides=None):
        return cls.Catalog(source or cls.source(), overrides=overrides)

    @classmethod
    def environment(cls, source=None, overrides=None):
        catalog = cls.catalog(source, overrides)
        images = catalog.environment()
        tag = "3.1.14-arm64" if platform.system() == "Darwin" else "3.1.14"
        images["SOLANA_IMAGE"] = (
            f"{catalog.mirror_registry}/anza_solana:{tag}"
            if catalog.source == "aliyun"
            else f"solana:{tag}"
        )
        images["E2E_REDIS_IMAGE"] = images["REDIS_IMAGE"]
        images["E2E_REDIS_IMAGE"] = (
            os.environ if overrides is None else overrides
        ).get("E2E_REDIS_IMAGE", images["E2E_REDIS_IMAGE"])
        if catalog.source == "aliyun" and not images["E2E_REDIS_IMAGE"].startswith(
            catalog.mirror_registry + "/"
        ):
            raise ValueError("E2E_REDIS_IMAGE must use the selected Aliyun mirror")
        images["DOCKER_DEFAULT_PLATFORM"] = cls.platform
        return images

    @classmethod
    def chart_image(cls, path, reference):
        image = cls.catalog().image_fields(reference)
        if path in {
            "timescaledb.image",
            "timescaledb.curlImage",
            "emqx.image",
            "minio.image",
            "prometheus.server.image",
            "jaeger.allInOne.image",
        }:
            return cls.catalog().full_repository(image)
        return image

    @classmethod
    def prepare(cls):
        os.environ.update(cls.environment())

    @classmethod
    def ensure_local(cls, process, references):
        """Fetch missing build inputs through the required host mirror helper."""
        from util.docker import E2EDockerDeployer

        inspector = E2EDockerDeployer.Engine()
        engine = inspector.arguments()
        helper = (
            Path(os.environ.get("MIRROR_PULL_HELPER", Path.home() / "mirror-pull.sh"))
            .expanduser()
            .resolve()
        )
        for reference in dict.fromkeys(references):
            expected = cls.platform_for(reference)
            try:
                cls.verify_local(process, inspector, reference, expected)
                continue
            except RuntimeError:
                if not helper.is_file():
                    process.command(
                        engine + ["pull", "--platform", expected, reference]
                    )
                    cls.verify_local(process, inspector, reference, expected)
                    continue
                source_reference = reference
                catalog = cls.catalog("global", overrides={})
                global_images = cls.environment("global", overrides={})
                mirror_images = cls.environment("aliyun", overrides={})
                mirror_repository = None
                for key, candidate in mirror_images.items():
                    if not key.endswith("_IMAGE"):
                        continue
                    if candidate == reference or global_images[key] == reference:
                        mirror_reference = mirror_images[key].removeprefix(
                            catalog.mirror_registry + "/"
                        )
                        mirror_repository = mirror_reference.split("@", 1)[0].rsplit(
                            ":", 1
                        )[0]
                        source_reference = global_images[key]
                        break
                output = process.command(
                    [
                        "env",
                        f"MIRROR_PLATFORM={expected}",
                        "MIRROR_COPY_MODE="
                        + os.environ.get(
                            "MIRROR_COPY_MODE",
                            (
                                "docker"
                                if os.environ.get("MIRROR_TRANSFER") == "ssh"
                                else "registry"
                            ),
                        ),
                        str(helper),
                        source_reference,
                        *([mirror_repository] if mirror_repository else []),
                    ]
                )
                if "@sha256:" in source_reference:
                    metadata = dict(
                        line.split("=", 1)
                        for line in output.splitlines()
                        if line.startswith("MIRROR_") and "=" in line
                    )
                    key = (
                        "MIRROR_REGISTRY_IMAGE"
                        if cls.source() == "aliyun"
                        else "MIRROR_LOCAL_IMAGE"
                    )
                    if key not in metadata or "MIRROR_IMAGE_ID" not in metadata:
                        raise RuntimeError(
                            "mirror helper must support verified immutable digest aliases"
                        )
                    resolved = metadata[key]
                    actual_id = process.command(
                        engine + ["image", "inspect", "--format", "{{.Id}}", resolved]
                    ).strip()
                    if actual_id != metadata["MIRROR_IMAGE_ID"]:
                        raise RuntimeError("mirrored immutable image identity changed")
                    for variable, value in list(os.environ.items()):
                        if (
                            variable.endswith("_IMAGE")
                            and not variable.startswith("E2E_IMAGE_PIN_")
                            and value == reference
                        ):
                            os.environ["E2E_IMAGE_PIN_" + variable] = reference
                            os.environ[variable] = resolved
                    process.context.evidence(
                        "image-resolution-"
                        + hashlib.sha256(reference.encode()).hexdigest()[:12]
                        + ".json",
                        json.dumps(
                            {
                                "requested": reference,
                                "source": source_reference,
                                "resolved": resolved,
                                "image_id": actual_id,
                                "platform": expected,
                            },
                            indent=2,
                        ),
                    )
                    reference = resolved
            cls.verify_local(process, inspector, reference, expected)

    @staticmethod
    def verify_local(process, engine, reference, expected):
        metadata = engine.inspect_image(process, reference, expected)
        actual = metadata["Os"] + "/" + metadata["Architecture"]
        if actual != expected:
            raise RuntimeError(f"image {reference} is {actual}; expected {expected}")

    class Catalog:
        mirror_registry = "registry.cn-shenzhen.aliyuncs.com/wl4g"
        external_images = {
            "CERT_MANAGER_CONTROLLER_IMAGE": (
                "quay.io/jetstack/cert-manager-controller:v1.21.3",
                "jetstack_cert-manager-controller:v1.21.3",
            ),
            "CERT_MANAGER_WEBHOOK_IMAGE": (
                "quay.io/jetstack/cert-manager-webhook:v1.21.3",
                "jetstack_cert-manager-webhook:v1.21.3",
            ),
            "CERT_MANAGER_CAINJECTOR_IMAGE": (
                "quay.io/jetstack/cert-manager-cainjector:v1.21.3",
                "jetstack_cert-manager-cainjector:v1.21.3",
            ),
            "CERT_MANAGER_STARTUPAPICHECK_IMAGE": (
                "quay.io/jetstack/cert-manager-startupapicheck:v1.21.3",
                "jetstack_cert-manager-startupapicheck:v1.21.3",
            ),
            "ETCD_IMAGE": (
                "docker.io/bitnamilegacy/etcd:3.6.4-debian-12-r3",
                "bitnami_etcd:3.6.4-debian-12-r3",
            ),
            "ETCD_ARM64_IMAGE": (
                "docker.io/bitnamilegacy/etcd@sha256:e53bbc476f7bc4b26acfa49fe041314201f6a1492cb69e3646a07635aaee9ec2",
                "bitnami_etcd-arm64:3.6.4-debian-12-r3",
            ),
            "GRAFANA_IMAGE": (
                "docker.io/grafana/grafana:13.3.1-distroless",
                "grafana_grafana:13.3.1-distroless",
            ),
            "GRAFANA_DOWNLOAD_IMAGE": (
                "docker.io/curlimages/curl:8.23.0",
                "curlimages_curl:8.23.0",
            ),
            "GRAFANA_TEST_IMAGE": ("docker.io/bats/bats:1.14.0", "bats_bats:1.14.0"),
            "BUSYBOX_IMAGE": ("docker.io/library/busybox:1.38.0", "busybox:1.38.0"),
            "PROMETHEUS_RELOADER_IMAGE": (
                "quay.io/prometheus-operator/prometheus-config-reloader:v0.95.2",
                "prometheus-operator_prometheus-config-reloader:v0.95.2",
            ),
            "RUST_BUILDER_IMAGE": (
                "docker.io/library/rust:1.99.1-slim",
                "rust:1.99.1-slim",
            ),
            "RUNTIME_IMAGE": (
                "docker.io/library/debian:trixie-slim",
                "debian:trixie-slim",
            ),
            "WEB_NODE_IMAGE": ("docker.io/library/node:22-alpine", "node:22-alpine"),
            "WEB_RUNTIME_IMAGE": (
                "docker.io/nginxinc/nginx-unprivileged:1.27-alpine",
                "nginxinc_nginx-unprivileged:1.27-alpine",
            ),
            "PYTHON_IMAGE": ("docker.io/library/python:3.12-slim", "python:3.12-slim"),
            "POSTGRES_IMAGE": (
                "registry-1.docker.io/bitnami/postgresql:latest",
                "bitnami_postgresql:latest",
            ),
            "TIMESCALE_IMAGE": (
                "docker.io/timescale/timescaledb-ha:pg18",
                "timescale_timescaledb-ha:pg18",
            ),
            "PLATFORM_REDIS_IMAGE": (
                "docker.io/bitnamilegacy/redis-cluster:7.0.14-debian-11-r3",
                "bitnami_redis-cluster:7.0.14-debian-11-r3",
            ),
            "REDIS_IMAGE": (
                "docker.io/bitnamilegacy/redis-cluster:7.0.14-debian-11-r3",
                "bitnami_redis-cluster:7.0.14-debian-11-r3",
            ),
            "PGVECTOR_IMAGE": (
                "docker.io/pgvector/pgvector:pg18",
                "pgvector_pgvector:pg18",
            ),
            "EMQX_IMAGE": ("docker.io/emqx/emqx:6.3.2", "emqx_emqx:6.3.2"),
            "MINIO_IMAGE": (
                "quay.io/minio/minio:RELEASE.2025-04-22T22-12-26Z",
                "minio_minio:RELEASE.2025-04-22T22-12-26Z",
            ),
            "PROMETHEUS_IMAGE": (
                "docker.io/prom/prometheus:v3.2.1",
                "prom_prometheus:v3.2.1",
            ),
            "JAEGER_IMAGE": (
                "docker.io/jaegertracing/all-in-one:1.64.0",
                "jaegertracing_all-in-one:1.64.0",
            ),
            "KAFKA_IMAGE": ("docker.io/apache/kafka:4.1.1", "apache_kafka:4.1.1"),
            "AUTHGUARD_IMAGE": ("ghcr.io/wl4g/authguard:6.2.0", "authguard:6.2.0"),
            "AUTHGUARD_WEB_IMAGE": (
                "ghcr.io/wl4g/authguard-web:6.2.0",
                "authguard-web:6.2.0",
            ),
            "ENVOY_GATEWAY_IMAGE": (
                "docker.io/envoyproxy/gateway:v1.9.0",
                "envoyproxy_gateway:v1.9.0",
            ),
            "ENVOY_PROXY_IMAGE": (
                "docker.io/envoyproxy/envoy:distroless-v1.36.4",
                "envoyproxy_envoy:distroless-v1.36.4",
            ),
            "ENVOY_RATELIMIT_IMAGE": (
                "docker.io/envoyproxy/ratelimit:17b1956c",
                "envoyproxy_ratelimit:17b1956c",
            ),
            "AUTHGUARD_REDIS_IMAGE": (
                "docker.io/bitnamilegacy/redis-cluster:7.0.14-debian-11-r3",
                "bitnami_redis-cluster:7.0.14-debian-11-r3",
            ),
        }

        def __init__(self, source, version="1.0.0", overrides=None):
            if source not in {"aliyun", "global"}:
                raise ValueError("IMAGE_SOURCE must be aliyun or global")
            if not version or any(
                c
                not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
                for c in version
            ):
                raise ValueError("invalid image version")
            self.source, self.version = source, version
            self.overrides = os.environ if overrides is None else overrides

        def environment(self):
            index = 0 if self.source == "global" else 1
            images = {key: pair[index] for key, pair in self.external_images.items()}
            if self.source == "aliyun":
                images = {
                    key: f"{self.mirror_registry}/{name}"
                    for key, name in images.items()
                }
            if os.environ.get("ETCD_PLATFORM") == "linux/arm64":
                images["ETCD_IMAGE"] = images["ETCD_ARM64_IMAGE"]
            registry = (
                self.mirror_registry
                if self.source == "aliyun"
                else "ghcr.io/sigbot-labs"
            )
            images.update(
                SIGBOT_IMAGE=f"{registry}/sigbot-core:{self.version}",
                SIGBOT_WEB_IMAGE=f"{registry}/sigbot-core-web:{self.version}",
                MARKETPULSE_CARRIER_REPOSITORY=f"{registry}/sigbot-marketpulse-carrier",
            )
            for service in ("TWITTER", "TRUTHSOCIAL", "OPENAI", "MARKET", "IDENTITY"):
                images[f"MARKETPULSE_{service}_IMAGE"] = (
                    f"{registry}/sigbot-mock-{service.lower()}:{self.version}"
                )
            images.update(
                MARKETPULSE_POSTGRES_IMAGE=images["POSTGRES_IMAGE"],
                MARKETPULSE_TIMESCALE_IMAGE=images["TIMESCALE_IMAGE"],
                MARKETPULSE_EMQX_IMAGE=images["EMQX_IMAGE"],
                MARKETPULSE_MINIO_IMAGE=images["MINIO_IMAGE"],
                MARKETPULSE_KAFKA_IMAGE=images["KAFKA_IMAGE"],
            )
            for key in list(images):
                images[key] = self.overrides.get(key, images[key])
            for alias, original in {
                "MARKETPULSE_POSTGRES_IMAGE": "POSTGRES_IMAGE",
                "MARKETPULSE_TIMESCALE_IMAGE": "TIMESCALE_IMAGE",
                "MARKETPULSE_EMQX_IMAGE": "EMQX_IMAGE",
                "MARKETPULSE_MINIO_IMAGE": "MINIO_IMAGE",
                "MARKETPULSE_KAFKA_IMAGE": "KAFKA_IMAGE",
            }.items():
                images[alias] = self.overrides.get(alias, images[original])
            for key in images:
                if self.source == "aliyun" and not images[key].split("/", 1)[
                    0
                ].endswith(".aliyuncs.com"):
                    raise ValueError(
                        f"{key} must use an aliyuncs.com registry when IMAGE_SOURCE=aliyun"
                    )
            images["IMAGE_SOURCE"] = self.source
            return images

        @staticmethod
        def image_fields(reference):
            name, _, digest = reference.partition("@")
            registry, _, repository = name.rpartition("/")
            repository, separator, tag = repository.partition(":")
            return {
                "registry": registry,
                "repository": repository,
                "tag": tag if separator else "",
                "digest": digest,
            }

        def helm_values(self):
            images = self.environment()

            def image(key):
                return self.image_fields(images[key])

            result = {
                "global": {"imageSource": self.source},
                "sigbot": {
                    "image": image("SIGBOT_IMAGE"),
                    "controller": {
                        "image": image("SIGBOT_IMAGE"),
                        "middleware": {
                            "postgres": {"image": images["POSTGRES_IMAGE"]},
                            "redis": {"image": images["REDIS_IMAGE"]},
                            "pgvector": {"image": images["PGVECTOR_IMAGE"]},
                            "timescaledb": {"image": images["TIMESCALE_IMAGE"]},
                            "emqx": {"image": images["EMQX_IMAGE"]},
                        },
                    },
                    "web": {"image": image("SIGBOT_WEB_IMAGE")},
                },
                "middleware": {
                    "postgres": {"image": image("POSTGRES_IMAGE")},
                    "emqx": {"image": image("EMQX_IMAGE")},
                    "minio": {"image": image("MINIO_IMAGE")},
                    "jaeger": {"image": image("JAEGER_IMAGE")},
                    "prometheus": {"image": image("PROMETHEUS_IMAGE")},
                    "redis": {"image": image("REDIS_IMAGE")},
                    "authguard": {
                        "authguard": {
                            "authn": {
                                "image": self.full_repository(image("AUTHGUARD_IMAGE"))
                            },
                            "authz": {
                                "image": self.full_repository(image("AUTHGUARD_IMAGE"))
                            },
                            "web": {
                                "image": self.full_repository(
                                    image("AUTHGUARD_WEB_IMAGE")
                                )
                            },
                        },
                        "envoy_gateway": {
                            "global": {
                                "images": {
                                    "envoyGateway": {
                                        "image": images["ENVOY_GATEWAY_IMAGE"]
                                    },
                                    "envoyProxy": {
                                        "image": images["ENVOY_PROXY_IMAGE"]
                                    },
                                    "ratelimit": {
                                        "image": images["ENVOY_RATELIMIT_IMAGE"]
                                    },
                                }
                            }
                        },
                        "redis_cluster": {"image": image("AUTHGUARD_REDIS_IMAGE")},
                        "postgresql": {
                            "image": image("POSTGRES_IMAGE"),
                            "volumePermissions": {"image": image("POSTGRES_IMAGE")},
                        },
                    },
                },
            }

            middleware = result.pop("middleware")
            result["authguard"] = {"server": middleware["authguard"]}
            result["postgres"] = {"image": image("POSTGRES_IMAGE")}
            result["pgvector"] = {"image": image("PGVECTOR_IMAGE")}
            result["timescaledb"] = {
                "image": self.full_repository(image("TIMESCALE_IMAGE")),
                "curlImage": self.full_repository(image("GRAFANA_DOWNLOAD_IMAGE")),
            }
            result["redis"] = {"image": image("REDIS_IMAGE")}
            result["etcd"] = {"image": image("ETCD_IMAGE")}
            result["emqx"] = {"image": self.full_repository(image("EMQX_IMAGE"))}
            result["minio"] = {"image": self.full_repository(image("MINIO_IMAGE"))}
            result["prometheus"] = {
                "server": {"image": self.full_repository(image("PROMETHEUS_IMAGE"))}
            }
            result["jaeger"] = {
                "allInOne": {"image": self.full_repository(image("JAEGER_IMAGE"))}
            }
            result["grafana"] = {
                "image": image("GRAFANA_IMAGE"),
                "downloadDashboardsImage": image("GRAFANA_DOWNLOAD_IMAGE"),
                "testFramework": {"image": image("GRAFANA_TEST_IMAGE")},
                "initChownData": {"image": image("BUSYBOX_IMAGE")},
            }
            result["prometheus"]["configmapReload"] = {
                "prometheus": {
                    "image": self.full_repository(image("PROMETHEUS_RELOADER_IMAGE"))
                }
            }
            return result

        @staticmethod
        def full_repository(image):
            return {
                "repository": image["registry"] + "/" + image["repository"],
                "tag": image["tag"],
            }

        @classmethod
        def main(cls):
            parser = argparse.ArgumentParser(description=__doc__)
            parser.add_argument("--source", choices=["aliyun", "global"], required=True)
            parser.add_argument("--version", default=os.environ.get("VERSION", "1.0.0"))
            parser.add_argument(
                "--format", choices=["shell", "env", "names", "helm"], default="shell"
            )
            parser.add_argument("--get")
            args = parser.parse_args()
            catalog = cls(args.source, args.version)
            images = catalog.environment()
            if args.get:
                print(images[args.get])
            elif args.format == "names":
                print(" ".join(images))
            elif args.format == "helm":
                print(json.dumps(catalog.helm_values(), indent=2))
            else:
                separator = "\n" if args.format == "shell" else " "
                prefix = "export " if args.format == "shell" else ""
                print(
                    separator.join(
                        f"{prefix}{key}={shlex.quote(value)}"
                        for key, value in images.items()
                    )
                )


if __name__ == "__main__":
    E2EImagesDefinitions.Catalog.main()
