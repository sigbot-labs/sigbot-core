"""Frozen-history replay through actual strategy, order, matching and wallet processes."""

from __future__ import annotations

import json
import os
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import psycopg
from util.constant import E2EOtherDefinitions
from verifier.context import BaseVerifier, VerificationContext
from verifier.recovery_replay.broker import BrokerCredentials
from verifier.workflow_configuration.runtime import (
    FundingFixture,
    ProductServices,
    RuntimeConfiguration,
)


class ReplayConfiguration(RuntimeConfiguration):
    def __init__(self, context, history):
        super().__init__(context)
        self.run_id = context.run_id
        self.history = history
        self.mode = "backtest"
        self.management_port = 19510

    def strategy(self):
        argument = super().strategy()
        config = json.loads(argument["properties"]["runtime_config"])
        config["virtual_clock"] = True
        # Only routes listed in this fixture's replay barrier may drive callbacks.
        config.update(execution_node_ids=[], order_node_ids=[], wallet_node_ids=[])
        config["configuration"].update(
            acceptance_run_id=self.history["run_id"], enable_outputs=False
        )
        config["edges"] = [
            edge for edge in config["edges"] if edge["source_node_id"] not in (1, 2)
        ]
        config["edges"].append(
            {"source_node_id": 3, "target_node_id": 5, "kind": "feed_news"}
        )
        argument["properties"]["runtime_config"] = json.dumps(config)
        return argument

    def order(self):
        argument = super().order()
        config = json.loads(argument["properties"]["runtime_config"])
        config["exchange"]["endpoint"] = "http://127.0.0.1:18485"
        config["virtual_clock"] = True
        argument["properties"]["runtime_config"] = json.dumps(config)
        argument["properties"]["clock_mode"] = "virtual"
        return argument

    def subscriptions(self):
        scope = self.scope
        key = f"{scope['env']}:{scope['tenant_id']}"
        base = f"internal/v2/{scope['env']}/{scope['tenant_id']}"
        workflow = f"{base}/workflow/{self.workflow_id}"
        account = f"{base}/account/{self.account_id}"
        query = f"datafeed.query:{key}:{self.workflow_id}:3"
        wallet = f"wallet:{key}:{self.account_id}:8"
        routes = [
            (3, 5, workflow + "/feed/news", "strategy.5", "any"),
            (3, 5, workflow + "/feed/market", "strategy.5", "any"),
            (4, 5, workflow + "/evaluation/snapshot", "strategy.5", "any"),
            (5, 3, workflow + "/feed/snapshot/request", query, "any"),
            (3, 5, workflow + "/feed/snapshot/result", "strategy.5", "any"),
            (5, 3, workflow + "/compute/request", query, "any"),
            (3, 5, workflow + "/compute/result", "strategy.5", "any"),
            (5, 5, workflow + "/runtime/event", "strategy.5", "any"),
            (
                5,
                6,
                workflow + "/strategy/signal",
                f"order:{key}:{self.workflow_id}:6",
                "any",
            ),
            (
                6,
                8,
                account + "/wallet/reservation/request",
                wallet + ".reservation",
                "any",
            ),
            (
                8,
                6,
                account + "/wallet/reservation/result",
                f"order:{key}:{self.workflow_id}:6:reservation",
                "any",
            ),
            (7, 8, account + "/execution/event", "wallet.execution.8", "execution"),
            (
                7,
                6,
                account + "/execution/event",
                f"order.execution:{key}:{self.workflow_id}:6",
                "execution",
            ),
            (6, 8, account + "/order/event", wallet + ".status", "order_status"),
        ]
        return {
            "scope": scope,
            "run_id": self.run_id,
            "subscriptions": [
                {
                    "producer_node_id": producer,
                    "target_node_id": target,
                    "topic": topic,
                    "consumer": consumer,
                    "payload_kind": kind,
                }
                for producer, target, topic, consumer, kind in routes
            ],
            "terminal_topics": [
                account + "/portfolio/snapshot",
                account + "/order/event",
            ],
            "max_messages": 10000,
            "timeout_seconds": 45,
        }

    def backtest(self):
        argument = super().backtest()
        argument["properties"].update(bind_addr="127.0.0.1:18485", clock_mode="virtual")
        matching = json.loads(argument["properties"]["matching_config"])
        matching["virtual_clock"] = True
        argument["properties"]["matching_config"] = json.dumps(matching)
        argument["properties"]["replay_config"] = json.dumps(
            {
                "identity": {
                    "scope": self.scope,
                    "workflow_id": self.workflow_id,
                    "node_id": 7,
                    "run_id": self.run_id,
                },
                "history": self.history,
                "data_node_id": 3,
                "evaluation_node_id": 4,
                "barrier": self.subscriptions(),
                "page_size": 16,
                "max_steps": 1000,
                "warmup_from": (
                    datetime.fromisoformat(self.history["from"]) - timedelta(minutes=5)
                ).isoformat(),
                "warmup_limit": 1000,
            }
        )
        return argument

    def services(self):
        query = super().datafeed("binance", 3)
        query["datafeed_config"]["properties"].update(
            query_only="true", clock_mode="virtual"
        )
        return [
            ("api", "api", {"messager_config": self.messager("api")}),
            ("wallet", "wallet", self.wallet()),
            ("order", "order", self.order()),
            ("strategy", "strategy", self.strategy()),
            ("binance", "datafeed", query),
            ("backtest", "backtest", self.backtest()),
        ]


