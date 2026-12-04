# Stock 482 client

## Vendor client

The following tRPC API and push controller are for stock firmware, not the
native frame stream. `TekmarTn4Client` is the low-level vendor-only client.

```python
import asyncio

from tekmar_tn4 import TekmarTn4Client


async def main() -> None:
    async with TekmarTn4Client.serial("/dev/serial/by-id/usb-adapter") as client:
        await client.request_firmware_revision()
        message = await client.read_message(timeout=5)
        print(message)


asyncio.run(main())
```

For a raw TCP serial bridge:

```python
async with TekmarTn4Client.tcp("192.0.2.10", 3001) as client:
    addresses = await client.get_inventory_addresses(timeout=10)
```

The default inventory request (address zero) walks the whole table and ends
with a zero address. A nonzero `start_address` is an exact lookup, not the
start of a range: it returns a one-address tuple if present, or an empty tuple
if the gateway explicitly replies `0xFFFF`. There is no second end marker.
An inventory timeout raises `TimeoutError`, not an empty or partial device
list. The next scan waits for the outstanding inventory to finish. If that wait
expires after the original walk was abandoned, the client raises
`InventoryDrainTimeoutError`; reconnect before retrying. A running controller
handles this reconnect automatically. Discovery uses one timeout for the scan, including
time waiting to send and reading device metadata. If a metadata reply is
missing, rediscovery raises `TimeoutError` and leaves the controller's last
complete topology and capabilities in place.

During a live refresh, a missed runtime reply leaves the last observation in
place for an identified device; an explicit unavailable value replaces it.
Reconnecting starts with fresh readings. With `discover(manage_reporting=True)`,
success requires acknowledgment that reporting is back on. If the scan fails
after the disable was sent, restoration can take up to another five seconds
(or the scan timeout, whichever is shorter).

For a serialx socket URL:

```python
async with TekmarTn4Client.serial_url("socket://192.0.2.10:3001") as client:
    await client.request_protocol_version()
```

## Session dispatcher

Normal report subscriptions retain up to 512 reports by default.
`client.reports(max_queue_size=n)` sets a different bound; zero explicitly
opts into unbounded buffering. On overflow, that subscriber receives its
retained reports in order, then raises `ReportOverflowError`. Refresh state
and resubscribe; other subscribers and outstanding commands are unaffected.

Queued commands belong to the connection on which they were submitted. Closing
and reopening the client does not replay writes from the previous connection.
Closing cannot undo a write the gateway has already received.
When a newer write replaces an unsent one, the surviving writes keep their
submission order. This matters when the current and an explicit schedule slot
refer to the same setpoint.

For requests and setpoint writes, the exchange timeout starts when the command
takes the wire, not while it is queued. It covers the transport write and any
required acknowledgment. If a previous read timed out or was cancelled, an
indistinguishable retry waits for the old reply within that budget. The
session compares method and response service, device address or group ID,
and schedule slot when applicable. A `CURRENT` reply can name any slot.
Unrelated reads can proceed, and unsolicited reports are still delivered.

For an inline, non-indexed cache read whose reply never arrived, a successful
`await client.request_response(TrpcMethod.PROTOCOL_VERSION)` establishes that
the gateway has finished sending any earlier cache reply. The controller does
this before retrying a stock mode read. It does **not** establish completion of
a custom firmware bus read, an indexed exchange, an inventory walk, or a
write. Those need their own reply, terminator, or a fresh session on a known
quiescent gateway. A timed-out write may already have been applied; the
library does not retry it automatically.

`TekmarTn4Client` uses a `TekmarTn4Session` internally. The session owns the
single packet reader for the serial/TCP stream, matches request/response calls,
and keeps unsolicited tRPC messages available for monitors or report consumers:

```python
async with TekmarTn4Client.tcp("192.0.2.10", 3001) as client:
    async with client.reports() as reports:
        await client.set_reporting_state(enabled=True)
        async for message in reports:
            print(message)
```

The lower-level `TekmarTn4Session` can also be used directly with any
`PacketTransport` implementation when building integrations that need custom
lifecycle or reconnect handling.

