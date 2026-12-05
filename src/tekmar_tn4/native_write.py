"""Verified addressed tN4 edits. Link delivery and application state are distinct."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from .constants import TN4_PORTS
from .devices.identity import DeviceIdentity, check_identity
from .protocol.tn4.message import Tn4BlockQuery, Tn4Message
from .protocol.tn4.payloads.climate import (
    HEATING_SETUP,
    ThermostatConfiguration,
    ThermostatMode,
)
from .protocol.tn4.payloads.codec import require_type
from .protocol.tn4.payloads.layouts import MenuAccess
from .protocol.tn4.payloads.schedules import SETUP_BLOCK, SINGLE_WEEK, ScheduleProfile
from .protocol.tn4.payloads.writes import (
    SNOW_TIMER_MINUTES,
    BlockPatch,
    NativeField,
    WritableBlock,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from .protocol.tn4.message import Tn4Address, Tn4Frame, Tn4Targets
    from .protocol.tn4.payloads.observations import IdentityBlock
    from .raw import NativeBlockBatch, TxResult


# A shared family, model-only lookup or matching J alone is not sufficient.
SNOWMELT_654_J1226 = (105801, 1226)
_WRITER_IDENTITIES = {
    **dict.fromkeys(SNOW_TIMER_MINUTES, frozenset({SNOWMELT_654_J1226})),
    WritableBlock.PREFERENCES: frozenset(
        {
            (103301, 1191),
            (103301, 1206),
            (104103, 1191),
            (104103, 1206),  # 402
            (102304, 1182),  # 530
            (107201, 1234),  # 532
            (99202, 1128),  # 545
            (105102, 1222),
            (105102, 1336),  # 553
            SNOWMELT_654_J1226,
        },
    ),
}


def _writer_identified(block: int, identity: DeviceIdentity | None) -> bool:
    pairs = _WRITER_IDENTITIES.get(block)
    return pairs is None or (
        identity is not None
        and identity.j_number is not None
        and (identity.product_number, identity.j_number) in pairs
    )


def _units_access(identity: DeviceIdentity, report: Tn4Frame) -> bool:
    slots = report.message.block_slots
    if slots is None or identity.product is None:
        return False
    access = slots.value(0, 1)
    if access is None:
        return True  # An unsupported access byte is padding, not a lock state.
    if identity.product.model == "532":
        return access in MenuAccess  # Software units at either lock position.
    return access in (MenuAccess.USER, MenuAccess.INSTALLER) or (
        identity.product.model == "545" and access == MenuAccess.ADVANCED
    )


def settings_for_report(
    block: int,
    report: Tn4Frame,
    identity: DeviceIdentity | None,
) -> dict[NativeField, int]:
    """Read supported writer fields in wire units; never authorizes a UI operation.

    Supply identity from the same physical route. A missing identity, unusable
    peer report or layout that cannot preserve siblings gives no settings.
    Model, application, ownership and target limits still apply to semantic edits.
    """
    slots = report.message.block_slots
    if (
        identity is None
        or identity.product is None
        or block not in WritableBlock
        or report.port not in TN4_PORTS
        or not report.node & 31
        or not report.usable_for_state
        or slots is None
        or slots.header.block_id != block
        or not slots.header.identifiable
        or not _writer_identified(block, identity)
        or (block == WritableBlock.PREFERENCES and not _units_access(identity, report))
    ):
        return {}
    profile = ScheduleProfile(identity.product, identity.z_number)
    try:
        return WritableBlock(block).reported_values(
            slots.header.support_mask,
            report.message.payload[3:],
            profile,
        )
    except ValueError:
        return {}  # Incomplete positional image or unresolved calendar order.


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
        identity = None
        if is_schedule:
            if profile is None:
                fields = await self.identification(query.target)
                profile = ScheduleProfile.from_identification(fields)
            patch = patch.for_schedule(profile)
        elif patch.block in _WRITER_IDENTITIES:
            identity = DeviceIdentity.from_report(
                await self.identification(query.target),
            )
            if not _writer_identified(patch.block, identity):
                msg = f"{patch.block.name} requires a confirmed product and J number"
                raise ValueError(msg)
        elif before is None and self.expected_identity is not None:
            # Typed edits identified the target before reading its settings.
            await self.identification(query.target)
        if before is None:
            before = (await self.read(query)).require_report()
        if patch.block is WritableBlock.PREFERENCES and (
            identity is None or not _units_access(identity, before)
        ):
            msg = "reported menu access does not allow display temperature units"
            raise ValueError(msg)
        if expected_report is not None and not before.same_block_report(
            expected_report,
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
