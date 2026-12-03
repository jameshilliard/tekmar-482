"""Compare client block edits with frames emitted by the firmware state machine."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from tekmar_tn4.protocol.tn4.payloads.layouts import BLOCK_SELECTORS
from tekmar_tn4.protocol.tn4.payloads.writes import BlockPatch, WritableBlock

if TYPE_CHECKING:
    from collections.abc import Iterator

FIRMWARE = Path(__file__).resolve().parents[1] / "firmware"
_SCHEDULE_SETUP_WIDTH = 6


def vector(block: WritableBlock, old: bytes, new: bytes) -> str:
    selector_layout = BLOCK_SELECTORS.get(block)
    mask = selector_layout.mask if selector_layout else 0
    selector = old[0] & mask
    support = (1 << len(old)) - 1
    wire_id = int(block).to_bytes(2, "little")
    key = b"\x42\x07" + wire_id + bytes([mask, selector, support, len(old)]) + old + new
    query = (
        bytes.fromhex("6d70000b")
        + wire_id
        + bytes.fromhex("4240000000")
        + selector.to_bytes(4, "little")
    )
    body = wire_id + bytes([support]) + old
    report = (0x6E7421C0 | len(body)).to_bytes(4, "big") + body
    body = bytes.fromhex("4207") + wire_id + new
    update = (0x6DF00000 | len(body)).to_bytes(4, "big") + body
    op = "noop" if old == new[: len(old)] else "edit"
    return " ".join([op, *(x.hex() for x in (key, query, report, update))])


def verify(rows: Iterator[str]) -> None:
    subprocess.run(
        ["cargo", "run", "--quiet", "--locked", "--example", "check_block_edits"],  # noqa: S607
        cwd=FIRMWARE,
        input="\n".join(rows),
        text=True,
        check=True,
    )


def catalog_vectors() -> Iterator[str]:
    for block in WritableBlock:
        for field in block.fields:
            count = 0
            for length in range(1, 9):
                old = bytearray([1] * length)
                if (
                    block == WritableBlock.SCHEDULE_SETUP
                    and length == _SCHEDULE_SETUP_WIDTH
                ):
                    old[-1] = 0
                for value in (0, 1, 2):
                    try:
                        new = BlockPatch.from_fields(block, {field: value}).apply(
                            (1 << length) - 1,
                            bytes(old),
                        )
                    except ValueError:
                        continue
                    if new[:length] != old:
                        yield vector(block, bytes(old), new)
                        count += 1
                        break
            if not count:
                msg = f"No edit vector for {block.name}.{field.name}"
                raise ValueError(msg)


if __name__ == "__main__":
    verify(catalog_vectors())
