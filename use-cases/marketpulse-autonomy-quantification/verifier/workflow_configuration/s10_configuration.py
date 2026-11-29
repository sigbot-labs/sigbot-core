from util.process import E2EProcessHelper
from verifier.context import BaseVerifier, VerificationContext


class E2ES10ConfigurationVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """The owning checks redeploy only their required scenario dependencies."""

    @staticmethod
    def init(context: VerificationContext):
        """Initialization follows the actual producer/consumer sequence below."""

    @staticmethod
    def verify(context: VerificationContext):
        results = {}

        results["health"] = context.check(
            "health", E2ES10ConfigurationVerifier._verify_health
        )

        results["api"] = context.check("api", E2ES10ConfigurationVerifier._verify_api)

        results["internal-api"] = context.check(
            "internal-api", E2ES10ConfigurationVerifier._verify_internal_api
        )
        from verifier.workflow_configuration.client_checks import E2ES05ClientVerifier

        results["redis"] = context.check("redis", E2ES05ClientVerifier)
        return results

    @staticmethod
    def _verify_health(context: VerificationContext):
        return E2EProcessHelper.execute(
            context,
            "sigbot-core",
            "mgmt_health",
            [
                "real_http_requires_ready_business_and_reachable_database_and_detects_task_exit",
            ],
            {"MARKETPULSE_DATABASE_URL": context.secret("database_url_env")},
        )

    @staticmethod
    def _verify_api(context: VerificationContext):
        return E2EProcessHelper.execute(
            context,
            "sigbot-http",
            "http",
            [
                "signed_context_enforces_domain_crud_and_tenant_boundaries",
            ],
            {"MARKETPULSE_DATABASE_URL": context.secret("database_url_env")},
            ignored=False,
        )

    @staticmethod
    def _verify_internal_api(context: VerificationContext):
        return E2EProcessHelper.execute(
            context,
            "sigbot-http",
            "internal",
            ["http_configuration_and_grpc_ingestion_preserve_transactions"],
            {"MARKETPULSE_DATABASE_URL": context.secret("database_url_env")},
        )
