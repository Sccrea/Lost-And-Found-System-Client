# -*- coding: utf-8 -*-
"""关柜门提示界面：开柜后必须关好门，检测到关闭自动返回主界面。

- 没有手动返回按钮（避免用户没关门就离开）
- 默认 30 秒超时也会返回主界面（config.LOCKER_CLOSE_TIMEOUT_SEC）
"""

import time

import tkinter as tk

import config
import lock_controller
import screen_saver


class CloseDoorScreen:
    def __init__(self, root, locker_id, action="store", on_done=None):
        self.root = root
        self.locker_id = int(locker_id)
        self.action = action              # store / take
        self.on_done = on_done
        self.finished = False
        self.started = time.monotonic()
        self.timeout = float(getattr(config, "LOCKER_CLOSE_TIMEOUT_SEC", 30))
        self._after_id = None

    # ------------------------------------------------------------ 显示
    def show(self):
        screen_saver.activity()
        for widget in self.root.winfo_children():
            widget.destroy()

        frame = tk.Frame(self.root, bg='#f0f0f0')
        frame.pack(expand=True, fill='both')

        tk.Label(frame, text="请关闭 %d 号柜的柜门" % self.locker_id,
                 bg='#f0f0f0', fg='#1f6feb', font=('微软雅黑', 40, 'bold')).pack(pady=(70, 10))

        action_text = "放入物品后关门" if self.action == "store" else "取出物品后关门"
        tk.Label(frame, text=action_text, bg='#f0f0f0', fg='#444444',
                 font=('微软雅黑', 24)).pack(pady=(0, 24))

        self.state_label = tk.Label(frame, text="正在检测柜门状态…", bg='#f0f0f0',
                                    fg='#666666', font=('微软雅黑', 28, 'bold'))
        self.state_label.pack(pady=(0, 12))

        self.hint_label = tk.Label(frame, text="", bg='#f0f0f0', fg='#9E9E9E',
                                   font=('微软雅黑', 18))
        self.hint_label.pack()

        self._tick()

    # ------------------------------------------------------------ 轮询
    def _tick(self):
        if self.finished:
            return

        state = "unknown"
        try:
            state = lock_controller.get_controller().state_of(self.locker_id)
        except Exception:
            state = "unknown"

        if state == "closed":
            self._finish("closed")
            return

        elapsed = time.monotonic() - self.started
        remain = max(0, int(self.timeout - elapsed))

        if state == "open":
            self.state_label.config(text="柜门已打开，等待关闭…", fg='#F5A623')
        else:
            self.state_label.config(text="检测中…", fg='#666666')
        self.hint_label.config(text="关好柜门后会自动返回主界面 · %d 秒后自动返回" % remain)

        if elapsed >= self.timeout:
            self._finish("timeout")
            return

        self._after_id = self.root.after(500, self._tick)

    def _finish(self, reason):
        if self.finished:
            return
        self.finished = True
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:
                pass
        if reason == "closed":
            self.state_label.config(text="柜门已关闭", fg='#2e9e5b')
            self.root.update_idletasks()
            self.root.after(400, lambda: self._done(reason))
        else:
            self._done(reason)

    def _done(self, reason):
        if self.on_done:
            self.on_done(reason)


def wait_close(root, locker_id, action, on_done):
    """便捷入口：显示关柜门界面。"""
    screen = CloseDoorScreen(root, locker_id, action=action, on_done=on_done)
    screen.show()
    return screen
