# Guarded configuration edits

`settings_for_report(block, report, identity)` reads a `Tn4Frame` already in
memory. Supply a `DeviceIdentity` observed on the **same physical route**.
The result maps `NativeField` to raw integers from supported slots, even
when the display projects the value to Fahrenheit, a clock time or a name.
Weekday keys follow the identified owner's calendar order. Unknown models,
invalid/echo frames, wrong blocks, missing indexed selectors, ambiguous or
incomplete positional baselines cannot supply settings. An empty mapping
does not mean a device returned zero.

These are known **wire fields**, not a list of controls safe to generate
automatically. An update has no support mask. Do not re-encode display
strings, synthesize missing bytes, or fill from another route or selector.
The original report can still be displayed when it cannot support an edit.

```python
from tekmar_tn4 import NativeField, Tn4BlockQuery, WritableBlock, settings_for_report

block = WritableBlock.PREFERENCES
field = NativeField.TEMPERATURE_UNITS
if field in settings_for_report(block, report, identity):
    query = Tn4BlockQuery(report.message.source, block)
    guard = dict(expected_identity=identity, expected_report=report)
    review = await manager.write_block(report.port, query, {field: 1}, **guard)
    # After the operator confirms this exact proposal:
    # await manager.write_block(report.port, query, {field: 1}, preview=False, **guard)
```

On each call the Normal writer checks the fresh identity and compares the
whole tN4 report, including its header, peer address, support, selector,
unsupported bytes and physical port. Capture time/order and ACK are not part
of that comparison. A host-side mismatch raises `ValueError` before an
update, **even if the requested value is now current**. Review the new state;
do not retry with a substituted baseline. Normal firmware also compares the
full block before transmitting. A changed baseline or moved target at that
stage returns a no-send status. Only a separate addressed readback can
confirm application, not a link ACK. No write is automatically repeated.

## Choosing a writer

| Desired edit | Normal API and required evidence |
| --- | --- |
| Thermostat mode or stored target | Use `write_thermostat_mode` or `write_thermostat_target` with `expected_identity` and `expected_report`. `target_setup_block(product, target)` identifies the target's separate setup read, if any; use `target_edit_available` to check the reported setup. A target or mode byte alone does not establish equipment, limits or available modes. |
| 161/162 stored target | `write_setpoint_target` verifies the selected application and its limits. Pass the exact primary or secondary table being edited as `expected_report`, not an active temperature or the other table. |
| Stored slab target | `write_snowmelt_setpoint` verifies the operating application; pass `expected_application`, `expected_identity` and the exact target's `expected_report`. Idle and Storm permit Off; Melt does not. The published Celsius and Fahrenheit menu bounds are separate. |
| Schedule or event | For `write_schedule_time`, pass both `expected_config=week.config` and `expected_report=row.report` plus the owner identity. Grouping or ownership can change even when the weekday bytes do not. Use `configure_schedule` for assignment/format changes. |
| Stored 654 duration | Use `SnowmeltTimerSetting.from_reports(block, report, identity, reports)` and `manager.write_snowmelt_timer(setting, minutes, preview=...)`. Reuse the original setting for confirmation; see below. |
| 654 None/Away participation | `snowmelt_scene_participation(report, identity, application_report)` returns `False`, `True` or `None` (not established). Use `write_snowmelt_scene_participation(port, target, enabled=..., expected_identity=..., expected_report=..., expected_application_report=...)`. Requires the operating application and the eight-byte scene setup with mask exactly `80`, final byte 0/1. Copies the seven placeholders. Never selects a system scene. |
| Display units | Only `WritableBlock.PREFERENCES` / `NativeField.TEMPERATURE_UNITS` in block `14` is qualified here. Use guarded `write_block`. This changes display units, not stored target temperatures. |

Preview is the default for these Normal methods. Changed or missing
dependencies stop the guarded operations. A tN4 peer has no multi-block
lock: setup reads and the guarded write of the target block are not one
atomic transaction. Matching product and revision are not a serial number.
Older gateway firmware can reject a newly qualified layout; do not switch to
Raw, synthesize a different frame, or retry an uncertain write to work around it.

## 654 timers

