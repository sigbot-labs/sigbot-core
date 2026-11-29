"""Real same-venue multi-account compensation and recovery acceptance."""

from __future__ import annotations

import json
import os
import time
from dataclasses import replace
from decimal import Decimal

import paho.mqtt.publish as mqtt_publish
import psycopg
from util.constant import E2EOtherDefinitions
from verifier.context import BaseVerifier, VerificationContext
from verifier.recovery_replay.broker import BrokerCredentials
from verifier.workflow_configuration.runtime import (
    FundingFixture,
    ProductServices,
    RuntimeConfiguration,
)


class GroupConfiguration(RuntimeConfiguration):
    def __init__(self, context, accounts, wallets):
        super().__init__(context)
        self.run_id = context.run_id
        self.accounts = accounts
        self.wallets = wallets
        self.management_port = 19610

    def wallet_node(self, index):
        node, order = 8 + 10 * index, 6 + 10 * index
        properties = self.base(node)
        properties["runtime_config"] = json.dumps(
            {
                "scope": self.scope,
                "account_id": self.accounts[index],
                "node_id": node,
                "order_node_ids": [order],
            }
        )
        properties["refresh_interval_ms"] = "250"
        return {
            "messager_config": self.messager(f"wallet-{index}"),
            "properties": properties,
            "secrets": None,
        }

    def order_node(self, index):
        argument = super().order()
        config = json.loads(argument["properties"]["runtime_config"])
        config.update(
            node_id=6 + 10 * index,
            wallet_node_id=8 + 10 * index,
            account_id=self.accounts[index],
            execution_group_coordinator_ids=[6],
        )
        config["exchange"]["endpoint"] = "http://127.0.0.1:18486"
        argument["properties"] = {
            **self.base(config["node_id"]),
            "runtime_config": json.dumps(config),
            "refresh_interval_ms": "250",
        }
        argument["messager_config"] = self.messager(f"order-{index}")
        return argument

    def strategy(self):
        argument = super().strategy()
        config = json.loads(argument["properties"]["runtime_config"])
        config.update(
            code=(
                self.context.root / "verifier/decision/runtime_strategy.py"
            ).read_text(),
            class_name="GroupStrategy",
            execution_node_ids=[],
            order_node_ids=[],
            wallet_node_ids=[],
            configuration={"accounts": self.accounts, "wallets": self.wallets},
            edges=[
                {"source_node_id": 3, "target_node_id": 5, "kind": "feed_market"},
                {"source_node_id": 5, "target_node_id": 6, "kind": "strategy_signal"},
                {"source_node_id": 5, "target_node_id": 16, "kind": "strategy_signal"},
            ],
        )
        argument["properties"]["runtime_config"] = json.dumps(config)
        return argument

    def backtest(self):
        argument = super().backtest()
        argument["properties"]["bind_addr"] = "127.0.0.1:18486"
        return argument

    def services(self):
        return [
            ("api", "api", {"messager_config": self.messager("api")}),
            ("backtest", "backtest", self.backtest()),
            ("wallet-first", "wallet", self.wallet_node(0)),
            ("wallet-second", "wallet", self.wallet_node(1)),
            ("order-first", "order", self.order_node(0)),
            ("order-second", "order", self.order_node(1)),
            ("strategy", "strategy", self.strategy()),
            ("binance", "datafeed", self.datafeed("binance", 3)),
        ]


class GroupServices(ProductServices):
    def __init__(self, context, accounts, wallets):
        super().__init__(context)
        self.configuration = GroupConfiguration(context, accounts, wallets)

    def seed(self):
        with psycopg.connect(self.context.secret("database_url_env")) as connection:
            expected = (
                self.context.config["scope"]["env"],
                self.configuration.workflow_id,
            )
            actual = connection.execute(
                "SELECT env,workflow_id::text FROM wf_run WHERE run_id=%s",
                (self.context.run_id,),
            ).fetchone()
            if actual != expected:
                raise RuntimeError(
                    "multi-account runtime does not own its Workflow run"
                )
            from verifier.workflow_configuration.runtime_fixture import (
                RuntimeApiFixture,
            )

            connection.execute(
                "UPDATE wf_run SET params=COALESCE(params,'{}'::jsonb)||%s::jsonb WHERE run_id=%s",
                (
                    json.dumps(RuntimeApiFixture(self.configuration).snapshot()),
                    self.context.run_id,
                ),
            )

    def before_start(self, name):
        if name == "binance":
            # Only account one receives external capital. Wallet two must reject
            # its actual reservation through the ordinary service transaction.
            FundingFixture.publish(self.context, self.context.run_id)


