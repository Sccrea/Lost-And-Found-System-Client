# -*- coding: utf-8 -*-
"""锁控板串口通信封装。

核心 API（后续主程序可直接调用）：

    from locker import LockBoard

    board = LockBoard(port="COM3", address=1, channels=12)
    board.connect()
    status = board.read_status()
    print(status.states)                 # [LockState.OPEN, ...]
    result = board.open_lock(3)          # 打开 3 号锁
    board.disconnect()
"""

from __future__ import annotations

import os
import sys
import threading
import time
from typing import Callable, Iterable, List, Optional, Sequence

# 允许直接把本目录拷到主程序里使用；优先使用项目 vendor 目录中的 pyserial
try:
    import serial  # type: ignore
    from serial import SerialException  # type: ignore
except ImportError:  # pragma: no cover - 仅在缺少 pyserial 时执行
    _vendor = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "vendor"))
    if os.path.isdir(_vendor) and _vendor not in sys.path:
        sys.path.insert(0, _vendor)
    import serial  # type: ignore
    from serial import SerialException  # type: ignore

from .protocol import (
    BoardStatus,
    Frame,
    FrameKind,
    FrameParser,
    LockState,
    OpenResult,
    build_open,
    build_query_all,
    build_query_lock,
    decode_all_status,
    single_status_to_state,
    xor_checksum,
)

LogCallback = Callable[[str, str, str], None]


class LockBoardError(Exception):
    """锁控板通信/协议异常。"""


class NoResponseError(LockBoardError):
    """在规定时间内没有收到锁控板应答。"""


class ProtocolError(LockBoardError):
    """收到的数据帧不符合协议。"""


