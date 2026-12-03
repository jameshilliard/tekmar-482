"""Async Python client for the tekmar tN4 gateway."""

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ._api import *  # noqa: F403 - the typed facade defines its explicit __all__.
    from ._api import __all__ as __all__
else:

    def __getattr__(name: str) -> object:
        # Importing a wire codec must not initialize device services or the installer.
        if not name.startswith("_") or name == "__all__":
            api = import_module("._api", __name__)
            if name == "__all__" or name in api.__all__:
                exports = {key: getattr(api, key) for key in api.__all__}
                globals().update(exports, __all__=api.__all__)
                return globals()[name]
        msg = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(msg)

    def __dir__() -> list[str]:
        return sorted(set(globals()).union(import_module("._api", __name__).__all__))
