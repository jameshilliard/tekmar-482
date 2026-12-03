"""Snow sequence, mode synchronization and member/master status messages."""

from __future__ import annotations

from enum import IntEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .codec import Fields, Reader


class FcMessage(IntEnum):
    """Apparent member request, member status and master status message IDs."""

    MEMBER_REQUEST = 0x390
    MEMBER = 0x393
    MASTER = 0x394


class SyncMode(IntEnum):
    """The mode sync wire enum is not the thermostat setup enum."""

    OFF = 0
    HEAT = 1
    COOL = 2
    AUTO = 3


class _HydronicSequence(IntEnum):
    NONE = 1
    SLAB = 2
    SUPPLY = 3
    FULL = 4


class _ElectricSequence(IntEnum):
    NONE = 1
    COND = 2
    FULL = 3


class _FcState(IntEnum):
    DISABLED = 1
    IDLE = 2
    ACTIVE = 3


class _FcOverride(IntEnum):
    NONE = 0
    OFF = 1
    ON = 2
    PURGE = 3


def _named(key: str, value: int, kind: type[IntEnum]) -> Fields:
    fields: Fields = {key: value}
    if value in kind:
        fields[key + "_name"] = kind(value).name.lower()
    return fields


def mode_report(r: Reader) -> Fields:
    group, previous, current = r.take(3)
    return (
        {"group_id": group}
        | _named("previous_mode", previous, SyncMode)
        | _named("current_mode", current, SyncMode)
    )


def mode_enable(r: Reader) -> Fields:
    flags, group = r.take(2)
    return {"enabled": flags & 1, "reserved": flags >> 1, "group_id": group}


def snow_sequence(r: Reader) -> Fields:
    return _named("hydronic", r.byte(), _HydronicSequence) | _named(
        "electric",
        r.byte(),
        _ElectricSequence,
    )


def fc_member_request(r: Reader) -> Fields:
    subnet, selection = r.take(2)
    return {
        "target_subnet": subnet,
        "selection_raw": selection,
        "target_nodes_mask": f"0x{int.from_bytes(r.take(3), 'little'):06x}",
    }


def fc_member(r: Reader) -> Fields:
    subnet, flags, delay = r.take(3)
    return {
        "subnet": subnet,
        "user_disable": flags & 1,
        "control_disable": flags >> 1 & 1,
        "remote_disable": flags >> 2 & 1,
        "reserved": flags >> 7,
        "actuator_delay_raw": delay,
    } | (
        _named("override_status", flags >> 3 & 3, _FcOverride)
        | _named("master_state", flags >> 5 & 3, _FcState)
    )


def fc_master(r: Reader) -> Fields:
    return {"subnet": r.byte()} | _named("state", r.byte(), _FcState)
