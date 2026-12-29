"""Approved strategy fixtures executed by the real embedded PyO3 adapter."""

from __future__ import annotations

from datetime import datetime, timedelta

from sigbot_sdk import Effects


class MarketpulseStrategy:
    def on_hyperparameters(self, ctx, update):
        ctx.state["position_controls"]["max_position_ratio"] = update.parameters.get(
            "max_position_ratio", "0.20"
        )
        ctx.state["user"]["evaluated"] = True
        if not ctx.state["user"].get("snapshot_ready"):
            ctx.market.snapshot(
                {
                    "sources": ["binance"],
                    "symbols": ["BTCUSDT"],
                    "mode": {"kind": "LATEST"},
                    "max_age_ms": 300000,
                    "max_skew_ms": 300000,
                    "max_rows": 1,
                }
            )
        return Effects()

    def on_data(self, ctx, event):
        user = ctx.state["user"]
        if event.data.kind == "execution" and ctx.configuration.get(
            "enable_outputs", False
        ):
            return Effects(
                requests=[
                    {
                        "kind": "notification",
                        "query": {
                            "channel": "in_app",
                            "recipient": "trader",
                            "template": "fill",
                            "variables": {"symbol": event.symbol},
                        },
                    },
                    {
                        "kind": "export",
                        "query": {
                            "range": "Trades!A2:B2",
                            "rows": [[event.symbol, event.data.value.quantity]],
                        },
                    },
                ]
            )
        if event.data.kind == "snapshot":
            user["snapshot_ready"] = True
            end = datetime.fromisoformat(ctx.clock.now.replace("Z", "+00:00"))
            ctx.compute.submit(
                {
                    "history_from": (end - timedelta(minutes=5)).isoformat(),
                    "as_of": end.isoformat(),
                    "sources": ["binance"],
                    "symbols": ["BTCUSDT"],
                    "window_ms": 60000,
                    "group_by": ["symbol"],
                    "aggregations": ["count", "mean", "first", "last"],
                    "predict": {
                        "model_version": "mean-price-v1",
                        "partitioning": "independent_symbols",
                    },
                    "max_rows": 10,
                    "max_bytes": 8192,
                }
            )
            return Effects()
        if event.data.kind == "compute":
            user["compute_ready"] = True
            return Effects()
        if event.data.kind == "news":
            marker = ctx.configuration.get("acceptance_run_id", ctx.identity.run_id)
            if (
                f"marketpulse acceptance observation {marker}:"
                in event.data.value.text.lower()
            ):
                observations = user.setdefault("accepted_observations", [])
                if event.data.value.text not in observations:
                    observations.append(event.data.value.text)
                    user["pending_observations"] = (
                        user.get("pending_observations", 0) + 1
                    )
            return Effects()
        if (
            event.data.kind != "market"
            or not user.get("evaluated")
            or not user.get("compute_ready")
            or not user.get("pending_observations")
        ):
            return Effects()
        user["pending_observations"] = user["pending_observations"] - 1
        print("marketpulse: evaluated source facts produced a bounded trading intent")
        intent = {
            "account_id": ctx.portfolio.account_id,
            "wallet_id": ctx.portfolio.wallet_id,
            "exchange": "BINANCE",
            "symbol": event.symbol,
            "side": "BUY",
            "quantity": "0.001",
            "order_type": "MARKET",
            "limit_price": None,
            "reduce_only": False,
            "market": {
                "source": event.source,
                "event_time": event.event_time,
                "available_time": event.available_time,
                "price": str(event.data.value.price),
            },
        }
        return Effects(intents=[intent])


class GroupStrategy:
    def on_hyperparameters(self, ctx, update):
        return Effects()

    def on_data(self, ctx, event):
        if event.data.kind != "market" or ctx.state["user"].get("submitted"):
            return Effects()
        ctx.state["user"]["submitted"] = True
        deadline = (
            datetime.fromisoformat(ctx.clock.now.replace("Z", "+00:00"))
            + timedelta(seconds=120)
        ).isoformat()
        intents = []
        for index, account_id in enumerate(ctx.configuration.accounts):
            intents.append(
                {
                    "account_id": account_id,
                    "wallet_id": ctx.configuration.wallets[index],
                    "exchange": "BINANCE",
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "quantity": "0.001",
                    "order_type": "MARKET",
                    "limit_price": None,
                    "reduce_only": False,
                    "market": {
                        "source": event.source,
                        "event_time": event.event_time,
                        "available_time": event.available_time,
                        "price": str(event.data.value.price),
                    },
                    "execution_group": {
                        "group_seq": 0,
                        "coordinator_node_id": 6,
                        "leg_index": index,
                        "leg_count": 2,
                        "deadline": deadline,
                        "failure_policy": "compensate_filled",
                    },
                }
            )
        print("marketpulse: two-account group submitted to the real order coordinators")
        return Effects(intents=intents)


class DeploymentStrategy:
    def on_hyperparameters(self, ctx, update):
        return Effects()

    def on_data(self, ctx, event):
        user = ctx.state["user"]
        user["callbacks"] = user.get("callbacks", 0) + 1
        return Effects()
