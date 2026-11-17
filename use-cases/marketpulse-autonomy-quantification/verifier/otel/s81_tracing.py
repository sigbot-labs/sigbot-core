from verifier.context import BaseVerifier, VerificationContext


class E2ES81TracingVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """The owning checks redeploy only their required scenario dependencies."""

    @staticmethod
    def init(context: VerificationContext):
        """Initialization follows the actual producer/consumer sequence below."""

    @staticmethod
    def verify(context: VerificationContext):
        results = {}
        from verifier.otel.tracing_checks import E2ES71TracingVerifier

        results["otel-tracing"] = context.check("otel-tracing", E2ES71TracingVerifier)
        return results
