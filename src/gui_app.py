#!/usr/bin/env python3
"""Piggy anti-disconnect GUI."""

import ctypes
import json
import os
import queue
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path

if getattr(sys, "frozen", False):
    _bundle = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    os.environ["TCL_LIBRARY"] = str(_bundle / "tcl" / "tcl8.6")
    os.environ["TK_LIBRARY"] = str(_bundle / "tcl" / "tk8.6")

import tkinter as tk
from tkinter import messagebox, ttk


def _bundle_broken(exc):
    """Handle a wiped PyInstaller extraction folder instead of a raw traceback."""
    message = (
        "程序的临时解压目录被系统清理了，导致启动失败。\n"
        "正在自动重新启动，通常重新启动一次就能恢复正常。\n\n"
        "如果反复出现，请把程序所在目录换成非系统盘临时目录。\n\n"
        "详细信息：{}".format(exc)
    )
    try:
        ctypes.windll.user32.MessageBoxW(None, message, "猪猪防断联", 0x10)
    except Exception:
        pass
    try:
        if getattr(sys, "frozen", False) and not os.environ.get("PIGGY_CHILD"):
            os.environ["PIGGY_CHILD"] = "1"
            os.execv(sys.executable, [sys.executable] + sys.argv[1:])
    except Exception:
        pass
    os._exit(1)


try:
    import campus_net as cn
except Exception as exc:  # pragma: no cover - depends on wiped temp folder
    _bundle_broken(exc)

DEFAULT_CONFIG = {
    "WifiName": "DLU",
    "Username": "",
    "Password": "",
    "PortalBase": "http://10.17.10.166",
    "AcId": "3",
    "Theme": "pro",
    "CheckUrl": "http://www.baidu.com",
    "IntervalSeconds": 60,
    "BusyIntervalSeconds": 600,
    "BusyCpuThreshold": 45,
    "BusySampleSeconds": 1,
    "OfflineIntervalSeconds": 15,
    "TimeoutSeconds": 6,
    "Md5Mode": "auto",
    "LogFile": "logs/connect.log",
    "AutoConnect": True,
    "RunAtStartup": False
}


def config_path():
    return cn.base_dir() / "config.json"


def ensure_config():
    path = config_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        for key, value in DEFAULT_CONFIG.items():
            data.setdefault(key, value)
        return data
    except Exception:
        path.write_text(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
        return dict(DEFAULT_CONFIG)


def save_config(config):
    config_path().write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")


def exe_path():
    if getattr(sys, "frozen", False):
        return Path(sys.executable)
    return Path(sys.argv[0]).resolve()


def resource_path(name):
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / name
    return Path(__file__).parent / name


def child_environment():
    """Build a clean environment for the background child process.

    PyInstaller one-file mode extracts the bundle to %TEMP%\\_MEIxxxxxx and
    passes that path to child processes through _PYI_* variables. A child that
    inherits them reuses the parent's extraction folder, so the parent wiping
    that folder on exit kills the child (missing base_library.zip) and keeps
    the DLLs locked ("Failed to remove temporary directory").

    Rebuilding the environment from scratch guarantees the child gets its own
    extraction folder, and PYINSTALLER_RESET_ENVIRONMENT tells the bootloader
    not to reuse the parent's.
    """
    keep = (
        "PATH", "Path", "PATHEXT", "SYSTEMROOT", "SystemRoot", "WINDIR",
        "windir", "COMSPEC", "TEMP", "TMP", "USERPROFILE", "APPDATA",
        "LOCALAPPDATA", "PROGRAMFILES", "ProgramFiles", "ProgramFiles(x86)",
        "COMMONPROGRAMFILES", "ProgramData", "HOMEDRIVE", "HOMEPATH",
        "NUMBER_OF_PROCESSORS", "OS", "PROCESSOR_ARCHITECTURE",
        "PROCESSOR_IDENTIFIER", "PROCESSOR_LEVEL", "PROCESSOR_REVISION",
        "PSModulePath", "SESSIONNAME", "USERNAME", "USERDOMAIN",
        "ALLUSERSPROFILE", "PUBLIC", "SystemDrive", "SystemRoot",
    )
    env = {}
    for key in keep:
        for variant in (key, key.upper(), key.lower()):
            if variant in os.environ:
                env[variant] = os.environ[variant]
                break
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    env["PIGGY_CHILD"] = "1"
    return env


_MUTEX_HANDLE = None


def acquire_single_instance(name):
    global _MUTEX_HANDLE
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, name)
        if not handle:
            return True
        error = kernel32.GetLastError()
        if error == 183:
            kernel32.CloseHandle(handle)
            return False
        _MUTEX_HANDLE = handle
        return True
    except Exception:
        return True


def set_run_at_startup(enabled):
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE
        )
        if enabled:
            winreg.SetValueEx(key, "猪猪防断联", 0, winreg.REG_SZ, '"{}" --background'.format(exe_path()))
        else:
            try:
                winreg.DeleteValue(key, "猪猪防断联")
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
        return True
    except Exception:
        return False


