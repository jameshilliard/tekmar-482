"""Device identity assembled from supported bytes of tN4 block zero."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from tekmar_tn4.protocol.tn4.payloads.codec import require_type
from tekmar_tn4.protocol.tn4.payloads.products import (
    NativeProduct,
    corrected_identification,
    identify_product,
)

if TYPE_CHECKING:
    from tekmar_tn4.protocol.tn4.payloads.observations import IdentityBlock

_REVISION_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _software_version(j_number: int | None, revision: int | None) -> str | None:
    if j_number is None or j_number <= 0 or revision is None:
        return None
    if revision not in range(len(_REVISION_LETTERS)):
        return None
    return f"J{j_number}{_REVISION_LETTERS[revision]}"


@dataclass(frozen=True, slots=True)
class DeviceIdentity:
    """Supported fields from block zero, not a device-unique serial number."""

    product_number: int
    j_number: int | None
    z_number: int | None
    max_tn4_version: int | None

    @property
    def product(self) -> NativeProduct | None:
        return identify_product(self.product_number, self.j_number)

    @property
    def software_version(self) -> str | None:
        """Human-readable J/revision label, when both identity fields are known."""
        _, j_number = corrected_identification(self.product_number, self.j_number)
        return _software_version(j_number, self.z_number)

    @classmethod
    def from_report(
        cls,
        report: IdentityBlock | None,
        previous: DeviceIdentity | None = None,
    ) -> DeviceIdentity | None:
        """Merge fields; a changed revision alone cannot identify a replacement."""
        if report is None:
            return previous
        j_number = report.j_number
        if j_number == 0:
            return previous  # A corrupt block cannot establish or replace identity.
        number = report.product_number
        if number is None:
            if previous is None:
                return None
            product_number = previous.product_number
        else:
            product_number = number
        current = cls(
            product_number,
            j_number,
            report.z_number,
            report.max_tn4_version,
        )
        if previous is not None:
            merged = current.merge(previous)
            if merged is not None or number is None:
                return merged
        return current

    def _consistent_with(self, previous: DeviceIdentity) -> bool:
        return self.product_number == previous.product_number and all(
            a is None or b is None or a == b
            for a, b in (
                (self.j_number, previous.j_number),
                (self.z_number, previous.z_number),
                (self.max_tn4_version, previous.max_tn4_version),
            )
        )

    def merge(self, previous: DeviceIdentity) -> DeviceIdentity | None:
        """Combine compatible observations without inventing an identity on conflict."""
        if not self._consistent_with(previous):
            return None
        return DeviceIdentity(
            self.product_number,
            previous.j_number if self.j_number is None else self.j_number,
            previous.z_number if self.z_number is None else self.z_number,
            previous.max_tn4_version
            if self.max_tn4_version is None
            else self.max_tn4_version,
        )


class DeviceIdentityMismatchError(ValueError):
    """A fresh identity did not confirm the device selected for an edit."""

    def __init__(
        self,
        expected: DeviceIdentity,
        observed: DeviceIdentity | None,
    ) -> None:
        super().__init__("fresh tN4 identity does not confirm the selected device")
        self.expected = expected
        self.observed = observed


def check_identity(
    expected: DeviceIdentity | None,
    report: IdentityBlock | None,
) -> None:
    if expected is None:
        return
    require_type(expected, DeviceIdentity)
    observed = DeviceIdentity.from_report(report)
    if observed is None or observed.merge(expected) != observed:
        raise DeviceIdentityMismatchError(expected, observed)
