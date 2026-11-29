import hashlib
import json
import socket
import httpx
import psycopg
from verifier.infra.verification import DeploymentVerifier
from verifier.context import BaseVerifier, VerificationContext


class E2ES00InfrastructureVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """The owning checks redeploy only their required scenario dependencies."""

    @staticmethod
    def init(context: VerificationContext):
        """Initialization follows the actual producer/consumer sequence below."""

    @staticmethod
    def verify(context: VerificationContext):
        results = {}
        from verifier.infra.structure_checks import E2ES00StructureVerifier

        results["structure"] = context.check("structure", E2ES00StructureVerifier)

        results["schemas"] = context.check(
            "schemas", E2ES00InfrastructureVerifier._verify_schemas
        )

        if not context.config.get("render_only"):
            from verifier.infra.authguard import AuthguardDeployment

            results["authguard"] = context.check(
                "authguard", AuthguardDeployment.verify
            )
            results["infra"] = context.check(
                "infra", E2ES00InfrastructureVerifier._verify_infra
            )

        results["deployment"] = context.check(
            "deployment", E2ES00InfrastructureVerifier._verify_deployment
        )
        return results

    @staticmethod
    def _verify_schemas(context: VerificationContext):
        root = context.root / "deploy/mock-twitter-api/source/mock_twitter_api/config"
        provenance = json.loads((root / "twitter/provenance.json").read_text())
        actual = hashlib.sha256(
            (root / "twitter/openapi.json").read_bytes()
        ).hexdigest()
        assert actual == provenance["sha256"], "X official schema hash mismatch"
        assert provenance["official"] is True
        truth = json.loads(
            (
                context.root
                / "deploy/mock-truthsocial-api/source/mock_truthsocial_api/config/truthsocial/provenance.json"
            ).read_text()
        )
        assert (
            truth["official_openapi_available"] is False
        ), "do not misrepresent the local compatibility contract"
        for provider in ("twitter", "truthsocial"):
            fixtures = context.timeline(provider)(
                provider,
                context.root
                / f"deploy/mock-{provider}-api/source/mock_{provider}_api/config",
            )
            posts = fixtures.create()
            fixtures.response(posts)
        return {
            "x_schema_version": provenance["version"],
            "x_sha256": actual,
            "truthsocial": "Mastodon-compatible local subset; official licensed schema unavailable",
            "fixtures": "synthetic posts validated; no claim they are real public posts",
        }

    @staticmethod
    def _verify_infra(context: VerificationContext):
        result = {}
        with httpx.Client(timeout=context.timeout_seconds) as client:
            for name in ("twitter", "truthsocial", "openai"):
                response = client.get(context.endpoint(name) + "/healthz")
                response.raise_for_status()
                assert response.json()["status"] == "ok"
                result[name] = "healthy"
        mqtt = context.config["mqtt"]
        with socket.create_connection(
            (mqtt["host"], mqtt["port"]), timeout=context.timeout_seconds
        ):
            result["mqtt_tcp"] = "reachable (protocol verified by pipeline scenario)"
        with psycopg.connect(
            context.secret("database_url_env"), connect_timeout=10
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT to_regclass('mkt_event'),to_regclass('msg_outbox'),to_regclass('wf_checkpoint')"
                )
                assert all(
                    cursor.fetchone()
                ), "runtime migrations have not been applied"
                result["postgres"] = "runtime schema present"
        return result

    @staticmethod
    def _verify_deployment(context: VerificationContext):
        return DeploymentVerifier(context).run()
