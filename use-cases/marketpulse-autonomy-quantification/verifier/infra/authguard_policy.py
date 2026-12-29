"""Own IAM catalog writes, revisions and server-generated identifiers for this case."""

import httpx
import ssl


class AuthguardPolicy:
    @staticmethod
    def definitions(context):
        tenant = context.config["scope"]["tenant_id"]
        for resource in ("api", "internal", "a2a"):
            for method in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"):
                yield {
                    "scope": f"sigbot.{resource}.{method.lower()}",
                    "urn": f"urn:iam:default:sigbot:{tenant}:{resource}/**",
                    "method": method,
                    "description": "Isolated Sigbot E2E access",
                }

    @staticmethod
    def client(context, token):
        from verifier.infra.authguard import AuthguardDeployment

        return httpx.Client(
            verify=ssl.create_default_context(
                cafile=AuthguardDeployment.directory(context) / "ca.crt"
            ),
            base_url=context.endpoint("authguard_api") + "/api/v1/",
            timeout=60,
            trust_env=False,
            headers={"authorization": "Bearer " + token},
        )

    @classmethod
    def grant(cls, context, principal, name, *, token, workflow_id=None):
        policies = list(cls.definitions(context))
        with cls.client(context, token) as client:
            catalog = client.get("policy", params={"published": "true"})
            catalog.raise_for_status()
            current = {item["scope"]: item for item in catalog.json()["policies"]}
            missing = [item for item in policies if item["scope"] not in current]
            if missing:
                published = client.put(
                    "policy",
                    json={
                        "schemaVersion": "v1",
                        "kind": "Policy",
                        "policyVersion": "v1",
                        "metadata": {
                            "name": "sigbot-e2e",
                            "description": "Isolated Sigbot E2E policies",
                        },
                        "data": {"policies": missing},
                    },
                )
                published.raise_for_status()
                catalog = client.get("policy", params={"published": "true"})
                catalog.raise_for_status()
                current = {item["scope"]: item for item in catalog.json()["policies"]}
            policy_ids = [
                current[item["scope"]]["id"]
                for item in policies
                if workflow_id is None or item["scope"].startswith("sigbot.internal.")
            ]
            roles = client.get("roles")
            roles.raise_for_status()
            role = next(
                (role for role in roles.json()["items"] if role["name"] == name), None
            )
            if role is None:
                response = client.post(
                    "roles", json={"name": name, "policy_ids": policy_ids}
                )
                response.raise_for_status()
                role = response.json()
            existing = client.get("role-bindings")
            existing.raise_for_status()
            if any(
                binding["principal_id"] == principal
                and binding["role_id"] == role["id"]
                for binding in existing.json()["items"]
            ):
                return
            binding = {"principal_id": principal, "role_id": role["id"]}
            if workflow_id is not None:
                tenant = context.config["scope"]["tenant_id"]
                binding["conditions"] = {"tenant_id": tenant}
                binding["resource_urn"] = (
                    f"urn:iam:default:sigbot:{tenant}:internal/datafeed/workflows/{workflow_id}/**"
                )
            response = client.post("role-bindings", json=binding)
            response.raise_for_status()
