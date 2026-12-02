# -*- coding: utf-8 -*-
import unittest

from locker.protocol import (
    FrameKind,
    FrameParser,
    LockState,
    build_open,
    build_query_all,
    build_query_lock,
    decode_all_status,
    single_status_to_state,
    xor_checksum,
)


class ProtocolTest(unittest.TestCase):
    def test_checksum(self):
        self.assertEqual(xor_checksum(bytes.fromhex("80 01 00 33")), 0xB2)
        self.assertEqual(xor_checksum(bytes.fromhex("8A 01 0B 11")), 0x91)

    def test_build_frames(self):
        self.assertEqual(build_query_all(1), bytes.fromhex("80 01 00 33 B2"))
        self.assertEqual(build_query_lock(1, 11), bytes.fromhex("80 01 0B 33 B9"))
        self.assertEqual(build_open(1, 11), bytes.fromhex("8A 01 0B 11 91"))
        self.assertEqual(build_open(1, 1), bytes.fromhex("8A 01 01 11 9B"))
        self.assertEqual(build_open(1, 0), bytes.fromhex("8A 01 00 11 9A"))

    def test_decode_12_after_closing_11_12(self):
        states = decode_all_status((0x00, 0x0C, 0x00), channels=12)
        self.assertEqual(len(states), 12)
        for i in range(10):
            self.assertEqual(states[i], LockState.OPEN)
        self.assertEqual(states[10], LockState.CLOSED)
        self.assertEqual(states[11], LockState.CLOSED)

    def test_decode_12_after_opening_11(self):
        states = decode_all_status((0x00, 0x08, 0x00), channels=12)
        self.assertEqual(states[10], LockState.OPEN)
        self.assertEqual(states[11], LockState.CLOSED)

    def test_decode_all_zero(self):
        states = decode_all_status((0x00, 0x00, 0x00), channels=12)
        self.assertTrue(all(s == LockState.OPEN for s in states))

    def test_decode_24_doc_example(self):
        # 文档示例：FE FE FE 表示 1、9、17 号打开
        states = decode_all_status((0xFE, 0xFE, 0xFE), channels=24)
        self.assertEqual(states[0], LockState.OPEN)
        self.assertEqual(states[8], LockState.OPEN)
        self.assertEqual(states[16], LockState.OPEN)
        self.assertEqual(states[1], LockState.CLOSED)

    def test_single_status(self):
        self.assertEqual(single_status_to_state(0x11), LockState.CLOSED)
        self.assertEqual(single_status_to_state(0x00), LockState.OPEN)

    def test_parse_all_status(self):
        parser = FrameParser()
        frames = parser.feed(bytes.fromhex("80 01 00 0C 00 33 BE"))
        self.assertEqual(len(frames), 1)
        frame = frames[0]
        self.assertEqual(frame.kind, FrameKind.ALL_STATUS)
        self.assertEqual(frame.address, 1)
        self.assertEqual(frame.status_bytes, (0x00, 0x0C, 0x00))
        self.assertTrue(frame.checksum_ok)

    def test_parse_mixed_stream(self):
        # 实机测试时抓到的连续帧：开锁应答 + 事件 + 查询应答
        data = bytes.fromhex(
            "8A 01 0B 00 80 82 01 0B 00 88 80 01 0B 00 8A"
        )
        frames = FrameParser().feed(data)
        self.assertEqual([f.kind for f in frames], [
            FrameKind.OPEN_ACK, FrameKind.EVENT, FrameKind.LOCK_STATUS
        ])
        self.assertEqual(frames[0].lock, 11)
        self.assertEqual(frames[0].status, 0x00)
        self.assertEqual(frames[2].lock, 11)
        self.assertEqual(frames[2].status, 0x00)

    def test_parse_skips_noise(self):
        parser = FrameParser()
        frames = parser.feed(bytes.fromhex("00 FF 80 01 00 00 00 33 B2"))
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].kind, FrameKind.ALL_STATUS)

    def test_split_stream(self):
        parser = FrameParser()
        data = bytes.fromhex("80 01 00 0C 00 33 BE")
        frames = []
        for b in data:
            frames.extend(parser.feed(bytes([b])))
        self.assertEqual(len(frames), 1)

    def test_all_status_ambiguous_with_single(self):
        # 前 5 字节恰好也能通过单锁帧校验，必须等 7 字节按整板帧解析
        # 80 01 00 00 81 33 33 -> 8 号锁关闭，其余打开
        data = bytes.fromhex("80 01 00 00 81 33 33")
        parser = FrameParser("all")
        frames = []
        for b in data:
            frames.extend(parser.feed(bytes([b])))
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].kind, FrameKind.ALL_STATUS)
        self.assertEqual(frames[0].status_bytes, (0x00, 0x00, 0x81))

    def test_single_mode(self):
        frames = FrameParser("single").feed(bytes.fromhex("80 01 0B 11 9B"))
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].kind, FrameKind.LOCK_STATUS)
        self.assertEqual(frames[0].lock, 11)
        self.assertEqual(frames[0].status, 0x11)

    def test_invert(self):
        states = decode_all_status((0x00, 0x00, 0x00), channels=2, invert=True)
        self.assertTrue(all(s == LockState.CLOSED for s in states))


if __name__ == "__main__":
    unittest.main()
