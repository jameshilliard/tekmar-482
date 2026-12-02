"""Install only the bundled LPC2146 image using the documented ROM ISP."""

from __future__ import annotations

import asyncio
import binascii
import struct
from dataclasses import dataclass
from importlib.resources import files
from typing import TYPE_CHECKING

from ._firmware_info import (
    FIRMWARE_INFO,
    FIRMWARE_INFO_OFFSET,
    FirmwareInfo,
    FirmwareTarget,
)
from ._isp_identity import (
    identify_rom_target,
    read_flash,
    require_target,
    supported_target,
)
from .bridge import BridgeClient
from .exceptions import (
    ConnectionClosedError,
    FirmwareImageUnavailableError,
    ProtocolError,
)
from .management import decode_firmware_info

if TYPE_CHECKING:
    from ._wire import GatewayEndpoint, Wire

_PAGE = 4096
_SRAM = 0x40001000
_PART = 0x0402FF23
_CLOCK = b"12000"
_ROM_VECTORS = 64
_SMALL_SECTORS_END = 0x8000
_MAX_IMAGE = 0x10000
_TEXT_START = 0x200
_VECTOR_INSTRUCTION = 0xE59FF018
_CHECKSUM_SLOT = 5


@dataclass(frozen=True, slots=True)
class FirmwareBundle:
    info: FirmwareInfo
    image: bytes

    @classmethod
    def load(cls, target: FirmwareTarget) -> FirmwareBundle:
        try:
            image = (
                files("tekmar_tn4")
                .joinpath("_images", f"{target.slug}.bin")
                .read_bytes()
            )
        except FileNotFoundError as err:
            msg = "No flash image in this source checkout; install from the sdist"
            raise FirmwareImageUnavailableError(msg) from err
        info = decode_firmware_info(
            image[FIRMWARE_INFO_OFFSET : FIRMWARE_INFO_OFFSET + FIRMWARE_INFO.size],
        )
        require_target(info.target, target.value)
        if (
            info.revision is None
            or not _TEXT_START < len(image) <= _MAX_IMAGE
            or sum(struct.unpack_from("<8I", image)) & 0xFFFFFFFF
            or image[0x1FC:0x200] != b"\xff" * 4
            or any(
                v != _VECTOR_INSTRUCTION
                for i, v in enumerate(struct.unpack_from("<8I", image))
                if i != _CHECKSUM_SLOT
            )
            or any(
                v % 4 or not _TEXT_START <= v < len(image)
                for v in struct.unpack_from("<8I", image, 32)
            )
        ):
            msg = "invalid bundled flash image or revision"
            raise ProtocolError(msg)
        return cls(info, image)


async def _command(wire: Wire, command: str) -> None:
    await wire.write(command.encode("ascii") + b"\r\n")
    await wire.expect(b"0")


async def _synchronize(wire: Wire) -> None:
    await wire.write(b"?")
    await wire.expect(b"Synchronized")
    await _finish_sync(wire)


async def _finish_sync(wire: Wire) -> None:
    for command, ack in ((b"Synchronized", b"OK"), (_CLOCK, b"OK"), (b"A 0", b"0")):
        await wire.write(command + b"\r\n")
        await wire.expect(command)
        await wire.expect(ack)
    await _command(wire, "J")
    await wire.expect(str(_PART).encode())


async def _probe_line(wire: Wire) -> bytes | None:
    """Read a short ROM identification line, declining unsolicited binary traffic."""
    buf = bytearray()
    while len(buf) <= len(b"Synchronized\r"):
        byte = await wire.reader.read(1)
        if not byte:
            msg = "gateway disconnected during identification"
            raise ConnectionClosedError(msg)
        if byte == b"\n":
            return bytes(buf[:-1]) if buf.endswith(b"\r") else None
        if byte != b"\r" and not byte.isalnum() and byte != b"?":
            return None
        buf.extend(byte)
    return None


async def _rom_ready(wire: Wire) -> bool:
    """Identify a fresh or synchronized ROM without unlocking it."""
    await wire.write(b"?")
    try:
        async with asyncio.timeout(0.4):
            banner = await _probe_line(wire)
    except TimeoutError:
        pass
    else:
        if banner == b"Synchronized":
            await _finish_sync(wire)
            return True
        if banner not in {b"?", b""}:
            return False

    # Terminate the probe byte in an already synchronized command parser.
    # '?' is not an ISP command; J is the read-only part identification.
    await wire.write(b"\r\nJ\r\n")
    try:
        async with asyncio.timeout(0.4):
            row = await _probe_line(wire)
    except TimeoutError:
        return False
    if row is None:
        return False
    async with asyncio.timeout(2):
        for _ in range(5):
            if row == b"0":
                break
            if row not in {b"", b"?", b"1", b"J"}:
                return False
            row = await _probe_line(wire)
            if row is None:
                return False
        else:
            msg = "no ISP part identification status"
            raise ProtocolError(msg)
        await wire.expect(str(_PART).encode())
        await wire.write(b"A 0\r\n")
        reply = await wire.line()
        if reply == b"A 0":
            reply = await wire.line()
        if reply != b"0":
            msg = "cannot establish echo-off ISP session"
            raise ProtocolError(msg)
        await _command(wire, "J")
        await wire.expect(str(_PART).encode())
    return True


