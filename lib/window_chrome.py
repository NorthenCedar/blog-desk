"""Windows 原生无边框窗口框架：亚克力磨砂、边缘缩放、原生拖动与 Windows 11 分屏（Aero Snap / Snap Layouts）。"""

from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
import sys
import winreg

# Win32 样式与消息常量
GWL_STYLE = -16
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_THICKFRAME = 0x00040000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

WM_GETMINMAXINFO = 0x0024
WM_NCDESTROY = 0x0082
WM_NCCALCSIZE = 0x0083
WM_NCHITTEST = 0x0084
WM_NCLBUTTONDOWN = 0x00A1

HTCAPTION = 2
HTLEFT = 10
HTRIGHT = 11
HTTOP = 12
HTTOPLEFT = 13
HTTOPRIGHT = 14
HTBOTTOM = 15
HTBOTTOMLEFT = 16
HTBOTTOMRIGHT = 17

EDGE_HIT = {
    "n": HTTOP,
    "s": HTBOTTOM,
    "w": HTLEFT,
    "e": HTRIGHT,
    "nw": HTTOPLEFT,
    "ne": HTTOPRIGHT,
    "sw": HTBOTTOMLEFT,
    "se": HTBOTTOMRIGHT,
}

DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2
DWMWA_SYSTEMBACKDROP_TYPE = 38
DWMSBT_TRANSIENTWINDOW = 3


class MonitorInfo(ct.Structure):
    _fields_ = [
        ("size", wt.DWORD), ("monitor", wt.RECT), ("work", wt.RECT), ("flags", wt.DWORD),
    ]


class MinMaxInfo(ct.Structure):
    _fields_ = [(name, wt.POINT) for name in ("reserved", "size", "position", "minimum", "maximum")]


class NcCalcSizeParams(ct.Structure):
    _fields_ = [("rgrc", wt.RECT * 3), ("lppos", ct.c_void_p)]


def _win32_apis():
    user = ct.WinDLL("user32", use_last_error=True)
    controls = ct.WinDLL("comctl32", use_last_error=True)
    dwm = ct.WinDLL("dwmapi", use_last_error=True)

    is_64 = ct.sizeof(ct.c_void_p) == 8
    long_ptr = ct.c_ssize_t if is_64 else ct.c_long
    get_wl = user.GetWindowLongPtrW if is_64 else user.GetWindowLongW
    set_wl = user.SetWindowLongPtrW if is_64 else user.SetWindowLongW
    get_wl.argtypes = (wt.HWND, ct.c_int)
    get_wl.restype = long_ptr
    set_wl.argtypes = (wt.HWND, ct.c_int, long_ptr)
    set_wl.restype = long_ptr

    user.SetWindowPos.argtypes = (wt.HWND, wt.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT)
    user.SetWindowPos.restype = wt.BOOL
    user.MonitorFromWindow.argtypes = (wt.HWND, wt.DWORD)
    user.MonitorFromWindow.restype = wt.HMONITOR
    user.GetMonitorInfoW.argtypes = (wt.HMONITOR, ct.POINTER(MonitorInfo))
    user.GetMonitorInfoW.restype = wt.BOOL
    user.IsZoomed.argtypes = (wt.HWND,)
    user.IsZoomed.restype = wt.BOOL
    user.GetWindowRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))
    user.GetWindowRect.restype = wt.BOOL
    user.GetCursorPos.argtypes = (ct.POINTER(wt.POINT),)
    user.GetCursorPos.restype = wt.BOOL
    user.ReleaseCapture.argtypes = ()
    user.ReleaseCapture.restype = wt.BOOL
    user.SendMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
    user.SendMessageW.restype = ct.c_ssize_t

    dwm.DwmSetWindowAttribute.argtypes = (wt.HWND, wt.DWORD, ct.c_void_p, wt.DWORD)
    dwm.DwmSetWindowAttribute.restype = ct.c_long
    return user, controls, dwm, get_wl, set_wl


