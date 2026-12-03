# Development and releases

```bash
uv sync --dev
uv run pre-commit install
```

## Development checks

See the [layer map](architecture.md) for protocol boundaries and how a captured
message becomes a device reading.

The client owns the Python wire decoders in
[`tekmar_tn4.protocol.tn4.payloads`](../src/tekmar_tn4/protocol/tn4/payloads/).
The dashboard imports them; firmware development tools inspect framing without
interpreting application payloads. Only the firmware identity record and the
gateway diagnostics ABI are synchronized from the pinned firmware submodule
because its image build and standalone board tools also use them.

Use frozen dataclasses for wire records with known fields, and enums for
known identifiers. For example, `Tn4Message.block_report` returns a
`BlockReportHeader`; an indexed report with a missing selector is not the
same as selector zero. Use mappings for registries and dynamic field displays,
not as the interface between a parser and a consumer that needs a known field.
Retain original bytes when a layout is unknown or incomplete.

```bash
uv run ruff format src tests
uv run ruff check --fix src tests
uv run mypy src tests
uv run python -m unittest
```

CI also runs the Python client over loopback TCP against the pinned production
ARM image. The emulator checks the physical tN4 port and wire bytes against
synthetic peers. This exercises unsolicited mode reports, guarded writes,
weekly schedules, snowmelt control and status, and plant and I/O queries
without a gateway or live device changes. On Linux with Rust and Arm binutils
installed:

```bash
git submodule update --init
uv run python -m tools.check_edit_vectors
make -C firmware image
TEKMAR_TEST_FLASH_IMAGE=firmware/target/images/482-late.bin \
    uv run python -m unittest -v tests.test_firmware_interop
```

## Releases

Before the first upload, register a [PyPI Trusted Publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
for this repository, workflow `distributions.yml`, and GitHub environment
`pypi`. Restrict that environment to release tags and review publishing access
before creating a release.

Publish a GitHub Release from a tested commit with tag `v<project.version>`
(for example, `v0.1.0`). CI checks the tag, builds the source archive with
the pinned firmware, verifies installation with current uv and uv 0.9.11,
and publishes that same archive to PyPI.
Pushes and pull requests only build and verify the artifact. They cannot
publish a package.

## Trace replay

Decode a binary gateway-to-host Raw TPCK capture offline, without connecting
to a gateway or installing the serial extra:

```bash
tekmar-tn4 decode-capture capture.tpck --json
```

Tests and offline tools can replay scripted protocol traces without hardware:

```python
from tekmar_tn4 import (
    TekmarTn4Client,
    TraceReplayTransport,
    TraceStep,
    TrpcMethod,
    TrpcPacket,
    TrpcService,
)

transport = TraceReplayTransport(
    [
        TraceStep.request(
            TrpcMethod.PROTOCOL_VERSION,
            response=TrpcPacket.create(
                service=TrpcService.RESPONSE_REQUEST,
                method=TrpcMethod.PROTOCOL_VERSION,
                fields={"version": 3},
            ),
        )
    ]
)

async with TekmarTn4Client(transport) as client:
    print(await client.request_response(TrpcMethod.PROTOCOL_VERSION))
```

Use `dump_trace()` and `load_trace()` to store these replay steps as JSON
fixtures.
