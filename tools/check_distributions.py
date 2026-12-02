"""Check the shipped flash image and reject firmware sources in distributions."""

import argparse
import tarfile
from pathlib import Path, PurePosixPath

from tools.bundle_firmware import PACKAGED_TARGETS, ROOT, SOURCE


def check(paths: list[str]) -> None:
    allowed = {"_images", *(f"{s}.bin" for s in PACKAGED_TARGETS)}
    for name in paths:
        path = PurePosixPath(name)
        if (
            "firmware" in path.parts
            or ("_images" in path.parts and path.name not in allowed)
            or (path.suffix == ".bin" and path.parent.name != "_images")
            or path.suffix in {".rs", ".hex", ".elf", ".S"}
            or path.name in {"Cargo.lock", "Cargo.toml", ".gitmodules", "link.x"}
        ):
            msg = f"unexpected firmware source or build product: {name}"
            raise ValueError(msg)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    directory = parser.parse_args().directory
    (sdist,) = directory.glob("*.tar.gz")
    if any(directory.glob("*.whl")):
        msg = "publish only the sdist, not a standalone wheel"
        raise ValueError(msg)
    with tarfile.open(sdist) as source:
        paths = source.getnames()
        name = f"{sdist.name.removesuffix('.tar.gz')}/LICENSE"
        license_file = source.extractfile(name) if name in paths else None
        expected_license = (ROOT / "LICENSE").read_bytes()
        if license_file is None or license_file.read() != expected_license:
            msg = "source distribution must include the repository LICENSE"
            raise ValueError(msg)
        check(paths)
        for slug in PACKAGED_TARGETS:
            (binary,) = (
                p for p in paths if p.endswith(f"/tekmar_tn4/_images/{slug}.bin")
            )
            stream = source.extractfile(binary)
            expected = SOURCE / "target/images" / f"{slug}.bin"
            if stream is None or stream.read() != expected.read_bytes():
                msg = f"distribution firmware differs from the tested {slug} image"
                raise ValueError(msg)


if __name__ == "__main__":
    main()