def _make_lparam(x: int, y: int) -> int:
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def start_native_nc_action(form, hwnd: int, hit_code: int) -> bool:
    """把拖动或边缘缩放交还给 Windows 窗口管理器（须在 UI 线程调用 ReleaseCapture + WM_NCLBUTTONDOWN）。

    优点：
      · 100% 原生零延迟跟手（不再经过 JS → IPC → Form.move()）；
      · 自动解锁 Aero Snap 拖边半屏、拖到顶边唤出 Windows 11 Snap Layouts 分屏条；
      · 最大化状态下拖住顶栏下拉可原生还原并跟手；
      · 四边四角任意缩放长宽比。
    """
    if not hwnd:
        return False
    user, _, _, _, _ = _win32_apis()

    def _run():
        try:
            pt = wt.POINT()
            user.GetCursorPos(ct.byref(pt))
            user.ReleaseCapture()
            user.SendMessageW(
                wt.HWND(hwnd),
                WM_NCLBUTTONDOWN,
                wt.WPARAM(hit_code),
                wt.LPARAM(_make_lparam(pt.x, pt.y)),
            )
        except Exception:  # noqa: BLE001
            pass

    if form is not None:
        try:
            import importlib
            action_cls = getattr(importlib.import_module("System"), "Action")
            form.BeginInvoke(action_cls(_run))
            return True
        except Exception:  # noqa: BLE001
            pass
    _run()
    return True


def respect_work_area(hwnd):
    """给无边框窗口补回标准 Win32 帧能力（自由缩放、Aero Snap、Windows 11 分屏与圆角），同时去掉原生标题栏。"""
    user, controls, dwm, get_wl, set_wl = _win32_apis()

    # 补回 WS_CAPTION | WS_THICKFRAME | WS_MAXIMIZEBOX | WS_MINIMIZEBOX，但**明确去掉 WS_SYSMENU**：
    #   · WS_THICKFRAME + WS_CAPTION + WS_MAXIMIZEBOX 保证系统原生圆角、阴影、拖边半屏 Aero Snap、
    #     Windows 11 顶部 Snap Layouts 分屏栏与 Win+←/→ 快捷键全部可用；
    #   · 去掉 WS_SYSMENU 可让 DWM 完全不绘制右上角原生「— □ ×」三个按钮（实测 DWMWA_CAPTION_BUTTON_BOUNDS 宽归零）。
    style = get_wl(hwnd, GWL_STYLE)
    wanted = WS_CAPTION | WS_THICKFRAME | WS_MAXIMIZEBOX | WS_MINIMIZEBOX
    next_style = (style | wanted) & ~WS_SYSMENU
    if style != next_style:
        set_wl(hwnd, GWL_STYLE, next_style)

    # Windows 11 原生圆角（老版本 Windows 会忽略此属性，不影响运行）
    if sys.getwindowsversion().build >= 22000:
        pref = ct.c_int(DWMWCP_ROUND)
        dwm.DwmSetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ct.byref(pref), ct.sizeof(pref))

    subclass = ct.WINFUNCTYPE(ct.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, ct.c_size_t, ct.c_size_t)
    controls.SetWindowSubclass.argtypes = (wt.HWND, subclass, ct.c_size_t, ct.c_size_t)
    controls.SetWindowSubclass.restype = wt.BOOL
    controls.RemoveWindowSubclass.argtypes = (wt.HWND, subclass, ct.c_size_t)
    controls.RemoveWindowSubclass.restype = wt.BOOL
    controls.DefSubclassProc.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
    controls.DefSubclassProc.restype = ct.c_ssize_t

    @subclass
    def on_message(handle, message, wparam, lparam, identifier, _):
        if message == WM_NCDESTROY:
            controls.RemoveWindowSubclass(handle, on_message, identifier)
            return controls.DefSubclassProc(handle, message, wparam, lparam)

        if message == WM_NCCALCSIZE and wparam and lparam:
            # 去掉原生非客户区标题栏与粗边框（保留 WS_THICKFRAME 的缩放和分屏语义）。
            # 最大化时 Windows 会把窗口外扩隐形边框厚度，这里把客户区严丝合缝贴齐工作区，
            # 防止红绿灯与边缘被屏幕裁切或遮挡任务栏。
            if user.IsZoomed(handle):
                monitor = user.MonitorFromWindow(handle, 2)
                info = MonitorInfo(size=ct.sizeof(MonitorInfo))
                if user.GetMonitorInfoW(monitor, ct.byref(info)):
                    params = NcCalcSizeParams.from_address(lparam)
                    params.rgrc[0].left = info.work.left
                    params.rgrc[0].top = info.work.top
                    params.rgrc[0].right = info.work.right
                    params.rgrc[0].bottom = info.work.bottom
            return 0

        if message == WM_NCHITTEST and not user.IsZoomed(handle):
            # 顶层窗口四边 6px / 四角 12px 命中测试（WebView2 之外的细缘兜底）
            rect = wt.RECT()
            if user.GetWindowRect(handle, ct.byref(rect)):
                x = ct.c_short(lparam & 0xFFFF).value
                y = ct.c_short((lparam >> 16) & 0xFFFF).value
                bw = 6
                left = x < rect.left + bw
                right = x >= rect.right - bw
                top = y < rect.top + bw
                bottom = y >= rect.bottom - bw
                if top and left:
                    return HTTOPLEFT
                if top and right:
                    return HTTOPRIGHT
                if bottom and left:
                    return HTBOTTOMLEFT
                if bottom and right:
                    return HTBOTTOMRIGHT
                if left:
                    return HTLEFT
                if right:
                    return HTRIGHT
                if top:
                    return HTTOP
                if bottom:
                    return HTBOTTOM

        result = controls.DefSubclassProc(handle, message, wparam, lparam)
        if message == WM_GETMINMAXINFO and lparam:
            monitor = user.MonitorFromWindow(handle, 2)
            info = MonitorInfo(size=ct.sizeof(MonitorInfo))
            if user.GetMonitorInfoW(monitor, ct.byref(info)):
                bounds = MinMaxInfo.from_address(lparam)
                bounds.position = wt.POINT(info.work.left - info.monitor.left, info.work.top - info.monitor.top)
                bounds.size = wt.POINT(info.work.right - info.work.left, info.work.bottom - info.work.top)
        return result

    if not controls.SetWindowSubclass(hwnd, on_message, 1, 0):
        raise ct.WinError(ct.get_last_error())

    # 通知 DWM 立刻按新的无非客户区样式刷新窗口框
    user.SetWindowPos(
        hwnd, 0, 0, 0, 0, 0,
        SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
    )
    return on_message  # 窗口销毁前须保留函数指针。