class LockBoard:
    """一块 RS485 锁控板。线程安全，可在轮询线程和开锁线程中共享。"""

    def __init__(
        self,
        port: str = "COM3",
        baudrate: int = 9600,
        address: int = 1,
        channels: int = 12,
        timeout: float = 0.35,
        invert: bool = False,
        logger: Optional[LogCallback] = None,
    ) -> None:
        if not 1 <= int(address) <= 99:
            raise ValueError("板地址必须在 1..99 之间")
        if not 1 <= int(channels) <= 24:
            raise ValueError("通道数必须在 1..24 之间")

        self.port = str(port)
        self.baudrate = int(baudrate)
        self.address = int(address)
        self.channels = int(channels)
        self.timeout = float(timeout)
        self.invert = bool(invert)
        self.logger = logger

        self._serial: Optional[serial.Serial] = None
        self._lock = threading.RLock()
        self._closed = True

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    @property
    def is_connected(self) -> bool:
        return bool(self._serial is not None and self._serial.is_open and not self._closed)

    def connect(self, verify: bool = True) -> None:
        """打开串口。verify=True 时会先读一次状态，确认板子在线。"""
        with self._lock:
            self.disconnect()
            try:
                self._serial = serial.Serial(
                    port=self.port,
                    baudrate=self.baudrate,
                    bytesize=serial.EIGHTBITS,
                    parity=serial.PARITY_NONE,
                    stopbits=serial.STOPBITS_ONE,
                    timeout=0.03,
                    write_timeout=0.6,
                )
            except (SerialException, OSError) as exc:
                self._serial = None
                raise LockBoardError("无法打开串口 %s：%s" % (self.port, exc)) from exc

            self._closed = False
            try:
                time.sleep(0.12)
                self._serial.reset_input_buffer()
                self._serial.reset_output_buffer()
                self._log("INFO", "", "已打开 %s @ %d 8N1，板地址 %d" %
                          (self.port, self.baudrate, self.address))
                if verify:
                    self.read_status()
            except Exception:
                self.disconnect()
                raise

    def disconnect(self) -> None:
        with self._lock:
            self._closed = True
            if self._serial is not None:
                try:
                    self._serial.close()
                except Exception:
                    pass
                self._serial = None

    close = disconnect

    def __enter__(self) -> "LockBoard":
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.disconnect()

    # ------------------------------------------------------------------
    # 读取状态
    # ------------------------------------------------------------------
    def read_status(self) -> BoardStatus:
        """读取整板 1..channels 路状态。"""
        with self._lock:
            self._ensure_open()
            query = build_query_all(self.address)
            frames = self._send_and_collect(
                query,
                timeout=self.timeout,
                stop_when=lambda f: (
                    f.kind == FrameKind.ALL_STATUS and f.address == self.address
                ),
                parser_mode="all",
            )
            matched = [
                f for f in frames
                if f.kind == FrameKind.ALL_STATUS and f.address == self.address
            ]
            if not matched:
                raise NoResponseError(
                    "板地址 %d 没有返回状态（检查 A/B 线、波特率、地址拨码）" %
                    self.address
                )
            frame = matched[-1]
            assert frame.status_bytes is not None
            states = decode_all_status(
                frame.status_bytes, channels=self.channels, invert=self.invert
            )
            return BoardStatus(
                address=self.address,
                channels=self.channels,
                states=states,
                status_bytes=frame.status_bytes,
                raw=frame.raw,
                port=self.port,
                invert=self.invert,
            )

    def read_lock(self, channel: int) -> LockState:
        """读取单个锁状态（只读）。"""
        self._validate_channel(channel)
        with self._lock:
            self._ensure_open()
            query = build_query_lock(self.address, channel)
            frames = self._send_and_collect(
                query,
                timeout=self.timeout,
                stop_when=lambda f: (
                    f.kind == FrameKind.LOCK_STATUS
                    and f.address == self.address
                    and f.lock == channel
                ),
                parser_mode="single",
            )
            matched = [
                f for f in frames
                if f.kind == FrameKind.LOCK_STATUS
                and f.address == self.address
                and f.lock == channel
            ]
            if not matched:
                raise NoResponseError("读取 %d 号锁状态超时" % channel)
            return single_status_to_state(matched[-1].status or 0, invert=self.invert)

    # ------------------------------------------------------------------
    # 开锁
    # ------------------------------------------------------------------
    def open_lock(self, channel: int, verify: bool = True, poll_timeout: float = 1.4) -> OpenResult:
        """打开指定锁。

        开锁是脉冲动作：板子给锁通电一段时间后自动断电，柜门需要手动/机械回位。
        返回结果中的 state_after 是动作后回读到的门状态。
        """
        self._validate_channel(channel)
        with self._lock:
            self._ensure_open()
            started = time.monotonic()

            state_before: Optional[LockState] = None
            if verify:
                try:
                    state_before = self.read_status().states[channel - 1]
                except LockBoardError:
                    state_before = None

            frame = build_open(self.address, channel)
            frames = self._send_and_collect(
                frame,
                timeout=0.35,
                stop_when=lambda f: (
                    f.kind == FrameKind.OPEN_ACK
                    and f.address == self.address
                    and f.lock == channel
                ),
            )
            ack = next(
                (f for f in frames
                 if f.kind == FrameKind.OPEN_ACK
                 and f.address == self.address
                 and f.lock == channel),
                None,
            )

            state_after: Optional[LockState] = None
            if verify:
                deadline = time.monotonic() + max(0.3, poll_timeout)
                while time.monotonic() < deadline:
                    time.sleep(0.10)
                    try:
                        current = self.read_status().states[channel - 1]
                    except LockBoardError:
                        continue
                    state_after = current
                    if current == LockState.OPEN:
                        break

            accepted = bool(ack is not None and (ack.status or 0) == 0x00)
            opened = state_after == LockState.OPEN

            if opened:
                message = "%d 号柜门已打开" % channel
            elif accepted:
                message = "锁板已接受开锁指令（%d 号），但门状态未变为打开" % channel
            elif ack is not None:
                message = "锁板应答异常：%s" % ack.hex
            else:
                message = "开锁未收到应答"

            result = OpenResult(
                channel=channel,
                success=bool(accepted or opened),
                message=message,
                ack=ack,
                state_before=state_before,
                state_after=state_after,
                accepted=accepted,
                opened=opened,
                elapsed=time.monotonic() - started,
            )
            self._log(
                "INFO", "",
                "开锁 %d：%s（%.0f ms）" % (channel, message, result.elapsed * 1000),
            )
            return result

    def open_all(self, verify: bool = True, poll_timeout: float = 1.8) -> OpenResult:
        """打开整块板全部锁（lock=0）。请只在确认安全时调用。"""
        with self._lock:
            self._ensure_open()
            started = time.monotonic()
            state_before = None
            if verify:
                try:
                    before = self.read_status()
                    state_before = (
                        LockState.OPEN if before.open_count > 0 else LockState.CLOSED
                    )
                except LockBoardError:
                    pass

            frame = build_open(self.address, 0x00)
            frames = self._send_and_collect(
                frame,
                timeout=0.4,
                stop_when=lambda f: (
                    f.kind == FrameKind.OPEN_ACK and f.address == self.address
                ),
            )
            ack = next(
                (f for f in frames
                 if f.kind == FrameKind.OPEN_ACK and f.address == self.address),
                None,
            )

            state_after = None
            if verify:
                deadline = time.monotonic() + max(0.4, poll_timeout)
                while time.monotonic() < deadline:
                    time.sleep(0.10)
                    try:
                        current = self.read_status()
                    except LockBoardError:
                        continue
                    state_after = (
                        LockState.OPEN if current.open_count > 0 else LockState.CLOSED
                    )
                    if current.all_closed is False:
                        break

            accepted = bool(ack is not None and (ack.status or 0) == 0x00)
            opened = state_after == LockState.OPEN
            success = bool(accepted or opened)
            result = OpenResult(
                channel=0,
                success=success,
                message="已发送全开指令" if success else "全开指令未确认",
                ack=ack,
                state_before=state_before,
                state_after=state_after,
                accepted=accepted,
                opened=opened,
                elapsed=time.monotonic() - started,
            )
            self._log("INFO", "", "全开：%s" % result.message)
            return result

    # ------------------------------------------------------------------
    # 扫描板地址
    # ------------------------------------------------------------------
    def scan_addresses(self, start: int = 1, end: int = 32, timeout: float = 0.12) -> List[int]:
        """只读扫描总线上的板地址，返回有应答的地址列表。"""
        with self._lock:
            self._ensure_open()
            original = self.address
            found: List[int] = []
            try:
                for address in range(max(1, start), min(99, end) + 1):
                    self.address = address
                    try:
                        self.read_status()
                    except LockBoardError:
                        continue
                    found.append(address)
                    self._log("INFO", "", "发现锁控板地址 %d" % address)
            finally:
                self.address = original
            return found

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _ensure_open(self) -> None:
        if not self.is_connected:
            raise LockBoardError("串口未连接")

    def _validate_channel(self, channel: int) -> None:
        if not 1 <= int(channel) <= self.channels:
            raise ValueError("锁通道必须在 1..%d 之间" % self.channels)

    def _send_and_collect(
        self,
        data: bytes,
        timeout: float,
        stop_when: Optional[Callable[[Frame], bool]] = None,
        parser_mode: str = "auto",
    ) -> List[Frame]:
        assert self._serial is not None
        parser = FrameParser(parser_mode)
        self._serial.reset_input_buffer()
        self._serial.write(data)
        self._serial.flush()
        self._log("TX", data.hex(" ").upper(), "")

        frames: List[Frame] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            waiting = self._serial.in_waiting
            chunk = self._serial.read(waiting if waiting > 0 else 1)
            if chunk:
                for frame in parser.feed(chunk):
                    frames.append(frame)
                    self._log("RX", frame.hex, frame.kind.value)
                    if stop_when is not None and stop_when(frame):
                        return frames
            else:
                time.sleep(0.004)
        return frames

    def _log(self, direction: str, data: str, note: str) -> None:
        if self.logger is None:
            return
        try:
            self.logger(direction, data, note)
        except Exception:
            pass


def scan_board_addresses(
    port: str,
    baudrate: int = 9600,
    start: int = 1,
    end: int = 32,
    timeout: float = 0.12,
    logger: Optional[LogCallback] = None,
) -> List[int]:
    """独立扫描函数：不依赖已有 LockBoard 实例。"""
    board = LockBoard(
        port=port,
        baudrate=baudrate,
        address=start,
        channels=12,
        timeout=timeout,
        logger=logger,
    )
    board.connect(verify=False)
    try:
        return board.scan_addresses(start=start, end=end, timeout=timeout)
    finally:
        board.disconnect()
