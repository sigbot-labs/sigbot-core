from util.process import E2EProcessHelper
import os
import psycopg
from verifier.workflow_configuration.runtime import ProductServices
from verifier.context import BaseVerifier, VerificationContext


class E2ES30DecisionVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """The owning checks redeploy only their required scenario dependencies."""

    @staticmethod
    def init(context: VerificationContext):
        """Initialization follows the actual producer/consumer sequence below."""

    @staticmethod
    def verify(context: VerificationContext):
        results = {}
        from verifier.execution_settlement.pipeline_checks import E2ES41PipelineVerifier

        results["pipeline"] = context.check("pipeline", E2ES41PipelineVerifier)

        results["strategy"] = context.check(
            "strategy", E2ES30DecisionVerifier._verify_strategy
        )

        results["evaluator"] = context.check(
            "evaluator", E2ES30DecisionVerifier._verify_evaluator
        )
        return results

    @staticmethod
    def _verify_strategy(context: VerificationContext):
        effects = E2EProcessHelper.execute(
            context,
            "sigbot-strategy-runner",
            "service_effects",
            [
                "account_callbacks_commit_requests_once_and_service_results_return_through_on_data",
                "lost_checkpoint_owner_rolls_back_inbox_and_all_service_requests",
            ],
            {"MARKETPULSE_DATABASE_URL": context.secret("database_url_env")},
        )

        routing = E2EProcessHelper.execute(
            context,
            "sigbot-strategy-runner",
            "strategy_routing",
            [
                "previous_run_is_durably_quarantined_per_instance_before_clock_or_callback",
                "routing_quarantine_cannot_bypass_scope_or_workflow",
                "same_topic_other_targets_and_edges_are_durable_without_consuming_the_intended_inbox",
            ],
            {"MARKETPULSE_DATABASE_URL": context.secret("database_url_env")},
        )
        return {"effects": effects, "routing": routing}

    @staticmethod
    def _verify_evaluator(context: VerificationContext):
        service = ProductServices(context).ready("evaluator")
        run_id = os.environ[context.config["workflow"]["run_id_env"]]
        with psycopg.connect(context.secret("database_url_env")) as connection:
            rows = connection.execute(
                "SELECT probabilities,model_version,facts,inferences,as_of,available_at,valid_until "
                "FROM eval_snapshot WHERE env=%s AND tenant_id=%s AND workflow_id=%s AND run_id=%s",
                (
                    context.config["scope"]["env"],
                    context.config["scope"]["tenant_id"],
                    context.config["workflow_id"],
                    run_id,
                ),
            ).fetchall()
        assert rows, "real Evaluator did not persist a snapshot"
        for probabilities, model, facts, inferences, as_of, available, expires in rows:
            assert set(probabilities) == {
                "trend",
                "range",
                "stabilizing",
                "suppression",
                "unknown",
            }
            assert abs(sum(map(float, probabilities.values())) - 1) < 0.000001
            assert (
                model
                and facts
                and inferences
                and as_of <= available
                and as_of < expires
            )
        return {
            "service": service,
            "snapshots": len(rows),
            "model_boundary": "explicit external model fixture",
        }
