# -*- coding: utf-8 -*-
"""智能失物招领柜 RS485 锁控板核心模块。"""

from .board import (
    LockBoard,
    LockBoardError,
    NoResponseError,
    ProtocolError,
    scan_board_addresses,
)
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
    xor_checksum,
)

__all__ = [
    "LockBoard",
    "LockBoardError",
    "NoResponseError",
    "ProtocolError",
    "scan_board_addresses",
    "BoardStatus",
    "Frame",
    "FrameKind",
    "FrameParser",
    "LockState",
    "OpenResult",
    "build_open",
    "build_query_all",
    "build_query_lock",
    "decode_all_status",
    "xor_checksum",
]
