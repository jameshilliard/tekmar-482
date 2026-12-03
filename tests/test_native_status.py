import asyncio
import unittest

from tekmar_tn4 import (
    FailureReason,
    NativeAddress,
    NativeBlockQuery,
    NativeFrame,
    NativeMessage,
    NativeStatusQuery,
    Packet,
    ProtocolError,
    RejectReason,
    SnowmeltRole,
    StatusRequest,
    TekmarError,
    TxStatus,
    read_snowmelt_status,
)
from tekmar_tn4.raw import RawDispatcher

_HOST = NativeAddress(0, 0)
_PEER = NativeAddress(0x23, 6)
_SNOW = NativeStatusQuery.snowmelt(SnowmeltRole.ZONE, 3, bytes.fromhex("23221922"))
_CLOCK = NativeStatusQuery(StatusRequest.CLOCK)


class NativeStatusTests(unittest.IsolatedAsyncioTestCase):
    def test_486_broadcast_request_is_a_raw_multi_peer_operation(self) -> None:
        message = NativeMessage.request_snowmelt_broadcast(source=_HOST)
        self.assertEqual(
            message.to_bytes(),
            bytes.fromhex(
                "17f00014 ff12 19 1a 1b 1c 1d 21 22 23 24 27 28 29 2a 2b 2c 2d 2e 30",
            ),
        )
        self.assertEqual(message.decoded["broadcast"], True)

    async def asyncSetUp(self) -> None:
        self.tx: asyncio.Queue[bytes] = asyncio.Queue()
        rx: asyncio.Queue[Packet] = asyncio.Queue()
        self.stream = RawDispatcher(self.tx.put, 32)
        await self.enterAsyncContext(self.stream.receiving(rx.get))

    async def sent(self) -> NativeMessage:
        async with asyncio.timeout(2):
            data = await self.tx.get()
        assert data[:2] == b"\0\x02"
        return NativeMessage.from_bytes(data[6:])

    def result(self, *outcome: int) -> None:
        self.stream.feed(Packet(1, bytes([2, 2, *outcome])))

    def capture(
        self,
        mid: int,
        payload: str,
        *,
        port: int = 2,
        peer: NativeAddress = _PEER,
    ) -> NativeFrame:
        body = NativeMessage(mid, peer, bytes.fromhex(payload)).to_bytes()
        self.stream.feed(Packet(1, bytes([0, port, 9, 0, 0, 0]) + body + bytes(1)))
        return NativeFrame(port, 9, body)

    async def test_snowmelt_collects_distinct_keys_from_one_reporting_peer(
        self,
    ) -> None:
        stale = self.capture(0x17E, "19 03 230001 220002 190003")
        task = asyncio.create_task(
            self.stream.read_status(2, _SNOW, source=_HOST, peer=_PEER),
        )
        assert (await self.sent()).to_bytes() == bytes.fromhex("17f00006 110423221922")
        self.capture(0x17E, "19 03 230001 220002 190003")
        self.result(TxStatus.FAILED, FailureReason.NO_ACK)
        self.capture(0x17E, "19 01 230001", port=1)
        self.capture(0x17E, "19 01 230001", peer=NativeAddress(_PEER.subnet, 5))
        self.capture(
            0x17E,
            "11 01 230001",
        )  # Zero-based request address is not the report address.
        self.capture(0x17E, "1a 01 230001")  # Same number on a sensor, not the zone.
        self.capture(0x17E, "19 02 230001")  # Truncated declared pair count.
        self.capture(0x17E, "19 01 990001 230001")  # Extension is not a pair.
        first = self.capture(0x17E, "19 02 220101 220201")
        updated = self.capture(0x17E, "19 01 220301")
        last = self.capture(
            0x17E,
            "19 02 190001 230101",
            peer=NativeAddress(_PEER.subnet, 38),
        )
        batch = await task
        assert batch.answered and batch.complete and not batch.missing_keys
        assert batch.reports == (updated, last) and batch.expected_count == 3
        assert batch.covered == {0x19, 0x22, 0x23}
        assert batch.tx_result and batch.tx_result.reason is FailureReason.NO_ACK
        assert (
            first.decoded["pair0_slab_temperature_raw"]
            != first.decoded["pair1_slab_temperature_raw"]
        )
        assert await self.stream.read() == stale

    async def test_dual_selector_humidity_read_still_requires_the_exact_peer(
        self,
    ) -> None:
        query = NativeStatusQuery.humidity_for_node(_PEER.subnet, _PEER.node)
        task = asyncio.create_task(
            self.stream.read_status(2, query, source=_HOST, peer=_PEER),
        )
        assert (await self.sent()).to_bytes() == bytes.fromhex(
            "32200009 23 00000400 40000000",
        )
        self.result(TxStatus.ACK)
        self.capture(0x323, "00002a001020", peer=NativeAddress(_PEER.subnet, 5))
        report = self.capture(0x323, "00002a001020")
        assert (await task).reports == (report,)

    async def test_snowmelt_scan_preserves_unknown_keys_without_claiming_exhaustion(
        self,
    ) -> None:
        query = NativeStatusQuery.snowmelt_scan(3)
        task = asyncio.create_task(
            self.stream.read_status(2, query, source=_HOST, peer=_PEER, timeout=0.03),
        )
        assert (await self.sent()).to_bytes() == bytes.fromhex("17f00003 1701ff")
        self.result(TxStatus.ACK)
        self.capture(0x17E, "11 01 38 3412")
        self.capture(0x17E, "19 01 38 3412", peer=NativeAddress(_PEER.subnet, 7))
        first = self.capture(0x17E, "19 01 38 3412")
        updated = self.capture(0x17E, "19 01 38 7856")
        last = self.capture(0x17E, "19 01 30 0100")
        batch = await task
        assert batch.answered and not batch.complete
        assert batch.expected_count is None and batch.missing_keys == ()
        assert batch.covered == {0x38, 0x30}
        assert batch.reports == (updated, last)
        pair = batch.snowmelt_pair(0x38)
        assert pair is not None and pair.raw == 0x5678
        assert first.decoded["pair0_key"] == "0x38"
        assert first.decoded["pair0_value_raw"] == 0x1234

        task = asyncio.create_task(
            self.stream.read_status(2, query, source=_HOST, timeout=0.03),
        )
        await self.sent()
        self.result(TxStatus.ACK)
        empty = await task
        assert not empty.answered and not empty.complete and not empty.reports

    async def test_pretransmit_announcement_cannot_select_a_wildcard_peer(self) -> None:
        query = NativeStatusQuery.gateway_access()
        task = asyncio.create_task(self.stream.read_status(2, query, source=_HOST))
        await self.sent()
        prior = self.capture(0x200, "00", peer=NativeAddress(_PEER.subnet, 7))
        self.result(TxStatus.ACK)
        reply = self.capture(0x200, "02")
        async with asyncio.timeout(2):
            batch = await task
        assert batch.answered and batch.peer == _PEER
        assert batch.reports == (reply,)
        assert await self.stream.read() == prior
        assert await self.stream.read() == reply

    async def test_gateway_access_requires_report_not_query_echo(self) -> None:
        query = NativeStatusQuery.gateway_access()
        for flag in (0, 2):
            task = asyncio.create_task(
                self.stream.read_status(2, query, source=_HOST, peer=_PEER),
            )
            assert (await self.sent()).to_bytes() == bytes.fromhex("20000001 01")
            self.capture(0x200, "01", peer=_HOST)
            self.capture(0x200, "03", peer=_PEER)
            self.capture(0x200, "02", port=1)
            self.capture(0x200, "02", peer=NativeAddress(3, 2))
            self.result(TxStatus.ACK)
            frame = self.capture(0x200, f"{flag:02x}")
            batch = await task
            assert batch.answered and batch.reports == (frame,)
            assert frame.decoded["access_open"] == bool(flag)

    async def test_partial_and_missing_tx_do_not_claim_a_complete_read(self) -> None:
        for terminal in (True, False):
            task = asyncio.create_task(
                self.stream.read_status(2, _SNOW, source=_HOST, timeout=0.03),
            )
            await self.sent()
            if terminal:
                self.result(TxStatus.ACK)
            self.capture(0x17E, "19 01 220301")
            batch = await task
            assert not batch.answered and not batch.complete
            missing = (0x23, 0x19) if terminal else (0x23, 0x22, 0x19)
            assert batch.missing_keys == missing
            assert (batch.tx_result is not None) is terminal
        with self.assertRaisesRegex(ProtocolError, "send already in progress"):
            await self.stream.read_status(2, _CLOCK, source=_HOST)
        self.result(TxStatus.ACK)
        self.stream.check_drained()

    async def test_io_discovery_uses_channel_counts_from_one_source(self) -> None:
        query = NativeStatusQuery.io(0xA5, 0x81)
        task = asyncio.create_task(self.stream.read_status(2, query, source=_HOST))
        assert (await self.sent()).to_bytes() == bytes.fromhex("1f600002a581")
        self.result(TxStatus.ACK)
        first = self.capture(0x1F5, "a581 0702 414243444546 010200")
        revised = self.capture(0x1F5, "a581 0702 414243444546 010300")
        self.capture(
            0x1F5,
            "a581 1002 414243444546 010400",
            peer=NativeAddress(0x23, 7),
        )
        self.capture(0x1F5, "a582 1002 414243444546 010500")
        last = self.capture(0x1F5, "a581 1002 414243444546 010600")
        batch = await task
        assert batch.answered and batch.covered == {7, 16}
        assert batch.reports == (revised, last) and batch.peer == _PEER
        assert await self.stream.read() == first  # The complete capture is independent.
        task = asyncio.create_task(
            self.stream.read_status(2, query, source=_HOST, timeout=0.03),
        )
        await self.sent()
        self.result(TxStatus.ACK)
        self.capture(0x1F5, "a581 0704 414243444546 010200")
        self.capture(0x1F5, "a581 1002 414243444546 010600")
        conflict = await task
        assert not conflict.complete and conflict.expected_count == 0

    async def test_reject_cancel_and_conflicting_port_use(self) -> None:
        for cancel in (True, False):
            task = asyncio.create_task(self.stream.read_status(2, _CLOCK, source=_HOST))
            assert (await self.sent()).to_bytes() == bytes.fromhex("31700000")
            with self.assertRaisesRegex(ProtocolError, "native read already"):
                await self.stream.read_block(
                    2,
                    NativeBlockQuery(_PEER, 0),
                    source=_HOST,
                )
            with self.assertRaisesRegex(ProtocolError, "native read already"):
                await self.stream.send(2, NativeMessage.request_clock(source=_HOST))
            if cancel:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                with self.assertRaisesRegex(ProtocolError, "send already in progress"):
                    await self.stream.read_status(2, _CLOCK, source=_HOST)
                self.result(TxStatus.ACK)
            else:
                self.result(TxStatus.REJECTED, RejectReason.PIN_UNAVAILABLE)
                batch = await task
                assert not batch.answered and not batch.reports
        with self.assertRaisesRegex(ValueError, "reporting peer"):
            await self.stream.read_status(
                2,
                NativeStatusQuery.humidity(2, 1),
                source=_HOST,
            )
        assert self.tx.empty()

    async def test_snowmelt_resolution_reads_only_the_model_specific_number(
        self,
    ) -> None:
        for app, id_block, addr in ((1, 0xC0, 0x09), (4, 0xC1, 0x0A)):
            call = asyncio.create_task(
                read_snowmelt_status(self.stream, 2, _PEER, source=_HOST, keys=b"\x22"),
            )
            for block, payload in (
                (0xD0, f"d00001{app:02x}"),
                (id_block, f"{id_block:02x}000102"),
            ):
                assert await self.sent() == NativeBlockQuery(_PEER, block).request(
                    _HOST,
                )
                self.result(TxStatus.ACK)
                self.capture(0x2E7, payload)
            assert (await self.sent()).to_bytes() == bytes.fromhex(
                f"17f00003 {addr:02x}0122",
            )
            self.result(TxStatus.ACK)
            self.capture(0x17E, f"{addr + 8:02x} 01 220002")
            assert (await call).answered
        call = asyncio.create_task(
            read_snowmelt_status(self.stream, 2, _PEER, source=_HOST),
        )
        await self.sent()
        self.result(TxStatus.ACK)
        self.capture(0x2E7, "d00000")
        with self.assertRaisesRegex(TekmarError, "did not report application_mode"):
            await call
        assert self.tx.empty()

    async def test_snowmelt_all_keys_requires_a_zone(self) -> None:
        call = asyncio.create_task(
            read_snowmelt_status(
                self.stream,
                2,
                _PEER,
                source=_HOST,
                all_keys=True,
                timeout=0.03,
            ),
        )
        for block, payload in ((0xD0, "d0000101"), (0xC0, "c0000103")):
            assert await self.sent() == NativeBlockQuery(_PEER, block).request(_HOST)
            self.result(TxStatus.ACK)
            self.capture(0x2E7, payload)
        assert (await self.sent()).to_bytes() == bytes.fromhex("17f00003 1701ff")
        self.result(TxStatus.ACK)
        self.capture(0x17E, "19 01 01 0100")
        assert (await call).answered

        call = asyncio.create_task(
            read_snowmelt_status(
                self.stream,
                2,
                _PEER,
                source=_HOST,
                all_keys=True,
            ),
        )
        assert await self.sent() == NativeBlockQuery(_PEER, 0xD0).request(_HOST)
        self.result(TxStatus.ACK)
        self.capture(0x2E7, "d0000104")
        assert await self.sent() == NativeBlockQuery(_PEER, 0xC1).request(_HOST)
        self.result(TxStatus.ACK)
        self.capture(0x2E7, "c1000103")
        with self.assertRaisesRegex(ValueError, "configured snowmelt zone"):
            await call
        assert self.tx.empty()

        with self.assertRaisesRegex(ValueError, "individual keys"):
            await read_snowmelt_status(
                self.stream,
                2,
                _PEER,
                source=_HOST,
                keys=b"\x22",
                all_keys=True,
            )
