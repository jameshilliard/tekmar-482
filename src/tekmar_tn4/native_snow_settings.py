"""Reviewed snowmelt settings, separate from group commands and live status."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self

from .native_write import SNOWMELT_654_J1226, settings_for_report
from .protocol.tn4.message import SnowmeltSetpoint, Tn4BlockQuery
from .protocol.tn4.payloads.layouts import FIXED_BLOCKS
from .protocol.tn4.payloads.layouts import SnowmeltBlock as Block
from .protocol.tn4.payloads.snowmelt import SnowmeltApplication
from .protocol.tn4.payloads.writes import (
    SNOW_TIMER_MINUTES,
    BlockPatch,
    NativeField,
    WritableBlock,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .devices.identity import DeviceIdentity
    from .native_write import NativeBlockEditor, NativeWriteResult
    from .protocol.tn4.message import Tn4Address, Tn4Frame
    from .protocol.tn4.payloads.observations import BlockKey


def _first_value(
    setting: Tn4Frame,
    frame: Tn4Frame | None,
    block: Block,
) -> int | None:
    if (
        frame is None
        or not frame.usable_for_state
        or frame.port != setting.port
        or frame.message.source != setting.message.source
    ):
        return None
    slots = frame.message.block_slots
    layout = FIXED_BLOCKS[block]
    size = sum(width for _, width in layout)
    if (
        slots is None
        or slots.header.key != (block, None)
        or slots.header.support_mask >> size
        or len(slots.wire) + len(slots.extension) > size
    ):
        return None
    return slots.value(0, layout[0][1])


def _control_application(setting: Tn4Frame, application: Tn4Frame | None) -> bool:
    raw = _first_value(setting, application, Block.APPLICATION_MODE)
    return (
        raw is not None
        and raw in SnowmeltApplication
        and SnowmeltApplication(raw).control_writes_supported
    )


@dataclass(frozen=True, slots=True)
class SnowmeltTimerSetting:
    """A stored duration with the observations needed to review a semantic edit."""

    block: Block
    report: Tn4Frame
    identity: DeviceIdentity
    minutes: int
    dependencies: tuple[Tn4Frame, ...]

    @property
    def bounds_minutes(self) -> tuple[int, int]:
        limits = SNOW_TIMER_MINUTES[self.block]
        return limits.start, limits.stop - 1

    @classmethod
    def from_reports(
        cls,
        block: Block,
        report: Tn4Frame,
        identity: DeviceIdentity | None,
        reports: Mapping[BlockKey, Tn4Frame],
    ) -> Self | None:
        """Resolve from this route only, without I/O or inferring installed sensors."""
        if identity is None or block not in SNOW_TIMER_MINUTES:
            return None
        (field,) = WritableBlock(block).fields
        minutes = settings_for_report(block, report, identity).get(field)
        if minutes is None:
            return None
        app = reports.get((Block.APPLICATION_MODE, None))
        if app is None or not _control_application(report, app):
            return None
        dependencies = [app]
        if block == Block.STORM_TIME:
            storm = reports.get((Block.STORM_SETPOINT, None))
            if (
                storm is None
                or _first_value(report, storm, Block.STORM_SETPOINT) is None
                or not SnowmeltSetpoint.from_frame(storm).has_temperature
            ):
                return None
            dependencies.append(storm)
        return cls(block, report, identity, minutes, tuple(dependencies))


async def edit_snowmelt_timer(
    editor: NativeBlockEditor,
    setting: SnowmeltTimerSetting,
    minutes: int,
    *,
    preview: bool,
) -> NativeWriteResult:
    reports = {
        header.key: frame
        for frame in setting.dependencies
        if (header := frame.message.block_report) is not None
    }
    if (
        SnowmeltTimerSetting.from_reports(
            setting.block,
            setting.report,
            setting.identity,
            reports,
        )
        != setting
    ):
        msg = "invalid or incomplete reviewed snowmelt timer"
        raise ValueError(msg)
    (field,) = WritableBlock(setting.block).fields
    patch = BlockPatch.from_fields(setting.block, {field: minutes})
    target = setting.report.message.source
    for (block, selector), expected in reports.items():
        fresh = (
            await editor.read(Tn4BlockQuery(target, block, selector))
        ).require_report()
        if not fresh.same_block_report(expected):
            msg = "fresh snowmelt configuration does not match the reviewed dependency"
            raise ValueError(msg)
    # The common writer checks fresh block zero and the timer under this port lock.
    return await editor.write(
        Tn4BlockQuery(target, setting.block),
        patch,
        expected_report=setting.report,
        preview=preview,
    )


_PARTICIPATION_MASK = 0x80


def snowmelt_scene_participation(
    report: Tn4Frame,
    identity: DeviceIdentity | None,
    application_report: Tn4Frame | None,
) -> bool | None:
    """Read the 654's stored None/Away setting, never its current scene."""
    if (
        identity is None
        or (identity.product_number, identity.j_number) != SNOWMELT_654_J1226
        or not _control_application(report, application_report)
        or (header := report.message.block_report) is None
        or header.support_mask != _PARTICIPATION_MASK
    ):
        return None
    fields = settings_for_report(WritableBlock.SCENE_SETUP, report, identity)
    raw = fields.get(NativeField.SCENES_ENABLED)
    return bool(raw) if raw in (0, 1) else None


async def edit_snowmelt_scene_participation(
    editor: NativeBlockEditor,
    target: Tn4Address,
    *,
    enabled: bool,
    expected_report: Tn4Frame,
    expected_application_report: Tn4Frame,
    preview: bool,
) -> NativeWriteResult:
    if (
        not isinstance(enabled, bool)
        or snowmelt_scene_participation(
            expected_report,
            editor.expected_identity,
            expected_application_report,
        )
        is None
    ):
        msg = "expected a reviewed 654 None/Away setting and a boolean"
        raise ValueError(msg)
    await editor.identification(target)
    app = (
        await editor.read(Tn4BlockQuery(target, Block.APPLICATION_MODE))
    ).require_report()
    if not app.same_block_report(expected_application_report):
        msg = "fresh snowmelt application does not match the reviewed report"
        raise ValueError(msg)
    query = Tn4BlockQuery(target, WritableBlock.SCENE_SETUP)
    before = (await editor.read(query)).require_report()
    patch = BlockPatch.from_fields(
        query.block_id,
        {NativeField.SCENES_ENABLED: int(enabled)},
    )
    return await editor.write(
        query,
        patch,
        before=before,
        expected_report=expected_report,
        preview=preview,
    )
