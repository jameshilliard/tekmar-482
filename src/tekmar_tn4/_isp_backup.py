"""Publish a private content-addressed backup only after checking the physical hash."""

from __future__ import annotations

import asyncio
import os
import stat
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

from ._isp_inspection import FLASH_BYTES, VECTOR_BYTES, inspect_flash
from ._isp_io import read_memory
from .exceptions import ProtocolError

if TYPE_CHECKING:
    from ._wire import Wire


def _destination(directory: Path | None, digest: bytes) -> Path:
    if directory is None:
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        directory = state / "tekmar-tn4" / "backups"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return directory / f"lpc2146-{digest.hex()}.bin"


def _already_saved(path: Path, digest: bytes) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if (
        stat.S_ISREG(info.st_mode)
        and info.st_size == FLASH_BYTES
        and sha256(path.read_bytes()).digest() == digest
    ):
        return True
    msg = f"refusing to overwrite conflicting backup: {path}"
    raise ProtocolError(msg)


def _publish(path: Path, data: bytes, digest: bytes) -> None:
    if len(data) != FLASH_BYTES or sha256(data).digest() != digest:
        msg = "full flash backup did not match the device SHA-256; no backup saved"
        raise ProtocolError(msg)
    with NamedTemporaryFile(dir=path.parent) as dest:
        dest.write(data)
        dest.flush()
        os.fsync(dest.fileno())
        try:
            os.link(dest.name, path)
        except FileExistsError:
            if not _already_saved(path, digest):
                raise


async def backup_flash(wire: Wire, directory: Path | None) -> Path:
    result = await inspect_flash(wire, FLASH_BYTES, dump=True)
    dest = await asyncio.to_thread(_destination, directory, result.digest)
    if not await asyncio.to_thread(_already_saved, dest, result.digest):
        tail = await read_memory(wire, VECTOR_BYTES, FLASH_BYTES - VECTOR_BYTES)
        await asyncio.to_thread(_publish, dest, result.vectors + tail, result.digest)
    return dest