The 486 describes word-wide timer updates; the earlier catalog names
little-endian minutes. The [654 Set Temp menu, p. 14](https://www.watts.com/dfsmedia/0533dbba17714b1ab581ab07a4cbb521/81803-source/638820695340000000/654-d-03.pdf#page=14)
supplies the ranges and operating contexts. Require product 105801 **and**
J1226, two data bytes, mask exactly `03`, and both old and proposed values
in range. Do not generalize these ranges to other snowmelt models.

| Block | Field | Accepted integer minutes |
| --- | --- | --- |
| `74` | `MELT_RUN_TIME_MINUTES` (manual) | 30..1440 |
| `75` | `ADDITIONAL_MELT_TIME_MINUTES` | 0..360 |
| `79` | `STORM_TIME_MINUTES` | 30..1440 |

`from_reports` takes a mapping keyed by `(block_id, selector)` and returns
`None` for missing evidence. It requires the same route's block `D0` control
application (PWM, boiler, mixing or electric); Storm duration also needs a
complete `78` target in the temperature range, not Off. The returned
`minutes`, inclusive `bounds_minutes`, original `report` and `dependencies`
can be shown without I/O. The writer rereads those prerequisites, verifies
identity and compares the exact timer. It does not start a melt or a storm.

Additional time is a **stored** duration. Its effect depends on a 090/094
snow/ice sensor or zone tracking. A supported timer does not identify
installed hardware or establish that it is effective. A confirmed directed
edit and readback at User access distinguish storage from front-panel
visibility; the writer neither requires nor changes the panel access level.
Do not infer a sensor option or tracking state from an unmapped numeric code.

## Display units

The 486 describes a six-byte positional update. Byte one (zero-based)
with support bit `02` is Fahrenheit (0) or Celsius (1); require a known
current and proposed code. Every other byte is copied exactly, including
unsupported nonzero placeholders. No write to access, backlight, clock,
DST or exercise is exposed. The client's model/J allowlist is limited to
documented software-selectable displays:

| Model / menu reference | Product; J | Allowed access when reported |
| --- | --- | --- |
| [402, p. 18](https://www.watts.com/dfsmedia/0533dbba17714b1ab581ab07a4cbb521/81499-source/638820695310000000/402-d-07.pdf#page=18) | 103301 or 104103; 1191 or 1206 | User, Installer |
| [530, p. 8](https://www.watts.com/dfsmedia/0533dbba17714b1ab581ab07a4cbb521/81647-source/638820697260000000/530-ul-06.pdf#page=8) | 102304; 1182 | User, Installer |
| [532, p. 15](https://www.watts.com/dfsmedia/0533dbba17714b1ab581ab07a4cbb521/42950-source/638820695680000000/532-dl-01.pdf#page=15) | 107201; 1234 | Locked or unlocked; known access codes only |
| [545, p. 22](https://www.watts.com/dfsmedia/0533dbba17714b1ab581ab07a4cbb521/81708-source/545-d-06.pdf#page=22) | 99202; 1128 | User, Installer, Advanced |
| [553, p. 16](https://www.watts.com/dfsmedia/0533dbba17714b1ab581ab07a4cbb521/42964-source/638820695680000000/553-dl-01.pdf#page=16) | 105102; 1222 or 1336 | User, Installer |
| [654, p. 17](https://www.watts.com/dfsmedia/0533dbba17714b1ab581ab07a4cbb521/81803-source/638820695340000000/654-d-03.pdf#page=17) | 105801; 1226 | User, Installer |

These are conservative editing guards, not a claim about device-side
access enforcement. An unsupported access slot is not a reported value.

## Read-only distinctions

- The 486 schedule binding descriptors cover offsets 0..5 and copy all six
  data bytes. Byte five is RTC setback: preserve it verbatim when bit
  `20` is set, never offer it as editable. When the bit is absent a legacy
  five-byte report can supply the first five positions and a zero pad; an
  explicitly present unsupported nonzero sixth byte blocks the edit.
- Knowing a scalar's name or even its units does not establish a writer:
  water sensitivity (`73`), weather thresholds (`76`, `77`), maximum melt
  time (`7D`), tracked zone (`C4`) and cooling purge (`A7`) remain
  display/read-only here. Do not generate an editor for an arbitrary byte.
- Runtime registers (including the reset-only tank counter), setup addresses,
  installer equipment settings and packed schedule mastership flags are not
  ordinary settings controls merely because a low-level encoder exists.
  Counters can destroy history, and changing an assignment can affect other
  devices. Keep those out of generic UI editors.
