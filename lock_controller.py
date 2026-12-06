# -*- coding: utf-8 -*-
"""锁控（RS485 实米锁板）主程序适配层。

- 全局单例 LockController：后台线程周期读板，缓存每个柜门的开/关状态
- 业务柜号 → 板通道号：默认一一对应，可用 config.LOCKER_CHANNEL_MAP 覆盖
- 对外只暴露：open_locker() / states() / state_of() / wait_closed() / shutdown()
"""

import threading
import time

import config

try:
    from locker import LockBoard, LockBoardError
except Exception:  # pragma: no cover - 锁板模块缺失时降级
    LockBoard = None

    class LockBoardError(Exception):
        pass


_lock = threading.Lock()
_controller = None


def locker_ids():
    """本终端启用的柜门号（业务编号）。"""
    ids = getattr(config, "LOCKER_CHANNELS", None)
    if isinstance(ids, (list, tuple)) and ids:
        return [int(i) for i in ids]
    return list(range(1, 13))


def installed_ids():
    """已装锁的柜门号；未配置则视为全部已装。"""
    ids = getattr(config, "LOCKER_INSTALLED", None) or []
    try:
        return {int(i) for i in ids} or None
    except (TypeError, ValueError):
        return None


def channel_of(locker_id):
    """业务柜号 → 锁板通道号。"""
    mapping = getattr(config, "LOCKER_CHANNEL_MAP", None) or {}
    try:
        return int(mapping.get(str(locker_id), locker_id))
    except (TypeError, ValueError):
        return int(locker_id)


class LockController:
    def __init__(self):
        self.port = getattr(config, "LOCKER_PORT", "") or ""
        self.baudrate = int(getattr(config, "LOCKER_BAUDRATE", 9600))
        self.address = int(getattr(config, "LOCKER_BOARD_ADDRESS", 1))
        self.channels = int(getattr(config, "LOCKER_COUNT", 12))
        self.poll_interval = float(getattr(config, "LOCKER_POLL_SEC", 0.8))

        self._board = None
        self._states = {}          # channel -> "open" / "closed" / "unknown"
        self._raw = ""
        self._error = ""
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None

    # ------------------------------------------------------------ 连接
    def _connect_locked(self):
        if self._board is not None:
            return self._board
        if LockBoard is None:
            raise LockBoardError("缺少 locker 模块（pyserial 未安装？）")

        ports = [self.port] if self.port else []
        ports += ["/dev/ttyUSB0", "/dev/ttyUSB1", "/dev/serial0", "COM3", "COM4"]
        last_error = None
        tried = []
        for port in ports:
            if not port or port in tried:
                continue
            tried.append(port)
            try:
                board = LockBoard(port=port, baudrate=self.baudrate,
                                  address=self.address, channels=self.channels)
                board.connect()
                self.port = port
                self._board = board
                self._error = ""
                print("[锁控] 已连接锁板：%s（地址 %d，%d 路）" % (port, self.address, self.channels))
                return board
            except Exception as exc:      # 串口不存在/无应答
                last_error = exc
                continue
        raise LockBoardError("锁板连接失败：%s" % (last_error or "无可用串口"))

    def _board_or_raise(self):
        with self._lock:
            return self._connect_locked()

    # ------------------------------------------------------------ 状态读取
    def refresh(self):
        """读一次板状态，更新缓存；返回是否成功。"""
        try:
            board = self._board_or_raise()
            status = board.read_status()
        except Exception as exc:
            with self._lock:
                self._error = "%s: %s" % (type(exc).__name__, exc)
                if self._board is not None:
                    try:
                        self._board.disconnect()
                    except Exception:
                        pass
                    self._board = None
            return False

        states = {}
        for index, state in enumerate(status.states, 1):
            value = getattr(state, "value", state)
            states[index] = value if value in ("open", "closed", "unknown") else "unknown"
        with self._lock:
            self._states = states
            self._raw = status.raw.hex(" ")
            self._error = ""
        return True

    def states(self):
        """{业务柜号: 'open' | 'closed' | 'unknown'}"""
        with self._lock:
            cached = dict(self._states)
        result = {}
        installed = installed_ids()
        for locker_id in locker_ids():
            if installed is not None and locker_id not in installed:
                result[locker_id] = "unknown"      # 没装锁的柜门没有门磁反馈
                continue
            result[locker_id] = cached.get(channel_of(locker_id), "unknown")
        return result

    def state_of(self, locker_id):
        return self.states().get(int(locker_id), "unknown")

    # ------------------------------------------------------------ 开锁
    def open_locker(self, locker_id):
        """开锁，返回 (ok, message)。"""
        channel = channel_of(locker_id)
        try:
            board = self._board_or_raise()
        except Exception as exc:
            return False, "锁板未连接：%s" % exc

        try:
            result = board.open_lock(channel)
        except Exception as exc:
            return False, "开锁失败：%s" % exc

        if getattr(result, "accepted", False):
            self.refresh()
            return True, "%d 号柜门已打开" % locker_id
        return False, str(getattr(result, "message", "") or "锁板未接受开锁指令")

    # ------------------------------------------------------------ 等待关门
    def wait_closed(self, locker_id, timeout, on_tick=None):
        """轮询直到柜门关闭；返回 True=已关闭，False=超时。"""
        deadline = time.monotonic() + float(timeout)
        channel = channel_of(locker_id)
        while time.monotonic() < deadline:
            if self.refresh():
                state = self._states.get(channel, "unknown")
                if state == "closed":
                    return True
            if on_tick:
                try:
                    on_tick(self.state_of(locker_id))
                except Exception:
                    pass
            time.sleep(0.5)
        return False

    # ------------------------------------------------------------ 后台轮询
    def start(self):
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._poll_loop, name="lock-poll", daemon=True)
        self._thread.start()

    def _poll_loop(self):
        while not self._stop.is_set():
            self.refresh()
            self._stop.wait(self.poll_interval)

    def shutdown(self):
        self._stop.set()
        with self._lock:
            if self._board is not None:
                try:
                    self._board.disconnect()
                except Exception:
                    pass
                self._board = None


def get_controller():
    global _controller
    if _controller is None:
        with _lock:
            if _controller is None:
                _controller = LockController()
                _controller.refresh()      # 先同步连一次，启动即可用
                _controller.start()
    return _controller
