"""Case-owned server identities and namespace-scoped cert-manager bootstrap."""

import base64
import ipaddress
import json
import os
import tarfile
import tempfile
from datetime import datetime, timedelta, timezone

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
import yaml
from util.files import E2EFileHelper


class AuthguardCertificates:
    controller_release = "sigbot-cert-manager"
    pki_release = "sigbot-pki"

    @staticmethod
    def chart(context):
        directory = context.root / ".runtime/authguard-chart-6.2.0"
        directory.mkdir(parents=True, exist_ok=True)
        archive = (
            context.root.parents[1]
            / "deploy/helm/authguard-server/charts/authguard-charts-6.2.0.tgz"
        )
        with tarfile.open(archive) as source:
            source.extractall(directory, filter="data")
        return directory / "authguard-charts"

    @staticmethod
    def base_values():
        return {
            "authguard": {
                role: {"enabled": False} for role in ("authn", "authz", "web")
            },
            "envoy_gateway": {
                "enabled": False,
                "ext_authz": {"enabled": False, "gateway": {"create": False}},
            },
            "postgresql": {"enabled": False},
            "redis_cluster": {"enabled": False},
            "jaeger": {"enabled": False},
            "certmanager": {"enabled": False},
        }

    @staticmethod
    def install_release(deployer, release, chart, values):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml") as file:
            yaml.safe_dump(values, file)
            file.flush()
            deployer.command(
                [
                    "helm",
                    "upgrade",
                    "--install",
                    release,
                    str(chart),
                    "--namespace",
                    deployer.namespace,
                    "--wait",
                    "--timeout",
                    f"{int(deployer.context.timeout_seconds)}s",
                    "-f",
                    file.name,
                ]
            )

    @staticmethod
    def prepare(deployer, release, chart, values):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml") as file:
            yaml.safe_dump(values, file)
            file.flush()
            rendered = deployer.command(
                [
                    "helm",
                    "template",
                    release,
                    str(chart),
                    "--namespace",
                    deployer.namespace,
                    "-f",
                    file.name,
                ]
            )
        resources = [
            item
            for item in yaml.safe_load_all(rendered)
            if item
            and item.get("apiVersion") == "cert-manager.io/v1"
            and item["kind"] in ("Issuer", "Certificate")
        ]
        for resource in resources:
            metadata = resource["metadata"]
            metadata.setdefault("namespace", deployer.namespace)
            metadata.setdefault("labels", {})["app.kubernetes.io/managed-by"] = "Helm"
            metadata.setdefault("annotations", {}).update(
                {
                    "meta.helm.sh/release-name": release,
                    "meta.helm.sh/release-namespace": deployer.namespace,
                }
            )
            deployer.apply(resource)
        for resource in resources:
            if resource["kind"] == "Certificate":
                deployer.command(
                    deployer.kubectl()
                    + [
                        "-n",
                        deployer.namespace,
                        "wait",
                        "--for=condition=Ready",
                        "certificate/" + resource["metadata"]["name"],
                        f"--timeout={int(deployer.context.timeout_seconds)}s",
                    ]
                )

    @classmethod
    def install(cls, context):
        deployer = context.controller()
        chart = cls.chart(context)
        deployments = json.loads(
            deployer.command(
                deployer.kubectl()
                + [
                    "get",
                    "deployments",
                    "-A",
                    "-l",
                    "app.kubernetes.io/name=cert-manager",
                    "-o",
                    "json",
                ]
            )
        )["items"]
        compatible = []
        for deployment in deployments:
            args = deployment["spec"]["template"]["spec"]["containers"][0].get(
                "args", []
            )
            namespaces = [
                argument.split("=", 1)[1]
                for argument in args
                if argument.startswith("--namespace=")
            ]
            if not namespaces or namespaces == [deployer.namespace]:
                compatible.append(deployment)
        if compatible:
            deployment = compatible[0]
            deployer.command(
                deployer.kubectl()
                + [
                    "-n",
                    deployment["metadata"]["namespace"],
                    "rollout",
                    "status",
                    "deployment/" + deployment["metadata"]["name"],
                    f"--timeout={int(context.timeout_seconds)}s",
                ]
            )
        else:
            from util.images import E2EImagesDefinitions
            from util.kubernetes import E2EKubernetesDeployer

            crds = deployer.command(
                deployer.kubectl()
                + [
                    "get",
                    "crd",
                    "certificates.cert-manager.io",
                    "--ignore-not-found",
                    "-o",
                    "name",
                ]
            )
            controller = {
                "enabled": True,
                "fullnameOverride": cls.controller_release,
                "crds": {"enabled": not bool(crds.strip()), "keep": True},
                "global": {"leaderElection": {"namespace": deployer.namespace}},
                "extraArgs": ["--namespace=" + deployer.namespace],
                "pki": {"issuerRef": {"name": "sigbot-pki-ca", "kind": "Issuer"}},
            }
            for component in ("controller", "webhook", "cainjector", "startupapicheck"):
                image = os.environ["CERT_MANAGER_" + component.upper() + "_IMAGE"]
                E2EImagesDefinitions.ensure_local(deployer, [image])
                E2EKubernetesDeployer.ImageLoader(deployer).import_image(image)
                target = (
                    controller
                    if component == "controller"
                    else controller.setdefault(component, {})
                )
                repository, tag = image.rsplit(":", 1)
                target["image"] = {
                    "repository": repository,
                    "tag": tag,
                    "pullPolicy": "IfNotPresent",
                }
                target["resources"] = {
                    "requests": {"cpu": "10m", "memory": "32Mi"},
                    "limits": {"cpu": "300m", "memory": "192Mi"},
                }
            selector = {
                "matchLabels": {"kubernetes.io/metadata.name": deployer.namespace}
            }
            controller["webhook"]["validatingWebhookConfiguration"] = {
                "namespaceSelector": selector
            }
            controller["webhook"]["mutatingWebhookConfiguration"] = {
                "namespaceSelector": selector
            }
            values = cls.base_values()
            values["certmanager"] = controller
            cls.install_release(deployer, cls.controller_release, chart, values)
        values = cls.base_values()
        values["fullnameOverride"] = cls.pki_release
        cls.prepare(deployer, cls.pki_release, chart, values)
        cls.install_release(deployer, cls.pki_release, chart, values)
        encoded = deployer.command(
            deployer.kubectl()
            + [
                "-n",
                deployer.namespace,
                "get",
                "secret",
                "sigbot-pki-ca",
                "-o",
                "jsonpath={.data.tls\\.crt}",
            ]
        )
        from verifier.infra.authguard import AuthguardDeployment

        directory = AuthguardDeployment.directory(context)
        directory.mkdir(parents=True, exist_ok=True)
        E2EFileHelper.write(directory / "ca.crt", base64.b64decode(encoded), 0o444)

    @classmethod
    def cleanup(cls, deployer):
        for release in (cls.pki_release, cls.controller_release):
            deployer.command(
                [
                    "helm",
                    "uninstall",
                    release,
                    "--namespace",
                    deployer.namespace,
                    "--ignore-not-found",
                    "--wait",
                    "--timeout",
                    f"{int(deployer.context.timeout_seconds)}s",
                ]
            )

    @staticmethod
    def docker(context):
        from verifier.infra.authguard import AuthguardDeployment

        directory = AuthguardDeployment.directory(context)
        now = datetime.now(timezone.utc)
        authority = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = x509.Name(
            [x509.NameAttribute(NameOID.COMMON_NAME, "Sigbot independent E2E CA")]
        )
        ca = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(authority.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=2))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(
                x509.KeyUsage(
                    False, False, False, False, False, True, True, False, False
                ),
                critical=True,
            )
            .sign(authority, hashes.SHA256())
        )
        directory.mkdir(parents=True, exist_ok=True)
        public_ca = ca.public_bytes(serialization.Encoding.PEM)
        E2EFileHelper.write(directory / "ca.crt", public_ca, 0o444)
        domain = context.config["deployment"]["authguard"]["domain"]
        names = {
            "gateway": [domain],
            "authn": ["sigbot-authguard-authn", "localhost"],
            "authz": ["sigbot-authguard", "localhost"],
            "web": ["sigbot-authguard-web"],
            "postgresql": ["sigbot-postgresql"],
            "redis_cluster": [
                "sigbot-redis-cluster",
                "sigbot-redis-cluster-1",
                "sigbot-redis-cluster-2",
            ],
            "identity": ["mock-identity-api"],
            "business-api": ["sigbot-api"],
            "business-web": ["web"],
        }
        for role, hosts in names.items():
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            leaf = directory / role
            leaf.mkdir(exist_ok=True)
            alternatives = [x509.DNSName(host) for host in hosts]
            if role in ("authn", "authz", "gateway"):
                alternatives.extend(
                    [
                        x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                        x509.IPAddress(ipaddress.ip_address("::1")),
                    ]
                )
            usages = [ExtendedKeyUsageOID.SERVER_AUTH]
            if role == "redis_cluster":
                usages.append(ExtendedKeyUsageOID.CLIENT_AUTH)
            certificate = (
                x509.CertificateBuilder()
                .subject_name(
                    x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hosts[0])])
                )
                .issuer_name(ca.subject)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=5))
                .not_valid_after(now + timedelta(days=2))
                .add_extension(
                    x509.SubjectAlternativeName(alternatives), critical=False
                )
                .add_extension(x509.ExtendedKeyUsage(usages), critical=False)
                .sign(authority, hashes.SHA256())
            )
            E2EFileHelper.write(
                leaf / "tls.crt",
                certificate.public_bytes(serialization.Encoding.PEM),
                0o444,
            )
            E2EFileHelper.write(leaf / "ca.crt", public_ca, 0o444)
            private = leaf / "tls.key"
            E2EFileHelper.write(
                private,
                key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                ),
                0o444,
            )
