"""Project native receive paths into logical addresses within a known network."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from tekmar_tn4.protocol.tn4.message import Tn4Address

    from .identity import DeviceIdentity
    from .state import Tn4Path


@dataclass(frozen=True, slots=True)
class NativeDeviceRoutes:
    """Observed paths to one address, not a device-unique hardware identifier."""

    address: Tn4Address
    paths: tuple[Tn4Path, ...]
    claiming_ports: tuple[int, ...]
    preferred: Tn4Path | None
    identity_conflict: bool


def _conflict(identities: Iterable[DeviceIdentity | None]) -> bool:
    combined = None
    for identity in identities:
        if identity is None:
            continue
        combined = identity if combined is None else identity.merge(combined)
        if combined is None:
            return True
    return False


def _preferred_port(
    claims: Mapping[int, tuple[int, ...]],
    subnet: int,
    claimed: tuple[int, ...],
) -> int | None:
    if len(claimed) == 1 and claims[claimed[0]] == (subnet,):
        return claimed[0]
    if not claimed and len(claims) == 1:
        port, announcements = next(iter(claims.items()))
        if not announcements:
            return port  # A caller explicitly scoped a direct line with no master.
    return None


def device_routes(
    observed: Iterable[tuple[Tn4Path, DeviceIdentity | None]],
    claims: Mapping[int, tuple[int, ...]],
) -> tuple[NativeDeviceRoutes, ...]:
    grouped: defaultdict[Tn4Address, dict[Tn4Path, DeviceIdentity | None]] = (
        defaultdict(dict)
    )
    for path, identity in observed:
        if path.port in claims and path.node:
            grouped[path.address][path] = identity
    result = []
    for address in sorted(grouped, key=lambda addr: (addr.subnet, addr.node)):
        identities = grouped[address]
        if not any(identities.values()):
            continue
        claiming = tuple(
            sorted(
                port for port, subnets in claims.items() if address.subnet in subnets
            ),
        )
        conflicting = _conflict(identities.values())
        port = (
            None if conflicting else _preferred_port(claims, address.subnet, claiming)
        )
        paths = tuple(sorted(identities))
        primary = next(
            (p for p in paths if p.port == port and identities[p] is not None),
            None,
        )
        result.append(
            NativeDeviceRoutes(address, paths, claiming, primary, conflicting),
        )
    return tuple(result)
