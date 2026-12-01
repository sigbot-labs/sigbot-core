import hashlib
import json
import os
import time

import psycopg
from verifier.delivery_audit.archive import ArchiveStorage
from verifier.context import BaseVerifier, VerificationContext
from verifier.recovery_replay.broker import BrokerPublisher
from verifier.workflow_configuration.runtime import ProductServices


class LoggerServiceProbe:
    @staticmethod
    def verify(context, run_id, record):
        service = ProductServices(context).ready("logger")
        storage = ArchiveStorage(context)
        payload = storage.read(record["object_key"])
        message = json.loads(payload)
        assert message["run_id"] == run_id and message["node_id"] == 5
        scope = context.config["scope"]
        topic = f"internal/v2/{scope['env']}/{scope['tenant_id']}/workflow/{context.config['workflow_id']}/log/event"
        # Replay the actual captured event without inventing an internal producer/fact.
        BrokerPublisher.publish(context, topic, message)
        manifest = json.loads(
            (context.report_root / "runtime/processes.json").read_text()
        )
        workload = next(item for item in manifest if item["name"] == "logger")
        spool = str(context.report_root / "runtime/data/logger.sqlite")
        deadline = time.monotonic() + context.timeout_seconds
        from verifier.workflow_configuration.deployment import RuntimeDeployment

        while time.monotonic() < deadline:
            script = (
                "import sqlite3,json; c=sqlite3.connect("
                + repr("file:" + spool + "?mode=ro")
                + ",uri=True); print(json.dumps(c.execute('SELECT archived,content_sha256 FROM log_buffer WHERE object_key=?',("
                + repr(record["object_key"])
                + ",)).fetchone()))"
            )
            row = json.loads(
                RuntimeDeployment.execute(workload, ["python3", "-c", script])
            )
            if row and row[0] == 1:
                assert row[1] == hashlib.sha256(payload).hexdigest() == record["sha256"]
                return {
                    "service": service,
                    "object_key": record["object_key"],
                    "sha256": row[1],
                    "boundary": "captured actual Strategy log -> Logger MQTT -> own durable WAL -> verified immutable archive/index",
                }
            time.sleep(0.2)
        raise AssertionError(
            "real Logger did not consume and archive the captured event"
        )


class E2ES45DeliveryVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        """No additional scenario deployment is required."""

    @staticmethod
    def init(context: VerificationContext):
        """No additional scenario initialization is required."""

    @staticmethod
    def verify(context: VerificationContext):
        run_id = os.environ.get(context.config["workflow"]["run_id_env"])
        if not run_id:
            raise RuntimeError(
                "a real pipeline run is required before log archive verification"
            )
        storage = ArchiveStorage(context)
        deadline = time.monotonic() + context.timeout_seconds
        after_cursor = 0
        verified = []
        rust_verified = []
        scope = context.config["scope"]
        while time.monotonic() < deadline:
            with psycopg.connect(
                context.secret("database_url_env"), connect_timeout=10
            ) as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT object_key,sha256,byte_length,cursor FROM log_chunk WHERE env=%s AND tenant_id=%s AND run_id=%s AND node_id=5 AND cursor>%s ORDER BY cursor LIMIT 32",
                        (scope["env"], scope["tenant_id"], run_id, after_cursor),
                    )
                    records = cursor.fetchall()
            if records:
                for key, checksum, size, index_cursor in records:
                    payload = storage.read(key)
                    if (
                        len(payload) != size
                        or hashlib.sha256(payload).hexdigest() != checksum
                    ):
                        raise AssertionError(
                            "immutable log object differs from its committed index"
                        )
                    event = json.loads(payload)
                    if (
                        event["scope"] != context.config["scope"]
                        or event["run_id"] != run_id
                    ):
                        raise AssertionError("log object crossed workflow isolation")
                    if event["workflow_id"] != context.config["workflow_id"]:
                        raise AssertionError("log object crossed workflow isolation")
                    after_cursor = index_cursor
                    if "requestSpanId" in event:
                        raise AssertionError(
                            "ephemeral reply correlation leaked into immutable logs"
                        )
                    if "marketpulse:" in event["payload"]["content"]:
                        verified.append(
                            {
                                "object_key": key,
                                "sha256": checksum,
                                "cursor": index_cursor,
                            }
                        )
                    if event["payload"]["source"].startswith("rust:"):
                        rust_verified.append(
                            {
                                "object_key": key,
                                "sha256": checksum,
                                "cursor": index_cursor,
                            }
                        )
                if verified and rust_verified:
                    logger_service = LoggerServiceProbe.verify(
                        context, run_id, verified[-1]
                    )
                    return {
                        "logger_service": logger_service,
                        "verified_objects": verified[:8],
                        "rust_objects": rust_verified[:8],
                        "last_cursor": after_cursor,
                        "path": "real Python stdout + Rust tracing → logger WAL → MinIO → PostgreSQL index",
                    }
            time.sleep(0.5)
        raise AssertionError(
            "both real strategy stdout and Rust tracing must reach the immutable object archive"
        )
