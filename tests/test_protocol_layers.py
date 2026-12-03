"""Each wire decoder must also work as a standalone, offline entry point."""

import subprocess
import sys
import unittest


class ProtocolLayerTests(unittest.TestCase):
    def test_importing_one_protocol_does_not_load_other_stacks(self) -> None:
        for protocol, dependencies in (
            ("tn4", {"constants", "units"}),
            ("tpck", {"exceptions", "protocol.packet"}),
            ("trpc", {"constants", "exceptions", "protocol.packet"}),
        ):
            with self.subTest(protocol=protocol):
                package = f"tekmar_tn4.protocol.{protocol}"
                # The test runner has already imported the full client.
                result = subprocess.run(  # noqa: S603 - fixed interpreter and modules.
                    [
                        sys.executable,
                        "-c",
                        "import importlib,sys; importlib.import_module(sys.argv[1]);"
                        "print(*(m for m in sys.modules "
                        "if m.startswith('tekmar_tn4.')))",
                        package,
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                others = {
                    name.removeprefix("tekmar_tn4.")
                    for name in result.stdout.split()
                    if name != package and not name.startswith(package + ".")
                }
                self.assertLessEqual(others, {"protocol", *dependencies})