async def _upload(wire: Wire, page: bytes) -> None:
    await _command(wire, f"W {_SRAM} {len(page)}")
    for start in range(0, len(page), 900):
        block = page[start : start + 900]
        for offset in range(0, len(block), 45):
            uu = (
                binascii.b2a_uu(block[offset : offset + 45], backtick=True).rstrip(
                    b"\n",
                )
                + b"\r\n"
            )
            await wire.write(uu)
            # drain() does not mean the ROM drained its input FIFO.
            await asyncio.sleep(len(uu) * 10 / wire.baudrate + 0.002)
        await wire.write(str(sum(block)).encode() + b"\r\n")
        await wire.expect(b"OK")


def _sector(address: int) -> int:
    return address // _PAGE if address < _SMALL_SECTORS_END else 8


async def _program(wire: Wire, image: bytes) -> None:
    """UM10139 chapter 21. Never retry an ambiguous erase or copy."""
    padded = image + bytes([0xFF]) * (-len(image) % _PAGE)
    # Stage and checksum a page before unlocking flash. Program boot vectors last.
    offsets = [*range(_PAGE, len(padded), _PAGE), 0]
    await _upload(wire, padded[offsets[0] : offsets[0] + _PAGE])
    await _command(wire, "U 23130")
    last = _sector(len(padded) - 1)
    await _command(wire, f"P 0 {last}")
    await _command(wire, f"E 0 {last}")
    for index, offset in enumerate(offsets):
        if index:
            await _upload(wire, padded[offset : offset + _PAGE])
        sector = _sector(offset)
        await _command(wire, f"P {sector} {sector}")
        await _command(wire, f"C {offset} {_SRAM} {_PAGE}")
        # ROM remaps its own vector table over the first 64 bytes.
        skip = 0 if offset else _ROM_VECTORS
        await _command(wire, f"M {offset + skip} {_SRAM + skip} {_PAGE - skip}")
    await wire.write(b"G 0 A\r\n")


async def install_firmware(
    endpoint: GatewayEndpoint,
    *,
    from_rom: bool = False,
    confirm_target: FirmwareTarget | None = None,
    rewrite: bool = False,
) -> bool:
    """Install the bundled custom image. Return False if already current.

    Manual migration from stock requires physical ROM entry.
    Explicit target confirmation is only for unidentified flash in ROM.
    Rewriting a matching image is only for explicit ROM recovery.
    Neither option can override a detected board mismatch.
    """
    if (confirm_target is not None or rewrite) and not from_rom:
        msg = "explicit target confirmation or rewrite requires --from-rom"
        raise ProtocolError(msg)
    async with endpoint.connect() as wire:
        running_bundle = None
        if not await _rom_ready(wire):
            if from_rom:
                msg = "no confirmed LPC2146 ROM on the selected endpoint"
                raise ProtocolError(msg)
            bridge = BridgeClient(wire)
            caps = await bridge.identify()
            info = await bridge.firmware_info()
            target = supported_target(info.target)
            if caps.ports != target.ports and not (
                caps.ports == 0 and target is FirmwareTarget.GATEWAY_485
            ):
                msg = "gateway capabilities do not match the running firmware target"
                raise ProtocolError(msg)
            running_bundle = await asyncio.to_thread(
                FirmwareBundle.load,
                target,
            )
            if info == running_bundle.info and caps.ports == target.ports:
                return False
            await bridge.enter_update_mode()
            await asyncio.sleep(0.1)
            await _synchronize(wire)
        bundle, changed = await _provision(
            wire,
            running_bundle=running_bundle,
            confirmed=confirm_target,
            rewrite=rewrite,
        )
        await asyncio.sleep(0.15)
    await _verify_boot(endpoint, bundle)
    return changed


async def _provision(
    wire: Wire,
    *,
    running_bundle: FirmwareBundle | None = None,
    confirmed: FirmwareTarget | None = None,
    rewrite: bool = False,
) -> tuple[FirmwareBundle, bool]:
    target, info = await identify_rom_target(wire, confirmed=confirmed)
    if running_bundle is None:
        bundle = await asyncio.to_thread(FirmwareBundle.load, target)
    else:
        require_target(target.value, running_bundle.info.target)
        bundle = running_bundle
    if info == bundle.info and not rewrite:
        # In recovery mode even a current stamp may accompany a damaged image.
        image = bundle.image + b"\xff" * (-len(bundle.image) % 4)
        if (
            await read_flash(wire, _ROM_VECTORS, len(image) - _ROM_VECTORS)
            == image[_ROM_VECTORS:]
        ):
            await _command(wire, "U 23130")
            await wire.write(b"G 0 A\r\n")
            return bundle, False
    await _program(wire, bundle.image)
    return bundle, True


async def provision_if_rom(endpoint: GatewayEndpoint) -> bool:
    """Flash a positively identified, idle ROM. Leave applications untouched."""
    async with endpoint.connect() as wire:
        if not await _rom_ready(wire):
            return False
        bundle, changed = await _provision(wire)
        await asyncio.sleep(0.15)
    await _verify_boot(endpoint, bundle)
    return changed


async def _verify_boot(endpoint: GatewayEndpoint, bundle: FirmwareBundle) -> None:
    # Open a fresh stream: some ROMs leave a partial Go reply behind.
    async with endpoint.connect() as wire:
        bridge = BridgeClient(wire)
        caps = await bridge.identify()
        if (
            await bridge.firmware_info() != bundle.info
            or caps.ports != supported_target(bundle.info.target).ports
        ):
            msg = "gateway did not boot the programmed target and revision"
            raise ProtocolError(msg)
