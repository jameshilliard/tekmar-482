from __future__ import annotations

import json
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from tekmar_tn4 import (
    NullTransport,
    PacketTransport,
    ProtocolError,
    TekmarTn4Client,
    TraceReplayTransport,
    TraceStep,
    TrpcMethodId,
    TrpcPacket,
    TrpcService,
    WritableBlock,
    method_from_name,
)
from tekmar_tn4.cli import (
    CliError,
    build_parser,
    main,
    parse_fields,
    parse_host_port,
    run,
    supports_normal_session,
)

if TYPE_CHECKING:
    from argparse import Namespace
    from collections.abc import Callable


def response(method: str | TrpcMethodId, **fields: int) -> TrpcPacket:
    return TrpcPacket.create(
        service=TrpcService.RESPONSE_REQUEST,
        method=method_from_name(method) if isinstance(method, str) else method,
        fields=fields,
    )


def request_step(
    method: str | TrpcMethodId,
    *,
    response: TrpcPacket | None = None,
    **fields: int,
) -> TraceStep:
    return TraceStep(
        sent=TrpcPacket.create(
            service=TrpcService.REQUEST,
            method=method_from_name(method) if isinstance(method, str) else method,
            fields=fields,
        ),
        received=() if response is None else (response,),
    )


def client_factory(
    transport: PacketTransport,
) -> Callable[[Namespace], TekmarTn4Client]:
    def factory(args: Namespace) -> TekmarTn4Client:
        del args
        return TekmarTn4Client(transport)

    return factory


