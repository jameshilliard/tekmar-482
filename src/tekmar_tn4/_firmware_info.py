"""Image identity shared by ROM ISP reads and FirmwareBuild replies."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
from struct import Struct

FIRMWARE_INFO_OFFSET = 0x100
FIRMWARE_INFO = Struct("<8sHH40s")
FIRMWARE_MAGIC = b"TEKMARFW"
_UNVERSIONED = b"unversioned".ljust(40, b"\0")
INSPECTOR_FOOTER = Struct("<8sI32s")
INSPECTOR_MAGIC = b"TN4IMG01"
INSPECTOR_CAPACITY = 8192


def inspection_code(image: bytes, *, carrier: bool = True) -> bytes:
    """Validate the entire package and extract the inspector from its carrier."""
    if len(image) >= INSPECTOR_FOOTER.size:
        magic, length, digest = INSPECTOR_FOOTER.unpack_from(
            image,
            len(image) - INSPECTOR_FOOTER.size,
        )
        end = len(image) - INSPECTOR_FOOTER.size
        if (
            magic == INSPECTOR_MAGIC
            and bool(length) == carrier
            and length <= INSPECTOR_CAPACITY
            and length % 4 == 0
            and end - length >= 0x200  # noqa: PLR2004
            and sha256(image[: -len(digest)]).digest() == digest
        ):
            return image[end - length : end]
    msg = "invalid bundled image checksum or ISP inspector"
    raise ValueError(msg)


class FirmwareTarget(Enum):
    """Supported board targets, distinct even for images built at the same revision."""

    EARLY_482 = (482, 1)
    LATE_482 = (482, 2)
    GATEWAY_485 = (485, 1)

    @property
    def slug(self) -> str:
        return {
            FirmwareTarget.EARLY_482: "482-early",
            FirmwareTarget.LATE_482: "482-late",
            FirmwareTarget.GATEWAY_485: "485",
        }[self]

    @property
    def ports(self) -> int:
        return 4 if self is FirmwareTarget.GATEWAY_485 else 5


TARGETS_BY_NAME = {target.slug: target for target in FirmwareTarget}


@dataclass(frozen=True, slots=True)
class FirmwareInfo:
    """The intended board, hardware profile and source revision of an image."""

    model: int
    profile: int
    revision: str | None

    @property
    def target(self) -> tuple[int, int]:
        return self.model, self.profile

    @classmethod
    def decode(cls, data: bytes) -> FirmwareInfo:
        if len(data) == FIRMWARE_INFO.size:
            magic, model, profile, text = FIRMWARE_INFO.unpack(data)
            if magic == FIRMWARE_MAGIC and model:
                if text == _UNVERSIONED:
                    return cls(model, profile, None)
                if re.fullmatch(rb"[0-9a-f]{40}", text):
                    return cls(model, profile, text.decode("ascii"))
        msg = "invalid TEKMARFW identity record"
        raise ValueError(msg)


if __name__ == "__main__":
    sys.stdout.write(" ".join(TARGETS_BY_NAME) + "\n")
