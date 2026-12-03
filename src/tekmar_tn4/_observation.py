"""Join native reads to a single consumer of the same connection's peer trace."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from .constants import TN4_PORTS
from .exceptions import ConnectionClosedError, ProtocolError
from .management import (
    BridgeFeature,
    BridgeMode,
    _NativeResultTimeoutError,
    _OccupiedPortError,
)
from .normal_trace import NormalNativeSession, NormalPeerCapture
from .protocol.tn4.message import Tn4Address
from .raw import BridgeStream, RawDispatcher

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable

    from .native_status import NativeStatusBatch
    from .protocol.tn4.message import Tn4BlockQuery
    from .protocol.tn4.queries import NativeStatusQuery
    from .raw import NativeBlockBatch, RawLink, TxResult

type ObservationStream = BridgeStream | NormalPeerCapture | NormalNativeSession
type Capture = BridgeStream | NormalPeerCapture


def capture_ports(stream: RawLink | NormalPeerCapture) -> tuple[int, ...] | range:
    if isinstance(stream, NormalPeerCapture):
        return tuple(p for p in TN4_PORTS if stream.port_mask & (1 << p))
    if isinstance(stream, RawDispatcher):
        return stream.field_ports
    return TN4_PORTS


class DeferredReadError(Exception):
    """An unadmitted read whose port is ready to reconsider queued work."""


class ExpiredReadError(Exception):
    """An admitted read exceeded its host deadline, then finished. Do not repeat it."""


@dataclass(frozen=True, slots=True)
class OrderedNormalReads:
    session: NormalNativeSession
    features: BridgeFeature

    async def _ordered[T](self, port: int, read: Callable[[], Awaitable[T]]) -> T:
        try:
            async with self.session.management._hold_port_until_terminal(  # noqa: SLF001
                port,
            ):
                batch = await read()
        except _OccupiedPortError:
            # Address changes and loss preceding the old terminal must retire
            # queued reads before the worker chooses another operation.
            await self.session.peers.wait_consumed()
            raise DeferredReadError from None
        except _NativeResultTimeoutError:
            await self.session.peers.wait_consumed()
            raise ExpiredReadError from None
        await self.session.peers.wait_consumed()
        return batch

    async def discover_subnet(
        self,
        port: int,
        subnet: int,
        *,
        timeout: float,
    ) -> TxResult | None:
        return await self._ordered(
            port,
            lambda: self.session.management.discover_subnet(
                port,
                subnet,
                timeout=timeout,
                wait_for_edits=True,
            ),
        )

    async def read_block_group(
        self,
        port: int,
        query: Tn4BlockQuery,
        *,
        source: Tn4Address,
        timeout: float,
        wait_for_edits: bool = False,
    ) -> NativeBlockBatch:
        return await self._ordered(
            port,
            lambda: self.session.management.read_block_group(
                port,
                query,
                source=source,
                timeout=timeout,
                wait_for_edits=wait_for_edits,
            ),
        )

    async def read_status(
        self,
        port: int,
        query: NativeStatusQuery,
        *,
        source: Tn4Address,
        peer: Tn4Address | None = None,
        timeout: float,
        wait_for_edits: bool = False,
    ) -> NativeStatusBatch:
        return await self._ordered(
            port,
            lambda: self.session.management.read_status(
                port,
                query,
                source=source,
                peer=peer,
                timeout=timeout,
                wait_for_edits=wait_for_edits,
            ),
        )


async def observation(
    stream: ObservationStream,
    ports: Iterable[int],
    source: Tn4Address | None,
) -> tuple[Capture, BridgeStream | OrderedNormalReads | None]:
    capture = stream.peers if isinstance(stream, NormalNativeSession) else stream
    if isinstance(capture, NormalPeerCapture):
        if capture.closed:
            msg = "Normal peer capture has ended"
            raise ConnectionClosedError(msg)
        if any(not capture.port_mask & (1 << p) for p in ports):
            msg = "selected paths must be on captured ports"
            raise ValueError(msg)
    if isinstance(stream, NormalPeerCapture):
        if source is not None:
            msg = "a Normal peer capture is passive; use source=None"
            raise ValueError(msg)
        return capture, None
    if source is None:
        return capture, None
    if isinstance(stream, NormalNativeSession):
        if source != Tn4Address(0, 0):
            msg = "Normal observation uses the gateway source address (0, 0)"
            raise ValueError(msg)
        caps = await stream.management.capabilities()
        if (
            caps is None
            or caps.mode != BridgeMode.NORMAL
            or not caps.features & BridgeFeature.ORDERED_NATIVE_RESULTS
        ):
            msg = "active Normal observation requires ordered native results"
            raise ProtocolError(msg)
        return capture, OrderedNormalReads(stream, caps.features)
    return stream, stream
