"""Paste text into the focused Windows application, then restore the clipboard."""

import ctypes
import os
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)


def _api(dll, name, restype, *argtypes):
    function = getattr(dll, name)
    function.restype, function.argtypes = restype, argtypes
    return function


H, B, U, D = wintypes.HANDLE, wintypes.BOOL, wintypes.UINT, wintypes.DWORD
OpenClipboard = _api(user32, "OpenClipboard", B, wintypes.HWND)
CloseClipboard = _api(user32, "CloseClipboard", B)
EmptyClipboard = _api(user32, "EmptyClipboard", B)
EnumClipboardFormats = _api(user32, "EnumClipboardFormats", U, U)
GetClipboardData = _api(user32, "GetClipboardData", H, U)
SetClipboardData = _api(user32, "SetClipboardData", H, U, H)
RegisterClipboardFormat = _api(user32, "RegisterClipboardFormatW", U, wintypes.LPCWSTR)
GetClipboardSequenceNumber = _api(user32, "GetClipboardSequenceNumber", D)
GetForegroundWindow = _api(user32, "GetForegroundWindow", wintypes.HWND)
GetWindowThreadProcessId = _api(user32, "GetWindowThreadProcessId", D, wintypes.HWND, ctypes.POINTER(D))
GetAsyncKeyState = _api(user32, "GetAsyncKeyState", ctypes.c_short, ctypes.c_int)
GlobalAlloc = _api(kernel32, "GlobalAlloc", H, U, ctypes.c_size_t)
GlobalLock = _api(kernel32, "GlobalLock", ctypes.c_void_p, H)
GlobalUnlock = _api(kernel32, "GlobalUnlock", B, H)
GlobalSize = _api(kernel32, "GlobalSize", ctypes.c_size_t, H)
GlobalFree = _api(kernel32, "GlobalFree", H, H)
OpenProcess = _api(kernel32, "OpenProcess", H, D, B, D)
CloseHandle = _api(kernel32, "CloseHandle", B, H)
GetCurrentProcess = _api(kernel32, "GetCurrentProcess", H)
OpenProcessToken = _api(advapi32, "OpenProcessToken", B, H, D, ctypes.POINTER(H))
GetTokenInformation = _api(advapi32, "GetTokenInformation", B, H, ctypes.c_int,
                           ctypes.c_void_p, D, ctypes.POINTER(D))

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
# Formats whose handle is not a plain memory block and cannot be copied byte for byte.
# Bitmaps are still preserved through CF_DIB.
UNCOPYABLE = {2, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E}


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", D),
                ("time", D), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):  # only here so the union has the right size
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", D),
                ("dwFlags", D), ("time", D), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", D), ("u", _INPUTUNION)]


SendInput = _api(user32, "SendInput", U, U, ctypes.POINTER(INPUT), ctypes.c_int)


class _Clipboard:
    """Open the clipboard, retrying while another program holds it."""

    def __init__(self, hwnd):
        self.hwnd = hwnd

    def __enter__(self):
        for _ in range(20):
            if OpenClipboard(self.hwnd):
                return self
            time.sleep(0.05)
        raise OSError("the clipboard is in use by another program")

    def __exit__(self, *_):
        CloseClipboard()


def _put(fmt, data: bytes):
    handle = GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not handle:
        raise MemoryError("GlobalAlloc failed")
    pointer = GlobalLock(handle)
    ctypes.memmove(pointer, data, len(data))
    GlobalUnlock(handle)
    if not SetClipboardData(fmt, handle):
        GlobalFree(handle)  # ownership did not pass to Windows
        raise ctypes.WinError(ctypes.get_last_error())


def _snapshot():
    """Copy every memory-backed format. The clipboard must already be open."""
    saved, fmt = [], 0
    while True:
        fmt = EnumClipboardFormats(fmt)
        if not fmt:
            return saved
        if fmt in UNCOPYABLE or 0x200 <= fmt <= 0x3FF:
            continue
        handle = GetClipboardData(fmt)
        size = GlobalSize(handle) if handle else 0
        if not size:
            continue
        pointer = GlobalLock(handle)
        if pointer:
            saved.append((fmt, ctypes.string_at(pointer, size)))
            GlobalUnlock(handle)


def _is_elevated(process):
    token = H()
    if not OpenProcessToken(process, 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
        return None
    elevated, length = D(), D()
    ok = GetTokenInformation(token, 20, ctypes.byref(elevated), 4, ctypes.byref(length))
    CloseHandle(token)
    return bool(elevated.value) if ok else None


def _target_problem():
    """Return why Ctrl+V cannot reach the focused window, or None."""
    window = GetForegroundWindow()
    if not window:
        return "No window is focused on the PC"
    pid = D()
    GetWindowThreadProcessId(window, ctypes.byref(pid))
    if pid.value == os.getpid():
        return "Click into a text field on the PC first (TextBridge is focused)"
    if not _is_elevated(GetCurrentProcess()):
        process = OpenProcess(0x1000, False, pid.value)  # query limited information
        if process:
            elevated = _is_elevated(process)
            CloseHandle(process)
            if elevated:
                return "The focused app runs as administrator; Windows blocks the paste"
    return None


def _modifiers_held():
    # Shift, Alt, left Win, right Win would turn Ctrl+V into another shortcut.
    return any(GetAsyncKeyState(key) & 0x8000 for key in (0x10, 0x12, 0x5B, 0x5C))


def _send_ctrl_v():
    def key(code, up=False):
        return INPUT(1, _INPUTUNION(ki=KEYBDINPUT(code, 0, 2 if up else 0, 0, 0)))

    events = (INPUT * 4)(key(0x11), key(0x56), key(0x56, True), key(0x11, True))
    return SendInput(4, events, ctypes.sizeof(INPUT)) == 4


class ClipboardPaster:
    def __init__(self, hwnd):
        # Windows needs a real owner window for SetClipboardData to be reliable.
        self.hwnd = hwnd

    def paste(self, text: str):
        problem = _target_problem()
        if problem:
            return False, problem
        for _ in range(30):
            if not _modifiers_held():
                break
            time.sleep(0.05)
        else:
            return False, "Release the Shift, Alt or Windows key on the PC and retry"

        windows_text = text.replace("\r\n", "\n").replace("\n", "\r\n")
        data = windows_text.encode("utf-16-le") + b"\x00\x00"
        # Keeps phone text out of Windows clipboard history and cloud sync.
        private = RegisterClipboardFormat("ExcludeClipboardContentFromMonitorProcessing")

        with _Clipboard(self.hwnd):
            saved = _snapshot()
            EmptyClipboard()
            try:
                _put(CF_UNICODETEXT, data)
                _put(private, b"\x00")
            except Exception:
                self._write(saved)
                raise
        sequence = GetClipboardSequenceNumber()

        time.sleep(0.05)
        sent = _send_ctrl_v()
        # The target reads the clipboard asynchronously: give slow apps time.
        time.sleep(0.8 if sent else 0)

        try:
            if GetClipboardSequenceNumber() == sequence:
                with _Clipboard(self.hwnd):
                    EmptyClipboard()
                    self._write(saved)
        except OSError:
            pass  # the paste already happened; do not report it as failed

        if not sent:
            return False, "Windows rejected the Ctrl+V keystroke"
        return True, "Text pasted successfully"

    @staticmethod
    def _write(saved):
        for fmt, data in saved:
            try:
                _put(fmt, data)
            except OSError:
                continue  # one unrestorable format must not lose the others
