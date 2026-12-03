"""Read-only tN4 status requests and their reply matching rules."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import TYPE_CHECKING

from .payloads.codec import require_type
from .payloads.io import IO_DISCOVER, IO_DISCOVERY, IO_REPLY, IO_REQUEST
from .payloads.line import ACCESS_STATUS, GatewayAccess, LineReportKind
from .payloads.observations import TruncatedPayload
from .payloads.snowmelt import (
    SNOW_REPORT,
    SNOW_REQUEST,
    SNOW_SCAN_KEY,
    SNOW_SCAN_ROLE,
    SnowmeltAddress,
    SnowmeltApplication,
    SnowmeltRole,
)

if TYPE_CHECKING:
    from .message import Tn4Message

_SNOW_QUERY_PREFIX = 2
_SNOW_KEY_COUNTS = range(1, (1 << 6) - _SNOW_QUERY_PREFIX)
_LAST_THERMOSTAT_NODE = 24


class StatusRequest(IntEnum):
    ZONE_SYNC = 0x011
    SNOWMELT = SNOW_REQUEST
    IO_CHANNEL = IO_REQUEST
    IO_DISCOVERY = IO_DISCOVER
    GATEWAY_ACCESS = ACCESS_STATUS
    WWSD = 0x307
    CLOCK = 0x317
    HUMIDITY = 0x322
    OUTDOOR = 0x327
    MASTER = 0x3F7

    @property
    def reply_id(self) -> int:
        return _REPLIES[self]


_REPLIES = {
    StatusRequest.ZONE_SYNC: LineReportKind.ZONE_SYNC,
    StatusRequest.SNOWMELT: SNOW_REPORT,
    StatusRequest.IO_CHANNEL: IO_REPLY,
    StatusRequest.IO_DISCOVERY: IO_DISCOVERY,
    StatusRequest.WWSD: LineReportKind.WWSD,
    StatusRequest.CLOCK: LineReportKind.CLOCK,
    StatusRequest.HUMIDITY: 0x323,
    StatusRequest.OUTDOOR: LineReportKind.OUTDOOR,
    StatusRequest.MASTER: 0x3FF,
    StatusRequest.GATEWAY_ACCESS: ACCESS_STATUS,
}
_WIDTHS = {
    StatusRequest.IO_CHANNEL: (3,),
    StatusRequest.IO_DISCOVERY: (2,),
    StatusRequest.HUMIDITY: (5, 9),
}


@dataclass(frozen=True, slots=True)
class ReplyPart:
    items: frozenset[int]
    expected_count: int


@dataclass(frozen=True, slots=True)
class NativeStatusQuery:
    """One native query. The request payload never includes the native header."""

    kind: StatusRequest
    payload: bytes = b""

    def __post_init__(self) -> None:
        require_type(self.kind, StatusRequest)
        require_type(self.payload, bytes)
        if self.kind is StatusRequest.SNOWMELT:
            if (
                len(self.payload) - _SNOW_QUERY_PREFIX not in _SNOW_KEY_COUNTS
                or self.payload[1] != len(self.payload) - _SNOW_QUERY_PREFIX
            ):
                msg = "a snowmelt request needs 1..61 ordered keys"
                raise ValueError(msg)
            if self.payload[0] & 7 == SNOW_SCAN_ROLE:
                if (
                    self.payload[1:] != bytes((1, SNOW_SCAN_KEY))
                    or self.payload[0] >> 3 >= SnowmeltRole.ZONE.maximum
                ):
                    msg = "snowmelt scan needs one wildcard key and a zone 1..12"
                    raise ValueError(
                        msg,
                    )
            else:
                role = SnowmeltRole(self.payload[0] & 7)
                if self.payload[0] >> 3 >= role.maximum:
                    msg = "snowmelt destination outside the configured range"
                    raise ValueError(
                        msg,
                    )
        elif self.kind is StatusRequest.GATEWAY_ACCESS:
            if self.payload != b"\x01":
                msg = "gateway access query must request status only"
                raise ValueError(msg)
        elif len(self.payload) not in _WIDTHS.get(self.kind, (0,)):
            msg = f"wrong payload width for {self.kind.name.lower()} request"
            raise ValueError(
                msg,
            )

    @classmethod
    def snowmelt(
        cls,
        role: SnowmeltRole,
        number: int,
        keys: bytes,
    ) -> NativeStatusQuery:
        address = SnowmeltAddress(role, number)
        if not isinstance(keys, bytes) or len(keys) not in _SNOW_KEY_COUNTS:
            msg = "a snowmelt request needs 1..61 ordered keys"
            raise ValueError(msg)
        return cls(
            StatusRequest.SNOWMELT,
            bytes([address.request_byte, len(keys)]) + keys,
        )

    @classmethod
    def snowmelt_scan(cls, zone: int) -> NativeStatusQuery:
        """Request the 486's open-ended status burst for one configured zone."""
        address = SnowmeltAddress(SnowmeltRole.ZONE, zone)
        return cls(
            StatusRequest.SNOWMELT,
            bytes((address.request_byte | SNOW_SCAN_ROLE, 1, SNOW_SCAN_KEY)),
        )

    @classmethod
    def for_snowmelt_device(
        cls,
        application: int,
        number: int,
        keys: bytes | None = None,
    ) -> NativeStatusQuery:
        role = SnowmeltRole.for_application(application)
        return cls.snowmelt(
            role,
            number,
            SnowmeltApplication(application).status_keys if keys is None else keys,
        )

    @classmethod
    def gateway_access(cls) -> NativeStatusQuery:
        return cls(StatusRequest.GATEWAY_ACCESS, b"\x01")

    @classmethod
    def io(
        cls,
        subnet: int,
        node: int,
        channel: int | None = None,
    ) -> NativeStatusQuery:
        if channel is None:
            return cls(StatusRequest.IO_DISCOVERY, bytes([subnet, node]))
        return cls(StatusRequest.IO_CHANNEL, bytes([subnet, node, channel]))

    @classmethod
    def humidity(
        cls,
        subnet: int,
        selector: int,
        *,
        direct_selector: int | None = None,
    ) -> NativeStatusQuery:
        masks = (selector,) if direct_selector is None else (selector, direct_selector)
        if not all(0 <= mask < 1 << 32 for mask in masks):
            msg = "RHQuery selectors must be unsigned 32-bit integers"
            raise ValueError(msg)
        return cls(
            StatusRequest.HUMIDITY,
            bytes([subnet]) + b"".join(mask.to_bytes(4, "little") for mask in masks),
        )

    @classmethod
    def humidity_for_node(cls, subnet: int, node: int) -> NativeStatusQuery:
        """Select a thermostat in both address numbering schemes."""
        if not 1 <= node <= _LAST_THERMOSTAT_NODE:
            msg = "expected a thermostat node in 1..24"
            raise ValueError(msg)
        return cls.humidity(
            subnet,
            1 << (_LAST_THERMOSTAT_NODE - node),
            direct_selector=1 << node,
        )

    @property
    def keys(self) -> bytes:
        return (
            self.payload[2:]
            if self.kind is StatusRequest.SNOWMELT and not self.is_snowmelt_scan
            else b""
        )

    @property
    def is_snowmelt_scan(self) -> bool:
        return (
            self.kind is StatusRequest.SNOWMELT
            and self.payload[0] & 7 == SNOW_SCAN_ROLE
        )

    def match(self, message: Tn4Message) -> ReplyPart | None:
        if message.message_id != self.kind.reply_id or isinstance(
            message.observation,
            TruncatedPayload,
        ):
            return None
        data = message.payload
        if self.kind is StatusRequest.GATEWAY_ACCESS and GatewayAccess(data[0]).request:
            return None  # The query and reply share an ID; ignore query echoes.
        if self.kind is StatusRequest.SNOWMELT:
            # Requests use (configured number - 1), reports use the configured number.
            expected_address = self.payload[0] + 8
            if self.is_snowmelt_scan:
                expected_address = ((self.payload[0] >> 3) + 1) << 3 | SnowmeltRole.ZONE
            if data[0] != expected_address:
                return None
            reported = frozenset(data[2 : 2 + 3 * data[1] : 3])
            if self.is_snowmelt_scan:
                return ReplyPart(reported, 0) if reported else None
            requested = frozenset(self.keys)
            items = requested.intersection(reported)
            return ReplyPart(items, len(requested)) if items else None
        if self.kind in (StatusRequest.IO_CHANNEL, StatusRequest.IO_DISCOVERY):
            if not data.startswith(self.payload):
                return None
            count = data[3] if self.kind is StatusRequest.IO_DISCOVERY else 1
            return ReplyPart(frozenset([data[2]]), count)
        if (
            self.kind is StatusRequest.HUMIDITY
            and message.source.subnet != self.payload[0]
        ):
            return None
        return ReplyPart(frozenset([0]), 1)
