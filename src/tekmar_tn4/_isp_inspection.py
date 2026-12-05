"""Read-only LPC2146 flash inspection from a positively identified ROM session."""

from __future__ import annotations

import asyncio
import secrets
from dataclasses import dataclass
from importlib.resources import files
from struct import Struct
from typing import TYPE_CHECKING

from ._firmware_info import FirmwareTarget, inspection_code
from ._isp_io import SRAM, command, finish_sync, read_memory, write_ram
from .exceptions import FirmwareImageUnavailableError, ProtocolError

if TYPE_CHECKING:
    from ._wire import Wire

FLASH_BYTES = 256 * 1024
VECTOR_BYTES = 64
_CRP_WORD = 0x1FC
_PROTECTED = {0x12345678, 0x87654321, 0x43218765, 0x4E697370}
_MAILBOX = 0x40004000
_JOB = Struct("<4sI16s4sI16s32s64s")


def _load_inspector() -> bytes:
    # The early-482 image carries the release's common inspector. This choice
    # never selects a flash target or executes bytes obtained from the gateway.
    resource = files("tekmar_tn4").joinpath(
        "_images",
        f"{FirmwareTarget.EARLY_482.slug}.bin",
    )
    try:
        return inspection_code(resource.read_bytes())
    except FileNotFoundError as err:
        msg = "No packaged ISP inspector; install from the sdist"
        raise FirmwareImageUnavailableError(msg) from err
    except ValueError as err:
        raise ProtocolError(str(err)) from err


@dataclass(frozen=True, slots=True)
class Inspection:
    digest: bytes
    vectors: bytes


async def _return_to_rom(wire: Wire) -> None:
    # Reinvoke ISP starts a fresh autobaud session after hashing. Only '?' is
    # retryable; never repeat Go or assume silence means the helper finished.
    async with asyncio.timeout(20):
        while True:
            await wire.write(b"?")
            try:
                async with asyncio.timeout(0.5):
                    await wire.expect(b"Synchronized")
            except TimeoutError:
                continue
            break
        await finish_sync(wire)


async def require_unprotected(wire: Wire) -> None:
    crp = await read_memory(wire, _CRP_WORD, 4)
    if int.from_bytes(crp, "little") in _PROTECTED:
        msg = "LPC2146 protection or NO_ISP word set; refusing to proceed"
        raise ProtocolError(msg)


async def inspect_flash(wire: Wire, length: int, *, dump: bool = False) -> Inspection:
    if not VECTOR_BYTES <= length <= FLASH_BYTES or (dump and length != FLASH_BYTES):
        msg = "invalid ISP inspection length"
        raise ValueError(msg)
    await require_unprotected(wire)
    code = await asyncio.to_thread(_load_inspector)
    nonce = secrets.token_bytes(16)
    op = b"DUMP" if dump else b"HASH"
    request = _JOB.pack(op, length, nonce, b"", 0, b"", b"", b"")
    for address, data in ((SRAM, code), (_MAILBOX, request)):
        await write_ram(wire, address, data)
        if await read_memory(wire, address, len(data)) != data:
            msg = "ISP inspector SRAM readback mismatch"
            raise ProtocolError(msg)
    # The documented Go command requires unlocking even for SRAM execution.
    await command(wire, "U 23130")
    await command(wire, f"G {SRAM} A")
    await _return_to_rom(wire)
    job = await read_memory(wire, _MAILBOX, _JOB.size)
    tag, size, cookie, done, hashed, echoed, digest, vectors = _JOB.unpack(job)
    if (tag, size, cookie, done, hashed, echoed) != (
        op,
        length,
        nonce,
        b"DONE",
        length,
        nonce,
    ):
        msg = "incomplete or stale ISP inspection result"
        raise ProtocolError(msg)
    return Inspection(digest, vectors)
