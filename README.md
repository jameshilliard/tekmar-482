# tekmar-tn4

An asyncio Python client and command-line tool for tekmarNet gateways. Use it
to discover equipment, monitor live tN4 traffic and read or change supported
device settings. TCP works with the Python standard library through a transparent
serial bridge such as ser2net. Direct serial connections use optional `serialx`.

## Get started

```bash
uv add tekmar-tn4           # TCP
uv add 'tekmar-tn4[serial]' # Direct serial
```

The default is the [custom gateway firmware](https://github.com/jameshilliard/tekmar-tn4-firmware)
for either 482 board or the 485 MCU. Installing the package doesn't flash
hardware. Connecting to a gateway already in ROM programming mode can provision
a recognized target; see [firmware installation and updates](docs/firmware-management.md).
To use an original 482 instead, explicitly select `--vendor` or `vendor=True`.

```bash
tekmar-tn4 gateway-info --tcp 192.0.2.10:3001
tekmar-tn4 discover --serial /dev/ttyUSB0
tekmar-tn4 monitor --tcp 192.0.2.10:3001
```

`discover` issues read-only identity requests. `monitor` listens without
changing device settings. To read the gateway panel from Python:

```python
import asyncio

from tekmar_tn4 import BridgeClient, GatewayEndpoint, open_gateway

async def main() -> None:
    async with open_gateway(GatewayEndpoint.tcp("192.0.2.10", 3001)) as gateway:
        if isinstance(gateway, BridgeClient):
            print(await gateway.panel())

asyncio.run(main())
```

## Documentation

- [Bridge, discovery and CLI](docs/bridge.md) | [Monitoring and integration](docs/monitoring.md)
- [Thermostats, plant and snowmelt](docs/devices.md) | [Schedules and scenes](docs/schedules-scenes.md)
- [Original 482 client](docs/vendor-client.md) | [Development, replay and releases](docs/development.md)
- [Python module and protocol layers](docs/architecture.md)
- [Protocol guide by layer](https://github.com/jameshilliard/tekmar-tn4-firmware/blob/master/docs/protocol.md) | [Known protocol unknowns](https://github.com/jameshilliard/tekmar-tn4-firmware/blob/master/docs/protocol-unknowns.md)