class App:
    def __init__(self, root):
        self.root = root
        self.config = ensure_config()
        self.queue = queue.Queue()
        self.stop_event = threading.Event()
        self.immediate_event = threading.Event()
        self.worker = None
        self.log_file = cn.base_dir() / self.config.get("LogFile", "logs/connect.log")
        self.log_file.parent.mkdir(parents=True, exist_ok=True)

        root.title("猪猪防断联")
        try:
            root.iconbitmap(str(resource_path("pig.ico")))
        except Exception:
            pass
        root.geometry("470x500")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        style = ttk.Style()
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass

        main = ttk.Frame(root, padding=14)
        main.pack(fill=tk.BOTH, expand=True)

        ttk.Label(main, text="🐖 猪猪防断联", font=("Microsoft YaHei UI", 14, "bold")).pack(pady=(0, 12))

        form = ttk.LabelFrame(main, text="账号设置", padding=10)
        form.pack(fill=tk.X)

        ttk.Label(form, text="账号").grid(row=0, column=0, sticky=tk.W, pady=4)
        self.user_var = tk.StringVar(value=self.config.get("Username", ""))
        ttk.Entry(form, textvariable=self.user_var, width=30).grid(row=0, column=1, sticky=tk.EW, pady=4)

        ttk.Label(form, text="密码").grid(row=1, column=0, sticky=tk.W, pady=4)
        self.pass_var = tk.StringVar(value=self.config.get("Password", ""))
        ttk.Entry(form, textvariable=self.pass_var, show="*", width=30).grid(row=1, column=1, sticky=tk.EW, pady=4)

        ttk.Label(form, text="WiFi 名称").grid(row=2, column=0, sticky=tk.W, pady=4)
        self.wifi_var = tk.StringVar(value=self.config.get("WifiName", "DLU"))
        ttk.Entry(form, textvariable=self.wifi_var, width=30).grid(row=2, column=1, sticky=tk.EW, pady=4)

        ttk.Label(form, text="登录网址").grid(row=3, column=0, sticky=tk.W, pady=4)
        self.portal_var = tk.StringVar(value=self.config.get("PortalBase", "http://10.17.10.166"))
        ttk.Entry(form, textvariable=self.portal_var, width=30).grid(row=3, column=1, sticky=tk.EW, pady=4)
        form.columnconfigure(1, weight=1)

        options = ttk.LabelFrame(main, text="运行选项", padding=10)
        options.pack(fill=tk.X, pady=(10, 0))

        self.auto_var = tk.BooleanVar(value=self.config.get("AutoConnect", True))
        ttk.Checkbutton(options, text="后台自动连接（低占用）", variable=self.auto_var).pack(anchor=tk.W)

        self.startup_var = tk.BooleanVar(value=self.config.get("RunAtStartup", False))
        ttk.Checkbutton(options, text="开机自动运行", variable=self.startup_var).pack(anchor=tk.W, pady=(4, 0))
        ttk.Label(
            options,
            text="在线时：电脑繁忙 10 分钟查一次，空闲 60 秒查一次；断网始终 15 秒重试",
            foreground="#666666",
            wraplength=420
        ).pack(anchor=tk.W, pady=(6, 0))

        buttons = ttk.Frame(main)
        buttons.pack(fill=tk.X, pady=(12, 0))
        ttk.Button(buttons, text="保存并连接", command=self.on_save_connect).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(buttons, text="断开网络", command=self.on_logout).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(buttons, text="后台运行(省内存)", command=self.on_hide).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(buttons, text="退出", command=self.on_close).pack(side=tk.LEFT)

        self.status_var = tk.StringVar(value="状态：正在检测...")
        self.status_label = ttk.Label(main, textvariable=self.status_var, foreground="#0066cc")
        self.status_label.pack(anchor=tk.W, pady=(12, 4))

        log_frame = ttk.LabelFrame(main, text="运行日志", padding=6)
        log_frame.pack(fill=tk.BOTH, expand=True)
        self.log_widget = tk.Text(log_frame, height=9, wrap=tk.WORD, font=("Consolas", 9))
        self.log_widget.pack(fill=tk.BOTH, expand=True, side=tk.LEFT)
        scrollbar = ttk.Scrollbar(log_frame, command=self.log_widget.yview)
        scrollbar.pack(fill=tk.Y, side=tk.RIGHT)
        self.log_widget.config(yscrollcommand=scrollbar.set)

        self.root.after(150, self.poll_queue)
        if self.auto_var.get():
            self.start_worker()

    def log(self, message, level="INFO"):
        try:
            with self.log_file.open("a", encoding="utf-8") as handle:
                from datetime import datetime
                stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                handle.write("{} [{}] {}\n".format(stamp, level, message))
        except OSError:
            pass
        self.queue.put(("log", message, level))

    def poll_queue(self):
        try:
            while True:
                kind, message, level = self.queue.get_nowait()
                if kind == "status":
                    self.status_var.set("状态：" + message)
                    color = "#008000" if "在线" in message and "离线" not in message else "#cc3300"
                    self.status_label.configure(foreground=color)
                else:
                    self.log_widget.insert(tk.END, message + "\n")
                    self.log_widget.see(tk.END)
        except queue.Empty:
            pass
        self.root.after(150, self.poll_queue)

    def worker_loop(self):
        self.log("后台自动连接已启动")
        while not self.stop_event.is_set():
            config = ensure_config()
            client_ip = cn.get_client_ip(config)
            if cn.is_online(config, client_ip):
                busy = cn.is_system_busy(config)
                wait = max(60, int(config.get("BusyIntervalSeconds", 600))) if busy else max(10, int(config.get("IntervalSeconds", 60)))
                suffix = "（电脑繁忙，10分钟检测）" if busy else ""
                self.queue.put(("status", "在线，IP：{}{}".format(client_ip, suffix)))
            else:
                if config.get("WifiName") and not self.immediate_event.is_set():
                    cn.ensure_wifi(config, lambda msg, lvl="INFO": self.log(msg, lvl))
                    client_ip = cn.get_client_ip(config)
                self.queue.put(("status", "离线，正在连接..."))
                if client_ip:
                    ok = cn.login_once(config, client_ip, lambda msg, lvl="INFO": self.log(msg, lvl))
                    if ok:
                        self.log("认证成功，等待网络确认")
                    else:
                        self.log("认证未成功，稍后重试", "WARN")
                else:
                    self.log("获取客户端 IP 失败", "WARN")
                wait = max(5, int(config.get("OfflineIntervalSeconds", 15)))

            self.immediate_event.clear()
            if self.stop_event.wait(wait):
                break

    def start_worker(self):
        if self.worker and self.worker.is_alive():
            return
        self.stop_event.clear()
        self.worker = threading.Thread(target=self.worker_loop, daemon=True)
        self.worker.start()

    def apply_inputs(self):
        self.config["Username"] = self.user_var.get().strip()
        self.config["Password"] = self.pass_var.get()
        self.config["WifiName"] = self.wifi_var.get().strip()
        self.config["PortalBase"] = self.portal_var.get().strip().rstrip("/")
        self.config["AutoConnect"] = self.auto_var.get()
        self.config["RunAtStartup"] = self.startup_var.get()
        save_config(self.config)
        set_run_at_startup(self.config["RunAtStartup"])

    def on_save_connect(self):
        if not self.user_var.get().strip() or not self.pass_var.get():
            messagebox.showwarning("提示", "账号和密码不能为空")
            return
        if not self.portal_var.get().strip():
            messagebox.showwarning("提示", "登录网址不能为空")
            return
        self.apply_inputs()
        self.log("配置已保存")
        if self.auto_var.get():
            self.start_worker()
        else:
            self.stop_event.set()
        self.immediate_event.set()

    def on_logout(self):
        self.apply_inputs()
        cn.logout_once(self.config, lambda msg, lvl="INFO": self.log(msg, lvl))
        self.queue.put(("status", "已断开"))

    def on_hide(self):
        self.apply_inputs()
        try:
            subprocess.Popen(
                [str(exe_path()), "--background"],
                creationflags=0x00000008,
                env=child_environment()
            )
        except Exception as exc:
            messagebox.showerror("错误", "无法启动后台模式：{}".format(exc))
            return
        self.on_close()

    def on_close(self):
        self.stop_event.set()
        self.root.destroy()


def run_headless():
    if not acquire_single_instance(r"Local\PiggyWifiAutoBackground"):
        return
    config = ensure_config()
    log = cn.make_logger(config, False)
    log("后台无界面模式已启动")
    while True:
        config = ensure_config()
        client_ip = cn.get_client_ip(config)
        if cn.is_online(config, client_ip):
            busy = cn.is_system_busy(config)
            wait = max(60, int(config.get("BusyIntervalSeconds", 600))) if busy else max(10, int(config.get("IntervalSeconds", 60)))
            log("在线，IP：{}，下次检测 {}s{}".format(client_ip, wait, "（电脑繁忙）" if busy else ""))
            time.sleep(wait)
            continue
        if config.get("WifiName"):
            cn.ensure_wifi(config, log)
            client_ip = cn.get_client_ip(config)
        log("离线，正在连接，IP：{}".format(client_ip))
        if client_ip:
            cn.login_once(config, client_ip, log)
        time.sleep(max(5, int(config.get("OfflineIntervalSeconds", 15))))


def main():
    if "--background" in sys.argv:
        run_headless()
        return
    if not acquire_single_instance(r"Local\PiggyWifiAutoGui"):
        return
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
