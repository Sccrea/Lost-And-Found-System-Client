# -*- coding: utf-8 -*-
"""锁控板命令行工具（便于联调和主程序集成前验证）。

示例：
    python locker_cli.py status
    python locker_cli.py status --json
    python locker_cli.py open 5 --yes
    python locker_cli.py monitor
    python locker_cli.py scan
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import List, Optional

from locker import LockBoard, LockBoardError, LockState, scan_board_addresses

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "files", "locker_gui.json")


def load_config() -> dict:
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def add_common_args(parser: argparse.ArgumentParser) -> None:
    cfg = load_config()
    parser.add_argument("--port", default=cfg.get("port", "COM3"),
                        help="串口，例如 COM3")
    parser.add_argument("--baud", type=int, default=cfg.get("baudrate", 9600),
                        help="波特率，默认 9600")
    parser.add_argument("--address", type=int, default=cfg.get("address", 1),
                        help="板地址，默认 1")
    parser.add_argument("--channels", type=int, default=cfg.get("channels", 12),
                        help="通道数，默认 12")
    parser.add_argument("--invert", action="store_true",
                        default=bool(cfg.get("invert", False)),
                        help="反转状态位（特殊锁型）")
    parser.add_argument("--verbose", action="store_true", help="打印 TX/RX 原始帧")


def make_logger(verbose: bool):
    if not verbose:
        return None

    def logger(direction: str, data: str, note: str) -> None:
        if direction in ("TX", "RX"):
            print("  %-2s %s%s" % (direction, data, ("  [%s]" % note) if note else ""))
        elif direction == "ERROR":
            print("  ERR %s" % data)

    return logger


def make_board(args) -> LockBoard:
    return LockBoard(
        port=args.port,
        baudrate=args.baud,
        address=args.address,
        channels=args.channels,
        invert=args.invert,
        logger=make_logger(args.verbose),
    )


def print_status(status) -> None:
    print("")
    print("板地址 %d · %s · %d 路" % (status.address, status.port, status.channels))
    print("原始帧  %s" % status.raw.hex(" ").upper())
    print("状态字节  s1(17-24)=%02X  s2(9-16)=%02X  s3(1-8)=%02X" %
          status.status_bytes)
    print("")
    print("  通道   状态     说明")
    print("  ----   ------   --------")
    for index, state in enumerate(status.states, 1):
        mark = "●" if state == LockState.CLOSED else "○" if state == LockState.OPEN else "?"
        print("  %4d   %s %-5s" % (index, mark, state.label))
    print("")
    print("汇总：已关闭 %d，已打开 %d，未知 %d" %
          (status.closed_count, status.open_count, status.unknown_count))
    print("")


def cmd_status(args) -> int:
    board = make_board(args)
    try:
        board.connect()
        status = board.read_status()
    except LockBoardError as exc:
        print("错误：%s" % exc, file=sys.stderr)
        return 1
    finally:
        board.disconnect()

    if args.json:
        print(json.dumps(status.as_dict(), ensure_ascii=False, indent=2))
    else:
        print_status(status)
    return 0


def cmd_open(args) -> int:
    channel = int(args.channel)
    if not args.yes:
        try:
            answer = input("确定打开 %d 号柜门？输入 yes 继续：" % channel).strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("yes", "y"):
            print("已取消")
            return 2

    board = make_board(args)
    try:
        board.connect()
        result = board.open_lock(channel)
    except LockBoardError as exc:
        print("错误：%s" % exc, file=sys.stderr)
        return 1
    finally:
        board.disconnect()

    print(("成功：" if result.success else "未确认：") + result.message)
    print("应答=%s 已接受=%s 已打开=%s 动作前=%s 动作后=%s 耗时=%.0fms" % (
        result.ack.hex if result.ack else "无",
        "是" if result.accepted else "否",
        "是" if result.opened else "否",
        result.state_before.label if result.state_before else "未知",
        result.state_after.label if result.state_after else "未知",
        result.elapsed * 1000,
    ))
    return 0 if result.success else 1


def cmd_open_all(args) -> int:
    if not args.yes:
        try:
            answer = input("确定打开全部柜门？此操作会解锁所有柜门！输入 yes 继续：").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("yes", "y"):
            print("已取消")
            return 2

    board = make_board(args)
    try:
        board.connect()
        result = board.open_all()
    except LockBoardError as exc:
        print("错误：%s" % exc, file=sys.stderr)
        return 1
    finally:
        board.disconnect()

    print(("成功：" if result.success else "未确认：") + result.message)
    return 0 if result.success else 1


def cmd_monitor(args) -> int:
    board = make_board(args)
    last = None
    try:
        board.connect()
        print("开始监视 %s（板地址 %d，%d 路），Ctrl+C 退出" %
              (args.port, args.address, args.channels))
        while True:
            status = board.read_status()
            signature = tuple(s.value for s in status.states)
            if signature != last:
                stamp = time.strftime("%H:%M:%S")
                parts = []
                for i, s in enumerate(status.states, 1):
                    parts.append("%d:%s" % (i, "关" if s == LockState.CLOSED else "开"))
                print("%s  %s" % (stamp, "  ".join(parts)))
                last = signature
            time.sleep(max(0.2, args.interval))
    except KeyboardInterrupt:
        print("\n已停止")
        return 0
    except LockBoardError as exc:
        print("错误：%s" % exc, file=sys.stderr)
        return 1
    finally:
        board.disconnect()


def cmd_scan(args) -> int:
    print("扫描 %s @ %d，地址 1..32（只读）…" % (args.port, args.baud))
    try:
        found = scan_board_addresses(
            port=args.port,
            baudrate=args.baud,
            start=1,
            end=32,
            timeout=0.14,
            logger=make_logger(args.verbose),
        )
    except Exception as exc:
        print("错误：%s" % exc, file=sys.stderr)
        return 1
    if found:
        print("发现锁控板地址：%s" % ", ".join(str(x) for x in found))
        return 0
    print("未发现锁控板")
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="RS485 锁控板命令行工具")
    sub = parser.add_subparsers(dest="command")

    p_status = sub.add_parser("status", help="读取全部锁状态")
    add_common_args(p_status)
    p_status.add_argument("--json", action="store_true", help="输出 JSON")
    p_status.set_defaults(func=cmd_status)

    p_open = sub.add_parser("open", help="打开指定柜门")
    add_common_args(p_open)
    p_open.add_argument("channel", type=int, help="锁通道号，从 1 开始")
    p_open.add_argument("--yes", action="store_true", help="跳过交互确认")
    p_open.set_defaults(func=cmd_open)

    p_all = sub.add_parser("open-all", help="打开全部柜门（危险）")
    add_common_args(p_all)
    p_all.add_argument("--yes", action="store_true", help="跳过交互确认")
    p_all.set_defaults(func=cmd_open_all)

    p_mon = sub.add_parser("monitor", help="持续监视状态变化")
    add_common_args(p_mon)
    p_mon.add_argument("--interval", type=float, default=0.8, help="轮询间隔秒")
    p_mon.set_defaults(func=cmd_monitor)

    p_scan = sub.add_parser("scan", help="只读扫描板地址")
    add_common_args(p_scan)
    p_scan.set_defaults(func=cmd_scan)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 2
    try:
        return int(args.func(args))
    except ValueError as exc:
        print("参数错误：%s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
