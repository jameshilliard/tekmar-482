"""Image identity shared by ROM ISP reads and FirmwareBuild replies."""

from __future__ import annotations

import re
from dataclasses import dataclass
from struct import Struct

FIRMWARE_INFO_OFFSET = 0x100
FIRMWARE_INFO = Struct("<8sHH40s")
FIRMWARE_MAGIC = b"TEKMARFW"
TARGET_482_LATE = (482, 2)
_UNVERSIONED = b"unversioned".ljust(40, b"\0")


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
