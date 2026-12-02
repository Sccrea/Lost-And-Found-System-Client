# -*- coding: utf-8 -*-
"""智能失物招领柜 · RS485 锁控板调试台（核心功能演示界面）。

运行：
    python locker_gui.py
"""

from __future__ import annotations

import json
import os
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Dict, List, Optional

from serial.tools import list_ports

from locker import BoardStatus, LockBoard, LockBoardError, LockState

APP_TITLE = "智能失物招领柜 · 锁控台"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "files", "locker_gui.json")

BG = "#F4F6FA"
WHITE = "#FFFFFF"
TEXT = "#1F2937"
MUTED = "#6B7280"
BORDER = "#E5E7EB"
BLUE = "#2563EB"
BLUE_DARK = "#1D4ED8"
BLUE_LIGHT = "#EFF6FF"
GREEN = "#15803D"
GREEN_BG = "#ECFDF3"
ORANGE = "#C2410C"
ORANGE_BG = "#FFF7ED"
RED = "#B91C1C"
RED_BG = "#FEF2F2"
GRAY_BG = "#F3F4F6"
DARK = "#0F172A"

FONT = "Microsoft YaHei UI"
FONT_MONO = "Consolas"


class ScrollableFrame(tk.Frame):
    """带纵向滚动的容器。"""

    def __init__(self, master, bg=BG, **kwargs):
        super().__init__(master, bg=bg, **kwargs)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner.bind("<Configure>", self._on_inner_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Enter>", self._bind_wheel)
        self.canvas.bind("<Leave>", self._unbind_wheel)

    def _on_inner_configure(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self.after_idle(self._update_scrollbar)

    def _on_canvas_configure(self, event):
        self.canvas.itemconfigure(self._window, width=event.width)
        self.after_idle(self._update_scrollbar)

    def _update_scrollbar(self):
        need = self.inner.winfo_reqheight() > self.canvas.winfo_height() + 1
        mapped = bool(self.scrollbar.winfo_ismapped())
        if need and not mapped:
            self.scrollbar.pack(side="right", fill="y")
        elif not need and mapped:
            self.scrollbar.pack_forget()

    def _bind_wheel(self, _event=None):
        self.canvas.bind_all("<MouseWheel>", self._on_wheel)

    def _unbind_wheel(self, _event=None):
        self.canvas.unbind_all("<MouseWheel>")

    def _on_wheel(self, event):
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")


class LockerApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1180x790")
        self.minsize(1040, 700)
        self.configure(bg=BG)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        try:
            self.tk.call("tk", "scaling", 1.15)
        except Exception:
            pass

        self.cfg = self._load_config()
        self.board: Optional[LockBoard] = None
        self.status: Optional[BoardStatus] = None
        self.cards: Dict[int, dict] = {}
        self._poll_stop = threading.Event()
        self._poll_thread: Optional[threading.Thread] = None
        self._alive = True
        self._busy = False
        self._connecting = False
        self._error_count = 0
        self._last_scan: Optional[List[int]] = None

        self.port_var = tk.StringVar(value=self.cfg.get("port", "COM3"))
        self.baud_var = tk.StringVar(value=str(self.cfg.get("baudrate", 9600)))
        self.addr_var = tk.StringVar(value=str(self.cfg.get("address", 1)))
        self.channels_var = tk.StringVar(value=str(self.cfg.get("channels", 12)))
        self.invert_var = tk.BooleanVar(value=bool(self.cfg.get("invert", False)))
        self.auto_poll_var = tk.BooleanVar(value=bool(self.cfg.get("auto_poll", True)))
        self.confirm_var = tk.BooleanVar(value=bool(self.cfg.get("confirm_open", True)))

        self._build_style()
        self._build_ui()
        self._refresh_ports()
        self._rebuild_cards()
        self._set_connected_ui(False)
        self.after(350, self._auto_connect)

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------
    def _load_config(self) -> dict:
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_config(self) -> None:
        data = {
            "port": self.port_var.get().strip(),
            "baudrate": int(self.baud_var.get() or 9600),
            "address": int(self.addr_var.get() or 1),
            "channels": int(self.channels_var.get() or 12),
            "invert": bool(self.invert_var.get()),
            "auto_poll": bool(self.auto_poll_var.get()),
            "confirm_open": bool(self.confirm_var.get()),
        }
        try:
            os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
            with open(CONFIG_FILE, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 样式
    # ------------------------------------------------------------------
    def _build_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "TCombobox",
            fieldbackground=WHITE,
            background=WHITE,
            foreground=TEXT,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            arrowcolor=MUTED,
            padding=4,
        )
        style.map("TCombobox", fieldbackground=[("readonly", WHITE)])
        style.configure("TSpinbox", fieldbackground=WHITE, foreground=TEXT,
                        bordercolor=BORDER, arrowcolor=MUTED, padding=3)
        style.configure("TCheckbutton", background=WHITE, foreground=TEXT,
                        font=(FONT, 9), focuscolor=WHITE)
        style.map("TCheckbutton", background=[("active", WHITE)])
        style.configure("Vertical.TScrollbar", background="#CBD5E1",
                        troughcolor=BG, bordercolor=BG, arrowcolor=MUTED)

    # ------------------------------------------------------------------
    # 界面
    # ------------------------------------------------------------------
    def _build_ui(self):
        self._build_header()

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=16, pady=(12, 8))

        left = tk.Frame(body, bg=BG, width=278)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)

        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=(14, 0))

        self._build_connection_card(left)
        self._build_options_card(left)

        self._build_summary(right)
        self._build_locker_area(right)
        self._build_log(right)

        self.statusbar = tk.Label(
            self, text="就绪", bg=WHITE, fg=MUTED, anchor="w",
            font=(FONT, 9), padx=18, pady=6, highlightthickness=1,
            highlightbackground=BORDER,
        )
        self.statusbar.pack(fill="x", side="bottom")

    def _build_header(self):
        header = tk.Frame(self, bg=WHITE, height=72, highlightthickness=1,
                          highlightbackground=BORDER)
        header.pack(fill="x", side="top")
        header.pack_propagate(False)

        logo = tk.Canvas(header, width=38, height=38, bg=WHITE,
                         highlightthickness=0)
        logo.pack(side="left", padx=(18, 10), pady=17)
        logo.create_rectangle(0, 0, 38, 38, fill=BLUE, outline=BLUE)
        # 白色挂锁图标
        logo.create_arc(10, 6, 28, 25, start=0, extent=180,
                        style="arc", outline=WHITE, width=2)
        logo.create_line(10, 15, 10, 20, fill=WHITE, width=2)
        logo.create_line(28, 15, 28, 20, fill=WHITE, width=2)
        logo.create_rectangle(9, 19, 29, 31, fill=WHITE, outline=WHITE)
        logo.create_oval(17, 23, 21, 27, fill=BLUE, outline=BLUE)

        titles = tk.Frame(header, bg=WHITE)
        titles.pack(side="left", pady=13)
        tk.Label(titles, text="智能失物招领柜", bg=WHITE, fg=TEXT,
                 font=(FONT, 15, "bold"), anchor="w").pack(anchor="w")
        tk.Label(titles, text="RS485 锁控台 · 实米 24 路锁控板", bg=WHITE,
                 fg=MUTED, font=(FONT, 9), anchor="w").pack(anchor="w")

        self.status_pill = tk.Label(
            header, text="● 未连接", bg=GRAY_BG, fg=MUTED,
            font=(FONT, 9, "bold"), padx=14, pady=6,
        )
        self.status_pill.pack(side="right", padx=18)

        self.header_hint = tk.Label(
            header, text="", bg=WHITE, fg=MUTED, font=(FONT, 9),
        )
        self.header_hint.pack(side="right", padx=(0, 10))

    def _card(self, parent, **kwargs) -> tk.Frame:
        outer = tk.Frame(parent, bg=WHITE, highlightthickness=1,
                         highlightbackground=BORDER, **kwargs)
        return outer

    def _card_title(self, parent, text, hint=""):
        row = tk.Frame(parent, bg=WHITE)
        row.pack(fill="x")
        tk.Label(row, text=text, bg=WHITE, fg=TEXT,
                 font=(FONT, 11, "bold")).pack(side="left")
        if hint:
            tk.Label(row, text=hint, bg=WHITE, fg=MUTED,
                     font=(FONT, 8)).pack(side="right")

    def _build_connection_card(self, parent):
        card = self._card(parent)
        card.pack(fill="x", pady=(0, 10))
        inner = tk.Frame(card, bg=WHITE, padx=14, pady=13)
        inner.pack(fill="x")
        self._card_title(inner, "设备连接", "RS485")

        row = tk.Frame(inner, bg=WHITE)
        row.pack(fill="x", pady=(10, 0))
        tk.Label(row, text="串口", bg=WHITE, fg=MUTED,
                 font=(FONT, 9)).pack(side="left")
        self.port_combo = ttk.Combobox(row, textvariable=self.port_var,
                                       width=10, state="readonly")
        self.port_combo.pack(side="left", padx=(8, 5))
        self.btn_refresh_ports = self._small_button(row, "刷新", self._refresh_ports)
        self.btn_refresh_ports.pack(side="left")

        grid = tk.Frame(inner, bg=WHITE)
        grid.pack(fill="x", pady=(8, 0))
        grid.columnconfigure(1, weight=1)

        tk.Label(grid, text="波特率", bg=WHITE, fg=MUTED,
                 font=(FONT, 9)).grid(row=0, column=0, sticky="w", pady=3)
        self.baud_combo = ttk.Combobox(
            grid, textvariable=self.baud_var, width=10, state="readonly",
            values=("9600", "19200", "38400", "57600", "115200"),
        )
        self.baud_combo.grid(row=0, column=1, sticky="e", pady=3)

        tk.Label(grid, text="板地址", bg=WHITE, fg=MUTED,
                 font=(FONT, 9)).grid(row=1, column=0, sticky="w", pady=3)
        self.addr_spin = ttk.Spinbox(grid, from_=1, to=99, width=8,
                                     textvariable=self.addr_var)
        self.addr_spin.grid(row=1, column=1, sticky="e", pady=3)

        tk.Label(grid, text="通道数", bg=WHITE, fg=MUTED,
                 font=(FONT, 9)).grid(row=2, column=0, sticky="w", pady=3)
        self.channels_spin = ttk.Spinbox(
            grid, from_=1, to=24, width=8, textvariable=self.channels_var,
            command=self._on_channels_changed,
        )
        self.channels_spin.grid(row=2, column=1, sticky="e", pady=3)

        self.btn_connect = tk.Button(
            inner, text="连接锁控板", bg=BLUE, fg=WHITE,
            activebackground=BLUE_DARK, activeforeground=WHITE,
            relief="flat", bd=0, cursor="hand2", font=(FONT, 10, "bold"),
            padx=10, pady=7, command=self._toggle_connect,
        )
        self.btn_connect.pack(fill="x", pady=(11, 0))

        self.btn_scan = self._small_button(inner, "只读扫描板地址", self._scan_addresses)
        self.btn_scan.pack(fill="x", pady=(6, 0))

        self.conn_hint = tk.Label(inner, text="", bg=WHITE, fg=MUTED,
                                  font=(FONT, 8), anchor="w", justify="left")
        self.conn_hint.pack(fill="x", pady=(7, 0))

    def _build_options_card(self, parent):
        card = self._card(parent)
        card.pack(fill="x")
        inner = tk.Frame(card, bg=WHITE, padx=14, pady=13)
        inner.pack(fill="x")
        self._card_title(inner, "运行选项")

        tk.Checkbutton(
            inner, text="自动刷新锁状态", variable=self.auto_poll_var,
            command=self._toggle_poll, bg=WHITE, fg=TEXT,
            activebackground=WHITE, selectcolor=WHITE, font=(FONT, 9),
            anchor="w", bd=0, highlightthickness=0,
        ).pack(fill="x", pady=(8, 1))
        tk.Checkbutton(
            inner, text="开锁前二次确认", variable=self.confirm_var,
            bg=WHITE, fg=TEXT, activebackground=WHITE, selectcolor=WHITE,
            font=(FONT, 9), anchor="w", bd=0, highlightthickness=0,
        ).pack(fill="x", pady=1)
        tk.Checkbutton(
            inner, text="状态位反转（特殊锁型）", variable=self.invert_var,
            bg=WHITE, fg=TEXT, activebackground=WHITE, selectcolor=WHITE,
            font=(FONT, 9), anchor="w", bd=0, highlightthickness=0,
            command=self._on_invert_changed,
        ).pack(fill="x", pady=1)

        tk.Frame(inner, bg=BORDER, height=1).pack(fill="x", pady=9)
        self.btn_open_all = tk.Button(
            inner, text="全部开锁", bg=RED_BG, fg=RED,
            activebackground="#FEE2E2", activeforeground=RED,
            relief="flat", bd=0, cursor="hand2", font=(FONT, 9, "bold"),
            padx=8, pady=6, command=self._open_all,
        )
        self.btn_open_all.pack(fill="x")
        tk.Label(
            inner, text="开锁为脉冲动作，柜门需手动关闭；\n全部开锁请务必确认现场安全。",
            bg=WHITE, fg=MUTED, font=(FONT, 8), justify="left",
        ).pack(fill="x", pady=(7, 0))

    def _build_summary(self, parent):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x")
        left = tk.Frame(row, bg=BG)
        left.pack(side="left")
        tk.Label(left, text="柜门状态", bg=BG, fg=TEXT,
                 font=(FONT, 13, "bold")).pack(anchor="w")
        self.updated_label = tk.Label(left, text="等待连接", bg=BG, fg=MUTED,
                                      font=(FONT, 9))
        self.updated_label.pack(anchor="w", pady=(2, 0))

        stats = tk.Frame(row, bg=BG)
        stats.pack(side="right")
        self.stat_closed = self._stat_chip(stats, "已关闭", GREEN, GREEN_BG)
        self.stat_open = self._stat_chip(stats, "已打开", ORANGE, ORANGE_BG)
        self.stat_unknown = self._stat_chip(stats, "未知", MUTED, GRAY_BG)

    def _stat_chip(self, parent, label, fg, bg):
        chip = tk.Frame(parent, bg=bg, padx=14, pady=6)
        chip.pack(side="left", padx=(8, 0))
        value = tk.Label(chip, text="0", bg=bg, fg=fg, font=(FONT, 15, "bold"))
        value.pack(side="left")
        tk.Label(chip, text=label, bg=bg, fg=fg, font=(FONT, 8)).pack(
            side="left", padx=(7, 0)
        )
        return value

    def _build_locker_area(self, parent):
        wrap = tk.Frame(parent, bg=BG)
        wrap.pack(fill="both", expand=True, pady=(10, 0))
        self.scroll = ScrollableFrame(wrap, bg=BG)
        self.scroll.pack(fill="both", expand=True)
        self.grid_frame = self.scroll.inner
        for col in range(4):
            self.grid_frame.columnconfigure(col, weight=1, uniform="locker")

    def _build_log(self, parent):
        card = self._card(parent)
        card.pack(fill="x", pady=(10, 0))
        inner = tk.Frame(card, bg=WHITE, padx=12, pady=9)
        inner.pack(fill="x")

        head = tk.Frame(inner, bg=WHITE)
        head.pack(fill="x")
        tk.Label(head, text="通信日志", bg=WHITE, fg=TEXT,
                 font=(FONT, 10, "bold")).pack(side="left")
        self.btn_clear_log = self._small_button(head, "清空", self._clear_log)
        self.btn_clear_log.pack(side="right")

        text_wrap = tk.Frame(inner, bg=DARK)
        text_wrap.pack(fill="x", pady=(7, 0))
        self.log_text = tk.Text(
            text_wrap, height=6, bg=DARK, fg="#CBD5E1", insertbackground=WHITE,
            relief="flat", bd=0, font=(FONT_MONO, 9), wrap="none",
            padx=8, pady=6,
        )
        scroll = ttk.Scrollbar(text_wrap, orient="vertical",
                               command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.log_text.tag_configure("TX", foreground="#93C5FD")
        self.log_text.tag_configure("RX", foreground="#86EFAC")
        self.log_text.tag_configure("INFO", foreground="#CBD5E1")
        self.log_text.tag_configure("ERROR", foreground="#FCA5A5")
        self.log_text.configure(state="disabled")

    # ------------------------------------------------------------------
    # 控件辅助
    # ------------------------------------------------------------------
    def _small_button(self, parent, text, command):
        return tk.Button(
            parent, text=text, bg=WHITE, fg=BLUE,
            activebackground=BLUE_LIGHT, activeforeground=BLUE_DARK,
            relief="flat", bd=0, cursor="hand2", font=(FONT, 8),
            padx=6, pady=3, highlightthickness=1,
            highlightbackground=BORDER, command=command,
        )

    # ------------------------------------------------------------------
    # 串口 / 连接
    # ------------------------------------------------------------------
    def _refresh_ports(self):
        ports = []
        descriptions = {}
        try:
            for item in list_ports.comports():
                ports.append(item.device)
                descriptions[item.device] = item.description
        except Exception:
            pass
        if not ports:
            ports = ["COM3"]
        self.port_combo["values"] = ports
        current = self.port_var.get().strip()
        if current not in ports:
            self.port_var.set(ports[0])
        desc = descriptions.get(self.port_var.get(), "")
        self.conn_hint.configure(text=(desc[:34] if desc else "未检测到串口设备"))

    def _auto_connect(self):
        if not self._alive:
            return
        if self.port_var.get().strip():
            self._connect()

    def _toggle_connect(self):
        if self._connecting:
            return
        if self.board is not None and self.board.is_connected:
            self._disconnect()
        else:
            self._connect()

    def _connect(self):
        if self._connecting:
            return
        port = self.port_var.get().strip()
        if not port:
            messagebox.showwarning("提示", "请选择串口")
            return
        try:
            baud = int(self.baud_var.get())
            address = int(self.addr_var.get())
            channels = int(self.channels_var.get())
        except ValueError:
            messagebox.showwarning("提示", "波特率、地址、通道数必须是数字")
            return

        self._connecting = True
        self._set_connected_ui(False)
        self.btn_connect.configure(text="连接中…", state="disabled")
        self.status_pill.configure(text="● 连接中", bg="#FEF3C7", fg="#92400E")
        self._append_log("INFO", "", "正在连接 %s @ %d …" % (port, baud))

        board = LockBoard(
            port=port, baudrate=baud, address=address, channels=channels,
            invert=bool(self.invert_var.get()), logger=self._serial_log,
        )

        def worker():
            try:
                board.connect()
            except Exception as exc:
                self._ui(lambda: self._on_connect_error(board, exc))
                return
            self._ui(lambda: self._on_connected(board))

        threading.Thread(target=worker, daemon=True, name="locker-connect").start()

    def _on_connected(self, board: LockBoard):
        self._connecting = False
        self.board = board
        self._save_config()
        self._set_connected_ui(True)
        self.btn_connect.configure(text="断开连接", state="normal", bg="#475569",
                                   activebackground="#334155")
        self.status_pill.configure(text="● 已连接", bg=GREEN_BG, fg=GREEN)
        self.conn_hint.configure(
            text="%s · %d 8N1 · 板地址 %d" % (board.port, board.baudrate, board.address)
        )
        self._append_log("INFO", "", "连接成功，开始读取状态")
        self._set_status_text("已连接 %s，板地址 %d" % (board.port, board.address))
        self._start_poll()

    def _on_connect_error(self, board: LockBoard, exc: Exception):
        self._connecting = False
        self.board = None
        self._set_connected_ui(False)
        self.btn_connect.configure(text="连接锁控板", state="normal", bg=BLUE,
                                   activebackground=BLUE_DARK)
        self.status_pill.configure(text="● 未连接", bg=GRAY_BG, fg=MUTED)
        self.conn_hint.configure(text="连接失败：%s" % str(exc)[:60])
        self._append_log("ERROR", "", "连接失败：%s" % exc)
        self._set_status_text("连接失败")
        messagebox.showerror(
            "连接失败",
            "无法连接锁控板：\n%s\n\n请检查：\n"
            "1. USB-RS485 是否插好、COM 口是否正确\n"
            "2. 波特率是否为 9600\n"
            "3. 板地址拨码是否为 %s\n"
            "4. A/B 线是否接反或松动" % (exc, self.addr_var.get()),
        )

    def _disconnect(self):
        self._stop_poll()
        board = self.board
        self.board = None
        if board is not None:
            try:
                board.disconnect()
            except Exception:
                pass
        self.status = None
        self._set_connected_ui(False)
        self.btn_connect.configure(text="连接锁控板", state="normal", bg=BLUE,
                                   activebackground=BLUE_DARK)
        self.status_pill.configure(text="● 未连接", bg=GRAY_BG, fg=MUTED)
        self.conn_hint.configure(text="已断开，可重新连接")
        self.updated_label.configure(text="等待连接")
        self._update_cards()
        self._set_status_text("已断开")
        self._append_log("INFO", "", "串口已断开")

    def _set_connected_ui(self, connected: bool):
        state = "disabled" if connected else "readonly"
        self.port_combo.configure(state=state)
        self.baud_combo.configure(state=state)
        self.addr_spin.configure(state="disabled" if connected else "normal")
        self.channels_spin.configure(state="disabled" if connected else "normal")
        self.btn_refresh_ports.configure(state="disabled" if connected else "normal")
        self.btn_scan.configure(state="normal" if connected else "disabled")
        self.btn_open_all.configure(state="normal" if connected else "disabled")
        if connected:
            self.btn_connect.configure(state="normal")

    def _set_busy_ui(self, busy: bool):
        if busy:
            self.btn_connect.configure(state="disabled")
            self.btn_scan.configure(state="disabled")
            self.btn_open_all.configure(state="disabled")
            return
        connected = self.board is not None and self.board.is_connected
        self.btn_connect.configure(state="normal" if not self._connecting else "disabled")
        self.btn_scan.configure(state="normal" if connected else "disabled")
        self.btn_open_all.configure(state="normal" if connected else "disabled")

    def _serial_log(self, direction: str, data: str, note: str):
        self._ui(lambda: self._append_log(direction, data, note))

    # ------------------------------------------------------------------
    # 轮询
    # ------------------------------------------------------------------
    def _start_poll(self):
        self._stop_poll()
        if not self.auto_poll_var.get():
            self._refresh_once()
            return
        self._poll_stop.clear()

        def loop():
            while not self._poll_stop.is_set():
                board = self.board
                if board is None:
                    break
                try:
                    status = board.read_status()
                except Exception as exc:
                    self._ui(lambda e=exc: self._poll_error(e))
                else:
                    self._ui(lambda s=status: self._apply_status(s))
                self._poll_stop.wait(0.75)

        self._poll_thread = threading.Thread(target=loop, daemon=True, name="locker-poll")
        self._poll_thread.start()

    def _stop_poll(self):
        self._poll_stop.set()
        thread = self._poll_thread
        self._poll_thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.2)

    def _toggle_poll(self):
        if self.board is None or not self.board.is_connected:
            return
        if self.auto_poll_var.get():
            self._start_poll()
        else:
            self._stop_poll()
            self.updated_label.configure(text="自动刷新已暂停")

    def _refresh_once(self):
        board = self.board
        if board is None:
            return

        def worker():
            try:
                status = board.read_status()
            except Exception as exc:
                self._ui(lambda e=exc: self._poll_error(e))
            else:
                self._ui(lambda s=status: self._apply_status(s))

        threading.Thread(target=worker, daemon=True, name="locker-refresh").start()

    def _poll_error(self, exc: Exception):
        self._error_count += 1
        self._append_log("ERROR", "", "读取状态失败：%s" % exc)
        if self._error_count >= 3:
            self.status_pill.configure(text="● 通信异常", bg=RED_BG, fg=RED)
        self._set_status_text("读取状态失败：%s" % str(exc)[:80])

    def _apply_status(self, status: BoardStatus):
        self.status = status
        self._error_count = 0
        self.status_pill.configure(text="● 已连接", bg=GREEN_BG, fg=GREEN)
        self.updated_label.configure(
            text="最后刷新 " + time.strftime("%H:%M:%S") + " · " + status.raw.hex(" ").upper()
        )
        self.stat_closed.configure(text=str(status.closed_count))
        self.stat_open.configure(text=str(status.open_count))
        self.stat_unknown.configure(text=str(status.unknown_count))
        self._update_cards()
        self._set_status_text(
            "板地址 %d · %d 路 · 已关闭 %d / 已打开 %d" % (
                status.address, status.channels, status.closed_count, status.open_count
            )
        )

    # ------------------------------------------------------------------
    # 柜门卡片
    # ------------------------------------------------------------------
    def _rebuild_cards(self):
        for child in list(self.grid_frame.children.values()):
            child.destroy()
        self.cards = {}
        try:
            channels = max(1, min(24, int(self.channels_var.get())))
        except ValueError:
            channels = 12
        for channel in range(1, channels + 1):
            row = (channel - 1) // 4
            col = (channel - 1) % 4
            card = tk.Frame(self.grid_frame, bg=WHITE, highlightthickness=1,
                            highlightbackground=BORDER, bd=0)
            card.grid(row=row, column=col, sticky="nsew", padx=5, pady=4)
            card.grid_propagate(False)
            card.configure(height=102)

            top = tk.Frame(card, bg=WHITE)
            top.pack(fill="x", padx=12, pady=(10, 0))
            num = tk.Label(top, text="%02d" % channel, bg=WHITE, fg=TEXT,
                           font=(FONT, 16, "bold"))
            num.pack(side="left")
            badge = tk.Label(top, text="未知", bg=GRAY_BG, fg=MUTED,
                             font=(FONT, 8, "bold"), padx=8, pady=3)
            badge.pack(side="right")

            mid = tk.Frame(card, bg=WHITE)
            mid.pack(fill="x", padx=12, pady=(2, 0))
            icon = tk.Label(mid, text="🔒", bg=WHITE, fg=MUTED,
                            font=("Segoe UI Emoji", 19))
            icon.pack(side="left")
            state_label = tk.Label(mid, text="等待读取", bg=WHITE, fg=MUTED,
                                   font=(FONT, 9))
            state_label.pack(side="left", padx=(8, 0))

            bottom = tk.Frame(card, bg=WHITE)
            bottom.pack(fill="x", padx=12, pady=(4, 8))
            last = tk.Label(bottom, text="", bg=WHITE, fg="#9CA3AF",
                            font=(FONT, 7))
            last.pack(side="left")
            btn = tk.Button(
                bottom, text="开锁", bg=BLUE_LIGHT, fg=BLUE,
                activebackground="#DBEAFE", activeforeground=BLUE_DARK,
                relief="flat", bd=0, cursor="hand2", font=(FONT, 8, "bold"),
                padx=12, pady=3,
                command=lambda ch=channel: self._open_lock(ch),
            )
            btn.pack(side="right")

            card.bind("<Enter>", lambda e, c=card: c.configure(highlightbackground="#BFDBFE"))
            card.bind("<Leave>", lambda e, c=card: c.configure(highlightbackground=BORDER))
            self.cards[channel] = {
                "card": card, "badge": badge, "icon": icon,
                "state": state_label, "last": last, "button": btn,
            }

    def _update_cards(self):
        status = self.status
        for channel, widgets in self.cards.items():
            if status is None or channel > len(status.states):
                state = LockState.UNKNOWN
            else:
                state = status.states[channel - 1]

            if state == LockState.CLOSED:
                badge_bg, badge_fg, text, icon = GREEN_BG, GREEN, "已关闭", "🔒"
                card_bg = WHITE
            elif state == LockState.OPEN:
                badge_bg, badge_fg, text, icon = ORANGE_BG, ORANGE, "已打开", "🔓"
                card_bg = "#FFFBF5"
            else:
                badge_bg, badge_fg, text, icon = GRAY_BG, MUTED, "未知", "🔒"
                card_bg = WHITE

            widgets["card"].configure(bg=card_bg)
            for child in widgets["card"].winfo_children():
                child.configure(bg=card_bg)
                for sub in child.winfo_children():
                    try:
                        sub.configure(bg=card_bg)
                    except Exception:
                        pass
            widgets["badge"].configure(text=text, bg=badge_bg, fg=badge_fg)
            widgets["icon"].configure(text=icon, bg=card_bg,
                                      fg=(ORANGE if state == LockState.OPEN else MUTED))
            widgets["state"].configure(
                text=("柜门已关闭" if state == LockState.CLOSED else
                      "柜门已打开" if state == LockState.OPEN else "等待读取"),
                bg=card_bg,
                fg=(ORANGE if state == LockState.OPEN else TEXT),
            )
            widgets["button"].configure(
                state=("disabled" if (self.board is None or self._busy) else "normal")
            )

    def _on_channels_changed(self):
        if self.board is not None and self.board.is_connected:
            try:
                self.board.channels = max(1, min(24, int(self.channels_var.get())))
            except ValueError:
                return
        self._rebuild_cards()
        self._update_cards()

    def _on_invert_changed(self):
        if self.board is not None and self.board.is_connected:
            messagebox.showinfo("提示", "状态极性已修改，请断开并重新连接后生效。")
            self._append_log("INFO", "", "状态极性已修改，等待重连生效")

    # ------------------------------------------------------------------
    # 开锁
    # ------------------------------------------------------------------
    def _open_lock(self, channel: int):
        board = self.board
        if board is None or not board.is_connected:
            messagebox.showwarning("提示", "请先连接锁控板")
            return
        if self._busy:
            return
        if self.confirm_var.get():
            if not messagebox.askyesno(
                "确认开锁",
                "确定要打开 %d 号柜门吗？\n\n开锁后柜门会弹开，请确认现场安全。" % channel,
                icon="warning",
            ):
                return

        self._busy = True
        self._set_busy_ui(True)
        self._update_cards()
        self._set_status_text("正在打开 %d 号柜门…" % channel)
        self._append_log("INFO", "", "用户请求打开 %d 号柜门" % channel)

        def worker():
            try:
                result = board.open_lock(channel)
                try:
                    status = board.read_status()
                except Exception:
                    status = None
            except Exception as exc:
                self._ui(lambda e=exc: self._open_failed(channel, e))
                return
            self._ui(lambda: self._open_done(result, status))

        threading.Thread(target=worker, daemon=True, name="locker-open").start()

    def _open_done(self, result, status: Optional[BoardStatus]):
        self._busy = False
        self._set_busy_ui(False)
        if status is not None:
            self._apply_status(status)
        else:
            self._update_cards()
        if result.success:
            self._set_status_text(result.message, ok=True)
            self._append_log("INFO", "", result.message)
        else:
            self._set_status_text("开锁失败：%s" % result.message, ok=False)
            self._append_log("ERROR", "", "开锁失败：%s" % result.message)
            messagebox.showwarning("开锁未确认", result.message)

    def _open_failed(self, channel: int, exc: Exception):
        self._busy = False
        self._set_busy_ui(False)
        self._update_cards()
        self._set_status_text("开锁失败：%s" % str(exc)[:80], ok=False)
        self._append_log("ERROR", "", "开锁异常：%s" % exc)
        messagebox.showerror("开锁失败", "打开 %d 号柜门时发生异常：\n%s" % (channel, exc))

    def _open_all(self):
        board = self.board
        if board is None or not board.is_connected:
            messagebox.showwarning("提示", "请先连接锁控板")
            return
        if self._busy:
            return
        if not messagebox.askyesno(
            "全部开锁",
            "确定要打开全部 %d 个柜门吗？\n\n此操作会同时解锁所有柜门，请确认现场安全。"
            % board.channels,
            icon="warning",
        ):
            return

        self._busy = True
        self._set_busy_ui(True)
        self._update_cards()
        self._set_status_text("正在执行全部开锁…")
        self._append_log("INFO", "", "用户请求全部开锁")

        def worker():
            try:
                result = board.open_all()
                try:
                    status = board.read_status()
                except Exception:
                    status = None
            except Exception as exc:
                self._ui(lambda e=exc: self._open_failed(0, e))
                return
            self._ui(lambda: self._open_done(result, status))

        threading.Thread(target=worker, daemon=True, name="locker-open-all").start()

    def _scan_addresses(self):
        board = self.board
        if board is None or not board.is_connected:
            messagebox.showwarning("提示", "请先连接锁控板")
            return
        if self._busy:
            return
        self._busy = True
        self._set_busy_ui(True)
        self._set_status_text("正在只读扫描地址 1..32…")
        self._append_log("INFO", "", "开始扫描板地址（只读）")

        def worker():
            try:
                found = board.scan_addresses(1, 32, timeout=0.14)
            except Exception as exc:
                self._ui(lambda e=exc: self._scan_failed(e))
                return
            self._ui(lambda: self._scan_done(found))

        threading.Thread(target=worker, daemon=True, name="locker-scan").start()

    def _scan_done(self, found: List[int]):
        self._busy = False
        self._set_busy_ui(False)
        if found:
            self.addr_var.set(str(found[0]))
            self._append_log("INFO", "", "扫描完成，发现地址：%s" % found)
            self._set_status_text("发现锁控板地址：%s（已填入，可重连）" % found, ok=True)
            messagebox.showinfo("扫描完成", "发现锁控板地址：%s\n\n已填入板地址，重新连接即可使用。"
                                % ", ".join(str(x) for x in found))
        else:
            self._append_log("ERROR", "", "扫描完成，未发现锁控板")
            self._set_status_text("未发现锁控板，请检查接线和波特率", ok=False)
            messagebox.showwarning("扫描完成", "未发现锁控板。\n请检查 A/B 线、供电和波特率。")

    def _scan_failed(self, exc: Exception):
        self._busy = False
        self._set_busy_ui(False)
        self._append_log("ERROR", "", "扫描失败：%s" % exc)
        self._set_status_text("扫描失败：%s" % str(exc)[:80], ok=False)

    # ------------------------------------------------------------------
    # 日志 / 状态栏
    # ------------------------------------------------------------------
    def _append_log(self, direction: str, data: str, note: str):
        if not self._alive:
            return
        self.log_text.configure(state="normal")
        stamp = time.strftime("%H:%M:%S")
        if direction in ("TX", "RX"):
            line = "%s  %-2s  %s" % (stamp, direction, data)
            if note:
                line += "  [%s]" % note
            tag = direction
        else:
            line = "%s  %-4s %s" % (stamp, direction, data)
            tag = "ERROR" if direction == "ERROR" else "INFO"
        self.log_text.insert("end", line + "\n", tag)
        lines = int(self.log_text.index("end-1c").split(".")[0])
        if lines > 240:
            self.log_text.delete("1.0", "%d.0" % (lines - 200))
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _set_status_text(self, text: str, ok: Optional[bool] = None):
        self.statusbar.configure(
            text=text,
            fg=(GREEN if ok is True else RED if ok is False else MUTED),
        )

    def _ui(self, callback):
        if not self._alive:
            return
        try:
            self.after(0, callback)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 退出
    # ------------------------------------------------------------------
    def _on_close(self):
        self._save_config()
        self._alive = False
        self._stop_poll()
        if self.board is not None:
            try:
                self.board.disconnect()
            except Exception:
                pass
        self.destroy()


def main():
    app = LockerApp()
    app.mainloop()


if __name__ == "__main__":
    main()
