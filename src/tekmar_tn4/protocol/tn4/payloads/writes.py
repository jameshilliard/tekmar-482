"""Addressed 2DF field edits for known vendor writers, not advertised capabilities."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, IntEnum, auto
from types import MappingProxyType
from typing import TYPE_CHECKING

from .layouts import (
    H_UNAVAILABLE,
    MULTI_WEEK,
    RELAY_RUNTIME_BLOCKS,
    TERMINAL_RUNTIME_BLOCKS,
    SnowmeltBlock,
)
from .scenes import SCENE_RESPONSE_FIELDS, SceneResponse
from .schedules import (
    SETUP_BLOCK,
    SINGLE_WEEK,
    DailyEvents,
    ScheduleBinding,
    ScheduleCycle,
    ScheduleProfile,
)

if TYPE_CHECKING:
    from collections.abc import Mapping


class WritableBlock(IntEnum):
    HEATING_SETUP = 0x03
    HEATING_SETPOINTS = 0x05
    COOLING_SETPOINTS = 0x06
    FLOOR_SETPOINTS = 0x07
    VENTILATION = 0x09
    SCENE_SETUP = 0x0E
    SCHEDULE_SETUP = 0x0F
    WAKE_EVENT = 0x10
    UNOCCUPIED_EVENT = 0x11
    OCCUPIED_EVENT = 0x12
    SLEEP_EVENT = 0x13
    PREFERENCES = 0x14
    HEAT_STAGE1_RUNTIME = 0x1C
    HEAT_STAGE2_RUNTIME = 0x1D
    COOL_STAGE1_RUNTIME = 0x1E
    COOL_STAGE2_RUNTIME = 0x1F
    FAN1_RUNTIME = 0x20
    FAN2_RUNTIME = 0x21
    DHW_SETUP = 0x24
    SETPOINT_SETUP = 0x25
    APPLICATION_SETUP = 0x26
    OPERATION_SETUP = 0x27
    SETPOINT_TARGETS = 0x28
    SETPOINT_WAKE_SLEEP = 0x29
    HOT_TUB_TARGETS = 0x2A
    HOT_TUB_WAKE_SLEEP = 0x2B
    DHW_TARGETS = 0x2C
    DHW_WAKE_SLEEP = 0x2D
    FLOOR_TARGETS = 0x2E
    FLOOR_WAKE_SLEEP = 0x2F
    POOL_TARGETS = 0x30
    POOL_WAKE_SLEEP = 0x31
    MULTI_WAKE_EVENT = 0x38
    MULTI_UNOCCUPIED_EVENT = 0x39
    MULTI_OCCUPIED_EVENT = 0x3A
    MULTI_SLEEP_EVENT = 0x3B
    BOILER_RUNTIME = 0x43
    PUMP_RUNTIME = 0x44
    ENERGY_SAVINGS = 0x4C
    TANK_RUNTIME = 0x5A
    MELT_SETPOINT = 0x71
    IDLE_SETPOINT = 0x72
    MELT_RUN_TIME = SnowmeltBlock.MELT_RUN_TIME
    ADDITIONAL_MELT_TIME = SnowmeltBlock.ADDITIONAL_MELT_TIME
    STORM_SETPOINT = 0x78
    STORM_TIME = SnowmeltBlock.STORM_TIME
    HEAT_PUMP_RUNTIME = 0x98
    W1_HEAT_RUNTIME = 0x99
    W1_COOL_RUNTIME = 0x9A
    W2_HEAT_RUNTIME = 0x9B
    W2_COOL_RUNTIME = 0x9C
    Y1_HEAT_RUNTIME = 0x9D
    Y1_COOL_RUNTIME = 0x9E
    Y2_HEAT_RUNTIME = 0x9F
    Y2_COOL_RUNTIME = 0xA0
    HUMIDITY_RUNTIME = 0xA1
    DEHUMIDITY_RUNTIME = 0xA2
    HUMIDITY_SETPOINTS = 0xA4
    DEHUMIDITY_SETPOINTS = 0xA5

    @property
    def fields(self) -> tuple[NativeField, ...]:
        return tuple(slot.field for slot in _LAYOUTS[self].slots)

    def reported_values(
        self,
        support: int,
        body: bytes,
        profile: ScheduleProfile,
    ) -> dict[NativeField, int]:
        """Read supported raw fields from a whole update baseline, in logical order."""
        data = _update_image(self, support, body)
        slots = _LAYOUTS[self].slots
        result = {}
        for logical in slots:
            slot = (
                slots[profile.wire_day(self, logical.offset)]
                if self in SINGLE_WEEK
                else logical
            )
            if support & slot.support == slot.support:
                result[logical.field] = slot.get(data, slot.offset)
        return result


class NativeField(Enum):
    MODE_SETTING = auto()
    HEATING_CPH = auto()
    AIR_GROUP_ID = auto()
    WAKE = auto()
    UNOCCUPIED = auto()
    OCCUPIED = auto()
    SLEEP = auto()
    AWAY = auto()
    MAXIMUM = auto()
    AWAY_PERIOD = auto()
    HOLD_PERIOD = auto()
    PERMANENT_SCENE_1 = auto()
    PERMANENT_SCENE_4 = auto()
    PERMANENT_SCENE_5 = auto()
    TEMPORARY_SCENE_7 = auto()
    TEMPORARY_SCENE_8 = auto()
    SCENES_ENABLED = auto()
    HEATING_SCHEDULE_ID = auto()
    COOLING_SCHEDULE_ID = auto()
    SCHEDULE_CYCLING_RATE = auto()
    NUM_DAILY_EVENTS = auto()
    OPTIMUM_START_OPERATION = auto()
    MONDAY = auto()
    TUESDAY = auto()
    WEDNESDAY = auto()
    THURSDAY = auto()
    FRIDAY = auto()
    SATURDAY = auto()
    SUNDAY = auto()
    MASTER_FLAG = auto()
    HOURS = auto()
    MODE = auto()
    DHW_SENSOR_USAGE = auto()
    DHW_BOILER_COUNT = auto()
    APPLICATION_MODE = auto()
    MODE_CONFIGURATION = auto()
    RUN_MODE_CONFIGURATION = auto()
    RELAY_TWO_SAMPLING = auto()
    RELAY_TWO_START_TIME = auto()
    RELAY_TWO_DURATION = auto()
    SETPOINT_ENABLE_ADDRESS = auto()
    OUTDOOR_TEMP_ENABLE = auto()
    EXCHANGE_SUPPLY_TEMP = auto()
    MAXIMUM_SUPPLY_TEMP = auto()
    CYCLE_TIME = auto()
    DIFFERENTIAL = auto()
    MINIMUM_RELAY_ON_TIME = auto()
    MINIMUM_RELAY_OFF_TIME = auto()
    HEAT_SOURCE_TYPE = auto()
    PRIORITY = auto()
    WAKE_OCCUPIED = auto()
    UNOCCUPIED_SLEEP = auto()
    SLAB_TARGET = auto()
    ADDITIONAL_MELT_TIME_MINUTES = auto()
    MELT_RUN_TIME_MINUTES = auto()
    STORM_TIME_MINUTES = auto()
    TEMPERATURE_UNITS = auto()

    @property
    def label(self) -> str:
        return self.name.lower()


@dataclass(frozen=True, slots=True)
class _Slot:
    field: NativeField
    offset: int
    width: int
    mask: int
    shift: int = 0

    @property
    def support(self) -> int:
        return ((1 << self.width) - 1) << self.offset

    def get(self, data: bytes, offset: int) -> int:
        word = int.from_bytes(data[offset : offset + self.width], "little")
        return (word >> self.shift) & self.mask

    def put(self, data: bytearray, value: int) -> None:
        area = slice(self.offset, self.offset + self.width)
        previous = int.from_bytes(data[area], "little")
        data[area] = (
            (previous & ~(self.mask << self.shift)) | value << self.shift
        ).to_bytes(self.width, "little")


@dataclass(frozen=True, slots=True)
class _Layout:
    size: int
    slots: tuple[_Slot, ...]


def _slots(
    fields: tuple[NativeField, ...],
    *,
    width: int = 1,
    offset: int = 0,
) -> tuple[_Slot, ...]:
    return tuple(
        _Slot(f, offset + i * width, width, (1 << (8 * width)) - 1)
        for i, f in enumerate(fields)
    )


def _layout(*fields: NativeField, width: int = 1, offset: int = 0) -> _Layout:
    return _Layout(
        offset + len(fields) * width,
        _slots(fields, width=width, offset=offset),
    )


F = NativeField
_SETBACKS = (F.WAKE, F.UNOCCUPIED, F.OCCUPIED, F.SLEEP, F.AWAY)
_DAYS = (F.MONDAY, F.TUESDAY, F.WEDNESDAY, F.THURSDAY, F.FRIDAY, F.SATURDAY, F.SUNDAY)
_SCHEDULE = (
    F.HEATING_SCHEDULE_ID,
    F.COOLING_SCHEDULE_ID,
    F.SCHEDULE_CYCLING_RATE,
    F.NUM_DAILY_EVENTS,
    F.OPTIMUM_START_OPERATION,
)
# Confirmed stored durations on 654 J1226, not all snowmelt controllers.
SNOW_TIMER_MINUTES: Mapping[int, range] = MappingProxyType(
    {
        SnowmeltBlock.MELT_RUN_TIME: range(30, 1441),
        SnowmeltBlock.ADDITIONAL_MELT_TIME: range(361),
        SnowmeltBlock.STORM_TIME: range(30, 1441),
    },
)
_LAYOUTS = {
    0x03: _layout(F.MODE_SETTING, F.HEATING_CPH, F.AIR_GROUP_ID),
    **dict.fromkeys((0x05, 0x06, 0x09, 0xA4, 0xA5), _layout(*_SETBACKS)),
    0x07: _layout(*_SETBACKS, F.MAXIMUM),
    0x0E: _layout(
        F.AWAY_PERIOD,
        F.HOLD_PERIOD,
        F.PERMANENT_SCENE_1,
        F.PERMANENT_SCENE_4,
        F.PERMANENT_SCENE_5,
        F.TEMPORARY_SCENE_7,
        F.TEMPORARY_SCENE_8,
        F.SCENES_ENABLED,
    ),
    SETUP_BLOCK: _Layout(6, _slots(_SCHEDULE)),  # The sixth byte is copy-only.
    **dict.fromkeys(range(0x10, 0x14), _layout(*_DAYS)),
    WritableBlock.PREFERENCES: _Layout(6, _slots((F.TEMPERATURE_UNITS,), offset=1)),
    **dict.fromkeys(
        (*RELAY_RUNTIME_BLOCKS, 0x4C, *TERMINAL_RUNTIME_BLOCKS),
        _layout(F.HOURS, width=2),
    ),
    0x24: _layout(F.MODE, *_SETBACKS, F.DHW_SENSOR_USAGE, F.DHW_BOILER_COUNT),
    0x25: _layout(F.MODE, *_SETBACKS),
    0x26: _layout(
        F.APPLICATION_MODE,
        F.MODE_CONFIGURATION,
        F.RUN_MODE_CONFIGURATION,
        F.RELAY_TWO_SAMPLING,
        F.RELAY_TWO_START_TIME,
        F.RELAY_TWO_DURATION,
        F.SETPOINT_ENABLE_ADDRESS,
        F.OUTDOOR_TEMP_ENABLE,
    ),
    0x27: _layout(
        F.EXCHANGE_SUPPLY_TEMP,
        F.MAXIMUM_SUPPLY_TEMP,
        F.CYCLE_TIME,
        F.DIFFERENTIAL,
        F.MINIMUM_RELAY_ON_TIME,
        F.MINIMUM_RELAY_OFF_TIME,
        F.HEAT_SOURCE_TYPE,
        F.PRIORITY,
    ),
    **dict.fromkeys(
        range(0x28, 0x32, 2),
        _layout(F.WAKE_OCCUPIED, F.UNOCCUPIED_SLEEP, F.AWAY, F.MAXIMUM, width=2),
    ),
    **dict.fromkeys(range(0x29, 0x32, 2), _layout(F.WAKE, F.SLEEP, width=2)),
    **dict.fromkeys(
        MULTI_WEEK,
        _Layout(
            8,
            (
                _Slot(F.MASTER_FLAG, 0, 1, 1, 3),
                _Slot(F.SCHEDULE_CYCLING_RATE, 0, 1, 3, 4),
                _Slot(F.NUM_DAILY_EVENTS, 0, 1, 3, 6),
                *_slots(_DAYS, offset=1),
            ),
        ),
    ),
    **dict.fromkeys((0x43, 0x44, 0x5A, 0x98), _layout(F.HOURS, width=2, offset=1)),
    **dict.fromkeys((0x71, 0x72, 0x78), _layout(F.SLAB_TARGET, width=2)),
    SnowmeltBlock.MELT_RUN_TIME: _layout(F.MELT_RUN_TIME_MINUTES, width=2),
    SnowmeltBlock.ADDITIONAL_MELT_TIME: _layout(
        F.ADDITIONAL_MELT_TIME_MINUTES,
        width=2,
    ),
    SnowmeltBlock.STORM_TIME: _layout(F.STORM_TIME_MINUTES, width=2),
}

_RTC_SUPPORT = 0x20


def _check_scalar(block: int, value: int) -> None:
    if (limits := SNOW_TIMER_MINUTES.get(block)) is not None and (
        isinstance(value, bool) or value not in limits
    ):
        msg = f"expected integer minutes in {limits.start}..{limits.stop - 1}"
        raise ValueError(msg)
    if block == WritableBlock.PREFERENCES and (
        isinstance(value, bool) or value not in (0, 1)
    ):
        msg = "display temperature units must be 0 (Fahrenheit) or 1 (Celsius)"
        raise ValueError(msg)


def _update_image(block: WritableBlock, support: int, body: bytes) -> bytes:
    """Only documented positional baselines can be copied into a maskless update."""
    width = _LAYOUTS[block].size
    if block == SETUP_BLOCK and not support & _RTC_SUPPORT:
        if len(body) == 5:
            body += b"\x00"  # Legacy five-slot report; SW 11 writes a sixth zero.
        elif len(body) == width and body[5] != 0:
            msg = "unsupported nonzero RTC byte in schedule setup"
            raise ValueError(msg)
    if block == 0x2E and len(body) == 6 and not support & 0xC0:
        width = 6  # Some floor controls have no fourth word.
    if len(body) != width or support >> width:
        msg = "a native update requires the complete positional block"
        raise ValueError(msg)
    if block in SNOW_TIMER_MINUTES:
        if support != 0x03:
            msg = "expected two supported bytes of snowmelt timer data"
            raise ValueError(msg)
        _check_scalar(block, int.from_bytes(body, "little"))
    elif block is WritableBlock.PREFERENCES:
        if not support & 2:
            msg = "display temperature units not supported"
            raise ValueError(msg)
        _check_scalar(block, body[1])
    return body


@dataclass(frozen=True, slots=True)
class BlockPatch:
    """Validated host intent; only apply to a fresh report from the selected peer."""

    block: WritableBlock
    edits: tuple[tuple[_Slot, int], ...]
    schedule: ScheduleProfile | None = None

    @classmethod
    def from_fields(cls, block: int, values: Mapping[NativeField, int]) -> BlockPatch:
        if block not in _LAYOUTS:
            msg = f"no documented native writer for block {block:#x}"
            raise ValueError(msg)
        if not values or any(not isinstance(field, NativeField) for field in values):
            msg = "expected at least one typed native field"
            raise ValueError(msg)
        slots = {slot.field: slot for slot in _LAYOUTS[block].slots}
        edits = []
        for field, value in values.items():
            slot = slots.get(field)
            if slot is None:
                msg = f"{field.label} is not an editable field of block {block:#x}"
                raise ValueError(
                    msg,
                )
            if not isinstance(value, int) or not 0 <= value <= slot.mask:
                msg = f"{field.label} does not fit its wire field"
                raise ValueError(msg)
            _check_scalar(block, value)
            if field in _DAYS and value > 144:
                msg = (
                    "a schedule day must be a ten-minute slot 0..143 or disabled (144)"
                )
                raise ValueError(
                    msg,
                )
            if field.label in SCENE_RESPONSE_FIELDS and value not in range(
                len(SceneResponse),
            ):
                msg = "unknown scene response setting"
                raise ValueError(msg)
            if field is F.SCENES_ENABLED and value not in (0, 1):
                msg = "scenes_enabled must be zero or one"
                raise ValueError(msg)
            if field in (
                F.HEATING_SCHEDULE_ID,
                F.COOLING_SCHEDULE_ID,
            ) and value not in range(len(ScheduleBinding)):
                msg = "unknown native schedule binding"
                raise ValueError(msg)
            if field is F.NUM_DAILY_EVENTS and value not in range(len(DailyEvents)):
                msg = "unknown native daily event count code"
                raise ValueError(msg)
            if field is F.SCHEDULE_CYCLING_RATE and value not in range(
                len(ScheduleCycle),
            ):
                msg = "unknown native schedule cycling code"
                raise ValueError(msg)
            if block == 0x5A and value:
                msg = "only a reset to zero is documented for tank runtime"
                raise ValueError(msg)
            if block in (0x05, 0x06, 0x07) and value == 0xFF:
                msg = "cannot set an unavailable temperature"
                raise ValueError(msg)
            if (
                0x28 <= block <= 0x31 or field is F.SLAB_TARGET
            ) and value in H_UNAVAILABLE:
                msg = "cannot set an unavailable temperature"
                raise ValueError(msg)
            if block == 0x71 and value == 0:
                msg = "the melt slab target has no Off setting"
                raise ValueError(msg)
            edits.append((slot, value))
        return cls(WritableBlock(block), tuple(edits))

    def for_schedule(self, profile: ScheduleProfile) -> BlockPatch:
        """Resolve logical weekdays only after the addressed owner is identified."""
        if self.block in SINGLE_WEEK:
            layout = _LAYOUTS[self.block]
            edits = tuple(
                (layout.slots[profile.wire_day(self.block, slot.offset)], value)
                for slot, value in self.edits
            )
            return BlockPatch(self.block, edits, profile)
        return BlockPatch(self.block, self.edits, profile)

    def apply(self, support: int, body: bytes) -> bytes:
        """Produce positional update data without changing or synthesizing siblings."""
        body = _update_image(self.block, support, body)
        data = bytearray(body)
        for slot, value in self.edits:
            if support & slot.support != slot.support:
                msg = f"device does not report all bytes of {slot.field.label}"
                raise ValueError(
                    msg,
                )
            slot.put(data, value)
        result = bytes(data)
        if self.schedule and self.block == SETUP_BLOCK:
            self.schedule.check_setup_edit(support, body, result)
        return result

    def matches(self, support: int, body: bytes) -> bool | None:
        """Compare only edited bits. Missing or ambiguous readback is not a mismatch."""
        count, span = support.bit_count(), support.bit_length()
        if span > _LAYOUTS[self.block].size or len(body) > _LAYOUTS[self.block].size:
            return None
        positional = len(body) >= span
        if not positional and len(body) != count:
            return None
        if any(support & slot.support != slot.support for slot, _ in self.edits):
            return None
        for slot, expected in self.edits:
            offset = (
                slot.offset
                if positional
                else (support & ((1 << slot.offset) - 1)).bit_count()
            )
            if slot.get(body, offset) != expected:
                return False
        return True
