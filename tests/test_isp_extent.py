from __future__ import annotations

from hashlib import sha256
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from tekmar_tn4._firmware_info import INSPECTOR_MAGIC
from tekmar_tn4._isp_extent import IMAGE_LIMIT, STOCK_WINDOW, erase_through
from tekmar_tn4._isp_inspection import Inspection
from tekmar_tn4._wire import Wire
from tekmar_tn4.exceptions import UnknownFirmwareError


def _sealed(end: int) -> bytes:
    prefix = bytes(end - 44) + INSPECTOR_MAGIC + bytes(4)
    image = prefix + sha256(prefix).digest()
    return image.ljust(IMAGE_LIMIT, b"\xff")


class ExtendedEraseTests(IsolatedAsyncioTestCase):
    async def check(
        self,
        flash: bytes,
        *,
        custom: bool = True,
        length: int = IMAGE_LIMIT,
    ) -> int:
        async def read(_wire: Wire, start: int, size: int) -> bytes:
            return flash[start : start + size]

        async def inspect(_wire: Wire, size: int) -> Inspection:
            return Inspection(sha256(flash[:size]).digest(), flash[:64])

        with (
            patch("tekmar_tn4._isp_extent.read_memory", read),
            patch("tekmar_tn4._isp_extent.inspect_flash", inspect),
        ):
            return await erase_through(
                AsyncMock(spec=Wire),
                length,
                custom=custom,
                carrier=False,
            )

    async def test_recognizes_a_complete_prior_image_including_crossing_footer(
        self,
    ) -> None:
        for end in (STOCK_WINDOW + 4, STOCK_WINDOW + 1000, IMAGE_LIMIT):
            image = _sealed(end)
            self.assertEqual(await self.check(image), 9)
            self.assertEqual(await self.check(image, length=5000), 9)
            with self.assertRaises(UnknownFirmwareError):
                await self.check(image, custom=False)

    async def test_unknown_tail_or_damaged_prefix_cannot_authorize_an_erase(
        self,
    ) -> None:
        for index in (0, STOCK_WINDOW, IMAGE_LIMIT - 1):
            flash = bytearray(_sealed(STOCK_WINDOW + 200))
            flash[index] ^= 1
            with self.assertRaises(UnknownFirmwareError):
                await self.check(bytes(flash))
            self.assertEqual(await self.check(bytes(flash), length=5000), 1)

    async def test_blank_extension_is_available_even_for_recognized_stock(self) -> None:
        self.assertEqual(await self.check(b"\xff" * IMAGE_LIMIT, custom=False), 9)
