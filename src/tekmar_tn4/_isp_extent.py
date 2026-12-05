"""Bound the LPC2146 erase range and protect the sector beyond stock firmware."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ._firmware_info import INSPECTOR_CAPACITY, INSPECTOR_FOOTER, INSPECTOR_MAGIC
from ._isp_inspection import inspect_flash
from ._isp_io import read_memory
from .exceptions import UnknownFirmwareError

if TYPE_CHECKING:
    from ._wire import Wire

PAGE = 4096
LARGE_SECTOR = 0x8000
STOCK_WINDOW = 2 * LARGE_SECTOR
IMAGE_LIMIT = STOCK_WINDOW + LARGE_SECTOR
_ERASED = 0xFF


def sector(address: int) -> int:
    if not 0 <= address < IMAGE_LIMIT:
        msg = "address outside custom flash window"
        raise ValueError(msg)
    if address < LARGE_SECTOR:
        return address // PAGE
    return LARGE_SECTOR // PAGE + (address - LARGE_SECTOR) // LARGE_SECTOR


async def erase_through(wire: Wire, length: int, *, custom: bool, carrier: bool) -> int:
    """Check even a boundary-spanning seal before erasing sector zero."""
    last = sector(length - 1)
    if not custom and length <= STOCK_WINDOW:
        return last
    start = STOCK_WINDOW - INSPECTOR_FOOTER.size
    tail = await read_memory(wire, start, IMAGE_LIMIT - start)
    extra = tail[INSPECTOR_FOOTER.size :]
    if extra == bytes([_ERASED]) * LARGE_SECTOR:
        return last
    pos = tail.rfind(INSPECTOR_MAGIC)
    end = pos + INSPECTOR_FOOTER.size
    if custom and pos >= 0 and end <= len(tail) and not tail[end:].strip(b"\xff"):
        _, size, digest = INSPECTOR_FOOTER.unpack_from(tail, pos)
        if bool(size) == carrier and size <= INSPECTOR_CAPACITY and size % 4 == 0:
            # Hash physical flash, not the ROM's remapped first 64 bytes.
            actual = await inspect_flash(wire, start + end - len(digest))
            if actual.digest == digest:
                # Also clean a verified old tail when the new image is smaller.
                return sector(IMAGE_LIMIT - 1)
    if length <= STOCK_WINDOW:
        return last  # Outside the incoming erase range: leave unknown bytes alone.
    msg = "additional sector is neither blank nor part of a verified custom image"
    raise UnknownFirmwareError(msg)
