import binascii
import unittest
from hashlib import sha256
from unittest.mock import AsyncMock, patch

from tekmar_482 import FirmwareInfo, ProtocolError
from tekmar_482._isp_identity import check_rom_target, read_flash
from tekmar_482._wire import Wire

from .test_bridge import build_record


class FirmwareIdentityTests(unittest.IsolatedAsyncioTestCase):
    def test_identity_is_exact_and_retains_unknown_targets(self) -> None:
        assert FirmwareInfo.decode(build_record("a" * 40, 485, 1)) == FirmwareInfo(
            485,
            1,
            "a" * 40,
        )
        record = build_record()
        assert FirmwareInfo.decode(record) == FirmwareInfo(482, 2, None)
        for invalid in (
            record[:-1],
            record + b"\0",
            b"BADMAGIC" + record[8:],
            build_record("A" * 40),
            record[:-1] + b"X",
            build_record(model=0),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                FirmwareInfo.decode(invalid)

    async def test_unknown_target_needs_confirmation_but_mismatch_is_final(
        self,
    ) -> None:
        wire = AsyncMock(spec=Wire)
        expected = FirmwareInfo(482, 2, "a" * 40)
        with patch("tekmar_482._isp_identity.read_flash", return_value=b"\xff" * 52):
            with self.assertRaisesRegex(ProtocolError, "unidentified"):
                await check_rom_target(wire, expected, confirmed=False)
            assert await check_rom_target(wire, expected, confirmed=True) is None
        for record in (
            build_record(model=485),
            build_record(profile=1),
            build_record()[:-1],
        ):
            with (
                patch("tekmar_482._isp_identity.read_flash", return_value=record),
                self.assertRaises(ProtocolError),
            ):
                await check_rom_target(wire, expected, confirmed=True)
        wire.write.assert_not_awaited()

    async def test_stock_sample_requires_full_application_match(self) -> None:
        wire = AsyncMock(spec=Wire)
        sample, app = bytes(range(52)), bytes(range(200)) * 3
        target = FirmwareInfo(482, 2, "a" * 40)
        known = {
            sha256(sample).hexdigest(): (2, 64 + len(app), sha256(app).hexdigest()),
        }
        for actual in (app, bytes(len(app))):
            with (
                patch.dict("tekmar_482._isp_identity._STOCK_482", known, clear=True),
                patch(
                    "tekmar_482._isp_identity.read_flash",
                    side_effect=(sample, actual),
                ) as read,
            ):
                if actual == app:
                    assert await check_rom_target(wire, target, confirmed=False) is None
                else:
                    with self.assertRaisesRegex(ProtocolError, "fingerprint"):
                        await check_rom_target(wire, target, confirmed=True)
                assert read.await_args_list[1].args == (wire, 64, len(app))
        wire.write.assert_not_awaited()

    async def test_corrupt_isp_data_is_never_acknowledged(self) -> None:
        wire = AsyncMock(spec=Wire)
        wire.line.return_value = b"M"  # correct first count, truncated body
        with self.assertRaisesRegex(ProtocolError, "invalid ISP"):
            await read_flash(wire, 256, 52)
        wire.write.assert_awaited_once_with(b"R 256 52\r\n")
        wire.reset_mock()
        line = binascii.b2a_uu(bytes(4)).rstrip(b"\n")
        wire.line.return_value = line
        wire.expect.side_effect = [None, ProtocolError("bad checksum")]
        with self.assertRaisesRegex(ProtocolError, "checksum"):
            await read_flash(wire, 256, 4)
        wire.write.assert_awaited_once_with(b"R 256 4\r\n")