class GroupFixture:
    @staticmethod
    def prepare(context):
        scope = {
            **context.config["scope"],
            "env": f"group-marketpulse-{context.run_id}-{context.round_number}",
        }
        run_id = E2EOtherDefinitions.generate()
        with psycopg.connect(context.secret("database_url_env")) as connection:
            workflow = E2EOtherDefinitions.generate()
            connection.execute(
                "INSERT INTO workflow_info(id,env,tenant_id,name,status,created_by,updated_by) "
                "VALUES(%s,%s,%s,'Marketpulse multi-account compensation','RUNNING','marketpulse-e2e','marketpulse-e2e')",
                (workflow, scope["env"], scope["tenant_id"]),
            )
            accounts = []
            wallets = []
            for _ in range(2):
                wallet, account = (
                    E2EOtherDefinitions.generate(),
                    E2EOtherDefinitions.generate(),
                )
                connection.execute(
                    "INSERT INTO ledger_info(id,tenant_id,account_id,exchange,mode,env) VALUES(%s,%s,%s,'BINANCE','paper',%s)",
                    (wallet, scope["tenant_id"], account, scope["env"]),
                )
                wallets.append(wallet)
                accounts.append(account)
            connection.execute(
                "INSERT INTO wf_run(run_id,workflow_id,env,tenant_id,state) VALUES(%s,%s,%s,%s,'running')",
                (run_id, workflow, scope["env"], scope["tenant_id"]),
            )
        target = replace(
            context,
            config={
                **context.config,
                "scope": scope,
                "workflow_id": workflow,
                "account_id": accounts[0],
                "wallet_id": wallets[0],
            },
            run_id=run_id,
            report_root=context.report_root
            / "groups"
            / f"round-{context.round_number}",
        )
        return target, accounts, wallets


