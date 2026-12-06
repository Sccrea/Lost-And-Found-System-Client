import os
import sys
import threading
import time
import traceback
from datetime import datetime

import tkinter as tk
from tkinter import ttk, messagebox
from store_ui import StoreUI
from take_ui import TakeUI
import config
import heartbeat
import lock_controller
import item_recognizer
import ui_dialog
import screen_saver
import network_manager
import requests

class LostAndFoundApp:
    def __init__(self, root):
        self.root = root
        self.root.title("失物招领管理系统")
        self.root.geometry("700x600")
        self.root.configure(bg='#f0f0f0')

        # 当前界面（main / store / take），供"非主界面 30 秒无操作自动回主页"使用
        self.current_view = "main"
        self.last_activity = time.time()

        # 获取屏幕尺寸用于自适应
        self.screen_width = self.root.winfo_screenwidth()
        self.screen_height = self.root.winfo_screenheight()

        # ---------- 设置全屏 ----------
        self.root.attributes('-fullscreen', True)
        # labwc/XWayland 下全屏请求偶尔在窗口 map 之前被丢弃，延迟再确认两次
        self.root.after(200, self._ensure_fullscreen)
        self.root.after(1500, self._ensure_fullscreen)
        # 绑定 ESC 键退出全屏（按 ESC 可切换回窗口模式，不退出程序）
        self.root.bind('<Escape>', self._on_escape)

        # 初始化UI子模块
        self.store_ui = StoreUI(self)
        self.take_ui = TakeUI(self)

        # 任何触摸都算"有操作"
        self.root.bind_all('<Button-1>', self._touch, add='+')
        self.root.after(1000, self._idle_watch)

        # 锁控板：尽早连上，后台线程持续轮询柜门状态
        try:
            lock_controller.get_controller()
        except Exception as exc:
            print("[锁控] 初始化失败:", exc)

        # 空闲 30 秒熄屏（触摸自动亮屏）
        self.screen_saver = screen_saver.ScreenSaver(
            self.root,
            idle_seconds=getattr(config, "SCREEN_OFF_SEC", 30),
            on_before_sleep=self._prepare_sleep,
            enabled=getattr(config, "SCREEN_OFF_ENABLE", True),
            mode=getattr(config, "SCREEN_OFF_MODE", "black"),
            on_activity=self._touch,
        )

        # 显示主界面
        self.show_main_interface()
        self._register_terminal()

    def _ensure_fullscreen(self):
        """窗口管理器丢掉全屏请求时重试一次。"""
        try:
            if not self.root.attributes('-fullscreen'):
                self.root.attributes('-fullscreen', True)
        except Exception:
            pass

    def _register_terminal(self):
        try:
            result = network_manager.register_terminal()
            print(f"终端信息上传成功: {result['terminal_id']}，位置: {result['location']}")
        except Exception as e:
            print(f"终端信息上传失败: {e}，可能网络不可用，使用本地缓存")

    def show_main_interface(self):
        self.current_view = "main"
        self.last_activity = time.time()
        screen_saver.activity()
        self._clear_window()
        main_frame = tk.Frame(self.root, bg='#f0f0f0')
        main_frame.pack(expand=True, fill='both')

        # 根据屏幕尺寸计算字体大小（取宽高较小值除以20，最小16）
        base_size = min(self.screen_width, self.screen_height) // 20
        if base_size < 16:
            base_size = 16
        location_font = ('微软雅黑', base_size, 'bold')
        button_font = ('微软雅黑', base_size * 2, 'bold')

        # 位置标签（顶部）
        location_label = tk.Label(main_frame, text=f"当前位置：{config.LOCATION}",
                                  bg='#f0f0f0', font=location_font, fg='#333333')
        location_label.pack(pady=(30, 10))

        # 按钮容器（占据剩余全部空间）
        button_container = tk.Frame(main_frame, bg='#f0f0f0')
        button_container.pack(expand=True, fill='both')

        # 取物品按钮（左）
        take_btn = tk.Button(button_container, text="取物品", bg='#4A90E2', fg='white',
                             font=button_font, bd=0,
                             activebackground='#357ABD', activeforeground='white',
                             command=self.take_ui.show)
        # 存物品按钮（右）
        store_btn = tk.Button(button_container, text="存物品", bg='#F5A623', fg='white',
                              font=button_font, bd=0,
                              activebackground='#D18A15', activeforeground='white',
                              command=self.store_ui.show)

        # 两个按钮从左到右排列，均分容器宽度，高度填满，并留边距
        take_btn.pack(side=tk.LEFT, expand=True, fill='both', padx=20, pady=40)
        store_btn.pack(side=tk.LEFT, expand=True, fill='both', padx=20, pady=40)

        # 左上角退出按钮（点击后仍需确认，避免误触）
        # 触摸屏顶部边缘不好点，按钮做大一些：192x92，下半部分也落在可触区域内
        quit_btn = tk.Button(main_frame, text="退出", bg='#9E9E9E', fg='white',
                             font=('微软雅黑', 20, 'bold'), bd=0,
                             activebackground='#757575', activeforeground='white',
                             command=self._quit_app)
        quit_btn.place(x=12, y=12, width=192, height=92)

    def _clear_window(self):
        for widget in self.root.winfo_children():
            widget.destroy()

    def _on_escape(self, event=None):
        """ESC：预览中用于取消预览，否则走退出确认。"""
        handler = getattr(self.root, "escape_handler", None)
        if handler is not None:
            try:
                handler()
            except Exception:
                pass
            return
        self._quit_app()

    def _quit_app(self, event=None):
        """退出应用程序（内嵌确认框）"""
        ui_dialog.confirm(
            self.root, "确认退出", "确定要退出失物招领系统吗？",
            on_yes=self._do_quit,
            on_no=self.show_main_interface,
        )

    def _do_quit(self):
        try:
            lock_controller.get_controller().shutdown()
        except Exception:
            pass
        try:
            self.screen_saver.shutdown()
        except Exception:
            pass
        self.root.quit()
        self.root.destroy()

    # ------------------------------------------------------------ 空闲自动回主页
    def _touch(self, _event=None):
        self.last_activity = time.time()

    def _prepare_sleep(self):
        """熄屏前：如果还停在非主界面，先回到主界面。"""
        if self.current_view != "main":
            self.go_home()

    def _idle_watch(self):
        try:
            idle_limit = float(getattr(config, "PREVIEW_IDLE_TIMEOUT_SEC", 30))
            if self.current_view != "main" and time.time() - self.last_activity > idle_limit:
                self.go_home()
        except Exception:
            pass
        self.root.after(1000, self._idle_watch)

    def go_home(self):
        """从任意界面立即回到主界面（会先取消正在进行的预览）。"""
        handler = getattr(self.root, "escape_handler", None)
        if handler is not None:
            self.root.escape_handler = None
            try:
                handler()
            except Exception:
                pass
        self.show_main_interface()

