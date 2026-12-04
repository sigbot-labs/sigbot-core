from util.process import E2EProcessHelper
import os
import psycopg
from verifier.workflow_configuration.runtime import ProductServices
import json
from verifier.context import BaseVerifier, VerificationContext


class E2ES50DeliveryVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """The owning checks redeploy only their required scenario dependencies."""

    @staticmethod
    def init(context: VerificationContext):
        """Initialization follows the actual producer/consumer sequence below."""

    @staticmethod
    def verify(context: VerificationContext):
        results = {}

        results["exporter-contract"] = context.check(
            "exporter-contract", E2ES50DeliveryVerifier._verify_exporter_contract
        )
        from verifier.delivery_audit.archive_checks import E2ES35ArchiveVerifier

        results["logger-contract"] = context.check(
            "logger-contract", E2ES35ArchiveVerifier
        )
        from verifier.delivery_audit.delivery_checks import E2ES45DeliveryVerifier

        results["logs"] = context.check("logs", E2ES45DeliveryVerifier)

        results["notifier"] = context.check(
            "notifier", E2ES50DeliveryVerifier._verify_notifier
        )

        results["exporter"] = context.check(
            "exporter", E2ES50DeliveryVerifier._verify_exporter
        )
        return results

    @staticmethod
    def _verify_exporter_contract(context: VerificationContext):
        return E2EProcessHelper.execute(
            context,
            "sigbot-exporter",
            "export_delivery",
            [
                "real_kafka_ack_restart_dedup_out_of_order_cursor_and_scope",
            ],
            {
                "MARKETPULSE_DATABASE_URL": context.secret("database_url_env"),
                "MARKETPULSE_KAFKA_BROKERS": context.endpoint("kafka"),
            },
        )

    @staticmethod
    def _verify_notifier(context: VerificationContext):
        service = ProductServices(context).ready("notifier")
        run_id = os.environ[context.config["workflow"]["run_id_env"]]
        with psycopg.connect(context.secret("database_url_env")) as connection:
            rows = connection.execute(
                "SELECT channel,recipient,state,payload->>'body' FROM ntf_delivery "
                "WHERE env=%s AND tenant_id=%s AND run_id=%s AND owner_node_id=11 AND producer_node_id=5",
                (
                    context.config["scope"]["env"],
                    context.config["scope"]["tenant_id"],
                    run_id,
                ),
            ).fetchall()
        assert rows and all(
            row[:3] == ("in_app", "trader", "delivered") and row[3] for row in rows
        ), "actual Notifier did not deliver the Strategy requests"
        recovery = E2EProcessHelper.execute(
            context,
            "sigbot-notifier",
            "notifier_runtime",
            [
                "postgres_in_app_duplicate_scope_single_owner_and_crash_recovery",
            ],
            {"MARKETPULSE_DATABASE_URL": context.secret("database_url_env")},
        )
        return {
            "service": service,
            "deliveries": rows,
            "recovery": recovery,
            "scope": "real in-app service; not SMTP or Telegram acceptance",
        }

    @staticmethod
    def _verify_exporter(context: VerificationContext):
        service = ProductServices(context).ready("exporter")
        run_id = os.environ[context.config["workflow"]["run_id_env"]]
        with psycopg.connect(context.secret("database_url_env")) as connection:
            rows = connection.execute(
                "SELECT seq,cursor FROM exp_checkpoint WHERE env=%s AND tenant_id=%s AND run_id=%s AND partition_key='5'",
                (
                    context.config["scope"]["env"],
                    context.config["scope"]["tenant_id"],
                    run_id,
                ),
            ).fetchall()
        assert rows, "actual Exporter did not commit a Kafka checkpoint"
        output = BaseVerifier.middleware_exec(
            context,
            "kafka",
            [
                "env",
                "KAFKA_HEAP_OPTS=-Xmx128m",
                "/opt/kafka/bin/kafka-console-consumer.sh",
                "--bootstrap-server",
                "kafka:9092",
                "--topic",
                "marketpulse-runtime",
                "--from-beginning",
                "--timeout-ms",
                "10000",
                "--max-messages",
                "100",
            ],
            allow_exit_codes=(0, 1),
        )
        records = []
        for line in output.splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            expected = f"{context.config['scope']['env']}/{context.config['scope']['tenant_id']}/{run_id}/5/"
            if record.get("key", "").startswith(expected):
                records.append(record)
        assert records and all(
            record["rows"] and record["range"] == "Trades!A2:B2" for record in records
        ), "real Kafka has no export from this run"
        return {
            "service": service,
            "checkpoints": rows,
            "kafka_records": records,
            "scope": "real Kafka service; no Google Sheets acceptance",
        }
