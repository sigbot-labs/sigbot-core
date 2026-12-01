"""External capital fixture; only the real Wallet may commit its postings."""

import time

import psycopg
from verifier.recovery_replay.broker import BrokerPublisher


class FundingFixture:
    @staticmethod
    def publish(context, run_id):
        scope = context.config["scope"]
        account_id = context.config["account_id"]
        wallet_id = context.config["wallet_id"]
        # A fixed external source identity makes repeated bootstrap idempotent.
        occurred = "2026-10-27T00:00:00Z"
        payload = {
            "version": 2,
            "scope": scope,
            "workflow_id": context.config["workflow_id"],
            "account_id": account_id,
            "node_id": 9,
            "target_node_id": 8,
            "run_id": run_id,
            "seq": 0,
            "attempt_no": 0,
            "kind": "event",
            "event_time": occurred,
            "available_time": occurred,
            "produced_at": occurred,
            "traceparent": "00-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-cccccccccccccccc-01",
            "payload": {
                "wallet_id": wallet_id,
                "account_id": account_id,
                "exchange": "BINANCE",
                "source": "e2e-funding-provider",
                "source_event_id": "marketpulse-opening-USDT",
                "asset": "USDT",
                "amount": "10000",
                "occurred_at": occurred,
            },
        }
        topic = f"internal/v2/{scope['env']}/{scope['tenant_id']}/account/{account_id}/execution/event"
        BrokerPublisher.publish(context, topic, payload)
        deadline = time.monotonic() + min(context.timeout_seconds, 30)
        while time.monotonic() < deadline:
            with psycopg.connect(
                context.secret("database_url_env"), connect_timeout=10
            ) as connection:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT COUNT(*) FROM wlt_journal WHERE wallet_id=%s AND source='funding/e2e-funding-provider' AND fact_ref='marketpulse-opening-USDT'",
                        (wallet_id,),
                    )
                    if cursor.fetchone()[0] == 1:
                        return
            time.sleep(0.2)
        raise RuntimeError("real wallet did not commit opening funding fact")
