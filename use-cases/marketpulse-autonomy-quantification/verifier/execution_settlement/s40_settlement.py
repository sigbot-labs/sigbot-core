from util.process import E2EProcessHelper
import os
import psycopg
from verifier.workflow_configuration.runtime import ProductServices
from verifier.context import BaseVerifier, VerificationContext


class E2ES40SettlementVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """The owning checks redeploy only their required scenario dependencies."""

    @staticmethod
    def init(context: VerificationContext):
        """Initialization follows the actual producer/consumer sequence below."""

    @staticmethod
    def verify(context: VerificationContext):
        results = {}

        results["order"] = context.check(
            "order", E2ES40SettlementVerifier._verify_order
        )

        results["order-groups"] = context.check(
            "order-groups", E2ES40SettlementVerifier._verify_order_groups
        )

        results["backtest"] = context.check(
            "backtest", E2ES40SettlementVerifier._verify_backtest
        )

        results["wallet"] = context.check(
            "wallet", E2ES40SettlementVerifier._verify_wallet
        )
        from verifier.execution_settlement.integrity_checks import (
            E2ES04IntegrityVerifier,
        )

        results["database"] = context.check("database", E2ES04IntegrityVerifier)
        return results

    @staticmethod
    def _verify_order(context: VerificationContext):
        environment = {"MARKETPULSE_DATABASE_URL": context.secret("database_url_env")}
        delivery = E2EProcessHelper.execute(
            context,
            "sigbot-order",
            "venue_polling",
            [
                "account_broadcast_other_workflow_commits_quarantine_before_ack",
                "restart_restores_cursor_and_repeated_trades_do_not_duplicate_execution_or_fees",
                "missing_fees_and_invalid_pages_leave_facts_outbox_and_cursor_uncommitted",
                "leases_fence_expired_owners_and_scope_node_filters_select_only_owned_intents",
                "wallet_mode_mismatch_blocks_venue_observation_without_advancing_facts_or_cursor",
            ],
            environment,
        )
        reconciliation = E2EProcessHelper.execute(
            context,
            "sigbot-order",
            "order_reconciliation",
            [
                "unknown_submission_only_reconciles_and_preparation_is_immutable",
            ],
            environment,
        )
        return {"delivery": delivery, "reconciliation_and_mode_fence": reconciliation}

    @staticmethod
    def _verify_order_groups(context: VerificationContext):
        return E2EProcessHelper.execute(
            context,
            "sigbot-order",
            "execution_groups",
            [
                "completed_group_requires_wallet_booking_and_workflow_owner",
                "compensation_is_reduce_only_once_and_survives_coordinator_restart",
                "unknown_and_partial_fills_wait_for_terminal_cumulative_quantity",
                "hold_policy_never_emits_compensation",
                "rejected_compensation_is_a_visible_terminal_failure",
                "immutable_leg_identity_and_admission_deadline_are_enforced",
            ],
            {"MARKETPULSE_DATABASE_URL": context.secret("database_url_env")},
        )

    @staticmethod
    def _verify_backtest(context: VerificationContext):
        return E2EProcessHelper.execute(
            context,
            "sigbot-backtest",
            "resting_orders",
            [
                "limit_waits_for_a_later_crossing_tick_and_restart_cannot_duplicate_its_fill",
                "late_historical_ticks_cannot_fill_an_order_accepted_after_their_event_time",
            ],
            {"MARKETPULSE_DATABASE_URL": context.secret("database_url_env")},
        )

    @staticmethod
    def _verify_wallet(context: VerificationContext):
        service = ProductServices(context).ready("wallet")
        run_id = os.environ[context.config["workflow"]["run_id_env"]]
        wallet = context.config["wallet_id"]
        with psycopg.connect(context.secret("database_url_env")) as connection:
            executions = connection.execute(
                "SELECT COUNT(*) FROM wlt_journal WHERE wallet_id=%s AND run_id=%s AND source='execution'",
                (wallet, run_id),
            ).fetchone()[0]
            unbalanced = connection.execute(
                "SELECT asset,SUM(amount) FROM wlt_posting WHERE wallet_id=%s AND run_id=%s GROUP BY asset HAVING SUM(amount)<>0",
                (wallet, run_id),
            ).fetchall()
            balances = connection.execute(
                "SELECT asset,available::text,locked::text FROM wlt_balance WHERE wallet_id=%s ORDER BY asset",
                (wallet,),
            ).fetchall()
            portfolio = connection.execute(
                "SELECT COUNT(*) FROM msg_outbox WHERE run_id=%s AND node_id=8 AND topic LIKE '%%/portfolio/snapshot'",
                (run_id,),
            ).fetchone()[0]
        assert (
            executions > 0 and balances and portfolio > 0
        ), "real Wallet did not apply executions and publish its portfolio"
        assert not unbalanced, "actual Wallet postings are not balanced"
        return {
            "service": service,
            "execution_journals": executions,
            "balances": balances,
            "portfolio_events": portfolio,
        }
