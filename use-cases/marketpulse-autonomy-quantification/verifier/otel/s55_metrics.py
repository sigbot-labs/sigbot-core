from verifier.context import BaseVerifier, VerificationContext


class E2ES55MetricsVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """The owning checks redeploy only their required scenario dependencies."""

    @staticmethod
    def init(context: VerificationContext):
        """Initialization follows the actual producer/consumer sequence below."""

    @staticmethod
    def verify(context: VerificationContext):
        results = {}
        from verifier.otel.metrics_checks import E2ES70MetricsVerifier

        results["otel-metrics"] = context.check("otel-metrics", E2ES70MetricsVerifier)
        return results
