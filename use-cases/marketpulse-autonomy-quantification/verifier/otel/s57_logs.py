from verifier.context import BaseVerifier, VerificationContext


class E2ES57LogsVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """The owning checks redeploy only their required scenario dependencies."""

    @staticmethod
    def init(context: VerificationContext):
        """Initialization follows the actual producer/consumer sequence below."""

    @staticmethod
    def verify(context: VerificationContext):
        results = {}
        from verifier.otel.logs_checks import E2ES72LogsVerifier

        results["otel-logs"] = context.check("otel-logs", E2ES72LogsVerifier)
        return results
