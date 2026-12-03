from __future__ import annotations

from typing import TYPE_CHECKING

from tekmar_tn4 import Packet, Tn4Frame, Tn4Message, Tn4Path

if TYPE_CHECKING:
    from tekmar_tn4.protocol.tn4 import IdentityBlock

TEST_PATH = Tn4Path(3, 0x35, 7)


def identity_report(
    number: int,
    part: int | None = None,
    z: int | None = None,
) -> IdentityBlock:
    mask = 7
    data = number.to_bytes(3, "little")
    if part is not None:
        mask |= 0x18
        data += part.to_bytes(2, "little")
    if z is not None:
        mask |= 0x20
        data += bytes([z])
    report = block(0, bytes([mask]) + data).message.identity_block
    assert report is not None
    return report


def extended_rx(sample: Tn4Frame) -> Packet:
    return Packet(
        1,
        bytes([0, sample.port])
        + sample.timestamp_ms.to_bytes(4, "little")
        + sample.body
        + bytes([sample.rx_flags or 0]),
    )


def frame(
    mid: int,
    data: bytes,
    path: Tn4Path = TEST_PATH,
    *,
    stamp: int = 1,
) -> Tn4Frame:
    return Tn4Frame(
        path.port,
        stamp,
        Tn4Message(mid, path.address, data).to_bytes(),
    )


def block(b: int, mask_and_data: bytes, path: Tn4Path = TEST_PATH) -> Tn4Frame:
    return frame(0x2E7, b.to_bytes(2, "little") + mask_and_data, path)


def identity(
    number: int = 100103,
    z: int = 1,
    path: Tn4Path = TEST_PATH,
) -> Tn4Frame:
    return block(0, b"\x27" + number.to_bytes(3, "little") + bytes([z]), path)