class GroupPipelineVerifier:
    def __init__(self, context):
        self.context = context

    def financial_state(self, target):
        with psycopg.connect(target.secret("database_url_env")) as connection:
            result = {}
            for table in ("order_info", "ord_execution", "wlt_journal", "wlt_posting"):
                result[table] = connection.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE run_id=%s", (target.run_id,)
                ).fetchone()[0]
            result["balances"] = connection.execute(
                "SELECT asset,available::text,locked::text FROM wlt_balance WHERE wallet_id=%s ORDER BY asset",
                (target.config["wallet_id"],),
            ).fetchall()
            return result

    def run(self):
        target, accounts, wallets = self.context.state["fixture"]
        keys = [
            target.config["workflow"]["run_id_env"],
            target.config["mqtt"]["password_env"],
            target.config["mqtt"]["username_env"],
        ]
        previous = {key: os.environ.get(key) for key in keys}
        services = self.context.state["services"]
        try:
            BrokerCredentials.initialize(target)
            os.environ[target.config["workflow"]["run_id_env"]] = target.run_id
            services.start(initialize=False)
            deadline = time.monotonic() + self.context.timeout_seconds
            state = None
            while time.monotonic() < deadline:
                with psycopg.connect(target.secret("database_url_env")) as connection:
                    row = connection.execute(
                        "SELECT state FROM ord_execution_group WHERE run_id=%s AND producer_node_id=5 AND seq=0",
                        (target.run_id,),
                    ).fetchone()
                state = row[0] if row else None
                if state == "compensated":
                    break
                if state in {"compensation_failed", "completed", "held"}:
                    raise AssertionError(
                        f"expected real Wallet rejection followed by successful compensation, got {state}"
                    )
                if not all(
                    ProductServices.is_running(record)
                    for record in json.loads(services.manifest.read_text())
                ):
                    raise AssertionError(
                        "an actual multi-account product participant exited"
                    )
                time.sleep(0.2)
            else:
                raise AssertionError(
                    f"real multi-account coordinator did not settle: {state}"
                )
            with psycopg.connect(target.secret("database_url_env")) as connection:
                assert (
                    connection.execute(
                        "SELECT COUNT(*) FROM ord_execution_leg WHERE run_id=%s",
                        (target.run_id,),
                    ).fetchone()[0]
                    == 2
                )
                rows = connection.execute(
                    "SELECT side,price,quantity,fee FROM ord_execution WHERE run_id=%s AND wallet_id=%s ORDER BY executed_at,seq",
                    (target.run_id, wallets[0]),
                ).fetchall()
                assert len(rows) == 2 and [row[0] for row in rows] == [
                    "BUY",
                    "SELL",
                ], "actual buy and reverse execution are both required"
                assert rows[0][2] == rows[1][2] == Decimal("0.001")
                assert (
                    connection.execute(
                        "SELECT COUNT(*) FROM ord_execution WHERE run_id=%s AND wallet_id=%s",
                        (target.run_id, wallets[1]),
                    ).fetchone()[0]
                    == 0
                )
                assert (
                    connection.execute(
                        "SELECT COUNT(*) FROM order_info WHERE run_id=%s AND wallet_id=%s AND state='rejected'",
                        (target.run_id, wallets[1]),
                    ).fetchone()[0]
                    == 1
                ), "second wallet must reject the actual reservation"
                assert (
                    connection.execute(
                        "SELECT COUNT(*) FROM wlt_journal WHERE wallet_id=%s",
                        (wallets[1],),
                    ).fetchone()[0]
                    == 0
                )
                assert (
                    connection.execute(
                        "SELECT COUNT(*) FROM wlt_journal WHERE run_id=%s AND source='execution'",
                        (target.run_id,),
                    ).fetchone()[0]
                    == 2
                )
                assert not connection.execute(
                    "SELECT asset,SUM(amount) FROM wlt_posting WHERE run_id=%s GROUP BY asset HAVING SUM(amount)<>0",
                    (target.run_id,),
                ).fetchall()
                assert (
                    connection.execute(
                        "SELECT COUNT(*) FROM wlt_position WHERE wallet_id=%s AND size<>0",
                        (wallets[0],),
                    ).fetchone()[0]
                    == 0
                )
                expected_cash = (
                    Decimal("10000")
                    - rows[0][1] * rows[0][2]
                    + rows[1][1] * rows[1][2]
                    - rows[0][3]
                    - rows[1][3]
                )
                available, locked = connection.execute(
                    "SELECT available,locked FROM wlt_balance WHERE wallet_id=%s AND asset='USDT'",
                    (wallets[0],),
                ).fetchone()
                assert (
                    available == expected_cash and locked == 0
                ), "real fees and compensation cash flows disagree with Wallet"
                signals = connection.execute(
                    "SELECT topic,payload FROM msg_outbox WHERE run_id=%s AND topic LIKE '%%/strategy/signal' ORDER BY node_id,seq",
                    (target.run_id,),
                ).fetchall()
                assert (
                    len(signals) == 3
                ), "two original intents and one compensation must be persisted"
                compensation = [
                    payload for _, payload in signals if payload["node_id"] == 6
                ]
                assert (
                    len(compensation) == 1 and compensation[0]["payload"]["reduce_only"]
                )
                assert compensation[0]["payload"]["side"] == "SELL"
            baseline = self.financial_state(target)
            services.restart(
                {
                    "strategy",
                    "order-first",
                    "order-second",
                    "wallet-first",
                    "wallet-second",
                }
            )
            settings = target.config["mqtt"]
            mqtt_publish.multiple(
                [
                    {"topic": topic, "payload": json.dumps(payload), "qos": 1}
                    for _ in range(2)
                    for topic, payload in signals
                ],
                hostname=settings["host"],
                port=settings["port"],
                client_id=f"group-replay-{target.run_id}",
                auth={
                    "username": os.environ[settings["username_env"]],
                    "password": os.environ[settings["password_env"]],
                },
            )
            deadline = time.monotonic() + min(15, self.context.timeout_seconds)
            while time.monotonic() < deadline:
                assert (
                    self.financial_state(target) == baseline
                ), "duplicate group facts changed financial projections after restart"
                time.sleep(0.5)
            return {
                "run_id": target.run_id,
                "scope": target.config["scope"],
                "state": state,
                "accounts": accounts,
                "wallets": wallets,
                "actual_executions": 2,
                "compensation_intents": 1,
                "duplicate_financial_effects": 0,
                "runtime_manifest": str(services.manifest),
                "coverage": "same-venue two-account compensation with explicit external Binance API fixture and product BacktestExchange; not cross-venue acceptance",
            }
        finally:
            ProductServices.stop(services.manifest, backend=self.context.deployer)
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


class E2ES44CompensationVerifier(BaseVerifier):
    @staticmethod
    def deploy(context: VerificationContext):
        for manifest in (context.root / "reports").glob(
            "*/groups/**/runtime/processes.json"
        ):
            ProductServices.stop(manifest, backend=context.deployer)

    @staticmethod
    def init(context: VerificationContext):
        context.state["fixture"] = GroupFixture.prepare(context)
        target, accounts, wallets = context.state["fixture"]
        services = GroupServices(target, accounts, wallets)
        services.seed()
        context.state["services"] = services

    @staticmethod
    def verify(context: VerificationContext):
        return GroupPipelineVerifier(context).run()