def _write_crash_log(exc_text):
    """打包成 windowed exe 后没有控制台，把异常落到 files/error.log 便于排查。"""
    try:
        os.makedirs(config.FILES_DIR, exist_ok=True)
        path = os.path.join(config.FILES_DIR, "error.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write("[%s]\n%s\n\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), exc_text))
    except Exception:
        pass


def _enable_dpi_awareness():
    """Windows 高 DPI 下按物理像素渲染，避免全屏界面被系统放大后裁切。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main():
    _enable_dpi_awareness()
    try:
        print("[启动] 物品相机=%s 人脸相机=%s 后端=%s"
              % (config.CAMERA_INDEX, config.FACE_CAMERA_INDEX, config.CAMERA_BACKEND))
        try:
            import camera_source
            print(camera_source.describe_environment())
        except Exception as exc:
            print("[启动] 相机环境检查失败:", exc)

        root = tk.Tk()
        app = LostAndFoundApp(root)
        # 后台心跳：上报在线状态并执行网页端下发的开柜指令
        try:
            heartbeat.start()
        except Exception as exc:
            print("[启动] 心跳线程启动失败:", exc)

        # 后台预热识别模型，避免第一次拍照卡顿
        if config.ENABLE_RECOGNITION:
            threading.Thread(target=item_recognizer.get_recognizer, daemon=True).start()
        root.mainloop()
    except Exception:
        _write_crash_log(traceback.format_exc())
        raise


if __name__ == "__main__":
    try:
        main()
    except Exception:
        try:
            messagebox.showerror("程序异常", "程序发生异常，详情见 files/error.log")
        except Exception:
            pass
        sys.exit(1)