"""Source-local plant outputs and hydronic demand; commands are not measurements."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from .protocol.tn4.payloads.observations import ReportObservation
from .protocol.tn4.payloads.plant import (
    MIXING_PRESENT,
    MIXING_REPORT,
    PLANT_OUTPUT,
    MixingPresent,
    MixingReport,
    PlantOutput,
)
from .protocol.tn4.payloads.water import (
    BOILER_MAXIMUM,
    GENERAL_DEMAND,
    RELAY_HEARTBEAT,
    STAGE_DEMAND,
    WATER_CYCLE,
    BoilerMaximum,
    GeneralDemand,
    RelayHeartbeat,
    StageDemand,
    WaterCycle,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from .protocol.tn4.message import Tn4Frame
    from .protocol.tn4.payloads.observations import ReportValue

PLANT_REPORTS = frozenset(
    (
        MIXING_PRESENT,
        MIXING_REPORT,
        PLANT_OUTPUT,
        STAGE_DEMAND,
        GENERAL_DEMAND,
        BOILER_MAXIMUM,
        WATER_CYCLE,
        RELAY_HEARTBEAT,
    ),
)


@dataclass(frozen=True, slots=True)
class WaterSample[T: ReportValue]:
    timestamp_ms: int = field(compare=False)
    value: T
    extension: bytes


def read_sample[T: ReportValue](
    frame: Tn4Frame,
    kind: type[T],
) -> WaterSample[T]:
    observed = frame.message.observation
    if not isinstance(observed, ReportObservation) or not isinstance(
        observed.value,
        kind,
    ):
        msg = f"expected a complete {kind.__name__} report"
        raise TypeError(msg)
    return WaterSample(frame.timestamp_ms, observed.value, observed.extension)


def _store[T: ReportValue, K: (int, tuple[int, int])](
    samples: tuple[WaterSample[T], ...],
    new: WaterSample[T],
    key: Callable[[T], K],
) -> tuple[WaterSample[T], ...]:
    latest = {key(s.value): s for s in samples}
    latest[key(new.value)] = new
    return tuple(latest[k] for k in sorted(latest))


@dataclass(frozen=True, slots=True)
class PlantEquipment:
    outputs: tuple[WaterSample[PlantOutput], ...] = ()
    mixing_present: WaterSample[MixingPresent] | None = None
    mixing_report: WaterSample[MixingReport] | None = None
    stage_demands: tuple[WaterSample[StageDemand], ...] = ()
    general_demands: tuple[WaterSample[GeneralDemand], ...] = ()
    relay_heartbeats: tuple[WaterSample[RelayHeartbeat], ...] = ()
    boiler_maximum: WaterSample[BoilerMaximum] | None = None
    cycle: WaterSample[WaterCycle] | None = None

    def observe(self, frame: Tn4Frame) -> PlantEquipment:
        mid = frame.message_id
        if mid == PLANT_OUTPUT:
            output = read_sample(frame, PlantOutput)
            return replace(self, outputs=_store(self.outputs, output, lambda v: v.key))
        if mid == MIXING_PRESENT:
            setup = read_sample(frame, MixingPresent)
            prior = self.mixing_present
            changed = (
                prior is not None
                and prior.value.actuator_type != setup.value.actuator_type
            )
            return replace(
                self,
                mixing_present=setup,
                mixing_report=None if changed else self.mixing_report,
            )
        if mid == MIXING_REPORT:
            return replace(self, mixing_report=read_sample(frame, MixingReport))
        if mid == STAGE_DEMAND:
            demand = read_sample(frame, StageDemand)
            return replace(
                self,
                stage_demands=_store(
                    self.stage_demands,
                    demand,
                    lambda d: (d.subnet, d.stage),
                ),
            )
        if mid == GENERAL_DEMAND:
            general = read_sample(frame, GeneralDemand)
            return replace(
                self,
                general_demands=_store(
                    self.general_demands,
                    general,
                    lambda g: g.subnet,
                ),
            )
        if mid == RELAY_HEARTBEAT:
            pulse = read_sample(frame, RelayHeartbeat)
            return replace(
                self,
                relay_heartbeats=_store(
                    self.relay_heartbeats,
                    pulse,
                    lambda h: h.subnet,
                ),
            )
        if mid == BOILER_MAXIMUM:
            return replace(
                self,
                boiler_maximum=read_sample(frame, BoilerMaximum),
            )
        if mid == WATER_CYCLE:
            return replace(
                self,
                cycle=read_sample(frame, WaterCycle),
            )
        msg = "not a reported plant measurement or capability"
        raise ValueError(msg)
