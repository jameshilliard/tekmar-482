"""Verified addressed tN4 edits. Link delivery and application state are distinct."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from .devices.identity import DeviceIdentity, check_identity
from .protocol.tn4.message import Tn4BlockQuery, Tn4Message
from .protocol.tn4.payloads.climate import (
    HEATING_SETUP,
    ThermostatConfiguration,
    ThermostatMode,
)
from .protocol.tn4.payloads.codec import require_type
from .protocol.tn4.payloads.schedules import SETUP_BLOCK, SINGLE_WEEK, ScheduleProfile
from .protocol.tn4.payloads.writes import BlockPatch, NativeField

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from .protocol.tn4.message import Tn4Address, Tn4Frame, Tn4Targets
    from .protocol.tn4.payloads.observations import IdentityBlock
    from .raw import NativeBlockBatch, TxResult


class NativeWriteStatus(StrEnum):
    PREVIEW = "preview"
    UNCHANGED = "unchanged"
    CONFIRMED = "confirmed"
    DIFFERENT = "different"
    UNCONFIRMED = "unconfirmed"
    LINK_FAILED = "link_failed"
    BASELINE_CHANGED = "baseline_changed"
    TARGET_MOVED = "target_moved"
    NOT_SENT = "not_sent"


@dataclass(frozen=True, slots=True)
class NativeWriteResult:
    status: NativeWriteStatus
    before: Tn4Frame
    proposed: Tn4Message
    tx_result: TxResult | None = None
    readback: NativeBlockBatch | None = None
    guard_result: TxResult | None = None


@dataclass(frozen=True, slots=True)
class BlockDelivery:
    tx: TxResult | None
    guard: TxResult | None = None
    rejection: NativeWriteStatus | None = None


@dataclass(frozen=True, slots=True)
class NativeBlockEditor:
    """Callbacks borrowed only while the dispatcher owns the physical port."""

    source: Tn4Address
    read: Callable[[Tn4BlockQuery], Awaitable[NativeBlockBatch]]
    update: Callable[
        [Tn4BlockQuery, Tn4Frame, Tn4Message],
        Awaitable[BlockDelivery],
    ]
    timeout: float
    expected_identity: DeviceIdentity | None = None

    async def identification(
        self,
        target: Tn4Address | Tn4Targets,
    ) -> IdentityBlock:
        report = (await self.read(Tn4BlockQuery(target, 0))).require_report()
        block = report.message.identity_block
        check_identity(self.expected_identity, block)
        if block is None:
            msg = "device did not supply a usable identification block"
            raise ValueError(msg)
        return block

    async def write_mode(
        self,
        target: Tn4Address,
        mode: ThermostatMode,
        *,
        preview: bool,
        expected_report: Tn4Frame | None = None,
    ) -> NativeWriteResult:
        require_type(mode, ThermostatMode)
        identity = DeviceIdentity.from_report(await self.identification(target))
        product = identity.product if identity else None
        if identity is None or product is None or product.family != "thermostat":
            msg = "mode adjustment requires an identified thermostat"
            raise ValueError(msg)
        blocks = {}
        for b in mode.setup_dependencies(product):
            batch = await self.read(Tn4BlockQuery(target, b))
            if batch.tx_result is None:
                msg = "no terminal result for thermostat setup read"
                raise TimeoutError(msg)
            if batch.reports and batch.tx_result.completed_frame:
                blocks[b] = batch.reports[0].decoded
        query = Tn4BlockQuery(target, HEATING_SETUP)
        before = (await self.read(query)).require_report()
        blocks[HEATING_SETUP] = before.decoded
        config = ThermostatConfiguration.from_blocks(product, identity.z_number, blocks)
        if config.offers(mode) is not True:
            msg = f"{product.model}: {mode.name.lower()} mode not confirmed available"
            raise ValueError(msg)
        patch = BlockPatch.from_fields(
            HEATING_SETUP,
            {NativeField.MODE_SETTING: mode.value},
        )
        return await self.write(
            query,
            patch,
            preview=preview,
            before=before,
            expected_report=expected_report,
        )

    async def write(
        self,
        query: Tn4BlockQuery,
        patch: BlockPatch,
        *,
        preview: bool,
        profile: ScheduleProfile | None = None,
        before: Tn4Frame | None = None,
        expected_report: Tn4Frame | None = None,
    ) -> NativeWriteResult:
        is_schedule = query.block_id in SINGLE_WEEK or query.block_id == SETUP_BLOCK
        if is_schedule:
            if profile is None:
                fields = await self.identification(query.target)
                profile = ScheduleProfile.from_identification(fields)
            patch = patch.for_schedule(profile)
        elif before is None and self.expected_identity is not None:
            # Typed edits identified the target before reading its settings.
            await self.identification(query.target)
        if before is None:
            before = (await self.read(query)).require_report()
        if expected_report is not None and (
            expected_report.port != before.port
            or expected_report.message_id != before.message_id
            or expected_report.message.source != before.message.source
            or expected_report.message.payload != before.message.payload
        ):
            msg = (
                "fresh block does not match the selected report; review the new values"
            )
            raise ValueError(msg)
        return await _write_verified_block(
            patch,
            before,
            source=self.source,
            read=lambda: self.read(query),
            send=lambda message: self.update(query, before, message),
            timeout=self.timeout,
            preview=preview,
        )


async def _write_verified_block(
    patch: BlockPatch,
    before: Tn4Frame,
    *,
    source: Tn4Address,
    read: Callable[[], Awaitable[NativeBlockBatch]],
    send: Callable[[Tn4Message], Awaitable[BlockDelivery]],
    timeout: float,
    preview: bool,
) -> NativeWriteResult:
    payload = before.message.payload
    body = patch.apply(payload[2], payload[3:])
    proposed = Tn4Message.update_block(
        patch.block,
        body,
        source=source,
        target=before.message.source,
    )
    if patch.matches(payload[2], payload[3:]) is True:
        return NativeWriteResult(NativeWriteStatus.UNCHANGED, before, proposed)
    if preview:
        return NativeWriteResult(NativeWriteStatus.PREVIEW, before, proposed)

    try:
        async with asyncio.timeout(timeout):
            delivery = await send(proposed)
    except TimeoutError:
        # A missing UART admission or terminal cannot prove non-delivery.
        return NativeWriteResult(NativeWriteStatus.UNCONFIRMED, before, proposed)
    result = delivery.tx
    if result is None:
        return NativeWriteResult(
            delivery.rejection or NativeWriteStatus.NOT_SENT,
            before,
            proposed,
            guard_result=delivery.guard,
        )
    if not result.may_have_reached_peer:
        return NativeWriteResult(
            NativeWriteStatus.LINK_FAILED,
            before,
            proposed,
            result,
            guard_result=delivery.guard,
        )

    # Start a separate addressed read after TX. An unsolicited update or link
    # ACK seen during the send does not verify the destination's current value.
    try:
        batch = await read()
    except TimeoutError:
        return NativeWriteResult(
            NativeWriteStatus.UNCONFIRMED,
            before,
            proposed,
            result,
            guard_result=delivery.guard,
        )
    matches = None
    if batch.reports and batch.tx_result and batch.tx_result.completed_frame:
        payload = batch.reports[0].message.payload
        matches = patch.matches(payload[2], payload[3:])
    match matches:
        case True:
            status = NativeWriteStatus.CONFIRMED
        case False:
            status = NativeWriteStatus.DIFFERENT
        case None:
            status = NativeWriteStatus.UNCONFIRMED
    return NativeWriteResult(status, before, proposed, result, batch, delivery.guard)
