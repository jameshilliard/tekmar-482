import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tekmar_tn4 import FirmwareTarget
from tools.bundle_firmware import PACKAGED_TARGETS, sync_decoders, verify_images


class DecoderBundleTests(unittest.TestCase):
    def test_check_and_sync_missing_changed_and_removed_modules(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "tools"
            package = root / "package"
            canonical = source / "payloads"
            canonical.mkdir(parents=True)
            (canonical / "__init__.py").touch()
            (source / "bridge_diagnostics.py").touch()
            (source / "firmware_info.py").touch()
            sync_decoders(source, package, check=False)
            module = canonical / "service.py"
            copy = package / "_native_payloads" / module.name
            for value in (b"first", b"second", None):
                with self.subTest(value=value):
                    if value is None:
                        module.unlink()
                    else:
                        module.write_bytes(value)
                    with self.assertRaisesRegex(RuntimeError, r"service\.py"):
                        sync_decoders(source, package, check=True)
                    sync_decoders(source, package, check=False)
                    sync_decoders(source, package, check=True)
                    assert (copy.read_bytes() if copy.exists() else None) == value


class ImageBundleTests(unittest.TestCase):
    def test_runtime_and_release_target_catalogs_match(self) -> None:
        assert {
            target.slug: target.value for target in FirmwareTarget
        } == PACKAGED_TARGETS

    def test_release_requires_all_and_only_matching_boards_and_revisions(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            early, late = root / "482-early.bin", root / "482-late.bin"
            gateway = root / "485.bin"
            images = {"482-early": early, "482-late": late, "485": gateway}

            def image(model: int, profile: int, revision: bytes) -> bytes:
                return bytes(256) + struct.pack(
                    "<8sHH40s",
                    b"TEKMARFW",
                    model,
                    profile,
                    revision,
                )

            rev = b"a" * 40
            early.write_bytes(image(482, 1, rev))
            late.write_bytes(image(482, 2, rev))
            gateway.write_bytes(image(485, 1, rev))
            verify_images(images)
            verify_images(images, rev.decode())
            for wrong_set in (
                {"482-late": late},
                {**images, "bridge": early},
                {"482-early": early, "482-late": late},
            ):
                with (
                    self.subTest(names=tuple(wrong_set)),
                    self.assertRaisesRegex(
                        RuntimeError,
                        "exactly",
                    ),
                ):
                    verify_images(wrong_set)
            for bad in (
                image(482, 1, rev),
                image(485, 1, rev),
                image(482, 2, b"b" * 40),
                image(482, 2, b"unversioned"),
                b"",
            ):
                late.write_bytes(bad)
                with (
                    self.subTest(data=bad[-48:]),
                    self.assertRaisesRegex(
                        RuntimeError,
                        "482-late",
                    ),
                ):
                    verify_images(images)
