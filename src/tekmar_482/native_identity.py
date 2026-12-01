"""Native identification from supported bytes of block zero."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ._native_payloads.products import (
    NativeProduct,
    corrected_identification,
    identify_product,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

_REVISION_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _software_version(j_number: int | None, revision: int | None) -> str | None:
    if j_number is None or j_number <= 0 or revision is None:
        return None
    if revision not in range(len(_REVISION_LETTERS)):
        return None
    return f"J{j_number}{_REVISION_LETTERS[revision]}"


def _number(fields: Mapping[str, object], name: str) -> int | None:
    value = fields.get(name)
    return value if isinstance(value, int) else None


@dataclass(frozen=True, slots=True)
class NativeIdentity:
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
        fields: Mapping[str, object],
        previous: NativeIdentity | None = None,
    ) -> NativeIdentity | None:
        """Merge fields; a changed revision alone cannot identify a replacement."""
        j_number = _number(fields, "j_number")
        if j_number == 0:
            return previous  # A corrupt block cannot establish or replace identity.
        number = _number(fields, "product_number")
        if number is None:
            if previous is None:
                return None
            product_number = previous.product_number
        else:
            product_number = number
        current = cls(
            product_number,
            j_number,
            _number(fields, "z_number"),
            _number(fields, "max_tn4_version"),
        )
        if previous is not None:
            merged = current.merge(previous)
            if merged is not None or number is None:
                return merged
        return current

    def _consistent_with(self, previous: NativeIdentity) -> bool:
        return self.product_number == previous.product_number and all(
            a is None or b is None or a == b
            for a, b in (
                (self.j_number, previous.j_number),
                (self.z_number, previous.z_number),
                (self.max_tn4_version, previous.max_tn4_version),
            )
        )

    def merge(self, previous: NativeIdentity) -> NativeIdentity | None:
        """Combine compatible observations without inventing an identity on conflict."""
        if not self._consistent_with(previous):
            return None
        return NativeIdentity(
            self.product_number,
            previous.j_number if self.j_number is None else self.j_number,
            previous.z_number if self.z_number is None else self.z_number,
            previous.max_tn4_version
            if self.max_tn4_version is None
            else self.max_tn4_version,
        )


class NativeIdentityMismatchError(ValueError):
    """A fresh identity did not confirm the device selected for an edit."""

    def __init__(
        self,
        expected: NativeIdentity,
        observed: NativeIdentity | None,
    ) -> None:
        super().__init__("fresh tN4 identity does not confirm the selected device")
        self.expected = expected
        self.observed = observed


def check_identity(
    expected: object,
    fields: Mapping[str, object],
) -> None:
    if expected is None:
        return
    if not isinstance(expected, NativeIdentity):
        msg = "expected a NativeIdentity from the selected device"
        raise TypeError(msg)
    observed = NativeIdentity.from_report(fields)
    if observed is None or observed.merge(expected) != observed:
        raise NativeIdentityMismatchError(expected, observed)
