"""Background keyboard input using the native Windows Raw Input API.

Unlike a global keyboard hook, Raw Input is also delivered while a compatible
game owns the foreground window or uses exclusive/full-screen input handling.
The listener is read-only: it never injects, blocks, or modifies keystrokes.
"""

from __future__ import annotations

import ctypes
import logging
import os
import threading
from ctypes import wintypes
from typing import Callable


WM_INPUT = 0x00FF
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
RID_INPUT = 0x10000003
RIM_TYPEKEYBOARD = 1
RIDEV_INPUTSINK = 0x00000100
RI_KEY_BREAK = 0x0001
RI_KEY_E0 = 0x0002
MAPVK_VSC_TO_VK_EX = 3

VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_NUMPAD_ENTER_VENDOR = 0xFD


LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(
    LRESULT,
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [
        ("usUsagePage", wintypes.USHORT),
        ("usUsage", wintypes.USHORT),
        ("dwFlags", wintypes.DWORD),
        ("hwndTarget", wintypes.HWND),
    ]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [
        ("dwType", wintypes.DWORD),
        ("dwSize", wintypes.DWORD),
        ("hDevice", wintypes.HANDLE),
        ("wParam", wintypes.WPARAM),
    ]


class RAWKEYBOARD(ctypes.Structure):
    _fields_ = [
        ("MakeCode", wintypes.USHORT),
        ("Flags", wintypes.USHORT),
        ("Reserved", wintypes.USHORT),
        ("VKey", wintypes.USHORT),
        ("Message", wintypes.UINT),
        ("ExtraInformation", wintypes.ULONG),
    ]


user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

user32.DefWindowProcW.restype = LRESULT
user32.DefWindowProcW.argtypes = [
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
]
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wintypes.ATOM
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HWND,
    wintypes.HANDLE,
    wintypes.HINSTANCE,
    wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.GetMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
]
user32.GetMessageW.restype = ctypes.c_int
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.PostMessageW.argtypes = [
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
]
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.RegisterRawInputDevices.argtypes = [
    ctypes.POINTER(RAWINPUTDEVICE),
    wintypes.UINT,
    wintypes.UINT,
]
user32.RegisterRawInputDevices.restype = wintypes.BOOL
user32.GetRawInputData.argtypes = [
    wintypes.HANDLE,
    wintypes.UINT,
    wintypes.LPVOID,
    ctypes.POINTER(wintypes.UINT),
    wintypes.UINT,
]
user32.GetRawInputData.restype = wintypes.UINT
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE


def normalize_virtual_key(vkey: int, make_code: int, flags: int) -> int | None:
    """Convert generic Raw Input modifiers into their physical left/right VK."""
    if vkey == 0xFF:
        return None
    if vkey == VK_SHIFT:
        mapped = int(user32.MapVirtualKeyW(make_code, MAPVK_VSC_TO_VK_EX))
        if mapped in (VK_LSHIFT, VK_RSHIFT):
            return mapped
        if make_code == 0x2A:
            return VK_LSHIFT
        if make_code == 0x36:
            return VK_RSHIFT
    if vkey == VK_CONTROL:
        return VK_RCONTROL if flags & RI_KEY_E0 else VK_LCONTROL
    if vkey == VK_MENU:
        return VK_RMENU if flags & RI_KEY_E0 else VK_LMENU
    if vkey == VK_RETURN and flags & RI_KEY_E0:
        return VK_NUMPAD_ENTER_VENDOR
    return vkey


