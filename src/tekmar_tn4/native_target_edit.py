"""Read, edit and verify one physical slot of a native thermostat adjustment."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .devices.identity import DeviceIdentity
from .native_targets import floor_configured
from .protocol.tn4.message import Tn4BlockQuery
from .protocol.tn4.payloads.codec import require_type
from .protocol.tn4.payloads.sensors import SETUP as SENSOR_SETUP
from .protocol.tn4.payloads.sensors import SensorSlot, ThermostatSensors
from .protocol.tn4.payloads.thermostat import (
    FAN_SETUP,
    HUMIDITY_SETUP,
    FanSetup,
    HumiditySetup,
    TargetSlot,
    TargetTable,
    ThermostatTarget,
)
from .protocol.tn4.payloads.writes import BlockPatch, NativeField

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .native_write import NativeBlockEditor, NativeWriteResult
    from .protocol.tn4.message import Tn4Address, Tn4Frame
    from .protocol.tn4.payloads.products import NativeProduct

_UNAVAILABLE = 0xFF


@dataclass(frozen=True, slots=True)
class ThermostatTargetChange:
    """Celsius for heat/cool/floor; physical percent for fan and humidity."""

    target: ThermostatTarget
    slot: TargetSlot
    value: float

    def __post_init__(self) -> None:
        require_type(self.target, ThermostatTarget)
        require_type(self.slot, TargetSlot)
        if isinstance(self.value, bool) or not math.isfinite(self.value):
            msg = "expected a finite thermostat adjustment"
            raise ValueError(msg)

    def wire_value(self, model: str) -> int:
        return self.target.encode_value(self.value, model)


def target_setup_block(product: NativeProduct, target: ThermostatTarget) -> int | None:
    """Return the separate setup block, if needed; this does not authorize an edit."""
    if product.family != "thermostat" or target not in product.candidate_blocks:
        return None
    if target is ThermostatTarget.FAN:
        return FAN_SETUP
    if target in (ThermostatTarget.HUMIDIFY, ThermostatTarget.DEHUMIDIFY):
        return HUMIDITY_SETUP
    if target is ThermostatTarget.FLOOR:
        return (
            SensorSlot.EXTERNAL_1.block
            if product.model in ("528", "538")
            else SENSOR_SETUP
        )
    return None


def target_edit_available(
    product: NativeProduct,
    z: int | None,
    target: ThermostatTarget,
    blocks: Mapping[int, Mapping[str, object]],
) -> bool:
    """Whether the reported setup confirms this thermostat adjustment."""
    if product.family != "thermostat" or target not in product.candidate_blocks:
        return False
    b = target_setup_block(product, target)
    if b is None:
        return True
    if b not in blocks:
        return False
    if target is ThermostatTarget.FAN:
        return FanSetup.from_report(blocks[b]).enabled is True
    if target is ThermostatTarget.FLOOR:
        return (
            b in product.candidate_blocks
            and floor_configured(
                ThermostatSensors.from_blocks(product, z, blocks),
            )
            is True
        )
    return HumiditySetup.from_report(blocks[b]).enabled(target) is True


async def edit_thermostat_target(
    editor: NativeBlockEditor,
    address: Tn4Address,
    change: ThermostatTargetChange,
    *,
    preview: bool,
    expected_report: Tn4Frame | None = None,
) -> NativeWriteResult:
    identity = DeviceIdentity.from_report(await editor.identification(address))
    if (
        identity is None
        or not (product := identity.product)
        or product.family != "thermostat"
    ):
        msg = "target adjustment requires an identified thermostat"
        raise ValueError(msg)
    raw = change.wire_value(product.model)
    setup = target_setup_block(product, change.target)
    blocks = {}
    if setup is not None:
        blocks[setup] = (
            (await editor.read(Tn4BlockQuery(address, setup))).require_report().decoded
        )
    if not target_edit_available(product, identity.z_number, change.target, blocks):
        msg = f"{product.model}: {change.target.name.lower()} adjustment not available"
        raise ValueError(msg)
    query = Tn4BlockQuery(address, change.target)
    before = (await editor.read(query)).require_report()
    table = TargetTable.from_report(product.model, change.target, before.decoded)
    if (
        table.maximum_raw is not None
        and 0 < table.maximum_raw < _UNAVAILABLE
        and raw > table.maximum_raw
    ):
        msg = "floor target exceeds the reported maximum"
        raise ValueError(msg)
    patch = BlockPatch.from_fields(change.target, {NativeField[change.slot.name]: raw})
    return await editor.write(
        query,
        patch,
        before=before,
        preview=preview,
        expected_report=expected_report,
    )
