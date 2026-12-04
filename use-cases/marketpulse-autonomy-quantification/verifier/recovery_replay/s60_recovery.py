import json
from util.process import E2EProcessHelper
from verifier.workflow_configuration.runtime import RuntimeConfiguration
from verifier.context import BaseVerifier, VerificationContext


class E2ES60RecoveryVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """The owning checks redeploy only their required scenario dependencies."""

    @staticmethod
    def init(context: VerificationContext):
        """Initialization follows the actual producer/consumer sequence below."""

    @staticmethod
    def verify(context: VerificationContext):
        results = {}
        from verifier.recovery_replay.s61_redis_cluster import (
            E2ES61RedisClusterVerifier,
        )

        results["redis-recovery"] = context.check(
            "redis-recovery", E2ES61RedisClusterVerifier
        )
        from verifier.infra.acl_checks import E2ES03AclVerifier

        results["acl"] = context.check("acl", E2ES03AclVerifier)

        results["broker"] = context.check(
            "broker", E2ES60RecoveryVerifier._verify_broker
        )
        from verifier.recovery_replay.recovery_checks import E2ES42RecoveryVerifier

        results["recovery"] = context.check("recovery", E2ES42RecoveryVerifier)
        from verifier.recovery_replay.compensation_checks import (
            E2ES44CompensationVerifier,
        )

        results["groups"] = context.check("groups", E2ES44CompensationVerifier)
        from verifier.recovery_replay.replay_checks import E2ES43ReplayVerifier

        results["replay"] = context.check("replay", E2ES43ReplayVerifier)
        return results

    @staticmethod
    def _verify_broker(context: VerificationContext):
        configuration = RuntimeConfiguration(context).messager("replay-contract")
        configuration["properties"].update(
            mqtt_server=context.config["mqtt"]["host"],
            mqtt_port=str(context.config["mqtt"]["port"]),
        )
        return E2EProcessHelper.execute(
            context,
            "sigbot-messager",
            "postgres_replay",
            [
                "real_broker_replay_preserves_identity_and_quarantine_ack_is_durable",
            ],
            {
                "SIGBOT_TEST_DATABASE_URL": context.secret("database_url_env"),
                "SIGBOT_TEST_MESSAGE_SCOPE": json.dumps(context.config["scope"]),
                "SIGBOT_TEST_MQTT_CONFIG": json.dumps(configuration),
            },
        )