For user-facing controls that may emit repeated setpoint updates, the client
also exposes latest-value helpers. These abandon older unsent commands with the
same command key, while never canceling a command that has already started
writing to the gateway:

```python
await client.set_latest_heat_setpoint_celsius(address=1201, celsius=21.0)
```

With `confirm=True`, a latest-value helper returns the acknowledgment, returns
`None` if a newer command replaced it before transmission, and raises
`TimeoutError` if no matching acknowledgment arrived after transmission. A
timeout does not establish whether the thermostat applied the write. If the
gateway could echo the same acknowledgment for a later write (for example,
the same temperature for `AWAY` and `CURRENT`), the later write waits for
the missing reply or times out unsent. This also applies when the first
write used `confirm=False`: it returns after transmission, but its echo
cannot confirm a later write. This includes repeated writes of the same
thermostat mode; a targeted mode read can still proceed. Neither write is retried.
With setbacks disabled or not yet known, writes to different slots of the
same setpoint on one device keep their submission order. With setbacks
enabled, a write to an independent slot can proceed.
`get_setpoint_group(group_id)` reads recent activity without transmitting
on tN4. An idle group does not identify an installed device. For an observed
snowmelt zone, request its melt and storm group IDs (keys 0x25/0x26)
with `read_snowmelt_status()` in Raw mode without changing them.

`set_setpoint_group()` waits for a matching group report. Stock firmware
06 and custom Normal mode report only when reporting is enabled; neither directly acknowledges
the write. A timeout does not prove the command failed, and a matching report
does not prove that a snowmelt slab is heating.

`DiscoveredDevice.setback_events` decodes the tHA count (0, 2 or 4);
reserved or unavailable codes map to `None`. Raw tRPC packets retain
the original byte. The stock 482 starts an inventoried address at code 0
and copies the two event bits from each native schedule announcement
without checking the role. Zero does not prove the device lacks scheduling,
and a positive count does not prove the device owns the schedule. Consult
the native schedule role and setup to identify the owner.

`await client.get_device_attributes(address)` reads that device's observed
capability mask without requesting its identity or writing a setting. Zero
means no capability bits are set; it is not an absent-device indicator.
The controller applies capability reports and matched reads without a new
inventory walk, retaining measurements for controls that still exist.

## Push controller

See the [firmware 06 compatibility notes](firmware-06.md) for the scope
of the protocol review and the distinction between gateway and device state.

`gateway.reporting_enabled` is the software flag read from the gateway.
`gateway.reporting_dip_on` is the last physical switch position reported
during a front-panel Test, or `None` if none was observed. A DIP change does
not turn push on or off mid-session. The custom firmware returns a numeric
FirmwareRevision of 0 (unnumbered); `await bridge.firmware_info()` gives
the target model, hardware profile and Git revision (or `None` if unstamped).

In Normal mode, both the custom firmware and vendor firmware 06 support
`await client.set_datetime(value)`. Supply local wall time in years 2000
through 2255; seconds and timezone offsets are not transmitted. A successful
echo confirms the gateway queued a clock broadcast, not that each thermostat
applied it. A rejection raises `ProtocolError`; timeout returns `None`.
There is no Normal-mode clock read or report. Discovery and dumps do not
manufacture a live clock from the last accepted write.

In Raw mode, `Tn4Message.request_clock(source=...)` builds a native 317
for one line. Listen for 31F frames and use the frame's port and source to
identify the responding clock; a link ACK is not a clock reading.
`Tn4Message.clock_report(value, source=...)` builds the five-byte 482
payload. Supply **local civil time**: the encoder subtracts a daylight
hour before encoding the date, weekday and hour. A timezone-aware value
can supply the DST adjustment; use `dst=True` for an explicitly daylight
wall time. An offset alone is not DST. `dst_mode` adds the optional sixth
byte. On receive, `frame.clock.wall_datetime` is local time without a
timezone and is absent for time-only, invalid or contradictory reports.
`frame.clock.weekday_matches` is `None` when there is no valid calendar
date to compare. A weekday mismatch produces a separate decode notice;
it does not mean the wire layout is unknown.