def enable_acrylic(form):
    from webview.platforms.winforms import WinForms, Color

    if sys.getwindowsversion().build < 22621 or WinForms.SystemInformation.HighContrast:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\Themes\Personalize") as key:
            enabled, _ = winreg.QueryValueEx(key, "EnableTransparency")
    except FileNotFoundError:
        enabled = True
    if not enabled:
        return False

    dwm = ct.WinDLL("dwmapi")
    dwm.DwmSetWindowAttribute.argtypes = (wt.HWND, wt.DWORD, ct.c_void_p, wt.DWORD)
    dwm.DwmSetWindowAttribute.restype = ct.c_long

    class Margins(ct.Structure):
        _fields_ = [(side, ct.c_int) for side in ("left", "right", "top", "bottom")]

    dwm.DwmExtendFrameIntoClientArea.argtypes = (wt.HWND, ct.POINTER(Margins))
    dwm.DwmExtendFrameIntoClientArea.restype = ct.c_long
    hwnd = form.Handle.ToInt64()
    acrylic = ct.c_int(DWMSBT_TRANSIENTWINDOW)  # 系统桌面亚克力
    if dwm.DwmSetWindowAttribute(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, ct.byref(acrylic), ct.sizeof(acrylic)) != 0:
        return False
    if dwm.DwmExtendFrameIntoClientArea(hwnd, ct.byref(Margins(-1, -1, -1, -1))) != 0:
        return False
    # 黑色 WinForms 底面留给 DWM 合成，WebView2 只绘制网页本身。
    form.BackColor = Color.Black
    form.webview.DefaultBackgroundColor = Color.Transparent
    return True
