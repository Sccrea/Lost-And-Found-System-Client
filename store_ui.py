# -*- coding: utf-8 -*-
"""存物品：先认人，再存物。

用户点「存物品」后：
    人脸识别存物人 → 打开物品摄像头 → 识别到物品立刻裁剪保存
    → 上传服务端（带上存物人姓名）→ 开锁 → 提示开锁成功
异常情况（认不出人脸 / 无摄像头 / 未识别到物品 / 网络错误 / 无空闲柜）
会给出明确提示并返回主界面。
"""

import os

import tkinter as tk
from tkinter import messagebox
import requests

import config
import item_recognizer
import network_manager
import lock_controller
import photo_manager
import screen_saver
import ui_close
import ui_dialog
from face_recognize import FaceRecognition


class StoreUI:
    """存物品界面及逻辑（自动识别 + 自动开锁）"""

    def __init__(self, parent_app):
        self.parent = parent_app
        self.root = parent_app.root
        self.depositor_name = None      # 存物人（人脸识别结果）

    # ------------------------------------------------------------ 入口
    def show(self):
        """第一步：人脸识别存物人，识别成功后再拍物品。"""
        self.parent.current_view = "store"
        self.depositor_name = None
        self._clear_window()
        FaceRecognition().run_recognition(self.root, self._on_face_done,
                                                     title="存物 · 请正对摄像头")

    def _on_face_done(self, result):
        status = result.get("status")
        if status in ("cancelled", "timeout", "no_face"):
            # 触屏：取消 / 30 秒无操作或未识别 → 直接回主界面
            self._back_to_main()
            return
        if status == "error":
            self._alert("识别失败",
                        result.get("detail") or "人脸识别服务器不可用，请检查服务器、人脸库和模型配置")
            return

        self.depositor_name = result.get("name")
        if not self.depositor_name:
            self._back_to_main()
            return
        self._start_item_capture()

    def _start_item_capture(self):
        screen_saver.activity()
        """第二步：拍物品（原来的存物流程）。"""
        self._show_progress("正在打开摄像头…", "请把物品朝向镜头")
        # 先让状态页画出来，再清空窗口启动（非阻塞的）内嵌预览
        self.root.after(120, self._start_preview)

    def _start_preview(self):
        self._clear_window()
        photo_manager.capture_item_auto(self.root, self._on_capture_done)

    # ------------------------------------------------------------ 界面
    def _clear_window(self):
        for widget in self.root.winfo_children():
            widget.destroy()

    def _show_progress(self, text, sub=None):
        screen_saver.activity()
        """全屏状态提示（等待摄像头时使用）。"""
        self._clear_window()
        frame = tk.Frame(self.root, bg='#f0f0f0')
        frame.pack(expand=True, fill='both')
        tk.Label(frame, text=text, bg='#f0f0f0', fg='#333333',
                 font=('微软雅黑', 28, 'bold')).pack(expand=True)
        if sub:
            tk.Label(frame, text=sub, bg='#f0f0f0', fg='#666666',
                     font=('微软雅黑', 16)).pack(pady=(0, 40))
        self.root.update_idletasks()

    def _back_to_main(self, delay=0):
        if delay:
            self.root.after(delay, self.parent.show_main_interface)
        else:
            self.parent.show_main_interface()

    # ------------------------------------------------------------ 主流程
    def _on_capture_done(self, result):
        status = result.get("status")

        if status in ("cancelled", "timeout"):
            # 触屏：点「取消」或 30 秒无操作/未识别，都直接回主界面，不弹框挡路
            self._back_to_main()
            return

        if status == "no_item":
            self._back_to_main()
            return

        if status == "camera_error":
            self._alert("摄像头异常", result.get("detail", "无法打开摄像头"))
            return

        item = result["item"]
        photo_path = result["path"]
        category = item["label_cn"]
        confidence = item["score"]

        # 2) 找空闲柜
        self._show_progress("正在存放…", "%s  %.0f%%" % (category, confidence * 100))
        try:
            lockers = network_manager.get_lockers_status()
        except requests.exceptions.RequestException:
            self._alert("网络错误", "无法连接至服务器，请检查网络连接")
            return

        # 优先分配"装了锁"的空闲柜，避免开到没装锁的柜门
        installed = lock_controller.installed_ids()
        free_lock = None
        for lid, info in sorted(lockers.items()):
            if info.get("status") == 0 and (installed is None or lid in installed):
                free_lock = lid
                break
        if free_lock is None:       # 已装锁的都满了就退回任意空闲柜
            for lid, info in sorted(lockers.items()):
                if info.get("status") == 0:
                    free_lock = lid
                    break
        if free_lock is None:
            self._alert("无空闲柜子", "当前没有空闲柜子，请稍后再试。")
            return

        # 3) 上传裁剪后的物品图 + 识别结果
        try:
            network_manager.store_item(
                free_lock, photo_path,
                category=category, confidence=confidence,
                store_name=self.depositor_name,
            )
        except requests.exceptions.RequestException:
            self._alert("网络错误", "无法连接至服务器，物品未存入，请检查网络连接")
            return
        except Exception as exc:
            self._alert("存物失败", "上传物品信息失败：%s" % exc)
            return

        # 4) 直接开锁（不做二次确认）
        # 4) 开锁（RS485 锁控板）
        ok, message = lock_controller.get_controller().open_locker(free_lock)

        # 5) 返回结果
        if not ok:
            self._alert("开锁失败",
                        "物品已登记到 %s 号柜，但柜门未能打开：%s\n\n"
                        "请联系管理员处理（检查锁控板与电锁接线）。" % (free_lock, message))
            return

        # 6) 要求关好柜门：关好或 30 秒超时自动回主界面（没有手动返回按钮）
        self._close_door(free_lock, "store")

    # ------------------------------------------------------------ 内嵌提示框
    def _alert(self, title, message, kind="error"):
        """内嵌错误提示：点「确定」或 30 秒后回到主界面。"""
        ui_dialog.show(self.root, title, message, [("确定", True)], kind=kind,
                       on_close=lambda _v: self._back_to_main())

    def _close_door(self, locker_id, action):
        self.parent.current_view = "close"
        ui_close.wait_close(self.root, locker_id, action,
                            on_done=lambda _reason: self._back_to_main())
