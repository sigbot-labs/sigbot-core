"""Shared identifiers and case-independent constants."""

import secrets
import time
import uuid


class E2EOtherDefinitions:
    @staticmethod
    def traceparent() -> str:
        """A sampled external parent, independent of business identifiers."""
        return f"00-{uuid.uuid4().hex}-{uuid.uuid4().hex[:16]}-01"

    @staticmethod
    def generate() -> str:
        value = bytearray(
            int(time.time_ns() // 1_000_000).to_bytes(6, "big")
            + secrets.token_bytes(10)
        )
        value[6] = (value[6] & 0x0F) | 0x70
        value[8] = (value[8] & 0x3F) | 0x80
        return str(uuid.UUID(bytes=bytes(value)))

    @staticmethod
    def validate(value: str) -> str:
        parsed = uuid.UUID(str(value))
        if parsed.version != 7:
            raise ValueError("business identifiers must be UUIDv7")
        return str(parsed)
