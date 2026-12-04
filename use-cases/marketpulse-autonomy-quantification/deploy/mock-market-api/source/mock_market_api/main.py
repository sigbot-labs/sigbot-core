"""Explicit external market/RSS fixtures; all processing and trading remain in Sigbot."""

import time
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, HTTPException, Request, Response


class MarketApi:
    def __init__(self):
        self.app = FastAPI(title="Explicit synthetic external market APIs")
        for path, handler, methods in (
            ("/healthz", self.health, ["GET"]),
            ("/api/v3/trades", self.trades, ["GET"]),
            ("/api/v3/historicalTrades", self.trades, ["GET"]),
            ("/api/v3/ticker/price", self.ticker, ["GET"]),
            ("/api/v3/ticker/24hr", self.day_ticker, ["GET"]),
            ("/api/v3/exchangeInfo", self.exchange_info, ["GET"]),
            ("/info", self.hyperliquid, ["POST"]),
            ("/policy/fed", self.policy, ["GET"]),
            ("/policy/treasury", self.policy, ["GET"]),
        ):
            self.app.add_api_route(path, handler, methods=methods)

    @staticmethod
    def health():
        return {"status": "ready", "external_mock": True}

    @staticmethod
    def price(symbol):
        return "65000.00" if symbol == "BTCUSDT" else "20.00"

    def trades(self, symbol: str, limit: int = 1):
        if not symbol or not 1 <= limit <= 1000:
            raise HTTPException(400, "invalid public trade query")
        now = int(time.time() * 1000)
        return [
            {
                "id": now,
                "price": self.price(symbol),
                "qty": "1.00000000",
                "quoteQty": self.price(symbol),
                "time": now - 50,
                "isBuyerMaker": False,
                "isBestMatch": True,
            }
        ]

    def ticker(self, symbol: str):
        return {"symbol": symbol, "price": self.price(symbol)}

    def day_ticker(self, symbol: str):
        now = int(time.time() * 1000)
        price = self.price(symbol)
        return {
            "symbol": symbol,
            "openPrice": price,
            "highPrice": price,
            "lowPrice": price,
            "lastPrice": price,
            "volume": "100.00000000",
            "quoteVolume": "6500000.00",
            "openTime": now - 86400000,
            "closeTime": now - 50,
            "firstId": now - 100,
            "lastId": now,
            "count": 100,
        }

    @staticmethod
    def exchange_info():
        return {
            "timezone": "UTC",
            "serverTime": int(time.time() * 1000),
            "rateLimits": [],
            "exchangeFilters": [],
            "symbols": [
                {
                    "symbol": symbol,
                    "status": "TRADING",
                    "baseAsset": base,
                    "baseAssetPrecision": 8,
                    "quoteAsset": quote,
                    "quotePrecision": 8,
                    "quoteAssetPrecision": 8,
                    "orderTypes": ["MARKET", "LIMIT"],
                    "icebergAllowed": False,
                    "ocoAllowed": False,
                    "isSpotTradingAllowed": True,
                    "isMarginTradingAllowed": False,
                    "filters": [],
                }
                for symbol, base, quote in (
                    ("BTCUSDT", "BTC", "USDT"),
                    ("HYPEUSDC", "HYPE", "USDC"),
                )
            ],
        }

    @staticmethod
    async def hyperliquid(request: Request):
        query = await request.json()
        if query.get("type") == "recentTrades":
            now = int(time.time() * 1000)
            return [
                {
                    "coin": query["coin"],
                    "side": "B",
                    "px": "20.00",
                    "sz": "1.0",
                    "time": now - 50,
                    "hash": "0x" + "0" * 64,
                    "tid": now,
                    "users": ["0x" + "1" * 40, "0x" + "2" * 40],
                }
            ]
        if query.get("type") == "spotMeta":
            return {
                "tokens": [
                    {
                        "name": "HYPE",
                        "szDecimals": 2,
                        "weiDecimals": 8,
                        "index": 0,
                        "tokenId": "0x" + "0" * 31 + "1",
                        "isCanonical": True,
                    },
                    {
                        "name": "USDC",
                        "szDecimals": 8,
                        "weiDecimals": 8,
                        "index": 1,
                        "tokenId": "0x" + "0" * 31 + "2",
                        "isCanonical": True,
                    },
                ],
                "universe": [
                    {
                        "tokens": [0, 1],
                        "name": "@107",
                        "index": 107,
                        "isCanonical": True,
                    }
                ],
            }
        raise HTTPException(400, "unsupported external fixture operation")

    @staticmethod
    def policy(request: Request):
        date = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime(
            "%a, %d %b %Y %H:%M:%S GMT"
        )
        source = request.url.path.rsplit("/", 1)[-1]
        xml = (
            f'<rss version="2.0"><channel><title>Explicit synthetic {source} fixture</title>'
            "<link>https://market.e2e.test</link><description>External boundary only</description>"
            f"<item><title>Deterministic policy fixture</title><description>Read-only contract input</description>"
            f"<guid>mock-{source}-one</guid><pubDate>{date}</pubDate>"
            f"<link>https://market.e2e.test/{source}/one</link></item></channel></rss>"
        )
        return Response(xml, media_type="application/rss+xml")


app = MarketApi().app
