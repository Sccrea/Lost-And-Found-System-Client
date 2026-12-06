# -*- coding: utf-8 -*-
"""RS485 锁控板协议（实米/通用 8A-80 协议）。

已验证硬件：
    端口      COM3 (CH340 USB-RS485)
    串口参数  9600, 8, N, 1
    板地址    1
    通道      12（锁控板本身为 24 路协议，返回 3 个状态字节）

帧格式：
    查询全部  80 01 00 33 B2
    查询单锁  80 01 0B 33 ...
    开锁      8A 01 0B 11 ...
    开锁应答  8A 01 0B 00 80
    状态应答  80 01 [17-24] [9-16] [1-8] 33 XX

状态位：1 = 关闭，0 = 打开。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional, Sequence, Tuple


class LockState(str, Enum):
    OPEN = "open"
    CLOSED = "closed"
    UNKNOWN = "unknown"

    @property
    def label(self) -> str:
        return {
            LockState.OPEN: "已打开",
            LockState.CLOSED: "已关闭",
            LockState.UNKNOWN: "未知",
        }[self]


class FrameKind(str, Enum):
    ALL_STATUS = "all_status"
    LOCK_STATUS = "lock_status"
    OPEN_ACK = "open_ack"
    EVENT = "event"
    UNKNOWN = "unknown"


def xor_checksum(data: Sequence[int]) -> int:
    value = 0
    for item in data:
        value ^= int(item) & 0xFF
    return value & 0xFF


def build_query_all(address: int) -> bytes:
    """查询整块板所有锁状态。"""
    body = bytes((0x80, address & 0xFF, 0x00, 0x33))
    return body + bytes((xor_checksum(body),))


def build_query_lock(address: int, lock: int) -> bytes:
    """查询单个锁状态（只读，不会动作）。"""
    body = bytes((0x80, address & 0xFF, lock & 0xFF, 0x33))
    return body + bytes((xor_checksum(body),))


def build_open(address: int, lock: int) -> bytes:
    """开锁。lock=0 表示打开该板全部锁。"""
    body = bytes((0x8A, address & 0xFF, lock & 0xFF, 0x11))
    return body + bytes((xor_checksum(body),))


def frame_bytes(frame: "Frame") -> bytes:
    return frame.raw


@dataclass(frozen=True)
class Frame:
    kind: FrameKind
    address: int
    raw: bytes
    lock: Optional[int] = None
    status: Optional[int] = None
    status_bytes: Optional[Tuple[int, int, int]] = None

    @property
    def hex(self) -> str:
        return " ".join("%02X" % b for b in self.raw)

    @property
    def checksum_ok(self) -> bool:
        return len(self.raw) >= 2 and xor_checksum(self.raw[:-1]) == self.raw[-1]


def _try_frame(buf: bytearray, mode: str = "auto") -> Optional[Tuple[Frame, int]]:
    """尝试从缓冲区头部解析一帧，返回 (frame, consumed) 或 None。

    mode:
        all    - 正在等整板状态帧（80 ... 33），优先按 7 字节解析
        single - 正在等单锁状态帧（80 ...），优先按 5 字节解析
        auto   - 自动判断（用于开锁应答等短帧）
    """
    if len(buf) < 5:
        return None

    # 跳过帧头之前的杂散字节
    while buf and buf[0] not in (0x80, 0x82, 0x8A):
        del buf[0]
    if len(buf) < 5:
        return None

    header = buf[0]

    # 80 查询应答：整板 7 字节，单锁 5 字节
    if header == 0x80:
        # 整板状态：80 addr s1 s2 s3 33 chk
        if len(buf) >= 7 and buf[5] == 0x33 and xor_checksum(buf[:6]) == buf[6]:
            raw = bytes(buf[:7])
            frame = Frame(
                kind=FrameKind.ALL_STATUS,
                address=raw[1],
                raw=raw,
                status_bytes=(raw[2], raw[3], raw[4]),
            )
            return frame, 7

        single_ok = xor_checksum(buf[:4]) == buf[4]

        if mode == "all":
            # 整板帧没凑够 7 字节时不能提前按 5 字节吃掉，
            # 否则状态字节恰好让前 5 字节校验通过时会误判。
            if len(buf) < 7:
                return None
            if single_ok:
                raw = bytes(buf[:5])
                return Frame(
                    kind=FrameKind.LOCK_STATUS,
                    address=raw[1],
                    raw=raw,
                    lock=raw[2],
                    status=raw[3],
                ), 5
            del buf[0]
            return _try_frame(buf, mode)

        if mode == "single":
            if single_ok:
                raw = bytes(buf[:5])
                return Frame(
                    kind=FrameKind.LOCK_STATUS,
                    address=raw[1],
                    raw=raw,
                    lock=raw[2],
                    status=raw[3],
                ), 5
            if len(buf) < 7:
                return None
            del buf[0]
            return _try_frame(buf, mode)

        # auto
        if single_ok:
            raw = bytes(buf[:5])
            return Frame(
                kind=FrameKind.LOCK_STATUS,
                address=raw[1],
                raw=raw,
                lock=raw[2],
                status=raw[3],
            ), 5
        if len(buf) < 7:
            return None
        del buf[0]
        return _try_frame(buf, mode)

    # 8A 开锁应答 / 82 主动事件：都是 5 字节
    if xor_checksum(buf[:4]) == buf[4]:
        raw = bytes(buf[:5])
        frame = Frame(
            kind=FrameKind.OPEN_ACK if header == 0x8A else FrameKind.EVENT,
            address=raw[1],
            raw=raw,
            lock=raw[2],
            status=raw[3],
        )
        return frame, 5

    if len(buf) < 7:
        return None
    del buf[0]
    return _try_frame(buf, mode)


class FrameParser:
    """增量解析串口字节流。"""

    def __init__(self, mode: str = "auto") -> None:
        self.mode = mode
        self._buf = bytearray()
        self.bad_bytes = 0

    def feed(self, data: bytes) -> List[Frame]:
        self._buf.extend(data)
        frames: List[Frame] = []
        while True:
            item = _try_frame(self._buf, self.mode)
            if item is None:
                break
            frame, consumed = item
            del self._buf[:consumed]
            frames.append(frame)
        return frames

    def clear(self) -> None:
        self._buf.clear()


def decode_all_status(
    status_bytes: Sequence[int],
    channels: int = 12,
    invert: bool = False,
) -> List[LockState]:
    """把整板应答的 3 个状态字节解码为 1..channels 的状态。

    参数顺序固定为 s1(17-24), s2(9-16), s3(1-8)。
    """
    if len(status_bytes) != 3:
        raise ValueError("需要 3 个状态字节")
    if not 1 <= channels <= 24:
        raise ValueError("channels 必须在 1..24 之间")

    s1, s2, s3 = (int(status_bytes[0]) & 0xFF,
                  int(status_bytes[1]) & 0xFF,
                  int(status_bytes[2]) & 0xFF)
    states: List[LockState] = []
    for channel in range(1, channels + 1):
        if channel <= 8:
            bit = (s3 >> (channel - 1)) & 1
        elif channel <= 16:
            bit = (s2 >> (channel - 9)) & 1
        else:
            bit = (s1 >> (channel - 17)) & 1
        closed = bool(bit) ^ bool(invert)
        states.append(LockState.CLOSED if closed else LockState.OPEN)
    return states


def single_status_to_state(status: int, invert: bool = False) -> LockState:
    """单锁查询应答：11 关，00 开（按实测硬件）。"""
    closed = bool(int(status) & 0xFF) ^ bool(invert)
    return LockState.CLOSED if closed else LockState.OPEN


@dataclass
class BoardStatus:
    address: int
    channels: int
    states: List[LockState]
    status_bytes: Tuple[int, int, int]
    raw: bytes
    timestamp: float = field(default_factory=time.time)
    port: str = ""
    invert: bool = False

    @property
    def closed_count(self) -> int:
        return sum(1 for s in self.states if s == LockState.CLOSED)

    @property
    def open_count(self) -> int:
        return sum(1 for s in self.states if s == LockState.OPEN)

    @property
    def unknown_count(self) -> int:
        return sum(1 for s in self.states if s == LockState.UNKNOWN)

    @property
    def all_closed(self) -> bool:
        return self.closed_count == len(self.states)

    def as_dict(self) -> dict:
        return {
            "address": self.address,
            "channels": self.channels,
            "port": self.port,
            "timestamp": self.timestamp,
            "timestamp_iso": time.strftime(
                "%Y-%m-%d %H:%M:%S", time.localtime(self.timestamp)
            ),
            "status_bytes": list(self.status_bytes),
            "raw": self.raw.hex(" ").upper(),
            "closed": self.closed_count,
            "open": self.open_count,
            "locks": [
                {"channel": i + 1, "state": s.value, "label": s.label}
                for i, s in enumerate(self.states)
            ],
        }


@dataclass
class OpenResult:
    channel: int
    success: bool
    message: str
    ack: Optional[Frame] = None
    state_before: Optional[LockState] = None
    state_after: Optional[LockState] = None
    accepted: bool = False
    opened: bool = False
    elapsed: float = 0.0

    def as_dict(self) -> dict:
        return {
            "channel": self.channel,
            "success": self.success,
            "accepted": self.accepted,
            "opened": self.opened,
            "message": self.message,
            "ack": self.ack.hex if self.ack else None,
            "state_before": self.state_before.value if self.state_before else None,
            "state_after": self.state_after.value if self.state_after else None,
            "elapsed": self.elapsed,
        }
