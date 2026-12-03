import unittest

from tekmar_tn4.protocol.packet import TYPE_TN4, TYPE_TRPC, Packet
from tekmar_tn4.protocol.tpck import EOF, ESC, SOF, TpckParser, serialize


class TpckTest(unittest.TestCase):
    def test_stock_native_and_escaped_trpc_interleave_across_single_bytes(self) -> None:
        parser = TpckParser(strict_checksum=True)
        expected = []
        wire = bytearray()
        for length in (ESC, EOF):
            body = bytes((0, 8, 0, 0, 0, 0, 0x12, 0x30, 0, length - 10)) + bytes(
                (SOF,),
            ) * (length - 10)
            for packet, literal in [
                (Packet(TYPE_TN4, body), True),
                (Packet(TYPE_TRPC, bytes(length)), False),
            ]:
                expected.append(packet)
                wire.extend(serialize(packet, literal_header=literal))
        received = [reply for b in wire if (reply := parser.feed(b)) is not None]
        assert received == expected

    def test_485_stuffs_checksum_but_not_type(self) -> None:
        packet = Packet(EOF, b"")
        frame = bytes.fromhex("ca00352f3535")
        assert serialize(packet, literal_header=True) == frame
        assert TpckParser(literal_header=True).feed_many(frame) == [packet]
        assert serialize(packet) == bytes.fromhex("ca002f352f3535")

    def test_only_unescaped_eof_terminates_a_complete_frame(self) -> None:
        packet = Packet(TYPE_TRPC, bytes([EOF]))
        frame = serialize(packet)
        for invalid in (
            frame.replace(bytes([ESC, EOF]), bytes([EOF]), 1),
            frame[:-1] + bytes([ESC, EOF]),
            frame[:-1] + b"\x01" + frame[-1:],
        ):
            with self.subTest(invalid=invalid):
                assert TpckParser().feed_many(invalid + frame) == [packet]

    def test_tpck_round_trip_with_escaped_bytes(self) -> None:
        packet = Packet(TYPE_TRPC, bytes([SOF, EOF, ESC, 0x00]))

        frame = serialize(packet)

        assert frame.startswith(bytes([SOF]))
        assert bytes([ESC, SOF]) in frame
        assert bytes([ESC, EOF]) in frame
        assert bytes([ESC, ESC]) in frame
        assert TpckParser().feed_many(frame) == [packet]

    def test_tpck_parser_handles_split_frames(self) -> None:
        packet = Packet(TYPE_TRPC, b"\x01\x02\x03")
        frame = serialize(packet)
        parser = TpckParser()

        assert parser.feed_many(frame[:3]) == []
        assert parser.feed_many(frame[3:]) == [packet]

    def test_tpck_parser_ignores_bad_checksum_by_default(self) -> None:
        packet = Packet(TYPE_TRPC, b"\x01\x02\x03")
        frame = bytearray(serialize(packet))
        frame[-2] ^= 0xFF

        assert TpckParser().feed_many(frame) == []
