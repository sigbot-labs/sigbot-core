"""Provision and verify the actual Authguard middleware bundled by the platform chart."""

import base64
import hashlib
import os
import secrets
import ssl
import json
import tempfile
from urllib.parse import urlsplit

import httpx
import yaml

from util.images import E2EImagesDefinitions
from util.files import E2EFileHelper


class AuthguardDeployment:
    signing_key = "AUTHGUARD__AUTHZ__SCOPE_DELIVERY__DIRECT_CONTEXT_HMAC_KEY"
    api_token = "AG_AUTHZ_API_KEY"
    private_key = "AG_AUTHN_CANONICAL_TOKEN_PRIVATE_KEY_BASE64"
    resign_key = "AG_AUTHN_RESIGN_PRIVATE_KEY_BASE64"
    public_key = "AUTHGUARD__SDK__AUTHZ__TOKEN_PUBLIC_KEY_BASE64"
    encryption_key = "AG_AUTHN_PASSWORD_TOTP_KEY_BASE64"
    directory_token = "AG_AUTHZ_CUSTOM_API_KEY"
    required = (
        "AUTHGUARD__STORAGE__POSTGRES__PASSWORD",
        "AUTHGUARD__CACHE__REDIS__PASSWORD",
        signing_key,
        api_token,
        private_key,
        resign_key,
        encryption_key,
        directory_token,
    )

    @staticmethod
    def secret_file(context):
        return context.root / ".runtime/authguard-secrets-6.2.0.json"

    @staticmethod
    def directory(context):
        return context.root / ".runtime/authguard" / context.deployer

    @staticmethod
    def cleanup_gateway(context):
        if context.deployer != "kubernetes":
            return
        deployer = context.controller()
        command = deployer.kubectl()
        namespace = context.config["deployment"]["namespace"]
        found = deployer.command(
            command
            + ["get", "namespace", namespace, "--ignore-not-found", "-o", "json"]
        )
        if not found.strip():
            return
        if (
            json.loads(found)["metadata"]
            .get("labels", {})
            .get("app.kubernetes.io/part-of")
            != deployer.owner
        ):
            raise RuntimeError(
                "refusing Gateway cleanup outside the owned case namespace"
            )
        resources = deployer.command(
            command
            + ["api-resources", "--api-group=gateway.networking.k8s.io", "-o", "name"]
        )
        if "gateways.gateway.networking.k8s.io" not in resources.splitlines():
            return
        controller = deployer.command(
            command
            + [
                "-n",
                namespace,
                "get",
                "deployment",
                "envoy-gateway",
                "--ignore-not-found",
                "-o",
                "json",
            ]
        )
        for kind, name, namespaced in (
            ("gateway", "sigbot-gateway", True),
            ("gatewayclass", namespace + "-gateway", False),
        ):
            prefix = command + (["-n", namespace] if namespaced else [])
            value = deployer.command(
                prefix + ["get", kind, name, "--ignore-not-found", "-o", "json"]
            )
            if not value.strip():
                continue
            record = json.loads(value)
            if (
                record["metadata"]
                .get("annotations", {})
                .get("meta.helm.sh/release-namespace")
                != namespace
            ):
                raise RuntimeError(
                    "refusing Gateway cleanup with foreign Helm ownership"
                )
            active_controller = (
                bool(controller.strip())
                and json.loads(controller)["spec"].get("replicas", 0) > 0
            )
            if not active_controller and record["metadata"].get("finalizers"):
                deployer.command(
                    prefix
                    + [
                        "patch",
                        kind,
                        name,
                        "--type=merge",
                        "-p",
                        '{"metadata":{"finalizers":[]}}',
                    ]
                )
            deployer.command(
                prefix
                + [
                    "delete",
                    kind,
                    name,
                    "--ignore-not-found",
                    "--wait=true",
                    f"--timeout={int(context.timeout_seconds)}s",
                ]
            )

    @classmethod
    def configure(cls, context, provision=True):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        path = cls.secret_file(context)
        if path.exists():
            if path.stat().st_mode & 0o077:
                raise ValueError("Authguard fixture credentials must be owner-only")
            values = json.loads(path.read_text())
            if set(values) != set(cls.required) or any(
                not value for value in values.values()
            ):
                raise ValueError("Authguard fixture credentials are incomplete")
        else:
            values = {name: secrets.token_urlsafe(48) for name in cls.required}
            for name in (cls.private_key, cls.resign_key):
                key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
                values[name] = base64.b64encode(
                    key.private_bytes(
                        serialization.Encoding.PEM,
                        serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption(),
                    )
                ).decode()
            values[cls.encryption_key] = base64.b64encode(
                secrets.token_bytes(32)
            ).decode()
            values[cls.directory_token] = os.environ[context.config["token_env"]]
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w") as stream:
                json.dump(values, stream)
        os.environ.update(values)
        signing = serialization.load_pem_private_key(
            base64.b64decode(values[cls.resign_key]), password=None
        )
        os.environ[cls.public_key] = base64.b64encode(
            signing.public_key().public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
        ).decode()
        os.environ["MARKETPULSE_AUTHGUARD_DIRECTORY"] = str(cls.directory(context))
        os.environ["MARKETPULSE_AUTHGUARD_THEME_DIRECTORY"] = str(
            context.root.parents[1] / "deploy/helm/sigbot/files/authguard-theme"
        )
        keys = context.config["deployment"]["secret"]["keys"]
        keys.update({cls.signing_key: cls.signing_key, cls.public_key: cls.public_key})
        origin = cls.origin(context)
        context.config["endpoints"]["gateway"] = origin
        os.environ["MARKETPULSE_IAM_ISSUER"] = origin
        if context.deployer == "kubernetes":
            for forward in context.config["deployment"]["kubernetes"]["port_forwards"]:
                if forward["service"] == "sigbot-gateway":
                    forward["remote"] = urlsplit(origin).port
        if provision:
            cls.configure_gateway(context)

    @classmethod
    def role_payload(cls, role):
        names = (
            (cls.private_key, cls.encryption_key)
            if role == "authn"
            else (cls.api_token, cls.resign_key, cls.directory_token)
        )
        values = {name: os.environ[name] for name in names}
        if role == "authz":
            from cryptography.hazmat.primitives import serialization

            canonical_key = serialization.load_pem_private_key(
                base64.b64decode(os.environ[cls.private_key]), password=None
            )
            values["AG_AUTHZ_CANONICAL_TOKEN_PUBLIC_KEY_BASE64"] = base64.b64encode(
                canonical_key.public_key().public_bytes(
                    serialization.Encoding.PEM,
                    serialization.PublicFormat.SubjectPublicKeyInfo,
                )
            ).decode()
            values["AG_AUTHZ_SCOPE_HMAC_KEY"] = os.environ[cls.signing_key]
        return values

    @classmethod
    def write_role_files(cls, context):
        directory = cls.directory(context)
        for role in ("authn", "authz"):
            values = cls.role_payload(role)
            values.update({name: os.environ[name] for name in cls.required[:2]})
            certificate = directory / role
            values.update(
                {
                    "AG_RUNTIME_TLS_CERTIFICATE_BASE64": base64.b64encode(
                        (certificate / "tls.crt").read_bytes()
                    ).decode(),
                    "AG_RUNTIME_TLS_PRIVATE_KEY_BASE64": base64.b64encode(
                        (certificate / "tls.key").read_bytes()
                    ).decode(),
                    "AG_RUNTIME_TLS_CA_BASE64": base64.b64encode(
                        (directory / "ca.crt").read_bytes()
                    ).decode(),
                }
            )
            if role == "authz":
                values["AG_AUTHZ_CUSTOM_TLS_CA"] = values["AG_RUNTIME_TLS_CA_BASE64"]
            path = directory / (role + ".env")
            E2EFileHelper.write(
                path,
                (
                    "\n".join(name + "=" + value for name, value in values.items())
                    + "\n"
                ).encode(),
                0o444,
            )

    @staticmethod
    def origin(context):
        config = context.config["deployment"]["authguard"]
        port = config["gateway_port"] + (
            10000 if context.deployer == "kubernetes" else 0
        )
        return f"https://{config['domain']}:{port}"

    @classmethod
    def configure_gateway(cls, context):
        domain = context.config["deployment"]["authguard"]["domain"]
        if not domain or any(part in domain for part in ("/", ":", " ")):
            raise ValueError("E2E Authguard domain must be a bare DNS hostname")
        origin = cls.origin(context)
        directory = cls.directory(context)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.chmod(0o700)
        gateway_class = context.config["deployment"]["namespace"] + "-gateway"
        controller = "sigbot.e2e/" + gateway_class
        application = {
            "hosts": [domain],
            "display_name": "Sigbot E2E",
            "return_uris": [origin + "/**"],
            "theme": {
                "id": "sigbot",
                "stylesheet": "/auth/assets/themes/custom/sigbot.css",
            },
        }
        values = {
            "sigbot": {
                "api": {
                    "gateway": {
                        "enabled": True,
                        "create": True,
                        "name": "sigbot-gateway",
                        "listenerPort": urlsplit(origin).port,
                        "publicOrigin": origin,
                        "className": gateway_class,
                        "controllerName": controller,
                        "envoyDeploymentName": "sigbot-gateway",
                        "hostnames": [domain],
                        "tlsSecretName": "sigbot-e2e-tls",
                    }
                }
            },
            "authguard": {
                "integration": {
                    "enabled": True,
                    "issuer": origin,
                    "environment": context.config["scope"]["env"],
                },
                "server": {
                    "enabled": False,
                    "authguard": {
                        "backend-apps": {"sigbot": application},
                        "authn": {
                            "canonical_jwt": {
                                "remote_jwks": {
                                    "uri": "https://sigbot-authguard-authn:8082/auth/oidc/jwks",
                                    "backend_refs": [
                                        {"name": "sigbot-authguard-authn", "port": 8082}
                                    ],
                                },
                            },
                        },
                        "web": {"route": {"hostnames": [domain]}},
                    },
                    "envoy_gateway": {
                        "config": {
                            "envoyGateway": {"gateway": {"controllerName": controller}}
                        },
                        "ext_authz": {
                            "gateway": {"name": "sigbot-gateway", "create": False},
                            "authnRoute": {"hostnames": [domain]},
                        },
                    },
                },
            },
        }
        values["global"] = {
            "pki": {
                "issuerRef": {
                    "name": "sigbot-pki-ca",
                    "kind": "Issuer",
                    "group": "cert-manager.io",
                }
            }
        }
        path = context.root / ".runtime/authguard-values.yaml"
        path.write_text(yaml.safe_dump(values))
        image_values = E2EImagesDefinitions.catalog().helm_values()
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".yaml", dir=directory
        ) as image_file:
            yaml.safe_dump(image_values, image_file)
            image_file.flush()
            rendered = context.controller().command(
                [
                    "helm",
                    "template",
                    "sigbot-authguard",
                    str(context.root.parents[1] / "deploy/helm/sigbot"),
                    "--namespace",
                    context.config["deployment"]["namespace"],
                    "-f",
                    str(context.root / "deploy/sigbot/config/values-override.yaml"),
                    "-f",
                    image_file.name,
                    "-f",
                    str(path),
                    "-f",
                    str(
                        context.root
                        / "deploy/sigbot/config/authguard-server-values.yaml"
                    ),
                ]
            )
        configmap = next(
            document
            for document in yaml.safe_load_all(rendered)
            if document
            and document.get("kind") == "ConfigMap"
            and document["metadata"]["name"] == "sigbot-authguard-config"
        )
        runtime = yaml.safe_load(configmap["data"]["authguard.yaml"])
        standalone = runtime["authn"]["standalone"]
        standalone["password"]["enabled"] = True
        standalone["password"]["totp"]["enabled"] = True
        standalone["password"]["registration"]["public"]["enabled"] = False
        standalone["oidc_server"].update(
            enabled=True,
            clients={
                "sigbot": {
                    "grant_types": ["authorization_code"],
                    "token_endpoint_auth_method": "none",
                    "browser_session": True,
                    "redirect_uris": [origin + "/auth/oidc/callback"],
                    "scopes": ["openid", "profile", "api"],
                    "audience": "sigbot",
                }
            },
        )
        standalone["wallet"]["enabled"] = False
        runtime["authn"]["canonical"]["token"].update(
            issuer=origin, audience="sigbot", ttl="2h"
        )
        runtime["authn"]["resign"]["enabled"] = True
        runtime["authz"]["policy"].update(
            enabled=True, environment=context.config["scope"]["env"]
        )
        runtime["authz"]["scope_delivery"]["direct_urn_limit"] = 256
        runtime["authz"]["scope_delivery"]["context_ttl"] = "2h"
        runtime["server"]["request"]["timeout"] = "45s"
        runtime["storage"]["postgres"]["connect_timeout"] = "30s"
        from verifier.infra.authguard_oidc import AuthguardOidc

        AuthguardOidc.configure(context, runtime, cls.directory_token)
        if context.deployer == "docker":
            runtime["mgmt"]["otel"]["endpoint"] = context.config["deployment"][
                "internal"
            ]["otlp_endpoint"]
        values["authguard"]["server"]["authguard"]["authguard-config"] = json.dumps(
            runtime, indent=2
        )
        path.write_text(yaml.safe_dump(values, sort_keys=False))
        if context.deployer == "docker":
            from verifier.infra.authguard_certificates import AuthguardCertificates
            from verifier.infra.authguard_docker import AuthguardDocker

            AuthguardCertificates.docker(context)
            cls.write_role_files(context)
            AuthguardDocker.configure(context, directory, runtime)
            os.environ["MARKETPULSE_AUTHGUARD_DIRECTORY"] = str(directory)
            os.environ["MARKETPULSE_AUTHGUARD_THEME_DIRECTORY"] = str(
                context.root.parents[1] / "deploy/helm/sigbot/files/authguard-theme"
            )

    @classmethod
    def update_oidc_clients(cls, context, runtime):
        path = context.root / ".runtime/authguard-values.yaml"
        values = yaml.safe_load(path.read_text())
        # JSON is valid YAML and preserves JWK keys such as n through Helm's YAML 1.1 parser.
        values["authguard"]["server"]["authguard"]["authguard-config"] = json.dumps(
            runtime, indent=2
        )
        path.write_text(yaml.safe_dump(values, sort_keys=False))
        deployer = context.controller()
        if context.deployer == "docker":
            (cls.directory(context) / "authguard.yaml").write_text(
                yaml.safe_dump(runtime)
            )
            deployer.command(deployer.prefix() + ["restart", "sigbot-authguard-authn"])
        else:
            component = next(
                item
                for item in deployer.components
                if item["release"] == "sigbot-authguard"
            )
            deployer.deploy_component(component, hooks=False)
            for item in context.config["deployment"]["kubernetes"]["port_forwards"]:
                if item["service"] in {"sigbot-authguard", "sigbot-authguard-authn"}:
                    deployer.port_forward(
                        item["service"],
                        item["port"],
                        item["remote"],
                        context.root / ".runtime/kube-forwards.json",
                        restart=True,
                    )

    @classmethod
    def prepare_secrets(cls, context):
        if context.deployer != "kubernetes":
            return
        from verifier.infra.authguard_certificates import AuthguardCertificates

        deployer = context.controller()
        AuthguardCertificates.install(context)
        deployer.apply(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "type": "Opaque",
                "metadata": {
                    "name": "authguard-secrets",
                    "namespace": deployer.namespace,
                },
                "stringData": {name: os.environ[name] for name in cls.required[:2]},
            }
        )
        for role in ("authn", "authz"):
            deployer.apply(
                {
                    "apiVersion": "v1",
                    "kind": "Secret",
                    "type": "Opaque",
                    "metadata": {
                        "name": "authguard-" + role + "-secrets",
                        "namespace": deployer.namespace,
                    },
                    "stringData": {
                        "env": "\n".join(
                            name + "=" + value
                            for name, value in cls.role_payload(role).items()
                        )
                        + "\n"
                    },
                }
            )

    @staticmethod
    def prepare_images(context):
        from util.kubernetes import E2EKubernetesDeployer

        deployer = context.controller()
        references = [
            os.environ[key]
            for key in (
                "AUTHGUARD_IMAGE",
                "AUTHGUARD_WEB_IMAGE",
                "POSTGRES_IMAGE",
                "AUTHGUARD_REDIS_IMAGE",
                "ENVOY_PROXY_IMAGE",
            )
        ]
        if context.deployer == "kubernetes":
            references.append(os.environ["ENVOY_GATEWAY_IMAGE"])
        E2EImagesDefinitions.ensure_local(deployer, references)
        AuthguardDeployment.record_release(context)
        if context.deployer == "kubernetes":
            loader = E2EKubernetesDeployer.ImageLoader(deployer)
            for image in references:
                loader.import_image(image)

    @staticmethod
    def record_release(context):
        context.evidence(
            "authguard-release.json",
            json.dumps(
                {
                    "chart_version": "6.2.0",
                    "chart_archive_sha256": hashlib.sha256(
                        (
                            context.root.parents[1]
                            / "deploy/helm/authguard-server/charts/authguard-charts-6.2.0.tgz"
                        ).read_bytes()
                    ).hexdigest(),
                    "chart_oci_digest": "sha256:ae024157f2d83e2f118c055cea06d8631ad072d1989e11d9fcea06d28758d5aa",
                    "runtime_image": os.environ["AUTHGUARD_IMAGE"],
                    "web_image": os.environ["AUTHGUARD_WEB_IMAGE"],
                    "web_source_revision": os.environ.get(
                        "AUTHGUARD_WEB_SOURCE_REVISION"
                    ),
                    "remote_entry": "/auth/assets/authguard-remoteEntry.js",
                    "web_source_modified": os.environ.get(
                        "AUTHGUARD_WEB_SOURCE_MODIFIED"
                    )
                    == "true",
                    "web_source_patch_sha256": os.environ.get(
                        "AUTHGUARD_WEB_SOURCE_PATCH_SHA256"
                    ),
                },
                indent=2,
            ),
        )

    @classmethod
    def verify(cls, context):
        from verifier.infra.authguard_identity import AuthguardIdentity

        deployer = context.controller()
        services = {}
        for name in (
            "sigbot-authguard",
            "sigbot-authguard-authn",
            "sigbot-authguard-web",
        ):
            if context.deployer == "kubernetes":
                deployer.rollout(name)
                deployment = deployer.resource("deployment", name)
                assert (
                    deployment["status"].get("readyReplicas", 0)
                    == deployment["spec"]["replicas"]
                ), name
                services[name] = deployment["metadata"]["uid"]
            else:
                identifier = deployer.command(
                    deployer.prefix() + ["ps", "-q", name]
                ).strip()
                assert identifier, f"real Authguard container is missing: {name}"
                document = json.loads(
                    deployer.command(
                        deployer.engine.arguments() + ["inspect", identifier]
                    )
                )[0]
                assert document["State"]["Running"], name
                services[name] = document["Id"]
        domain = context.config["deployment"]["authguard"]["domain"]
        with httpx.Client(
            verify=ssl.create_default_context(cafile=cls.directory(context) / "ca.crt"),
            timeout=15,
            trust_env=False,
            headers={"host": domain},
        ) as client:
            metadata = client.get(
                context.endpoint("authguard_authn") + "/.well-known/authn.json"
            )
            metadata.raise_for_status()
            jwks = client.get(context.endpoint("authguard_authn") + "/auth/oidc/jwks")
            jwks.raise_for_status()
            assert jwks.json()["keys"], "real AuthN did not publish its signing key"
            url = context.endpoint("authguard_api") + "/api/v1/actions"
            denied = client.get(url)
            assert denied.status_code in {
                401,
                403,
            }, "AuthZ management API accepted anonymous access"
            allowed = client.get(
                url, headers={"authorization": "Bearer " + os.environ[cls.api_token]}
            )
            allowed.raise_for_status()
        from verifier.infra.authguard_gateway import GatewayClient

        gateway = GatewayClient(context, cls.directory(context) / "ca.crt")
        try:
            page = gateway.request("GET", "/auth/login")
            page.raise_for_status()
            assert (
                "<html" in page.text.lower()
            ), "Authguard Web did not serve its real assets"
        finally:
            gateway.close()
        if context.deployer == "kubernetes":
            api = deployer.resource("deployment", "sigbot-server")
            environment = api["spec"]["template"]["spec"]["containers"][0]["env"]
            signer = [item for item in environment if item["name"] == cls.signing_key]
            assert (
                len(signer) == 1
                and signer[0]["valueFrom"]["secretKeyRef"]["name"]
                == context.config["deployment"]["secret"]["name"]
            ), "Sigbot must use its scoped business verifier Secret"
        identity = AuthguardIdentity.prepare(context)
        AuthguardIdentity.workload(context, context.config["workflow_id"])
        return {
            "deployments": services,
            "metadata_version": metadata.json()["version"],
            "published_signing_keys": len(jwks.json()["keys"]),
            "management_api_anonymous_denied": True,
            "management_api_secret_authenticated": True,
            "sigbot_shared_signer_secret": True,
            "workload_identity_registered_and_granted": True,
            "test_principal_id": identity["principal_id"],
            "gateway_https_origin": identity["origin"],
        }
