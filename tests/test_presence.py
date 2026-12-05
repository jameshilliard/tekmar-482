"""Synthetic wire oracles for peer presence; no field-bus requests are needed."""

from __future__ import annotations

import asyncio
from contextlib import aclosing
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from tekmar_tn4 import (
    DeviceDirectory,
    PresenceChange,
    PresenceEvent,
    PresenceSnapshot,
    ProtocolError,
    ReportSubscription,
    Tn4Path,
    TrpcCommand,
    TrpcPacket,
    TrpcService,
)
from tekmar_tn4.management import BridgeMethod

STATS = bytes.fromhex(
    "00 9b 01 0500000000000000 14000000 0200000000000000 "
    "0100000000000000 0900000000000000 01",
)
ROW = bytes.fromhex("01 aa 07 06 0e000000")
CURSOR = bytes.fromhex("0100")


class PresenceTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.replies = {b"": STATS, CURSOR: CURSOR + ROW}
        self.updates: list[bytes] = []

    async def request(self, body: bytes) -> bytes:
        return self.replies[body]

    async def update(self, body: bytes) -> bytes:
        self.updates.append(body)
        return body

    async def test_snapshot_age_routes_and_pressure(self) -> None:
        directory = DeviceDirectory(self.request, self.update)
        snap = await directory.snapshot()
        (p,) = snap.devices
        assert p.path == Tn4Path(1, 0xAA, 7)
        assert p.ports == {1, 2}
        assert p.age_at(snap.stats.uptime_seconds) == 6
        assert (snap.stats.cache_evictions, snap.stats.evicted_rows) == (1, 9)
        assert not self.updates
        for invalid in (
            CURSOR,
            CURSOR + ROW[:-1],
            CURSOR + ROW[:3] + b"\x04" + ROW[4:],
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ProtocolError):
                self.replies[CURSOR] = invalid
                await directory.snapshot()

    async def test_returns_and_generation_gaps(self) -> None:
        queue: asyncio.Queue[
            tuple[TrpcPacket, TrpcCommand | None] | BaseException | None
        ] = asyncio.Queue()
        reports = ReportSubscription(queue, lambda: None)
        directory = DeviceDirectory(self.request, self.update)
        async with aclosing(directory.follow(reports)) as stream:
            assert isinstance(await anext(stream), PresenceSnapshot)
            for generation in (5, 6, 8):
                packet = TrpcPacket(
                    TrpcService.REPORT,
                    BridgeMethod.NORMAL_PRESENCE,
                    extra=b"\x02"
                    + generation.to_bytes(8, "little")
                    + bytes.fromhex("15000000")
                    + ROW,
                )
                queue.put_nowait((packet, None))
            change = await anext(stream)
            assert (
                isinstance(change, PresenceEvent)
                and change.change is PresenceChange.RETURNED
            )
            self.replies[b""] = STATS[:3] + (8).to_bytes(8, "little") + STATS[11:]
            snap = await anext(stream)
            assert isinstance(snap, PresenceSnapshot) and snap.stats.generation == 8
        assert self.updates == [b"\x01"]

    async def test_idle_subscriber_recovers_a_silent_reset_with_reporting_disabled(
        self,
    ) -> None:
        queue: asyncio.Queue[
            tuple[TrpcPacket, TrpcCommand | None] | BaseException | None
        ] = asyncio.Queue()
        reports = ReportSubscription(queue, lambda: None)

        async def enable(body: bytes) -> bytes:
            self.replies[b""] = self.replies[b""][:-1] + b"\x01"
            return await self.update(body)

        directory = DeviceDirectory(self.request, enable)
        with patch("tekmar_tn4._directory_watch._IDLE_CHECK_SECONDS", 0.002):
            async with (
                aclosing(directory.follow(reports)) as stream,
                asyncio.timeout(2),
            ):
                assert isinstance(await anext(stream), PresenceSnapshot)
                self.replies[b""] = bytes.fromhex("00 9b 00") + bytes(37)
                after = await anext(stream)
                assert isinstance(after, PresenceSnapshot)
                assert after.stats.generation == 0 and not after.devices
                assert self.updates == [b"\x01", b"\x01"]
