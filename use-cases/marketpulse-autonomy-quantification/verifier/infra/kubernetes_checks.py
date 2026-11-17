from verifier.context import BaseVerifier, VerificationContext
from verifier.workflow_configuration.workers import KubernetesWorkers


class E2ES10KubernetesVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        return KubernetesWorkers(context).deploy()

    @staticmethod
    def init(context: VerificationContext):
        """No additional scenario initialization is required."""

    @staticmethod
    def verify(context: VerificationContext):
        evidence = context.state["deployment"]
        assert evidence["connectivity"], "worker middleware connectivity is missing"
        return evidence