class ReplayServices(ProductServices):
    def __init__(self, context, history):
        super().__init__(context)
        self.configuration = ReplayConfiguration(context, history)

    def seed(self):
        scope = self.context.config["scope"]
        with psycopg.connect(self.context.secret("database_url_env")) as connection:
            row = connection.execute(
                "SELECT env,tenant_id::text,replay_of::text FROM wf_run WHERE run_id=%s",
                (self.configuration.run_id,),
            ).fetchone()
            if row != (
                scope["env"],
                scope["tenant_id"],
                self.configuration.history["run_id"],
            ):
                raise RuntimeError(
                    "historical replay run lacks its explicit source binding"
                )

    def before_start(self, name):
        if name == "backtest":
            FundingFixture.publish(self.context, self.configuration.run_id)


class ReplayFixture:
    @staticmethod
    def prepare(context, history=None, pass_number=1):
        scope = context.config["scope"]
        requested_run = os.environ.get("MARKETPULSE_REPLAY_SOURCE_RUN_ID")
        frozen = datetime.now(timezone.utc)
        with psycopg.connect(context.secret("database_url_env")) as connection:
            if history is None:
                source = connection.execute(
                    "SELECT run_id::text,workflow_id::text FROM wf_run r WHERE env=%s AND tenant_id=%s "
                    "AND (%s::text IS NULL OR run_id=%s) AND EXISTS(SELECT 1 FROM order_info o WHERE o.run_id=r.run_id AND state='filled') "
                    "ORDER BY started_at DESC LIMIT 1",
                    (scope["env"], scope["tenant_id"], requested_run, requested_run),
                ).fetchone()
                if not source:
                    raise RuntimeError(
                        "replay requires a previously completed actual product pipeline"
                    )
                begin = connection.execute(
                    "SELECT MIN(available_at) FROM mkt_event WHERE env=%s AND tenant_id=%s AND run_id=%s",
                    (scope["env"], scope["tenant_id"], source[0]),
                ).fetchone()[0]
                last = connection.execute(
                    "SELECT MAX(updated_at) FROM order_info WHERE run_id=%s AND state='filled'",
                    (source[0],),
                ).fetchone()[0]
                if begin is None or last is None:
                    raise RuntimeError(
                        "historical source lacks persisted market facts and completed executions"
                    )
                until = min(frozen, last + timedelta(seconds=5))
                if until - begin > timedelta(hours=1):
                    raise RuntimeError(
                        "case replay source exceeds the bounded one-hour history interval"
                    )
                history = {
                    "scope": scope,
                    "run_id": source[0],
                    "workflow_id": source[1],
                    "sources": ["twitter", "truthsocial", "binance"],
                    "from": begin.isoformat(),
                    "until": until.isoformat(),
                    "frozen_at": frozen.isoformat(),
                }
            if history["scope"] != scope:
                raise RuntimeError(
                    "fixed replay history belongs to a different source scope"
                )
            target_scope = {
                **scope,
                "env": f"replay-marketpulse-{context.run_id}-{context.round_number}-{pass_number}",
            }
            workflow = E2EOtherDefinitions.generate()
            workflow = connection.execute(
                "INSERT INTO workflow_info(id,env,tenant_id,name,status,dag_config,created_by,updated_by) "
                "SELECT %s,%s,tenant_id,%s,'RUNNING',dag_config,'marketpulse-e2e','marketpulse-e2e' "
                "FROM workflow_info WHERE id=%s RETURNING id::text",
                (
                    workflow,
                    target_scope["env"],
                    "Marketpulse frozen replay",
                    history["workflow_id"],
                ),
            ).fetchone()[0]
            wallet = E2EOtherDefinitions.generate()
            account = E2EOtherDefinitions.generate()
            connection.execute(
                "INSERT INTO ledger_info(id,tenant_id,account_id,exchange,mode,env) VALUES(%s,%s,%s,'BINANCE','backtest',%s)",
                (wallet, scope["tenant_id"], account, target_scope["env"]),
            )
            run_id = E2EOtherDefinitions.generate()
            connection.execute(
                "INSERT INTO wf_run(run_id,workflow_id,env,tenant_id,state,replay_of) VALUES(%s,%s,%s,%s,'running',%s)",
                (
                    run_id,
                    workflow,
                    target_scope["env"],
                    scope["tenant_id"],
                    history["run_id"],
                ),
            )
        config = {
            **context.config,
            "scope": target_scope,
            "workflow_id": workflow,
            "account_id": account,
            "wallet_id": wallet,
        }
        target = replace(
            context,
            config=config,
            run_id=run_id,
            report_root=context.report_root
            / "replay"
            / f"round-{context.round_number}"
            / f"pass-{pass_number}",
        )
        return target, history

    @staticmethod
    def activate(context):
        BrokerCredentials.initialize(context)
        os.environ[context.config["workflow"]["run_id_env"]] = context.run_id


