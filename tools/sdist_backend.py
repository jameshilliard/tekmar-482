"""Delegate to uv_build; stage the embedded image only for source releases."""

from __future__ import annotations

from contextlib import ExitStack
from importlib import import_module
from shutil import copyfileobj
from typing import TYPE_CHECKING

from .bundle_firmware import (
    PACKAGE,
    PACKAGED_TARGETS,
    ROOT,
    build_images,
    verify_images,
)

if TYPE_CHECKING:
    from collections.abc import Mapping


def __getattr__(name: str) -> object:
    return getattr(import_module("uv_build"), name)


def build_sdist(
    sdist_directory: str,
    config_settings: Mapping[str, object] | None = None,
) -> str:
    directory = PACKAGE / "_images"
    backend = import_module("uv_build")
    if not (ROOT / ".git").exists():
        # Repacking an extracted sdist must not require a submodule or Rust.
        if {p.name for p in directory.iterdir()} != {
            f"{s}.bin" for s in PACKAGED_TARGETS
        }:
            msg = "incomplete or unexpected packaged firmware images"
            raise RuntimeError(msg)
        verify_images({s: directory / f"{s}.bin" for s in PACKAGED_TARGETS})
        filename = backend.build_sdist(sdist_directory, config_settings)
    else:
        images = build_images()
        directory.mkdir(exist_ok=True)
        if any(directory.iterdir()):
            msg = "firmware staging directory is not empty"
            raise RuntimeError(msg)
        with ExitStack() as cleanup:
            for name, image in images.items():
                target = directory / f"{name}.bin"
                with image.open("rb") as source, target.open("xb") as dest:
                    cleanup.callback(target.unlink)
                    copyfileobj(source, dest)
            filename = backend.build_sdist(sdist_directory, config_settings)
    if not isinstance(filename, str):
        msg = "uv_build did not return an sdist filename"
        raise TypeError(msg)
    return filename
