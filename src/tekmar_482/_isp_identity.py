"""Read the installed target before allowing any ISP write or unlock."""

from __future__ import annotations

import asyncio
import binascii
from hashlib import sha256
from typing import TYPE_CHECKING

from ._firmware_info import (
    FIRMWARE_INFO,
    FIRMWARE_INFO_OFFSET,
    FIRMWARE_MAGIC,
    FirmwareTarget,
)
from .exceptions import ProtocolError
from .management import decode_firmware_info

if TYPE_CHECKING:
    from ._firmware_info import FirmwareInfo
    from ._wire import Wire

_UU_BIAS = 32
_UU_MAX_CHAR = 96
_UU_LINE = 45
_UU_BLOCK = _UU_LINE * 20
_USER_FLASH = 0x40  # The ROM overlays the vector area below this address.
# SHA-256 of the 52-byte sample and the user-flash span, respectively, from
# the public 482_sw_01 and 482_sw_06 HEX files (not an individual unit).
_STOCK_482 = {
    "408fd9171e0f0973d0fbb127efb1f7f17e31a059a0066e649cdcdf38c8129d21": (
        FirmwareTarget.EARLY_482,
        0xA284,
        "5cead5907e0da0c774d8c58f613df808245bd2c2351e972ed9597ed6ccce1039",
    ),
    "ea27cd70351cd7cc9dfbf60324758994a33cf01273432ffd2f390e659fc17b11": (
        FirmwareTarget.LATE_482,
        0xC5D4,
        "6aa286557f1f981cc01f3b112f7f7eec29fb9a09e530bcd5e9678ac05aad1c1a",
    ),
}


async def read_flash(wire: Wire, address: int, size: int) -> bytes:
    """Read aligned data, acknowledging only complete checksum-verified blocks."""
    result = bytearray()
    for offset in range(0, size, _UU_BLOCK):
        count = min(size - offset, _UU_BLOCK)
        block = bytearray()
        async with asyncio.timeout(5):
            await wire.write(f"R {address + offset} {count}\r\n".encode("ascii"))
            await wire.expect(b"0")
            while len(block) < count:
                line = await wire.line()
                n = min(count - len(block), _UU_LINE)
                groups = (n + 2) // 3
                if (
                    len(line) != 1 + 4 * groups
                    or line[0] != _UU_BIAS + n
                    or any(not _UU_BIAS <= b <= _UU_MAX_CHAR for b in line[1:])
                ):
                    msg = "invalid ISP read data"
                    raise ProtocolError(msg)
                # The LPC may populate the padding bytes in the last quartet.
                block.extend(
                    binascii.a2b_uu(bytes([_UU_BIAS + 3 * groups]) + line[1:])[:n],
                )
            await wire.expect(str(sum(block)).encode("ascii"))
            await wire.write(b"OK\r\n")
        result.extend(block)
    return bytes(result)


def require_target(actual: tuple[int, int], expected: tuple[int, int]) -> None:
    if actual != expected:
        msg = f"firmware target mismatch: found {actual}, expected {expected}"
        raise ProtocolError(msg)


def supported_target(key: tuple[int, int]) -> FirmwareTarget:
    try:
        return FirmwareTarget(key)
    except ValueError as err:
        msg = f"unsupported firmware target: {key}"
        raise ProtocolError(msg) from err


async def identify_rom_target(
    wire: Wire,
    *,
    confirmed: FirmwareTarget | None = None,
) -> tuple[FirmwareTarget, FirmwareInfo | None]:
    record = await read_flash(wire, FIRMWARE_INFO_OFFSET, FIRMWARE_INFO.size)
    if record.startswith(FIRMWARE_MAGIC):
        info = decode_firmware_info(record)
        target = supported_target(info.target)
        if confirmed is not None:
            require_target(info.target, confirmed.value)
        return target, info
    stock = _STOCK_482.get(sha256(record).hexdigest())
    if stock is not None:
        target, end, digest = stock
        if confirmed is not None:
            require_target(target.value, confirmed.value)
        if (
            sha256(await read_flash(wire, _USER_FLASH, end - _USER_FLASH)).hexdigest()
            != digest
        ):
            msg = "stock firmware fingerprint did not match the application"
            raise ProtocolError(msg)
        return target, None
    if confirmed is not None:
        return confirmed, None
    msg = "unidentified ISP board: verify the lot before using install --target"
    raise ProtocolError(msg)