class CliTest(unittest.IsolatedAsyncioTestCase):
    def test_session_sharing_rejects_transport_and_reporting_changes(self) -> None:
        parser = build_parser()
        for words, expected in (
            (["discover", "--passive"], True),
            (["discover", "--raw"], False),
            (["panel"], True),
            (["panel", "--auto-update"], False),
            (["discover", "--vendor"], True),
            (["discover", "--vendor", "--manage-reporting"], False),
            (["discover", "--vendor", "--disable-setback"], False),
        ):
            with self.subTest(words=words):
                args = parser.parse_args([*words, "--tcp", "127.0.0.1:3001"])
                self.assertIs(supports_normal_session(args), expected)

    async def test_decode_capture_without_transport(self) -> None:
        frame = bytes.fromhex("ca0c010003190000007d71234205820335")
        invalid = bytes.fromhex("ca0b01040200000000020900ab804835")
        result = bytes.fromhex("ca03010200000635")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.tpck"
            args = build_parser().parse_args(["decode-capture", "--json", str(path)])
            path.write_bytes(frame + invalid + result)
            output = StringIO()
            assert await run(args, stdout=output) == 0
            report, fault, tx = map(json.loads, output.getvalue().splitlines())
            assert (report["name"], report["id"], report["port"]) == (
                "NetworkError",
                0x3D7,
                3,
            )
            assert report["fields"]["code"] == 5
            assert (fault["bit_count"], fault["bits"]) == (9, "ab80")
            assert tx["port"] == 0 and tx["tx_result"]
            for corrupt in (
                frame[:-1],
                frame[:-2] + b"\xff\x35",
                frame[:1] + b"\x0b" + frame[2:],
                frame[:3] + b"\x2f" + frame[3:],
                bytes.fromhex("ca0b01040200000000020900ab814935"),
                bytes.fromhex("ca0b010003190000007d712342058035"),
                bytes.fromhex("ca020180008335"),
            ):
                path.write_bytes(corrupt)
                with self.assertRaises((ProtocolError, ValueError)):
                    await run(args, stdout=StringIO())

    async def test_write_fields_catalog_requires_no_gateway(self) -> None:
        parser = build_parser()
        stdout = StringIO()
        assert (
            await run(parser.parse_args(["write-fields", "--json"]), stdout=stdout) == 0
        )
        catalog = [json.loads(line) for line in stdout.getvalue().splitlines()]
        assert {block["block"] for block in catalog} == set(WritableBlock)
        stdout = StringIO()
        await run(parser.parse_args(["write-fields", "0x71"]), stdout=stdout)
        assert stdout.getvalue() == "0x71 melt_setpoint: slab_target\n"
        with self.assertRaisesRegex(CliError, "not available with --vendor"):
            await run(parser.parse_args(["--vendor", "write-fields"]))

    def test_parse_host_port(self) -> None:
        assert parse_host_port("127.0.0.1:3001") == ("127.0.0.1", 3001)
        assert parse_host_port("[::1]:3001") == ("::1", 3001)

    def test_parse_fields(self) -> None:
        assert parse_fields(["address=1001", "setback=0x07", "enable=true"]) == {
            "address": 1001,
            "setback": 7,
            "enable": 1,
        }

    def test_main_reports_invalid_tcp_without_traceback(
        self,
    ) -> None:
        stderr = StringIO()
        with redirect_stderr(stderr):
            status = main(["gateway-info", "--tcp", "bad"])

        assert status == 2
        assert "error: invalid host:port value: 'bad'" in stderr.getvalue()
        assert "Traceback" not in stderr.getvalue()

    async def test_cli_gateway_info_json(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            ["gateway-info", "--vendor", "--tcp", "127.0.0.1:3001", "--json"],
        )
        transport = TraceReplayTransport(
            [
                request_step(
                    "FirmwareRevision",
                    response=response("FirmwareRevision", revision=154),
                ),
                request_step(
                    "ProtocolVersion",
                    response=response("ProtocolVersion", version=3),
                ),
            ],
        )
        stdout = StringIO()

        status = await run(
            args,
            client_factory=client_factory(transport),
            stdout=stdout,
        )

        assert status == 0
        assert json.loads(stdout.getvalue()) == {
            "firmware_revision": 154,
            "protocol_version": 3,
        }

    async def test_cli_request_json_waits_for_response(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "request",
                "DeviceType",
                "address=1001",
                "--vendor",
                "--tcp",
                "127.0.0.1:3001",
                "--json",
            ],
        )
        transport = TraceReplayTransport(
            [
                TraceStep(
                    sent=request_step("DeviceType", address=1001).sent,
                    received=(
                        response("DeviceType", address=1201, type=107201),
                        response("DeviceType", address=1001, type=100101),
                    ),
                ),
            ],
        )
        stdout = StringIO()

        status = await run(
            args,
            client_factory=client_factory(transport),
            stdout=stdout,
        )

        payload = json.loads(stdout.getvalue())
        assert status == 0
        assert payload["sent"]["method"] == "DeviceType"
        assert payload["response"]["body"] == {"address": 1001, "type": 100101}

    async def test_cli_monitor_limit_text(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            ["monitor", "--vendor", "--tcp", "127.0.0.1:3001", "--limit", "1"],
        )
        transport = NullTransport()
        transport.queue_packet(response("ProtocolVersion", version=3).to_packet())
        stdout = StringIO()

        status = await run(
            args,
            client_factory=client_factory(transport),
            stdout=stdout,
        )

        assert status == 0
        assert stdout.getvalue() == "Response:Request ProtocolVersion <version=3>\n"

    async def test_cli_dump_json(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            [
                "dump",
                "--vendor",
                "--tcp",
                "127.0.0.1:3001",
                "--json",
                "--no-include-setbacks",
                "--write-delay",
                "0",
            ],
        )
        transport = TraceReplayTransport(
            [
                request_step(
                    "FirmwareRevision",
                    response=response("FirmwareRevision", revision=154),
                ),
                request_step(
                    "ProtocolVersion",
                    response=response("ProtocolVersion", version=3),
                ),
                request_step(
                    "DeviceInventory",
                    address=0,
                    response=response("DeviceInventory", address=0),
                ),
                request_step(
                    "ReportingState",
                    response=response("ReportingState", state=1),
                ),
                request_step(
                    "SetbackEnable",
                    response=response("SetbackEnable", enable=0),
                ),
                request_step(
                    "OutdoorTemp",
                    response=response("OutdoorTemp", temp=1550),
                ),
                request_step(
                    "NetworkError",
                    response=response("NetworkError", error=0),
                ),
                *(
                    request_step(
                        "SetpointGroupEnable",
                        group_id=group,
                        response=response(
                            "SetpointGroupEnable",
                            group_id=group,
                            enable=0,
                        ),
                    )
                    for group in range(1, 13)
                ),
            ],
        )
        stdout = StringIO()

        status = await run(
            args,
            client_factory=client_factory(transport),
            stdout=stdout,
        )

        payload = json.loads(stdout.getvalue())
        assert status == 0
        assert payload["gateway"]["info"]["firmware_revision"] == 154
        assert "date_time" not in payload["gateway"]
        assert payload["gateway"]["decoded"]["outdoor_temp"]["fahrenheit"] == 70.0
        assert (
            payload["gateway"]["decoded"]["network_error"]["description"] == "No Errors"
        )
        assert payload["gateway"]["outdoor_temp"] == 1550
        assert payload["gateway"]["setpoint_groups"]["1"] is False
        assert payload["devices"] == []
