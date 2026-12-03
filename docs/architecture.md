# Protocol and client layers

The gateway connects two different links. TPCK frames the **host** connection.
tN4 messages travel on the **field bus**. A tRPC thermostat report is the
gateway's interpretation of device state, not an encapsulated tN4 packet.
Use protocol names rather than assuming every message passes through one stack.

| Responsibility | Python module | Input and output |
| --- | --- | --- |
| Host I/O | `tekmar_tn4.transport` | Async serial or TCP bytes; both feed the same TPCK parser. |
| Host framing | `tekmar_tn4.protocol.tpck`, `protocol.packet` | Byte stream to validated gateway packets; no device or tRPC knowledge. |
| Gateway RPC | `tekmar_tn4.protocol.trpc` | Service, method and fields from a tRPC packet. No tN4 bus decoder required. |
| Gateway session and envelopes | `tekmar_tn4.session`, `normal_trace`, `raw` | Match replies or unwrap captures, preserving port, direction and gateway timestamp. |
| Field-bus message | `tekmar_tn4.protocol.tn4` | Parse the tN4 header and retain the original payload; independent of gateway mode. |
| Payload meaning | `tekmar_tn4.protocol.tn4.payloads` | Interpret one message without I/O or prior device state; retain unsupported bytes. |
| Device knowledge | `tekmar_tn4.devices.identity`, `devices.state`, `devices.routes` | Combine observations over time, distinguish bus paths from gateway addresses, and check identity. |

**Example:** A Normal trace packet and a Raw receive packet have different host
envelopes. After unwrapping, both supply the same tN4 message decoder. A tRPC
temperature report instead goes directly through the tRPC decoder. A saved
capture can enter at either protocol boundary without opening a connection.

```python
from tekmar_tn4.protocol.tn4 import IdentityBlock, Tn4Message

def reported_product(bus_message: bytes) -> int | None:
    observation = Tn4Message.from_bytes(bus_message).observation
    if isinstance(observation, IdentityBlock):
        return observation.product_number
    return None
```

A message owns its bytes and caches its payload observation on first use.
Identity and humidity have typed observations. A short payload, an ambiguous
block layout, and an unrecognized message are distinct results; none implies
that a device reported a fault. Families not yet migrated still project their
existing decoded fields. Use those mappings for presentation, not to decide
whether a typed identity is valid or a known field was present.

For example, identity mask `0x27` selects product slots 0..2 and revision
slot 5. Both `56 34 12 00` (packed) and `56 34 12 AA BB 00` (positional)
report product `0x123456` and revision zero. The positional padding is not a
J number. A fixed structure for the whole block would give the revision the
wrong offset in one case. `BlockSlots` resolves this once for all consumers.

Put new byte layouts and their wire tests in the protocol package. Put behavior
that needs multiple messages or a device's history in the device or session
layer. CLI output, dashboard colors, and archive storage are consumers, not
inputs to decoding. A link ACK is not confirmation that a device applied an
operation.
