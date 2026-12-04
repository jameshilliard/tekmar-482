"""Addressed device controls built on an exclusive Raw edit session."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Protocol

from .native_schedule import edit_schedule_time
from .native_schedule_setup import edit_schedule_setup
from .native_setpoint import edit_setpoint_target
from .native_snow_control import apply_snowmelt_group, edit_snowmelt_setpoint
from .native_target_edit import edit_thermostat_target
from .protocol.tn4.payloads.writes import BlockPatch

if TYPE_CHECKING:
    from collections.abc import Mapping
    from contextlib import AbstractAsyncContextManager

    from .devices.identity import DeviceIdentity
    from .native_schedule import ScheduleChange, ScheduleConfiguration, ScheduleTarget
    from .native_schedule_setup import ScheduleSetupChange, ScheduleSetupResult
    from .native_setpoint import SetpointTargetChange
    from .native_snow_control import SnowmeltGroupResult, SnowmeltOperation
    from .native_status import NativeStatusBatch
    from .native_target_edit import ThermostatTargetChange
    from .native_write import NativeBlockEditor, NativeWriteResult
    from .protocol.tn4.message import (
        Tn4Address,
        Tn4BlockQuery,
        Tn4Frame,
        Tn4Message,
        Tn4Targets,
    )
    from .protocol.tn4.payloads.climate import ThermostatMode
    from .protocol.tn4.payloads.layouts import SnowmeltBlock
    from .protocol.tn4.payloads.schedules import ScheduleBinding
    from .protocol.tn4.payloads.snowmelt import SnowmeltApplication
    from .protocol.tn4.payloads.writes import NativeField
    from .protocol.tn4.queries import NativeStatusQuery
    from .raw import TxResult


class DeviceOperations(Protocol):
    """Typed device commands on an extended Raw session."""

    async def write_block(
        self,
        port: int,
        query: Tn4BlockQuery,
        changes: Mapping[NativeField, int],
        *,
        source: Tn4Address,
        expected_identity: DeviceIdentity | None = None,
        timeout: float = 20,
        preview: bool = False,
    ) -> NativeWriteResult: ...
    async def write_thermostat_mode(
        self,
        port: int,
        target: Tn4Address,
        mode: ThermostatMode,
        *,
        source: Tn4Address,
        expected_identity: DeviceIdentity | None = None,
        expected_report: Tn4Frame | None = None,
        timeout: float = 20,
        preview: bool = False,
    ) -> NativeWriteResult: ...
    async def write_thermostat_target(
        self,
        port: int,
        target: Tn4Address,
        change: ThermostatTargetChange,
        *,
        source: Tn4Address,
        expected_identity: DeviceIdentity | None = None,
        expected_report: Tn4Frame | None = None,
        timeout: float = 20,
        preview: bool = True,
    ) -> NativeWriteResult: ...
    async def write_snowmelt_setpoint(
        self,
        port: int,
        target: Tn4Address,
        block: SnowmeltBlock,
        celsius: float | None,
        *,
        source: Tn4Address,
        expected_identity: DeviceIdentity | None = None,
        expected_application: SnowmeltApplication | None = None,
        timeout: float = 20,
        preview: bool = True,
    ) -> NativeWriteResult: ...
    async def write_setpoint_target(
        self,
        port: int,
        target: Tn4Address,
        change: SetpointTargetChange,
        *,
        source: Tn4Address,
        expected_identity: DeviceIdentity | None = None,
        timeout: float = 20,
        preview: bool = True,
    ) -> NativeWriteResult: ...
    async def set_snowmelt_group(
        self,
        port: int,
        target: Tn4Address,
        operation: SnowmeltOperation,
        *,
        enabled: bool,
        source: Tn4Address,
        expected_identity: DeviceIdentity | None = None,
        expected_group: int | None = None,
        expected_zone: int | None = None,
        timeout: float = 20,
        preview: bool = True,
    ) -> SnowmeltGroupResult: ...
    async def write_schedule_time(
        self,
        port: int,
        target: ScheduleTarget,
        change: ScheduleChange,
        *,
        source: Tn4Address,
        expected_identity: DeviceIdentity | None = None,
        timeout: float = 20,
        preview: bool = False,
    ) -> NativeWriteResult: ...
    async def configure_schedule(
        self,
        port: int,
        target: ScheduleTarget,
        change: ScheduleSetupChange,
        *,
        source: Tn4Address,
        expected_binding: ScheduleBinding | None = None,
        expected_config: ScheduleConfiguration | None = None,
        expected_identity: DeviceIdentity | None = None,
        timeout: float = 20,
        preview: bool = True,
    ) -> ScheduleSetupResult: ...


class RawDeviceOperations(ABC):
    @abstractmethod
    def _editor(
        self,
        port: int,
        target: Tn4Address | Tn4Targets,
        source: Tn4Address,
        timeout: float,
        *,
        expected_identity: DeviceIdentity | None,
    ) -> AbstractAsyncContextManager[NativeBlockEditor]: ...

    @abstractmethod
    async def _send(self, port: int, body: bytes | Tn4Message) -> TxResult: ...

    @abstractmethod
    async def _collect_status(
        self,
        port: int,
        query: NativeStatusQuery,
        source: Tn4Address,
        peer: Tn4Address | None,
        timeout: float,
    ) -> NativeStatusBatch: ...

    async def write_block(
        self,
        port: int,
        query: Tn4BlockQuery,
        changes: Mapping[NativeField, int],
        *,
        source: Tn4Address,
        expected_identity: DeviceIdentity | None = None,
        timeout: float = 20,
        preview: bool = False,
    ) -> NativeWriteResult:
        """Read, optionally update once, then verify. The timeout is per exchange."""
        patch = BlockPatch.from_fields(query.block_id, changes)
        async with self._editor(
            port,
            query.target,
            source,
            timeout,
            expected_identity=expected_identity,
        ) as editor:
            return await editor.write(query, patch, preview=preview)

    async def write_thermostat_mode(
        self,
        port: int,
        target: Tn4Address,
        mode: ThermostatMode,
        *,
        source: Tn4Address,
        expected_identity: DeviceIdentity | None = None,
        expected_report: Tn4Frame | None = None,
        timeout: float = 20,
        preview: bool = False,
    ) -> NativeWriteResult:
        async with self._editor(
            port,
            target,
            source,
            timeout,
            expected_identity=expected_identity,
        ) as editor:
            return await editor.write_mode(
                target,
                mode,
                preview=preview,
                expected_report=expected_report,
            )

    async def write_thermostat_target(
        self,
        port: int,
        target: Tn4Address,
        change: ThermostatTargetChange,
        *,
        source: Tn4Address,
        expected_identity: DeviceIdentity | None = None,
        expected_report: Tn4Frame | None = None,
        timeout: float = 20,
        preview: bool = True,
    ) -> NativeWriteResult:
        async with self._editor(
            port,
            target,
            source,
            timeout,
            expected_identity=expected_identity,
        ) as editor:
            return await edit_thermostat_target(
                editor,
                target,
                change,
                preview=preview,
                expected_report=expected_report,
            )

    async def write_snowmelt_setpoint(
        self,
        port: int,
        target: Tn4Address,
        block: SnowmeltBlock,
        celsius: float | None,
        *,
        source: Tn4Address,
        expected_identity: DeviceIdentity | None = None,
        expected_application: SnowmeltApplication | None = None,
        timeout: float = 20,
        preview: bool = True,
    ) -> NativeWriteResult:
        """Preview or verify a stored slab target without enabling a group."""
        async with self._editor(
            port,
            target,
            source,
            timeout,
            expected_identity=expected_identity,
        ) as editor:
            return await edit_snowmelt_setpoint(
                editor,
                target,
                block,
                celsius,
                expected_application=expected_application,
                preview=preview,
            )

    async def write_setpoint_target(
        self,
        port: int,
        target: Tn4Address,
        change: SetpointTargetChange,
        *,
        source: Tn4Address,
        expected_identity: DeviceIdentity | None = None,
        timeout: float = 20,
        preview: bool = True,
    ) -> NativeWriteResult:
        """Preview or verify one stored target on the specified 161/162 application."""
        async with self._editor(
            port,
            target,
            source,
            timeout,
            expected_identity=expected_identity,
        ) as editor:
            return await edit_setpoint_target(editor, target, change, preview=preview)

    async def set_snowmelt_group(
        self,
        port: int,
        target: Tn4Address,
        operation: SnowmeltOperation,
        *,
        enabled: bool,
        source: Tn4Address,
        expected_identity: DeviceIdentity | None = None,
        expected_group: int | None = None,
        expected_zone: int | None = None,
        timeout: float = 20,
        preview: bool = True,
    ) -> SnowmeltGroupResult:
        """Read the binding, optionally broadcast once, then query the selected zone."""
        async with self._editor(
            port,
            target,
            source,
            timeout,
            expected_identity=expected_identity,
        ) as editor:
            return await apply_snowmelt_group(
                editor,
                lambda msg: self._send(port, msg),
                lambda query: self._collect_status(
                    port,
                    query,
                    source,
                    target,
                    timeout,
                ),
                target,
                operation,
                enabled=enabled,
                expected_group=expected_group,
                expected_zone=expected_zone,
                preview=preview,
            )

    async def write_schedule_time(
        self,
        port: int,
        target: ScheduleTarget,
        change: ScheduleChange,
        *,
        source: Tn4Address,
        expected_identity: DeviceIdentity | None = None,
        timeout: float = 20,
        preview: bool = False,
    ) -> NativeWriteResult:
        """Verify ownership and grouping before updating one display event."""
        async with self._editor(
            port,
            target.address,
            source,
            timeout,
            expected_identity=expected_identity,
        ) as editor:
            return await edit_schedule_time(editor, target, change, preview=preview)

    async def configure_schedule(
        self,
        port: int,
        target: ScheduleTarget,
        change: ScheduleSetupChange,
        *,
        source: Tn4Address,
        expected_binding: ScheduleBinding | None = None,
        expected_config: ScheduleConfiguration | None = None,
        expected_identity: DeviceIdentity | None = None,
        timeout: float = 20,
        preview: bool = True,
    ) -> ScheduleSetupResult:
        """Prepare or apply a weekly schedule using addressed Raw transactions."""
        async with self._editor(
            port,
            target.address,
            source,
            timeout,
            expected_identity=expected_identity,
        ) as editor:
            return await edit_schedule_setup(
                editor,
                target,
                change,
                expected_binding=expected_binding,
                expected_config=expected_config,
                preview=preview,
            )
