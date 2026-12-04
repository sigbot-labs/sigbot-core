"""Own IAM catalog writes, revisions and server-generated identifiers for this case."""

import httpx


class AuthguardPolicy:
    @staticmethod
    def actions(context):
        scope = context.config["scope"]
        base = f"urn:iam:default:sigbot:global:{scope['tenant_id']}:"
        domain = context.config["deployment"]["authguard"]["domain"]
        actions = []
        for action, methods in (
            ("sigbot:read", ["GET", "HEAD"]),
            ("sigbot:write", ["POST", "PUT", "PATCH", "DELETE"]),
        ):
            matchers = []
            for index, path in enumerate(
                (
                    "/api/v1/{collection}",
                    "/api/v1/{collection}/{id}",
                    "/api/v1/{collection}/{id}/{operation}",
                    "/internal/datafeed",
                )
            ):
                matchers.append(
                    {
                        "id": f"{action.rsplit(':', 1)[1]}-{index}",
                        "methods": methods,
                        "hosts": [domain],
                        "path": path,
                        "resource_urn": base + path.lstrip("/"),
                        "parent_urns": [],
                    }
                )
            actions.append(
                {
                    "identifier": action,
                    "description": "Isolated Sigbot E2E access",
                    "route_matchers": matchers,
                }
            )
        return actions

    @staticmethod
    def client(context, token):
        return httpx.Client(
            base_url=context.endpoint("authguard_api") + "/api/v1/",
            timeout=30,
            trust_env=False,
            headers={"authorization": "Bearer " + token},
        )

    @classmethod
    def grant(cls, context, principal, actions, resources, name, *, token):
        with cls.client(context, token) as client:

            def create(collection, payload):
                policy = client.get("policy")
                policy.raise_for_status()
                response = client.post(
                    collection,
                    json=payload,
                    headers={"If-Match": str(policy.json()["revision"])},
                )
                response.raise_for_status()
                return response.json()["resource"]

            policy = client.get("policy")
            policy.raise_for_status()
            current = policy.json()
            identifiers = {action["identifier"] for action in current["actions"]}
            for action in cls.actions(context):
                if action["identifier"] not in identifiers:
                    create("actions", action)
            role = next(
                (role for role in current["roles"] if role["name"] == name), None
            )
            if role is None:
                role = create("roles", {"name": name, "action_ids": actions})
            base = (
                f"urn:iam:default:sigbot:global:{context.config['scope']['tenant_id']}:"
            )
            for resource in resources:
                urn = base + resource
                if not any(
                    binding["principal_id"] == principal
                    and binding["role_id"] == role["id"]
                    and binding["resource_urn"] == urn
                    for binding in current["role_bindings"]
                ):
                    create(
                        "role-bindings",
                        {
                            "principal_id": principal,
                            "role_id": role["id"],
                            "effect": "ALLOW",
                            "resource_urn": urn,
                            "conditions": {},
                        },
                    )
