"""Independent wire examples for observations shared by state and presentation."""

import unittest

from tekmar_tn4.devices.identity import (
    DeviceIdentity,
    DeviceIdentityMismatchError,
    check_identity,
)
from tekmar_tn4.devices.state import Tn4Path, Tn4State
from tekmar_tn4.protocol.tn4 import (
    AmbiguousBlock,
    DecodeQuality,
    HumidityObservation,
    IdentityBlock,
    OpaquePayload,
    ReportObservation,
    Tn4Address,
    Tn4BlockQuery,
    Tn4Frame,
    Tn4Message,
    TruncatedPayload,
    assess_observation,
)


class Tn4ObservationTests(unittest.TestCase):
    def test_group_report_padding_is_mapped_and_retained(self) -> None:
        for flags in range(256):
            with self.subTest(flags=flags):
                message = Tn4Message(0x20F, Tn4Address(0, 1), bytes([3, flags]))
                fields = message.decoded
                self.assertEqual(fields["flags_raw"], flags)
                self.assertEqual(fields["requested_enable"], flags & 1)
                self.assertEqual(fields["actual_enable"], (flags >> 4) & 1)
                self.assertEqual(fields["requested_padding"], (flags >> 1) & 7)
                self.assertEqual(fields["actual_padding"], flags >> 5)
                assessment = assess_observation(message.observation)
                assert assessment is not None
                self.assertIs(assessment.quality, DecodeQuality.COMPLETE)
                self.assertIsNone(assessment.notice)

    def test_clock_calendar_notice_is_independent_of_coverage(self) -> None:
        # 2024-02-29 was Thursday (4); the transmitted date is standard time.
        for padding in range(8):
            for weekday in (1, 4):
                with self.subTest(padding=padding, weekday=weekday):
                    payload = bytes([42, 0x60 | weekday, padding << 5 | 1, 28, 24])
                    frame = Tn4Frame(0, 0, bytes.fromhex("71f00045") + payload)
                    fields = frame.decoded
                    self.assertEqual(fields["month_padding"], padding)
                    self.assertEqual(fields["weekday_matches"], int(weekday == 4))
                    self.assertEqual("local_datetime" in fields, weekday == 4)
                    assessment = assess_observation(frame.message.observation)
                    assert assessment is not None
                    self.assertIs(assessment.quality, DecodeQuality.COMPLETE)
                    self.assertEqual(assessment.notice is None, weekday == 4)
        message = Tn4Message(0x31F, Tn4Address(0, 1), bytes.fromhex("2a61ffffff"))
        self.assertEqual(message.decoded["date_supported"], 0)
        self.assertNotIn("weekday_matches", message.decoded)
        self.assertNotIn("local_datetime", message.decoded)
        assessment = assess_observation(message.observation)
        assert assessment is not None
        self.assertIs(assessment.quality, DecodeQuality.COMPLETE)
        self.assertIsNone(assessment.notice)

    def test_padding_does_not_hide_extensions_or_short_reports(self) -> None:
        for mid, raw, expected in (
            (0x20F, "03 ff 00", DecodeQuality.PARTIAL),
            (0x31F, "2a 61 e1 1c 18 03 00", DecodeQuality.PARTIAL),
            (0x20F, "03", DecodeQuality.INVALID),
            (0x31F, "2a 61 e1 1c", DecodeQuality.INVALID),
        ):
            with self.subTest(mid=mid):
                message = Tn4Message(mid, Tn4Address(0, 1), bytes.fromhex(raw))
                assessment = assess_observation(message.observation)
                assert assessment is not None
                self.assertIs(assessment.quality, expected)
                if expected is DecodeQuality.PARTIAL:
                    self.assertEqual(message.decoded["extension_hex"], "00")
                    self.assertEqual(assessment.notice is not None, mid == 0x31F)

    def test_fault_observation_is_shared_with_state_and_display(self) -> None:
        frame = Tn4Frame(0, 1, bytes.fromhex("7d700043 8fe1 aa"))
        observed = frame.message.observation
        assert isinstance(observed, ReportObservation)
        self.assertIs(frame.network_fault, observed.value)
        state = Tn4State()
        state.observe(frame)
        report = state.fault_report(Tn4Path.from_frame(frame))
        assert report is not None
        self.assertIs(report.fault, observed.value)
        self.assertEqual(report.extension, observed.extension)
        self.assertEqual(observed.extension, b"\xaa")
        self.assertEqual(frame.decoded["extension_hex"], "aa")
        self.assertIsNone(Tn4Frame(0, 1, bytes.fromhex("7d700041 8f")).network_fault)

    def test_humidity_shares_one_observation_without_discarding_bytes(self) -> None:
        wire = bytes.fromhex("7230004b 02 a5 30 3412 28 81 82 20 45 fe")
        frame = Tn4Frame(0, 1, wire)
        value = frame.message.observation
        assert isinstance(value, HumidityObservation)
        self.assertIs(frame.thermostat_output, value.status)
        self.assertEqual(value.status.sensor_bytes, bytes.fromhex("81 82"))
        self.assertEqual(value.status.humidify_target_raw, 0x20)
        self.assertEqual(value.status.dehumidify_target_raw, 0x45)
        self.assertEqual(value.extension, b"\xfe")
        fields = frame.decoded
        fields.clear()
        self.assertEqual(frame.decoded["extension_hex"], "fe")
        self.assertIs(frame.message.observation, value)
        self.assertEqual(frame.message.to_bytes(), wire)
        assessment = assess_observation(value)
        assert assessment is not None
        self.assertIs(assessment.quality, DecodeQuality.PARTIAL)

    def test_packed_and_positional_identity_ignore_unsupported_padding(self) -> None:
        for wire, positional in (
            ("00 00 27 563412 00", False),
            ("00 00 27 563412 aabb 00", True),
        ):
            with self.subTest(wire=wire):
                message = Tn4Message(0x2E7, Tn4Address(0, 1), bytes.fromhex(wire))
                value = message.identity_block
                assert isinstance(value, IdentityBlock)
                self.assertIs(message.block_slots, value.slots)
                self.assertEqual(value.slots.positional, positional)
                self.assertEqual(value.product_number, 0x123456)
                self.assertEqual(value.z_number, 0)
                self.assertIsNone(value.j_number)
                self.assertIs(value.quality, DecodeQuality.COMPLETE)
                self.assertEqual(
                    DeviceIdentity.from_report(value),
                    DeviceIdentity(0x123456, None, 0, None),
                )
                if positional:
                    self.assertEqual(message.decoded["byte4_unsupported_raw"], 0xAA)

    def test_partial_identity_words_and_unmapped_slots_do_not_invent_values(
        self,
    ) -> None:
        for wire in ("00 00 01 ff", "00 00 80 ff", "00 00 00 ff"):
            with self.subTest(wire=wire):
                message = Tn4Message(0x2E7, Tn4Address(0, 1), bytes.fromhex(wire))
                value = message.identity_block
                assert isinstance(value, IdentityBlock)
                self.assertIs(value.quality, DecodeQuality.PARTIAL)
                self.assertIsNone(value.product_number)
                self.assertIsNone(DeviceIdentity.from_report(value))

    def test_ambiguous_and_truncated_are_not_usable_block_replies(self) -> None:
        address = Tn4Address(0, 1)
        expected = DeviceIdentity(1, None, None, None)
        for wire, kind, quality in (
            ("00 00 41 aa bb cc", AmbiguousBlock, DecodeQuality.PARTIAL),
            ("00 00 07 aa", TruncatedPayload, DecodeQuality.INVALID),
        ):
            with self.subTest(wire=wire):
                message = Tn4Message(0x2E7, address, bytes.fromhex(wire))
                value = message.observation
                self.assertIsInstance(value, kind)
                self.assertIsNone(message.block_slots)
                self.assertFalse(Tn4BlockQuery(address, 0).matches(message))
                with self.assertRaises(DeviceIdentityMismatchError):
                    check_identity(expected, message.identity_block)
                assessment = assess_observation(value)
                assert assessment is not None
                self.assertIs(assessment.quality, quality)
                if isinstance(value, TruncatedPayload):
                    self.assertEqual(
                        (value.offset, value.required, value.available),
                        (4, 5, 4),
                    )
                    self.assertEqual(
                        message.decoded,
                        {"truncated": "need_5_bytes_have_4"},
                    )

    def test_unknown_message_retains_opaque_bytes(self) -> None:
        message = Tn4Message(0x101, Tn4Address(0, 1), b"\x00\xc0\xff")
        self.assertEqual(
            message.observation,
            OpaquePayload(message.payload, named=False),
        )
        self.assertEqual(message.decoded, {})