class RawKeyboardListener:
    def __init__(
        self,
        on_press: Callable[[int], None],
        on_release: Callable[[int], None],
    ) -> None:
        self.on_press = on_press
        self.on_release = on_release
        self.ready = threading.Event()
        self.thread: threading.Thread | None = None
        self.hwnd: int | None = None
        self.error: Exception | None = None
        self.class_name = f"K619RawKeyboard-{os.getpid()}-{id(self)}"
        self._wnd_proc = WNDPROC(self._window_proc)

    def start(self) -> None:
        self.thread = threading.Thread(target=self._message_loop, name="K619RawInput", daemon=True)
        self.thread.start()
        if not self.ready.wait(timeout=3.0):
            raise TimeoutError("Windows Raw Input listener did not initialize")
        if self.error is not None:
            raise RuntimeError("Windows Raw Input listener failed") from self.error

    def stop(self) -> None:
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def join(self, timeout: float | None = None) -> None:
        if self.thread is not None:
            self.thread.join(timeout=timeout)

    def is_alive(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def _message_loop(self) -> None:
        instance = kernel32.GetModuleHandleW(None)
        atom = 0
        try:
            window_class = WNDCLASSW()
            window_class.lpfnWndProc = self._wnd_proc
            window_class.hInstance = instance
            window_class.lpszClassName = self.class_name
            atom = user32.RegisterClassW(ctypes.byref(window_class))
            if not atom:
                raise ctypes.WinError()

            hwnd_message = wintypes.HWND(-3)
            self.hwnd = user32.CreateWindowExW(
                0,
                self.class_name,
                self.class_name,
                0,
                0,
                0,
                0,
                0,
                hwnd_message,
                None,
                instance,
                None,
            )
            if not self.hwnd:
                raise ctypes.WinError()

            keyboard_device = RAWINPUTDEVICE(0x01, 0x06, RIDEV_INPUTSINK, self.hwnd)
            if not user32.RegisterRawInputDevices(
                ctypes.byref(keyboard_device),
                1,
                ctypes.sizeof(RAWINPUTDEVICE),
            ):
                raise ctypes.WinError()

            self.ready.set()
            message = wintypes.MSG()
            while True:
                result = user32.GetMessageW(ctypes.byref(message), None, 0, 0)
                if result == 0:
                    break
                if result == -1:
                    raise ctypes.WinError()
                user32.TranslateMessage(ctypes.byref(message))
                user32.DispatchMessageW(ctypes.byref(message))
        except Exception as error:
            self.error = error
            logging.exception("Windows Raw Input listener failed")
            self.ready.set()
        finally:
            if self.hwnd and user32.IsWindow(self.hwnd):
                user32.DestroyWindow(self.hwnd)
            self.hwnd = None
            if atom:
                user32.UnregisterClassW(self.class_name, instance)
            self.ready.set()

    def _window_proc(self, hwnd, message, wparam, lparam):
        try:
            if message == WM_INPUT:
                self._handle_raw_input(lparam)
                return 0
            if message == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if message == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception as error:
            self.error = error
            logging.exception("Could not process a Windows Raw Input event")
            user32.PostQuitMessage(1)
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def _handle_raw_input(self, raw_input_handle: int) -> None:
        size = wintypes.UINT(0)
        header_size = ctypes.sizeof(RAWINPUTHEADER)
        result = user32.GetRawInputData(
            raw_input_handle,
            RID_INPUT,
            None,
            ctypes.byref(size),
            header_size,
        )
        if result == 0xFFFFFFFF or not size.value:
            raise ctypes.WinError()

        buffer = ctypes.create_string_buffer(size.value)
        result = user32.GetRawInputData(
            raw_input_handle,
            RID_INPUT,
            buffer,
            ctypes.byref(size),
            header_size,
        )
        if result == 0xFFFFFFFF:
            raise ctypes.WinError()

        header = RAWINPUTHEADER.from_buffer_copy(buffer.raw)
        if header.dwType != RIM_TYPEKEYBOARD:
            return
        keyboard = RAWKEYBOARD.from_buffer_copy(buffer.raw, header_size)
        virtual_key = normalize_virtual_key(keyboard.VKey, keyboard.MakeCode, keyboard.Flags)
        if virtual_key is None:
            return
        if keyboard.Flags & RI_KEY_BREAK:
            self.on_release(virtual_key)
        else:
            self.on_press(virtual_key)