Humidity measurement and minimum/maximum humidity setpoints use independent
device attribute bits. When attributes are unavailable, a humidity-capable model
can indicate measurement support, but does not establish either setpoint.

`TekmarTn4Controller` owns the Home Assistant-style lifecycle: connect, disable
reporting during discovery, seed an initial runtime snapshot, enable reports,
apply live reports to state, and reconnect if the stream drops. On reconnect
it repeats discovery, reapplies the configured setback setting (if any), and
publishes the new inventory and runtime snapshot only after reporting is
confirmed. If a ReportingState readback shows reporting unexpectedly disabled,
the controller reconnects and reads fresh state, since updates may have been
missed. There is no periodic full-state poll. With setpoint groups enabled,
the controller rechecks only groups last seen on, after 60 seconds without a
refresh. Firmware 06 can clear these flags silently. An off reply stops the
checks, including when it was a reply to a diagnostic read on the same client.
No reply makes the group unknown until a new observation. This reads
the gateway flag, not the slab's heating state. A mode write that times out is
checked with a targeted read, never by repeating the write. A targeted mode
read that times out gets one retry unless a newer trigger supersedes it. Overlapping writes
to the same thermostat settle before that read takes the wire.

Pass a `GatewayEndpoint` to let the controller own the custom Normal
connection. On each open it identifies the running bridge, selects Normal
if needed, and starts a fresh session generation without flashing firmware
or replaying writes. A client borrowed from `bridge.normal()` has only
one physical connection: a controller using it reports a disconnect and
stops instead of retrying that closed session. An explicitly supplied
stock TCP or serial client retains its own reconnect behavior.

While reconnecting, `controller.data` remains the last published snapshot.
Controller writes and repeated calls to `start()` raise `ConnectionClosedError`
until the replacement connection has confirmed its inventory and reporting.
Writes attempted during this window are not queued for the new connection.
Rediscovery also rejects new controller writes until the inventory is confirmed
again; already admitted device writes finish before the inventory walk starts.
On a `TakingAddress` report the controller immediately rejects new and unsent
device writes for the old and new addresses and clears their runtime readings.
Only a successful inventory started after the report clears that restriction.
Even when the model is unchanged, readings from before identification are not
reused for the replacement device.
If a scan fails while reporting is paused, the controller reconnects and seeds
fresh state even if its attempt to restore reporting succeeds.

Snapshots apply read replies and unsolicited reports in the order the gateway
sends them. On a same-connection refresh, a missed read keeps the last known
value for the same device; an explicit unavailable value clears the decoded
reading. A scan interrupted by reconnection fails instead of combining readings
from two connections. A reconnect starts fresh. A reply to a `CURRENT` setpoint request can
identify the active schedule slot. An unsolicited report for a specific slot
updates that slot without selecting it. Firmware 06 shares cached values
between Wake and both Occupied slots, and between Sleep and both Unoccupied
slots; Away is separate. A confirmed write with setbacks disabled updates
all cached slots for that setpoint. If the setback setting is unknown, the
controller clears other slots that may have changed.

```python
import asyncio

from tekmar_tn4 import GatewayEndpoint, TekmarTn4Controller


async def main() -> None:
    controller = TekmarTn4Controller(GatewayEndpoint.tcp("192.0.2.10", 3001))

    def updated(data):
        runtime = data.device_runtime(1201)
        if runtime is not None:
            print(runtime.current_temperature)

    controller.add_listener(updated)
    async with controller:
        await asyncio.Event().wait()


asyncio.run(main())
```

The lower-level polling methods remain available for setup flows, diagnostics,
and command-line inspection. Runtime scans read current targets across devices
before optional schedule slots. They use the advertised schedule when known
and probe all named slots when it is unknown. The diagnostic `dump` requests
all slots by default, regardless of the advertised schedule.

## Runtime models

Snapshots keep the raw protocol values for compatibility, and also expose typed
runtime views:

```python
snapshot = await client.dump_available_info()
device = snapshot.devices[0]

print(device.values["current_temperature"])
print(device.runtime.current_temperature)
print(device.runtime.heat_setpoints.current)
```

Specialized runtime classes identify known categories such as thermostats,
setpoint devices, and snowmelt controllers.
