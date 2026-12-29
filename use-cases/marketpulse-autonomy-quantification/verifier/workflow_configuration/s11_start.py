import os
from util.process import E2EProcessHelper
from verifier.context import BaseVerifier, VerificationContext


class E2ES11StartVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """The owning checks redeploy only their required scenario dependencies."""

    @staticmethod
    def init(context: VerificationContext):
        """Initialization follows the actual producer/consumer sequence below."""

    @staticmethod
    def verify(context: VerificationContext):
        results = {}
        from verifier.infra.kubernetes_checks import E2ES10KubernetesVerifier

        if context.deployer == "kubernetes":
            results["kubernetes-prepare"] = context.check(
                "kubernetes-prepare", E2ES10KubernetesVerifier
            )

        if context.deployer == "kubernetes":
            results["controller"] = context.check(
                "controller", E2ES11StartVerifier._verify_controller
            )
        from verifier.workflow_configuration.runtime_checks import E2ES40RuntimeVerifier

        results["runtime"] = context.check("runtime", E2ES40RuntimeVerifier)
        return results

    @staticmethod
    def _verify_controller(context: VerificationContext):
        variables = [
            "MARKETPULSE_WORKER_IMAGE",
            "MARKETPULSE_WORKER_NAMESPACE",
            "MARKETPULSE_WORKER_WORKFLOW_ID",
            "MARKETPULSE_WORKER_NETWORK_TARGETS",
            "MARKETPULSE_WORKER_CONFIG_PATH",
            "MARKETPULSE_WORKER_SNAPSHOT_PATH",
            "MARKETPULSE_WORKER_EGRESS_CIDRS",
            "MARKETPULSE_WORKER_EGRESS_PORTS",
            "MARKETPULSE_WORKER_HOST_ALIASES",
            "MARKETPULSE_DATABASE_URL",
        ]
        environment = {name: os.environ[name] for name in variables}
        return E2EProcessHelper.execute(
            context,
            "sigbot-controller",
            "worker_lifecycle",
            [
                "real_kubernetes_worker_lifecycle_and_scope",
            ],
            environment,
        )
