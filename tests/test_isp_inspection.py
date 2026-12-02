from __future__ import annotations

import binascii
import json
import struct
import unittest
from contextlib import redirect_stderr
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
from unittest.mock import patch

from tekmar_tn4 import (
    FirmwareTarget,
    ProtocolError,
    UnknownFirmwareError,
    backup_firmware,
    install_firmware,
)
from tekmar_tn4._isp_identity import identify_rom_target
from tekmar_tn4._isp_io import rom_ready
from tekmar_tn4.cli import build_parser, run
from tekmar_tn4.firmware import provision_if_rom

from .test_bridge import listen

if TYPE_CHECKING:
    import asyncio

_SIZE = 256 * 1024
_TEST_CODE = b"synthetic inspector " * 4
_JOB = struct.Struct("<4sI16s4sI16s32s64s")


class ReadOnlyRom:
    """Allow only inspection traffic; reject any attempt to run, copy or erase flash."""

    def __init__(self) -> None:
        self.flash = bytes(range(256)) * 1024
        self.memory: dict[int, bytes] = {}
        self.jobs: list[tuple[bytes, int]] = []
        self.flash_reads: list[tuple[int, int]] = []
        self.part = 0x0402FF23
        self.fail = ""

    async def _sync(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        assert await reader.readexactly(1) == b"?"
        writer.write(b"Synchronized\r\n")
        for cmd, status in (
            (b"Synchronized", b"OK"),
            (b"12000", b"OK"),
            (b"A 0", b"0"),
        ):
            assert await reader.readline() == cmd + b"\r\n"
            writer.write(cmd + b"\r\n" + status + b"\r\n")
        assert await reader.readline() == b"J\r\n"
        part = self.part + (1 if self.jobs and self.fail == "handoff" else 0)
        writer.write(f"0\r\n{part}\r\n".encode())

    def _read(self, address: int, size: int) -> bytes:
        if address < _SIZE:
            assert 64 <= address < address + size <= _SIZE
            self.flash_reads.append((address, size))
            if address == 0x1FC and self.fail == "protected":
                return bytes.fromhex("78563412")
            data = self.flash[address : address + size]
            if address == 64 and self.fail == "bad download":
                return bytes([data[0] ^ 1]) + data[1:]
            return data
        for base, buf in self.memory.items():
            if base <= address and address + size <= base + len(buf):
                if base == 0x40001000 and self.fail == "bad upload":
                    return bytes(size)
                return buf[address - base : address - base + size]
        msg = f"out-of-range SRAM read {address:#x}"
        raise AssertionError(msg)

    def _execute(self) -> None:
        assert self.memory[0x40001000] == _TEST_CODE
        op, n, nonce, *fields = _JOB.unpack(self.memory[0x40004000])
        assert not any(any(f) if isinstance(f, bytes) else f for f in fields)
        assert (op == b"HASH" and 64 <= n <= _SIZE) or (op == b"DUMP" and n == _SIZE)
        self.jobs.append((op, n))
        self.memory[0x40004000] = _JOB.pack(
            op,
            n,
            nonce,
            b"DONE",
            n,
            bytes(16) if self.fail == "nonce" else nonce,
            sha256(self.flash[:n]).digest(),
            self.flash[:64] if op == b"DUMP" else b"",
        )

    async def serve(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        await self._sync(reader, writer)
        unlocked = False
        while row := await reader.readline():
            op, *params = row.split()
            if op == b"R":
                address, n = map(int, params)
                if address == 0x1FC and self.fail == "denied":
                    writer.write(b"19\r\n")
                    continue
                assert 0 < n <= 900
                data = self._read(address, n)
                writer.write(b"0\r\n")
                for i in range(0, n, 45):
                    writer.write(
                        binascii.b2a_uu(data[i : i + 45]).rstrip(b"\n") + b"\r\n",
                    )
                writer.write(f"{sum(data)}\r\n".encode())
                assert await reader.readline() == b"OK\r\n"
            elif op == b"W":
                address, n = map(int, params)
                assert (address, n) in {
                    (0x40001000, len(_TEST_CODE)),
                    (0x40004000, _JOB.size),
                }
                writer.write(b"0\r\n")
                buf = bytearray()
                while len(buf) < n:
                    buf.extend(binascii.a2b_uu(await reader.readline()))
                assert await reader.readline() == f"{sum(buf)}\r\n".encode()
                self.memory[address] = bytes(buf)
                writer.write(b"OK\r\n")
            elif row == b"U 23130\r\n":
                assert set(self.memory) == {0x40001000, 0x40004000}
                unlocked = True
                writer.write(b"0\r\n")
            elif row == b"G 1073745920 A\r\n" and unlocked:
                self._execute()
                unlocked = False
                writer.write(b"0\r\n")
                if self.fail == "slow":
                    # A probe arriving while the MCU is hashing is lost.
                    assert await reader.readexactly(1) == b"?"
                await self._sync(reader, writer)
            else:
                msg = f"unexpected ISP command {row!r}"
                raise AssertionError(msg)


class InspectionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.rom = ReadOnlyRom()
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            patch(
                "tekmar_tn4._isp_inspection._load_inspector",
                return_value=_TEST_CODE,
            ),
        )

    async def test_backup_cli_and_duplicate_capture(self) -> None:
        digest = sha256(self.rom.flash).hexdigest()
        path = self.directory / f"lpc2146-{digest}.bin"
        async with listen(self.rom.serve) as endpoint:
            args = build_parser().parse_args(
                [
                    "backup-firmware",
                    "--tcp",
                    f"{endpoint.address}:{endpoint.port}",
                    "--baudrate",
                    "187500",
                    "--backup-dir",
                    str(self.directory),
                    "--json",
                ],
            )
            stdout = StringIO()
            assert await run(args, stdout=stdout) == 0
            assert json.loads(stdout.getvalue()) == {"backup": str(path)}
            assert path.stat().st_mode & 0o777 == 0o600
            assert path.read_bytes() == self.rom.flash
            self.rom.flash_reads.clear()
            assert await backup_firmware(endpoint, self.directory) == path
            assert self.rom.flash_reads == [(0x1FC, 4)]
            assert self.rom.jobs == [(b"DUMP", _SIZE)] * 2

    def test_backup_command_rejects_programming_options(self) -> None:
        parser = build_parser()
        for flag in ("--auto-update", "--confirm", "--rewrite", "--vendor"):
            with (
                self.subTest(flag=flag),
                redirect_stderr(StringIO()),
                self.assertRaises(SystemExit),
            ):
                parser.parse_args(["backup-firmware", "--serial", "PORT", flag])

    async def test_unknown_never_flashes_with_target_and_rewrite(self) -> None:
        async with listen(self.rom.serve) as endpoint:
            with self.assertRaisesRegex(UnknownFirmwareError, "unidentified"):
                await provision_if_rom(endpoint)
            assert not self.rom.jobs
            with self.assertRaisesRegex(UnknownFirmwareError, "verified backup"):
                await install_firmware(
                    endpoint,
                    from_rom=True,
                    rewrite=True,
                    confirm_target=FirmwareTarget.GATEWAY_485,
                    backup_dir=self.directory,
                )
        assert self.rom.jobs == [(b"DUMP", _SIZE)]
        assert next(self.directory.iterdir()).read_bytes() == self.rom.flash

    async def test_stock_hash_and_vector_mismatch(self) -> None:
        length = 0x8468
        catalog = {
            sha256(self.rom.flash[256:308]).hexdigest(): (
                FirmwareTarget.GATEWAY_485,
                length,
                sha256(self.rom.flash[:length]).hexdigest(),
            ),
        }
        with patch.dict("tekmar_tn4._isp_identity._STOCK", catalog, clear=True):
            async with listen(self.rom.serve) as endpoint:
                async with endpoint.connect() as wire:
                    assert await rom_ready(wire)
                    assert await identify_rom_target(wire) == (
                        FirmwareTarget.GATEWAY_485,
                        None,
                    )
                assert self.rom.jobs == [(b"HASH", length)]
                assert self.rom.flash_reads == [(256, 52), (0x1FC, 4)]
                self.rom.flash = b"X" + self.rom.flash[1:]
                with self.assertRaisesRegex(
                    UnknownFirmwareError,
                    "fingerprint.*verified backup",
                ):
                    await install_firmware(
                        endpoint,
                        from_rom=True,
                        backup_dir=self.directory,
                    )
        assert self.rom.jobs == [(b"HASH", length), (b"HASH", length), (b"DUMP", _SIZE)]
        assert next(self.directory.iterdir()).read_bytes() == self.rom.flash

    async def test_failed_inspection_never_publishes_a_dump(self) -> None:
        for reason in (
            "protected",
            "denied",
            "bad upload",
            "handoff",
            "nonce",
            "bad download",
        ):
            self.rom = ReadOnlyRom()
            self.rom.fail = reason
            with self.subTest(reason=reason):
                async with listen(self.rom.serve) as endpoint:
                    with self.assertRaises(ProtocolError):
                        await backup_firmware(endpoint, self.directory)
                assert not list(self.directory.iterdir())
                if reason in {"protected", "denied"}:
                    assert not self.rom.memory
                if reason in {"protected", "denied", "bad upload"}:
                    assert not self.rom.jobs

    async def test_conflicting_file_is_preserved(self) -> None:
        path = self.directory / f"lpc2146-{sha256(self.rom.flash).hexdigest()}.bin"
        path.write_bytes(b"existing")
        async with listen(self.rom.serve) as endpoint:
            with self.assertRaisesRegex(ProtocolError, "conflicting backup"):
                await backup_firmware(endpoint, self.directory)
        assert path.read_bytes() == b"existing"
        assert self.rom.flash_reads == [(0x1FC, 4)]

    async def test_slow_hash_only_repeats_autobaud(self) -> None:
        self.rom.fail = "slow"
        async with listen(self.rom.serve) as endpoint:
            path = await backup_firmware(endpoint, self.directory)
        assert path.read_bytes() == self.rom.flash
        assert self.rom.jobs == [(b"DUMP", _SIZE)]

    async def test_wrong_mcu_never_uploads_an_inspector(self) -> None:
        self.rom.part = 123
        async with listen(self.rom.serve) as endpoint:
            with self.assertRaises(ProtocolError):
                await backup_firmware(endpoint, self.directory)
        assert not self.rom.flash_reads and not self.rom.memory
        assert not list(self.directory.iterdir())
