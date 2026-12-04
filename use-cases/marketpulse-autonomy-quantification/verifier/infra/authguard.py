"""Provision and verify the actual Authguard middleware bundled by the platform chart."""

import base64
import hashlib
import os
import secrets
import subprocess
import json
import tempfile

import httpx
import yaml

from util.images import E2EImagesDefinitions


class AuthguardDeployment:
    signing_key = "AUTHGUARD__AUTHZ__SCOPE_DELIVERY__DIRECT_CONTEXT_HMAC_KEY"
    api_token = "AUTHGUARD__AUTHZ__API__TOKEN"
    private_key = "AUTHGUARD__AUTHN__TOKEN__PRIVATE_KEY_B64"
    encryption_key = "AUTHGUARD__AUTHN__TOTP__CREDENTIAL_ENCRYPTION_KEY"
    directory_token = "MARKETPULSE_AUTHGUARD_DIRECTORY_TOKEN"
    required = (
        "AUTHGUARD__STORAGE__POSTGRES__PASSWORD",
        "AUTHGUARD__CACHE__REDIS__PASSWORD",
        signing_key,
        api_token,
        private_key,
        encryption_key,
        directory_token,
    )

    @staticmethod
    def secret_file(context):
        return context.root / ".runtime/authguard-secrets.env"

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
        path = cls.secret_file(context)
        if path.exists():
            if path.stat().st_mode & 0o077:
                raise ValueError("Authguard fixture credentials must be owner-only")
            values = dict(line.split("=", 1) for line in path.read_text().splitlines())
            if set(values) != set(cls.required) or any(not v for v in values.values()):
                raise ValueError("Authguard fixture credentials are incomplete")
        else:
            values = {key: secrets.token_urlsafe(48) for key in cls.required}
            key = subprocess.run(
                [
                    "openssl",
                    "genpkey",
                    "-algorithm",
                    "RSA",
                    "-pkeyopt",
                    "rsa_keygen_bits:2048",
                ],
                capture_output=True,
                check=True,
                timeout=30,
            ).stdout
            values[cls.private_key] = base64.b64encode(key).decode()
            values[cls.encryption_key] = base64.b64encode(
                secrets.token_bytes(32)
            ).decode()
            values[cls.directory_token] = os.environ[context.config["token_env"]]
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w") as stream:
                stream.write("\n".join(f"{k}={v}" for k, v in values.items()) + "\n")
        os.environ.update(values)
        os.environ["MARKETPULSE_AUTHGUARD_ENV"] = str(path)
        os.environ["MARKETPULSE_AUTHGUARD_DIRECTORY"] = str(cls.directory(context))
        os.environ["MARKETPULSE_AUTHGUARD_THEME_DIRECTORY"] = str(
            context.root.parents[1] / "deploy/helm/sigbot/files/authguard-theme"
        )
        if hasattr(context, "config"):
            context.config["endpoints"]["gateway"] = cls.origin(context)
            if provision:
                cls.configure_gateway(context)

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
        context.config["endpoints"]["gateway"] = origin
        directory = cls.directory(context)
        from verifier.infra.tls import CaseTls

        CaseTls.generate(
            directory,
            domain,
            f"DNS:{domain}",
            "gateway",
            key_mode=0o444 if context.deployer == "docker" else 0o600,
        )
        gateway_class = context.config["deployment"]["namespace"] + "-gateway"
        controller = "sigbot.e2e/" + gateway_class
        application = {
            "hosts": [domain],
            "displayName": "Sigbot E2E",
            "returnUris": [origin + "/**"],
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
                        "className": gateway_class,
                        "controllerName": controller,
                        "envoyDeploymentName": "sigbot-gateway",
                        "hostnames": [domain],
                        "tlsSecretName": "sigbot-e2e-tls",
                    }
                }
            },
            "authguard-middleware": {
                "enabled": False,
                "authguard": {
                    "authn": {
                        "applications": {"sigbot": application},
                        "canonical_jwt": {
                            "issuer": origin,
                            "audiences": ["sigbot"],
                            "remote_jwks": {
                                "uri": "http://sigbot-authguard-authn:8082/auth/oidc/jwks",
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
                        / "deploy/sigbot/config/authguard-middleware-values.yaml"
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
        runtime["authn"]["standalone"]["enabled"] = True
        runtime["authn"]["oidc"].update(
            enabled=True,
            clients={
                "sigbot": {
                    "grantTypes": ["authorization_code"],
                    "tokenEndpointAuthMethod": "none",
                    "browserSession": True,
                    "redirectUris": [origin + "/auth/oidc/callback"],
                    "scopes": ["openid", "profile", "api"],
                    "audience": "sigbot",
                }
            },
        )
        runtime["authn"]["wallet"]["enabled"] = False
        runtime["authn"]["accountLinking"]["strategy"] = "first-login"
        runtime["authn"]["token"].update(issuer=origin, audience="sigbot", ttl="2h")
        runtime["authz"]["scope_delivery"]["context_ttl"] = "2h"
        from verifier.infra.authguard_oidc import AuthguardOidc

        AuthguardOidc.configure(context, runtime, cls.directory_token)
        if context.deployer == "docker":
            runtime["mgmt"]["otel"]["endpoint"] = context.config["deployment"][
                "internal"
            ]["otlp_endpoint"]
        values["authguard-middleware"]["authguard"]["authguard-config"] = json.dumps(
            runtime, indent=2
        )
        path.write_text(yaml.safe_dump(values, sort_keys=False))
        if context.deployer == "docker":
            from verifier.infra.authguard_docker import AuthguardDocker

            AuthguardDocker.configure(context, directory, runtime)
            os.environ["MARKETPULSE_AUTHGUARD_DIRECTORY"] = str(directory)
            os.environ["MARKETPULSE_AUTHGUARD_THEME_DIRECTORY"] = str(
                context.root.parents[1] / "deploy/helm/sigbot/files/authguard-theme"
            )

    @classmethod
    def update_runtime(cls, context, runtime):
        path = context.root / ".runtime/authguard-values.yaml"
        values = yaml.safe_load(path.read_text())
        # JSON is valid YAML and preserves JWK keys such as n through Helm's YAML 1.1 parser.
        values["authguard-middleware"]["authguard"]["authguard-config"] = json.dumps(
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
            deployer.deploy_component(component)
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
    def prepare_gateway_secret(cls, context):
        if context.deployer != "kubernetes":
            return
        directory = cls.directory(context)
        context.controller().apply(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "type": "kubernetes.io/tls",
                "metadata": {
                    "name": "sigbot-e2e-tls",
                    "namespace": context.config["deployment"]["namespace"],
                },
                "data": {
                    "tls.key": base64.b64encode(
                        (directory / "gateway.key").read_bytes()
                    ).decode(),
                    "tls.crt": base64.b64encode(
                        (directory / "gateway.crt").read_bytes()
                    ).decode(),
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
        if (
            context.deployer == "docker"
            and (AuthguardDeployment.directory(context) / "envoy.yaml").is_file()
        ):
            from util.docker import E2EDockerDeployer

            docker = E2EDockerDeployer(context)
            directory = AuthguardDeployment.directory(context)
            docker.command(
                docker.engine.arguments()
                + [
                    "run",
                    "--rm",
                    "--network=none",
                    "--read-only",
                    "--tmpfs",
                    "/tmp:size=32m",
                    "--volume",
                    str(directory / "envoy.yaml") + ":/etc/envoy/envoy.yaml:ro",
                    "--volume",
                    str(directory) + ":/tls:ro",
                    os.environ["ENVOY_PROXY_IMAGE"],
                    "--mode",
                    "validate",
                    "-c",
                    "/etc/envoy/envoy.yaml",
                ]
            )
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
                    "chart_version": "2.3.5",
                    "chart_archive_sha256": hashlib.sha256(
                        (
                            context.root.parents[1]
                            / "deploy/helm/sigbot/charts/authguard-charts-2.3.5.tgz"
                        ).read_bytes()
                    ).hexdigest(),
                    "chart_oci_digest": "sha256:bda54ce70af4810228a84558416fb3c63a74f5782116d15378978a228adb93a0",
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
            timeout=15, trust_env=False, headers={"host": domain}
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
            page = client.get(context.endpoint("authguard_web") + "/auth/login")
            page.raise_for_status()
            assert (
                "<html" in page.text.lower()
            ), "Authguard Web did not serve its real assets"
        if context.deployer == "kubernetes":
            api = deployer.resource("deployment", "sigbot-server")
            environment = api["spec"]["template"]["spec"]["containers"][0]["env"]
            signer = [item for item in environment if item["name"] == cls.signing_key]
            assert (
                len(signer) == 1
                and signer[0]["valueFrom"]["secretKeyRef"]["name"]
                == "authguard-secrets"
            ), "Sigbot must use the real Authguard signer Secret"
        identity = AuthguardIdentity.prepare(context)
        AuthguardIdentity.issue_context(context, context.config["workflow_id"])
        return {
            "deployments": services,
            "metadata_version": metadata.json()["version"],
            "published_signing_keys": len(jwks.json()["keys"]),
            "management_api_anonymous_denied": True,
            "management_api_secret_authenticated": True,
            "sigbot_shared_signer_secret": True,
            "workload_grant_issued_by_real_authz": True,
            "test_principal_id": identity["principal_id"],
            "gateway_https_origin": identity["origin"],
        }
