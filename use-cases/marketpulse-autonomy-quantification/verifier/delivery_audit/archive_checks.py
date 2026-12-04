import os

from util.process import E2EProcessHelper
from verifier.delivery_audit.archive import ArchiveStorage
from verifier.context import BaseVerifier, VerificationContext


class E2ES35ArchiveVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """No additional scenario deployment is required."""

    @staticmethod
    def init(context: VerificationContext):
        ArchiveStorage(context).bootstrap()

    @staticmethod
    def verify(context: VerificationContext):
        persistence = E2EProcessHelper.execute(
            context,
            "sigbot-logger",
            "archive_persistence",
            [
                "durable_restart_late_cursor_dedup_and_scope",
            ],
            {"MARKETPULSE_DATABASE_URL": context.secret("database_url_env")},
        )
        archive = context.config["log_archive"]
        tracing = E2EProcessHelper.execute(
            context,
            "sigbot-logger",
            "tracing_archive",
            [
                "actual_tracing_offline_wal_restart_minio_index_and_cursor",
            ],
            {
                "MARKETPULSE_DATABASE_URL": context.secret("database_url_env"),
                archive["access_key_env"]: os.environ[archive["access_key_env"]],
                archive["secret_key_env"]: os.environ[archive["secret_key_env"]],
            },
        )

        return {"persistence": persistence, "tracing": tracing}