class ReplayVerifier:
    def __init__(self, context):
        self.context = context

    def economics(self, connection, run_id):
        return connection.execute(
            "SELECT symbol,side,price::text,quantity::text,fee::text,fee_asset "
            "FROM ord_execution WHERE run_id=%s ORDER BY executed_at,seq",
            (run_id,),
        ).fetchall()

    def wait(self, target, services):
        deadline = time.monotonic() + self.context.timeout_seconds
        while time.monotonic() < deadline:
            with psycopg.connect(target.secret("database_url_env")) as connection:
                row = connection.execute(
                    "SELECT state,steps,virtual_time FROM bt_checkpoint WHERE run_id=%s",
                    (target.run_id,),
                ).fetchone()
            if row and row[0] == "complete":
                return row
            records = json.loads(services.manifest.read_text())
            if not all(ProductServices.is_running(record) for record in records):
                raise AssertionError(
                    "an actual historical replay participant exited; inspect its runtime log"
                )
            time.sleep(0.2)
        raise AssertionError(
            f"actual historical replay never crossed its durable clock barrier; last checkpoint={row}"
        )

    def run(self):
        first, economics = self.execute()
        second, repeated = self.execute(first["source"], 2)
        assert (
            repeated == economics
        ), "identical frozen inputs changed replay execution economics"
        assert (
            first["steps"] == second["steps"]
        ), "identical frozen input changed clock admission count"
        return {
            "passes": [first, second],
            "equal_execution_economics": True,
            "comparison": "two isolated virtual-clock runs over identical frozen history, AI outputs and matching configuration",
        }

    def execute(self, history=None, pass_number=1):
        for manifest in (self.context.root / "reports").glob(
            "*/replay/**/runtime/processes.json"
        ):
            ProductServices.stop(manifest, backend=self.context.deployer)
        target, history = self.context.state["fixtures"][pass_number - 1]
        keys = [
            target.config["workflow"]["run_id_env"],
            target.config["mqtt"]["password_env"],
            target.config["mqtt"]["username_env"],
        ]
        previous = {key: os.environ.get(key) for key in keys}
        services = ReplayServices(target, history)
        try:
            ReplayFixture.activate(target)
            services.start()
            state, steps, virtual_time = self.wait(target, services)
            with psycopg.connect(target.secret("database_url_env")) as connection:
                source = self.economics(connection, history["run_id"])
                result = self.economics(connection, target.run_id)
                assert (
                    source and result and len(result) == len(source)
                ), "replay must execute every acceptance observation"
                # Live message/query latency is not the historical virtual clock.
                # Verify the real frozen source prices, then compare two isolated
                # replays in run() instead of assuming their ticks equal live ticks.
                for symbol, _, price, _, _, _ in result:
                    assert connection.execute(
                        "SELECT EXISTS(SELECT 1 FROM mkt_event WHERE env=%s AND tenant_id=%s "
                        "AND run_id=%s AND symbol=%s AND event_type='market' AND available_at BETWEEN %s AND %s AND recorded_at<=%s "
                        "AND (payload->>'price')::numeric=%s::numeric)",
                        (
                            history["scope"]["env"],
                            history["scope"]["tenant_id"],
                            history["run_id"],
                            symbol,
                            history["from"],
                            history["until"],
                            history["frozen_at"],
                            price,
                        ),
                    ).fetchone()[0], "replay fill has no actual frozen source tick"
                pending = connection.execute(
                    "SELECT COUNT(*) FROM msg_outbox WHERE run_id=%s AND state<>'sent'",
                    (target.run_id,),
                ).fetchone()[0]
                assert (
                    pending == 0
                ), "replay completed before outgoing effects reached the real broker"
                incomplete = connection.execute(
                    "SELECT COUNT(*) FROM order_info WHERE run_id=%s AND state<>'filled'",
                    (target.run_id,),
                ).fetchone()[0]
                assert (
                    incomplete == 0
                ), "replay completed before execution acknowledgement was reconciled"
                journals = connection.execute(
                    "SELECT COUNT(*) FROM wlt_journal WHERE run_id=%s AND source='execution'",
                    (target.run_id,),
                ).fetchone()[0]
                assert journals == len(
                    result
                ), "replay completed before the wallet booked real executions"
                assert not connection.execute(
                    "SELECT asset,SUM(amount) FROM wlt_posting WHERE run_id=%s GROUP BY asset HAVING SUM(amount)<>0",
                    (target.run_id,),
                ).fetchall(), "replay journal is unbalanced"
                assert (
                    connection.execute(
                        "SELECT COUNT(*) FROM eval_snapshot WHERE run_id=%s",
                        (target.run_id,),
                    ).fetchone()[0]
                    == 0
                ), "replay reran the LLM"
                ai = connection.execute(
                    "SELECT payload->'payload' FROM msg_outbox WHERE run_id=%s AND topic LIKE '%%/evaluation/snapshot' ORDER BY seq",
                    (target.run_id,),
                ).fetchall()
                expected_ai = connection.execute(
                    "SELECT version,probabilities,as_of FROM eval_snapshot WHERE run_id=%s AND available_at BETWEEN %s AND %s "
                    "AND recorded_at<=%s ORDER BY available_at,version",
                    (
                        history["run_id"],
                        history["from"],
                        history["until"],
                        history["frozen_at"],
                    ),
                ).fetchall()
                assert ai and len(ai) == len(
                    expected_ai
                ), "not all frozen AI outputs were replayed"
                assert [(row[0]["version"], row[0]["probabilities"]) for row in ai] == [
                    (row[0], row[1]) for row in expected_ai
                ], "AI replay changed frozen probabilities"
                future = connection.execute(
                    "SELECT COUNT(*) FROM msg_outbox WHERE run_id=%s AND (payload->>'available_time')::timestamptz>%s",
                    (target.run_id, history["until"]),
                ).fetchone()[0]
                assert (
                    future == 0
                ), "wall clock leaked into historical message availability"
                baseline = (
                    result,
                    journals,
                    connection.execute(
                        "SELECT COUNT(*) FROM wlt_posting WHERE run_id=%s",
                        (target.run_id,),
                    ).fetchone()[0],
                )
            services.restart({"backtest"})
            self.wait(target, services)
            with psycopg.connect(target.secret("database_url_env")) as connection:
                after = (
                    self.economics(connection, target.run_id),
                    connection.execute(
                        "SELECT COUNT(*) FROM wlt_journal WHERE run_id=%s AND source='execution'",
                        (target.run_id,),
                    ).fetchone()[0],
                    connection.execute(
                        "SELECT COUNT(*) FROM wlt_posting WHERE run_id=%s",
                        (target.run_id,),
                    ).fetchone()[0],
                )
                assert (
                    after == baseline
                ), "restarting a complete historical run duplicated financial effects"
            return {
                "source": history,
                "run_id": target.run_id,
                "scope": target.config["scope"],
                "state": state,
                "steps": steps,
                "virtual_time": virtual_time.isoformat(),
                "executions": len(result),
                "frozen_ai_outputs": len(ai),
                "restart_idempotent": True,
                "runtime_manifest": str(services.manifest),
                "implementation": "actual Rust replay source → MQTT → strategy/query/order/wallet with a durable clock barrier",
            }, result
        finally:
            ProductServices.stop(services.manifest, backend=self.context.deployer)
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


class E2ES43ReplayVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        for manifest in (context.root / "reports").glob(
            "*/replay/**/runtime/processes.json"
        ):
            ProductServices.stop(manifest, backend=context.deployer)

    @staticmethod
    def init(context: VerificationContext):
        first = ReplayFixture.prepare(context, pass_number=1)
        second = ReplayFixture.prepare(context, first[1], pass_number=2)
        context.state["fixtures"] = [first, second]

    @staticmethod
    def verify(context: VerificationContext):
        return ReplayVerifier(context).run()
