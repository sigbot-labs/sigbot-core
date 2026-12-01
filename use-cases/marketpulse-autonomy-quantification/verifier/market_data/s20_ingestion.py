from util.process import E2EProcessHelper
from verifier.context import BaseVerifier, VerificationContext


class E2ES20IngestionVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """The owning checks redeploy only their required scenario dependencies."""

    @staticmethod
    def init(context: VerificationContext):
        """Initialization follows the actual producer/consumer sequence below."""

    @staticmethod
    def verify(context: VerificationContext):
        results = {}
        from verifier.market_data.boundaries_checks import E2ES10BoundariesVerifier

        results["boundaries"] = context.check("boundaries", E2ES10BoundariesVerifier)

        results["datafeed"] = context.check(
            "datafeed", E2ES20IngestionVerifier._verify_datafeed
        )

        results["policy"] = context.check(
            "policy", E2ES20IngestionVerifier._verify_policy
        )
        from verifier.market_data.history_checks import E2ES14HistoryVerifier

        results["history"] = context.check("history", E2ES14HistoryVerifier)
        return results

    @staticmethod
    def _verify_datafeed(context: VerificationContext):
        return E2EProcessHelper.execute(
            context,
            "sigbot-datafeed",
            "contracts",
            [
                "real_rest_mcp_a2a_transport_equivalence",
                "postgres_late_revision_future_exclusion_and_partition_equivalence",
                "source_revisions_preserve_canonical_delivery_and_allocate_distinct_sequences",
                "as_of_uses_only_persisted_facts_and_duplicate_request_keeps_canonical_reply",
                "active_latest_commits_two_real_sources_and_reply_once_across_restart",
                "independent_symbol_checkpoints_and_reversed_queries_preserve_results",
            ],
            {
                "MARKETPULSE_TWITTER_URL": context.endpoint("twitter"),
                "MARKETPULSE_TRUTHSOCIAL_URL": context.endpoint("truthsocial"),
                "MARKETPULSE_DATABASE_URL": context.secret("database_url_env"),
                "MARKETPULSE_MARKET_URL": context.endpoint("market"),
            },
        )

    @staticmethod
    def _verify_policy(context: VerificationContext):
        return E2EProcessHelper.execute(
            context,
            "sigbot-datafeed",
            "policy_news",
            [
                "official_federal_reserve_feed_is_read_only_and_dated",
                "official_treasury_feed_is_read_only_and_dated",
            ],
            {
                "MARKETPULSE_POLICY_URL": context.endpoint("policy"),
                "MARKETPULSE_POLICY_CA_FILE": str(
                    context.root / ".runtime/market-tls/ca.crt"
                ),
            },
        )
