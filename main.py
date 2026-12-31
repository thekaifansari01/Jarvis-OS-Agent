import faulthandler
import os
import sys
import platform
import threading
import warnings
import logging
import signal
import hashlib
import time
import ctypes
from ctypes import wintypes
import atexit

os.environ['PYTHONUNBUFFERED'] = '1'
os.environ['OMP_NUM_THREADS'] = '4'
os.environ['MKL_NUM_THREADS'] = '4'
os.environ['KMP_DUPLICATE_LIB_OK'] = 'TRUE'
os.environ['ANONYMIZED_TELEMETRY'] = 'False'
os.environ['POSTHOG_DISABLED'] = '1'
os.environ['TOGETHER_NO_BANNER'] = '1'
os.environ['PYGAME_HIDE_SUPPORT_PROMPT'] = '1'
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '3'

warnings.filterwarnings('ignore')

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(PROJECT_ROOT)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(write_through=True)
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(write_through=True)

from core.logger.logger import logger, set_console_logging, configure_ui_log_bridge
from core.ui.terminalUi import terminal_ui
from terminalCommands import handle_cli_commands, create_lock_file, remove_lock_file, is_jarvis_running

_faulthandler_file = None


def _setup_faulthandler():
    global _faulthandler_file
    try:
        from pathlib import Path
        from core.brain.config import CONFIG
        log_dir = Path(CONFIG["LOG_FILE"]).parent
    except Exception:
        from pathlib import Path
        log_dir = Path(PROJECT_ROOT) / "Data" / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        _faulthandler_file = open(log_dir / "faulthandler.log", "a", encoding="utf-8")
        faulthandler.enable(file=_faulthandler_file)
    except Exception:
        pass


_setup_faulthandler()

_is_running = True
_shutdown_lock = threading.Lock()
_shutdown_started = False
_console_hwnd = None
_tray_icon = None
_tray_ready = False
_hidden_to_tray = False
_last_hidden_hwnd = None
_executor = None
_console_ctrl_handler_ref = None
_restore_grace_until = 0.0
_close_hook_handle = None
_close_hook_proc_ref = None
_close_hook_thread = None
_close_hook_thread_id = 0
_close_hook_lock = threading.Lock()
_swallow_lbuttonup_until = 0.0
_console_hicon_small = None
_console_hicon_big = None
_prev_hicon_small = None
_prev_hicon_big = None
_console_icon_hwnd = None
_instance_mutex_handle = None
_wake_event_handle = None
_wake_listener_thread = None
_start_in_tray = False
_power_thread = None
_power_thread_id = 0
_power_wndproc_ref = None
_power_lock = threading.Lock()
_last_resume_ts = 0.0

SW_HIDE = 0
SW_SHOWNORMAL = 1
SW_SHOW = 5
SW_RESTORE = 9
WM_SYSCOMMAND = 0x0112
SC_RESTORE = 0xF120
GA_ROOT = 2
GA_ROOTOWNER = 3
HWND_TOPMOST = wintypes.HWND(-1)
HWND_NOTOPMOST = wintypes.HWND(-2)
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_SHOWWINDOW = 0x0040

WH_MOUSE_LL = 14
WM_QUIT = 0x0012
WM_NCHITTEST = 0x0084
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
HTCLOSE = 20
SMTO_ABORTIFHUNG = 0x0002
DWMWA_CAPTION_BUTTON_BOUNDS = 5
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
SM_CXICON = 11
SM_CYICON = 12
SM_CXSMICON = 49
SM_CYSMICON = 50
ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
INFINITE = 0xFFFFFFFF
WAIT_OBJECT_0 = 0
ASFW_ANY = 0xFFFFFFFF
WM_POWERBROADCAST = 0x0218
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMRESUMEAUTOMATIC = 0x0012
HWND_MESSAGE = wintypes.HWND(-3)

LRESULT = ctypes.c_ssize_t
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HANDLE),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HANDLE),
    ]


_user32 = None
_kernel32 = None
_dwmapi = None
_set_thread_dpi_ctx = None
_get_dpi_for_window = None

if platform.system() == "Windows":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        _dwmapi.DwmGetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        _dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
    except Exception:
        _dwmapi = None

    _kernel32.GetConsoleWindow.restype = wintypes.HWND
    _kernel32.GetCurrentThreadId.argtypes = []
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    _kernel32.SetConsoleTitleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.SetConsoleTitleW.restype = wintypes.BOOL
    _kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateMutexW.restype = wintypes.HANDLE
    _kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateEventW.restype = wintypes.HANDLE
    _kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.OpenEventW.restype = wintypes.HANDLE
    _kernel32.SetEvent.argtypes = [wintypes.HANDLE]
    _kernel32.SetEvent.restype = wintypes.BOOL
    _kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindow.restype = wintypes.BOOL
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindowAsync.restype = wintypes.BOOL
    _user32.BringWindowToTop.argtypes = [wintypes.HWND]
    _user32.BringWindowToTop.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetAncestor.restype = wintypes.HWND
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.WindowFromPoint.argtypes = [wintypes.POINT]
    _user32.WindowFromPoint.restype = wintypes.HWND
    _user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    _user32.EnumWindows.restype = wintypes.BOOL
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    _user32.AttachThreadInput.restype = wintypes.BOOL
    _user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    _user32.SendMessageTimeoutW.restype = LRESULT
    _user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    _user32.SetWindowsHookExW.restype = wintypes.HANDLE
    _user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
    _user32.UnhookWindowsHookEx.restype = wintypes.BOOL
    _user32.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    _user32.CallNextHookEx.restype = LRESULT
    _user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    _user32.GetMessageW.restype = wintypes.BOOL
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.TranslateMessage.restype = wintypes.BOOL
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.DispatchMessageW.restype = LRESULT
    _user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.PostThreadMessageW.restype = wintypes.BOOL
    _user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL
    _user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE,
        wintypes.LPCWSTR,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    _user32.LoadImageW.restype = wintypes.HANDLE
    _user32.DestroyIcon.argtypes = [wintypes.HANDLE]
    _user32.DestroyIcon.restype = wintypes.BOOL
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int
    _user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
    _user32.AllowSetForegroundWindow.restype = wintypes.BOOL
    _user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    _user32.RegisterClassExW.restype = wintypes.ATOM
    _user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    _user32.UnregisterClassW.restype = wintypes.BOOL
    _user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.DestroyWindow.restype = wintypes.BOOL
    _user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.DefWindowProcW.restype = LRESULT

    try:
        _set_thread_dpi_ctx = _user32.SetThreadDpiAwarenessContext
        _set_thread_dpi_ctx.argtypes = [ctypes.c_void_p]
        _set_thread_dpi_ctx.restype = ctypes.c_void_p
    except AttributeError:
        _set_thread_dpi_ctx = None

    try:
        _get_dpi_for_window = _user32.GetDpiForWindow
        _get_dpi_for_window.argtypes = [wintypes.HWND]
        _get_dpi_for_window.restype = wintypes.UINT
    except AttributeError:
        _get_dpi_for_window = None


def _get_window_class(hwnd):
    if not _user32 or not hwnd:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(hwnd, buf, 256)
        return buf.value
    except Exception:
        return ""


def _get_window_text(hwnd):
    if not _user32 or not hwnd:
        return ""
    try:
        length = _user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        _user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value
    except Exception:
        return ""


def _get_window_pid(hwnd):
    if not _user32 or not hwnd:
        return 0
    try:
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def _is_window_cloaked(hwnd):
    if not _dwmapi or not hwnd:
        return False
    try:
        cloaked = ctypes.c_int(0)
        hr = _dwmapi.DwmGetWindowAttribute(
            hwnd,
            DWMWA_CLOAKED,
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        return hr == 0 and cloaked.value != 0
    except Exception:
        return False


def _is_real_visible_window(hwnd):
    if not _user32 or not hwnd:
        return False
    try:
        if not _user32.IsWindow(hwnd):
            return False
        if not _user32.IsWindowVisible(hwnd):
            return False
        if _is_window_cloaked(hwnd):
            return False
        if not _user32.IsIconic(hwnd):
            rect = wintypes.RECT()
            if not _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return False
            if (rect.right - rect.left) <= 40 or (rect.bottom - rect.top) <= 40:
                return False
        return True
    except Exception:
        return False


def _get_ancestor_wt_pids():
    pids = set()
    try:
        import psutil
        proc = psutil.Process(os.getpid())
        for parent in proc.parents():
            try:
                name = (parent.name() or "").lower()
                if "windowsterminal" in name:
                    pids.add(parent.pid)
            except Exception:
                continue
    except Exception:
        pass
    return pids


def _find_windows_terminal_hwnd(title_hint="Jarvis", wt_pids=None, exact_only=False):
    if not _user32:
        return None
    try:
        pid_title_matched = []
        title_matched = []
        pid_matched = []
        fallback = []
        target_pids = wt_pids or set()
        hint_lower = (title_hint or "").lower()

        def _enum_cb(hwnd, lparam):
            if not _is_real_visible_window(hwnd):
                return True
            if _get_window_class(hwnd) != "CASCADIA_HOSTING_WINDOW_CLASS":
                return True
            text_lower = _get_window_text(hwnd).lower()
            w_pid = _get_window_pid(hwnd)
            has_title = bool(hint_lower) and (hint_lower in text_lower)
            has_pid = w_pid in target_pids
            if has_pid and has_title:
                pid_title_matched.append(hwnd)
            elif has_title:
                title_matched.append(hwnd)
            elif not exact_only:
                if has_pid:
                    pid_matched.append(hwnd)
                else:
                    fallback.append(hwnd)
            return True

        cb = WNDENUMPROC(_enum_cb)
        _user32.EnumWindows(cb, 0)

        if pid_title_matched:
            return pid_title_matched[0]
        if title_matched:
            return title_matched[0]
        if exact_only:
            return None

        fg_hwnd = _user32.GetForegroundWindow()
        if fg_hwnd and _is_real_visible_window(fg_hwnd) and _get_window_class(fg_hwnd) == "CASCADIA_HOSTING_WINDOW_CLASS":
            if not target_pids or _get_window_pid(fg_hwnd) in target_pids:
                return fg_hwnd
        if pid_matched:
            return pid_matched[0]
        if fg_hwnd and _is_real_visible_window(fg_hwnd) and _get_window_class(fg_hwnd) == "CASCADIA_HOSTING_WINDOW_CLASS":
            return fg_hwnd
        if fallback:
            return fallback[0]
    except Exception:
        pass
    return None


def _write_osc_title(title):
    try:
        if sys.stdout and hasattr(sys.stdout, "isatty") and sys.stdout.isatty():
            sys.stdout.write(f"\033]0;{title}\007")
            sys.stdout.flush()
    except Exception:
        pass


def set_terminal_title(title="Jarvis"):
    try:
        if platform.system() == "Windows":
            if _kernel32:
                _kernel32.SetConsoleTitleW(title)
            _write_osc_title(title)
        else:
            sys.stdout.write(f"\033]0;{title}\007")
            sys.stdout.flush()
    except Exception:
        pass


def _resolve_console_hwnd(allow_probe=False):
    if platform.system() != "Windows" or not _user32 or not _kernel32:
        return None
    if os.environ.get("TERM_PROGRAM", "").lower() == "vscode":
        return None
    try:
        raw_hwnd = _kernel32.GetConsoleWindow()
        if raw_hwnd and _user32.IsWindow(raw_hwnd):
            root = _user32.GetAncestor(raw_hwnd, GA_ROOTOWNER)
            candidate = root if (root and _user32.IsWindow(root)) else raw_hwnd
            cls = _get_window_class(candidate)
            if cls in ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"):
                if _is_real_visible_window(candidate) or (_hidden_to_tray and cls == "ConsoleWindowClass"):
                    return candidate

        wt_pids = _get_ancestor_wt_pids()

        if allow_probe:
            probe_title = f"Jarvis [{os.getpid()}]"
            try:
                set_terminal_title(probe_title)
                for _ in range(6):
                    time.sleep(0.04)
                    probed = _find_windows_terminal_hwnd(
                        title_hint=probe_title,
                        wt_pids=wt_pids,
                        exact_only=True,
                    )
                    if probed:
                        return probed
            finally:
                set_terminal_title("Jarvis")

        wt_hwnd = _find_windows_terminal_hwnd(
            title_hint="Jarvis",
            wt_pids=wt_pids,
            exact_only=False,
        )
        if wt_hwnd:
            return wt_hwnd
    except Exception:
        return None
    return None


def get_console_hwnd(allow_probe=False):
    global _console_hwnd
    if platform.system() != "Windows" or not _user32 or not _kernel32:
        return None
    if os.environ.get("TERM_PROGRAM", "").lower() == "vscode":
        return None
    if _console_hwnd and _user32.IsWindow(_console_hwnd):
        if _hidden_to_tray or _is_real_visible_window(_console_hwnd):
            return _console_hwnd
        _console_hwnd = None

    resolved = _resolve_console_hwnd(allow_probe=allow_probe)
    if resolved:
        _console_hwnd = resolved
    return _console_hwnd


def _ensure_jarvis_ico_path():
    icons_dir = os.path.join(PROJECT_ROOT, "Data", "icons")
    png_path = os.path.join(icons_dir, "jarvis.png")
    ico_path = os.path.join(icons_dir, "jarvis.ico")

    if os.path.exists(ico_path):
        if not os.path.exists(png_path) or os.path.getmtime(ico_path) >= os.path.getmtime(png_path):
            return ico_path

    if os.path.exists(png_path):
        try:
            from PIL import Image

            with Image.open(png_path) as src_img:
                rgba = src_img.convert("RGBA")
                size = max(rgba.size)
                canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
                canvas.paste(rgba, ((size - rgba.width) // 2, (size - rgba.height) // 2), rgba)
                os.makedirs(icons_dir, exist_ok=True)
                canvas.save(
                    ico_path,
                    format="ICO",
                    sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
                )
            if os.path.exists(ico_path):
                return ico_path
        except Exception:
            pass

    return ico_path if os.path.exists(ico_path) else None


def _is_safe_icon_hwnd(hwnd):
    if not _user32 or not hwnd or not _user32.IsWindow(hwnd):
        return False
    cls = _get_window_class(hwnd)
    if cls == "ConsoleWindowClass":
        return True
    if cls == "CASCADIA_HOSTING_WINDOW_CLASS":
        if "jarvis" in _get_window_text(hwnd).lower():
            return True
        wt_pids = _get_ancestor_wt_pids()
        if wt_pids and _get_window_pid(hwnd) in wt_pids:
            return True
    return False


def apply_console_icon(hwnd=None):
    global _console_hicon_small, _console_hicon_big, _prev_hicon_small, _prev_hicon_big, _console_icon_hwnd
    if platform.system() != "Windows" or not _user32:
        return False
    try:
        target = hwnd or get_console_hwnd(allow_probe=False)
        if not _is_safe_icon_hwnd(target):
            return False

        ico_path = _ensure_jarvis_ico_path()
        if not ico_path or not os.path.exists(ico_path):
            return False

        if not _console_hicon_small:
            cx_sm = _user32.GetSystemMetrics(SM_CXSMICON) or 16
            cy_sm = _user32.GetSystemMetrics(SM_CYSMICON) or 16
            _console_hicon_small = _user32.LoadImageW(None, ico_path, IMAGE_ICON, cx_sm, cy_sm, LR_LOADFROMFILE)

        if not _console_hicon_big:
            cx_big = _user32.GetSystemMetrics(SM_CXICON) or 32
            cy_big = _user32.GetSystemMetrics(SM_CYICON) or 32
            _console_hicon_big = _user32.LoadImageW(None, ico_path, IMAGE_ICON, cx_big, cy_big, LR_LOADFROMFILE)

        if not _console_hicon_small and not _console_hicon_big:
            return False

        if _console_hicon_small:
            prev_sm = ctypes.c_size_t(0)
            _user32.SendMessageTimeoutW(
                target,
                WM_SETICON,
                ICON_SMALL,
                _console_hicon_small,
                SMTO_ABORTIFHUNG,
                100,
                ctypes.byref(prev_sm),
            )
            if _console_icon_hwnd != target:
                _prev_hicon_small = prev_sm.value

        if _console_hicon_big:
            prev_big = ctypes.c_size_t(0)
            _user32.SendMessageTimeoutW(
                target,
                WM_SETICON,
                ICON_BIG,
                _console_hicon_big,
                SMTO_ABORTIFHUNG,
                100,
                ctypes.byref(prev_big),
            )
            if _console_icon_hwnd != target:
                _prev_hicon_big = prev_big.value

        _console_icon_hwnd = target
        return True
    except Exception:
        return False


def cleanup_console_icon():
    global _console_hicon_small, _console_hicon_big, _prev_hicon_small, _prev_hicon_big, _console_icon_hwnd
    if platform.system() != "Windows" or not _user32:
        return
    try:
        if _console_icon_hwnd and _user32.IsWindow(_console_icon_hwnd):
            if _console_hicon_small:
                res = ctypes.c_size_t(0)
                _user32.SendMessageTimeoutW(
                    _console_icon_hwnd,
                    WM_SETICON,
                    ICON_SMALL,
                    _prev_hicon_small or 0,
                    SMTO_ABORTIFHUNG,
                    100,
                    ctypes.byref(res),
                )
            if _console_hicon_big:
                res = ctypes.c_size_t(0)
                _user32.SendMessageTimeoutW(
                    _console_icon_hwnd,
                    WM_SETICON,
                    ICON_BIG,
                    _prev_hicon_big or 0,
                    SMTO_ABORTIFHUNG,
                    100,
                    ctypes.byref(res),
                )
        if _console_hicon_small:
            _user32.DestroyIcon(_console_hicon_small)
        if _console_hicon_big:
            _user32.DestroyIcon(_console_hicon_big)
    except Exception:
        pass
    finally:
        _console_hicon_small = None
        _console_hicon_big = None
        _prev_hicon_small = None
        _prev_hicon_big = None
        _console_icon_hwnd = None


def _compute_instance_hash():
    normalized = os.path.abspath(PROJECT_ROOT).replace("/", "\\").rstrip("\\").lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def _get_instance_sync_names():
    h = _compute_instance_hash()
    return f"Local\\JarvisOSAgent_Mutex_{h}", f"Local\\JarvisOSAgent_Wake_{h}"


def _signal_existing_instance_wake():
    if platform.system() != "Windows" or not _kernel32 or not _user32:
        return False
    _, wake_name = _get_instance_sync_names()
    h_ev = None
    try:
        h_ev = _kernel32.OpenEventW(EVENT_MODIFY_STATE, False, wake_name)
        if not h_ev:
            return False
        _user32.AllowSetForegroundWindow(ASFW_ANY)
        return bool(_kernel32.SetEvent(h_ev))
    except Exception:
        return False
    finally:
        if h_ev:
            try:
                _kernel32.CloseHandle(h_ev)
            except Exception:
                pass


def _acquire_single_instance_mutex(silent_wake=False):
    global _instance_mutex_handle
    if platform.system() != "Windows" or not _kernel32:
        return True
    mutex_name, _ = _get_instance_sync_names()
    try:
        h_mutex = _kernel32.CreateMutexW(None, False, mutex_name)
        if not h_mutex:
            return True
        last_err = ctypes.get_last_error()
        if last_err == ERROR_ALREADY_EXISTS:
            try:
                _kernel32.CloseHandle(h_mutex)
            except Exception:
                pass
            if not silent_wake:
                _signal_existing_instance_wake()
            return False
        _instance_mutex_handle = h_mutex
        return True
    except Exception:
        return True


def _start_wake_event_listener():
    global _wake_event_handle, _wake_listener_thread
    if platform.system() != "Windows" or not _kernel32:
        return
    if _wake_event_handle:
        return
    _, wake_name = _get_instance_sync_names()
    try:
        h_ev = _kernel32.CreateEventW(None, False, False, wake_name)
        if not h_ev:
            return
        _wake_event_handle = h_ev

        def _wake_worker():
            while _is_running and not _shutdown_started and _wake_event_handle:
                res = _kernel32.WaitForSingleObject(_wake_event_handle, INFINITE)
                if not _is_running or _shutdown_started:
                    break
                if res == WAIT_OBJECT_0:
                    try:
                        restore_console()
                    except Exception:
                        pass
                else:
                    break

        _wake_listener_thread = threading.Thread(target=_wake_worker, daemon=True, name="JarvisWakeListener")
        _wake_listener_thread.start()
    except Exception:
        pass


def _cleanup_instance_sync_handles():
    global _instance_mutex_handle, _wake_event_handle, _wake_listener_thread
    if platform.system() != "Windows" or not _kernel32:
        return
    h_ev = _wake_event_handle
    _wake_event_handle = None
    if h_ev:
        try:
            _kernel32.SetEvent(h_ev)
        except Exception:
            pass
        try:
            _kernel32.CloseHandle(h_ev)
        except Exception:
            pass
    h_mutex = _instance_mutex_handle
    _instance_mutex_handle = None
    if h_mutex:
        try:
            _kernel32.CloseHandle(h_mutex)
        except Exception:
            pass
    _wake_listener_thread = None


def _is_shared_terminal_session():
    try:
        import psutil
        proc = psutil.Process(os.getpid())
        for parent in proc.parents():
            try:
                name = (parent.name() or "").lower()
                if name in ("cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe"):
                    return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def disable_quickedit():
    if platform.system() == "Windows":
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.GetStdHandle(-10)
            mode = ctypes.c_ulong()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                mode.value &= ~0x0040
                mode.value |= 0x0080
                kernel32.SetConsoleMode(handle, mode)
        except Exception:
            pass


def lock_console_window(cols=96, rows=28, width_px=860, height_px=540, buffer_rows=5000):
    if platform.system() != "Windows":
        return
    disable_quickedit()


def _find_any_console_hwnd():
    if platform.system() != "Windows" or not _user32 or not _kernel32:
        return None
    for cand in (_last_hidden_hwnd, _console_hwnd):
        if cand and _user32.IsWindow(cand):
            return cand
    try:
        raw_hwnd = _kernel32.GetConsoleWindow()
        if raw_hwnd and _user32.IsWindow(raw_hwnd):
            root = _user32.GetAncestor(raw_hwnd, GA_ROOTOWNER)
            cand = root if (root and _user32.IsWindow(root)) else raw_hwnd
            cls = _get_window_class(cand)
            if cls in ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"):
                return cand
    except Exception:
        pass
    try:
        wt_pids = _get_ancestor_wt_pids()
        matched = []

        def _enum_all(hwnd, lparam):
            if not _user32.IsWindow(hwnd):
                return True
            cls = _get_window_class(hwnd)
            if cls not in ("CASCADIA_HOSTING_WINDOW_CLASS", "ConsoleWindowClass"):
                return True
            title_l = _get_window_text(hwnd).lower()
            w_pid = _get_window_pid(hwnd)
            if "jarvis" in title_l or (wt_pids and w_pid in wt_pids):
                matched.append(hwnd)
            return True

        cb = WNDENUMPROC(_enum_all)
        _user32.EnumWindows(cb, 0)
        if matched:
            return matched[0]
    except Exception:
        pass
    return get_console_hwnd(allow_probe=False)


def hide_console_to_tray(hwnd=None):
    global _hidden_to_tray, _console_hwnd, _last_hidden_hwnd
    if platform.system() != "Windows" or not _user32 or not _tray_ready:
        return False
    try:
        target = hwnd or get_console_hwnd(allow_probe=False)
        if target and _user32.IsWindow(target):
            _console_hwnd = target
            _last_hidden_hwnd = target
            _hidden_to_tray = True
            _user32.ShowWindowAsync(target, SW_HIDE)
            return True
    except Exception:
        pass
    return False


def restore_console():
    global _restore_grace_until, _hidden_to_tray, _console_hwnd, _last_hidden_hwnd
    if platform.system() != "Windows" or not _user32 or not _kernel32:
        return
    try:
        hwnd = _find_any_console_hwnd()
        if not hwnd or not _user32.IsWindow(hwnd):
            logger.warning("Tray restore skipped: console window handle not found.")
            return

        _console_hwnd = hwnd
        _last_hidden_hwnd = hwnd
        _restore_grace_until = time.time() + 2.5
        _hidden_to_tray = False

        _user32.ShowWindowAsync(hwnd, SW_RESTORE)
        _user32.ShowWindow(hwnd, SW_SHOW)
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, SW_RESTORE)
            res = ctypes.c_size_t(0)
            _user32.SendMessageTimeoutW(
                hwnd,
                WM_SYSCOMMAND,
                SC_RESTORE,
                0,
                SMTO_ABORTIFHUNG,
                100,
                ctypes.byref(res),
            )
        else:
            _user32.ShowWindow(hwnd, SW_SHOWNORMAL)

        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW
        fg_hwnd = _user32.GetForegroundWindow()
        fg_tid = _user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        cur_tid = _kernel32.GetCurrentThreadId()
        target_tid = _user32.GetWindowThreadProcessId(hwnd, None)
        attached_fg = False
        attached_target = False
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(_user32.AttachThreadInput(cur_tid, fg_tid, True))
        if target_tid and target_tid != cur_tid and target_tid != fg_tid:
            attached_target = bool(_user32.AttachThreadInput(cur_tid, target_tid, True))
        try:
            _user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags)
            _user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, flags)
            _user32.BringWindowToTop(hwnd)
            _user32.SetForegroundWindow(hwnd)
        finally:
            if attached_target:
                _user32.AttachThreadInput(cur_tid, target_tid, False)
            if attached_fg:
                _user32.AttachThreadInput(cur_tid, fg_tid, False)
        apply_console_icon(hwnd)
    except Exception as exc:
        logger.warning(f"Failed to restore console from system tray: {exc}")


def _set_thread_dpi_aware():
    if not _set_thread_dpi_ctx:
        return
    for ctx_val in (-4, -3):
        try:
            if _set_thread_dpi_ctx(ctypes.c_void_p(ctx_val)):
                return
        except Exception:
            continue


def _get_window_dpi(hwnd):
    if _get_dpi_for_window and hwnd:
        try:
            dpi = int(_get_dpi_for_window(hwnd))
            if dpi > 0:
                return dpi
        except Exception:
            pass
    return 96


def _is_point_on_close_button(hwnd, pt):
    if not _user32 or not hwnd:
        return False
    try:
        win_rect = wintypes.RECT()
        if not _user32.GetWindowRect(hwnd, ctypes.byref(win_rect)):
            return False
        if pt.x < win_rect.left or pt.x > win_rect.right or pt.y < win_rect.top or pt.y > win_rect.bottom:
            return False

        pt_hwnd = _user32.WindowFromPoint(pt)
        if pt_hwnd:
            root_hwnd = _user32.GetAncestor(pt_hwnd, GA_ROOT)
            if root_hwnd and root_hwnd != hwnd:
                return False

        lparam_val = ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF)
        hit_result = ctypes.c_size_t(0)
        ok = _user32.SendMessageTimeoutW(
            hwnd,
            WM_NCHITTEST,
            0,
            lparam_val,
            SMTO_ABORTIFHUNG,
            35,
            ctypes.byref(hit_result),
        )
        if ok and hit_result.value == HTCLOSE:
            return True

        if _dwmapi:
            cb_rect = wintypes.RECT()
            hr = _dwmapi.DwmGetWindowAttribute(
                hwnd,
                DWMWA_CAPTION_BUTTON_BOUNDS,
                ctypes.byref(cb_rect),
                ctypes.sizeof(cb_rect),
            )
            if hr == 0 and (cb_rect.right - cb_rect.left) >= 60 and (cb_rect.bottom - cb_rect.top) >= 16:
                cb_left = win_rect.left + cb_rect.left
                cb_top = win_rect.top + cb_rect.top
                cb_right = win_rect.left + cb_rect.right
                cb_bottom = win_rect.top + cb_rect.bottom
                close_left = cb_left + ((cb_right - cb_left) * 2) // 3
                if close_left <= pt.x <= cb_right and cb_top <= pt.y <= cb_bottom:
                    return True

        if _get_window_class(hwnd) == "CASCADIA_HOSTING_WINDOW_CLASS":
            frame_rect = wintypes.RECT()
            has_frame = False
            if _dwmapi:
                hr_f = _dwmapi.DwmGetWindowAttribute(
                    hwnd,
                    DWMWA_EXTENDED_FRAME_BOUNDS,
                    ctypes.byref(frame_rect),
                    ctypes.sizeof(frame_rect),
                )
                has_frame = (hr_f == 0) and (frame_rect.right > frame_rect.left)
            if not has_frame:
                frame_rect = win_rect

            scale = _get_window_dpi(hwnd) / 96.0
            close_w = max(40, int(round(46 * scale)))
            close_h = max(28, int(round(38 * scale)))
            if (frame_rect.right - frame_rect.left) >= (close_w * 4):
                if (frame_rect.right - close_w) <= pt.x <= frame_rect.right and frame_rect.top <= pt.y <= (frame_rect.top + close_h):
                    return True
    except Exception:
        pass
    return False


def _low_level_mouse_proc(nCode, wParam, lParam):
    global _swallow_lbuttonup_until
    try:
        if nCode == 0 and _is_running and _tray_ready:
            if wParam == WM_LBUTTONUP:
                if _swallow_lbuttonup_until > 0.0:
                    now = time.monotonic()
                    if now <= _swallow_lbuttonup_until:
                        _swallow_lbuttonup_until = 0.0
                        return 1
                    _swallow_lbuttonup_until = 0.0
            elif wParam == WM_LBUTTONDOWN and not _hidden_to_tray:
                target_hwnd = _console_hwnd
                if target_hwnd and _user32.IsWindow(target_hwnd) and _user32.IsWindowVisible(target_hwnd) and not _user32.IsIconic(target_hwnd):
                    ms = ctypes.cast(lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                    if _is_point_on_close_button(target_hwnd, ms.pt):
                        _swallow_lbuttonup_until = time.monotonic() + 0.6
                        hide_console_to_tray(target_hwnd)
                        return 1
    except Exception:
        pass
    return _user32.CallNextHookEx(_close_hook_handle, nCode, wParam, lParam)


def _close_hook_worker():
    global _close_hook_handle, _close_hook_proc_ref, _close_hook_thread_id
    if not _user32 or not _kernel32:
        return
    _set_thread_dpi_aware()
    tid = _kernel32.GetCurrentThreadId()
    proc_ref = HOOKPROC(_low_level_mouse_proc)
    handle = _user32.SetWindowsHookExW(WH_MOUSE_LL, proc_ref, None, 0)
    if not handle:
        logger.warning("Could not install close-button tray hook.")
        return

    with _close_hook_lock:
        _close_hook_thread_id = tid
        _close_hook_proc_ref = proc_ref
        _close_hook_handle = handle

    msg = wintypes.MSG()
    try:
        while _is_running and _tray_ready:
            ret = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                break
            _user32.TranslateMessage(ctypes.byref(msg))
            _user32.DispatchMessageW(ctypes.byref(msg))
    except Exception:
        pass
    finally:
        with _close_hook_lock:
            if _close_hook_handle:
                try:
                    _user32.UnhookWindowsHookEx(_close_hook_handle)
                except Exception:
                    pass
                _close_hook_handle = None
            _close_hook_proc_ref = None
            _close_hook_thread_id = 0


def _start_close_button_hook():
    global _close_hook_thread
    if platform.system() != "Windows" or not _user32:
        return
    with _close_hook_lock:
        if _close_hook_thread and _close_hook_thread.is_alive():
            return
        _close_hook_thread = threading.Thread(target=_close_hook_worker, daemon=True)
        _close_hook_thread.start()


def _stop_close_button_hook():
    global _close_hook_thread
    if platform.system() != "Windows" or not _user32:
        return
    with _close_hook_lock:
        tid = _close_hook_thread_id
    if tid:
        try:
            _user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
        except Exception:
            pass
    _close_hook_thread = None


def _handle_system_resume():
    global _last_resume_ts
    now = time.monotonic()
    with _power_lock:
        if (now - _last_resume_ts) < 10.0:
            return
        _last_resume_ts = now

    def _recovery_worker():
        for _ in range(12):
            if not _is_running or _shutdown_started:
                return
            time.sleep(0.25)
        logger.info("System resume from sleep detected — refreshing audio & background services...")
        try:
            from core.voice import stt
            if hasattr(stt, "recover_after_sleep"):
                stt.recover_after_sleep()
        except Exception as exc:
            logger.warning(f"STT sleep recovery error: {exc}")
        try:
            from core.voice import tts
            if hasattr(tts, "reinit_audio_output"):
                tts.reinit_audio_output()
        except Exception as exc:
            logger.warning(f"TTS sleep recovery error: {exc}")
        try:
            from core.main.BackgroundServices import recover_after_sleep
            recover_after_sleep()
        except Exception as exc:
            logger.warning(f"Background services sleep recovery error: {exc}")
        terminal_ui.show_notice("Power", "System resumed — audio & services refreshed", level="info")

    threading.Thread(target=_recovery_worker, daemon=True, name="JarvisSleepRecovery").start()


def _power_event_worker():
    global _power_thread_id, _power_wndproc_ref
    if not _user32 or not _kernel32:
        return

    hinst = _kernel32.GetModuleHandleW(None)
    cls_name = f"JarvisPowerMonitor_{os.getpid()}"

    def _wnd_proc(hwnd, msg, wparam, lparam):
        try:
            if msg == WM_POWERBROADCAST and wparam in (PBT_APMRESUMEAUTOMATIC, PBT_APMRESUMESUSPEND):
                if _is_running and not _shutdown_started:
                    _handle_system_resume()
                return 1
        except Exception:
            pass
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    wndproc_ref = WNDPROC(_wnd_proc)
    wc = WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wc.lpfnWndProc = wndproc_ref
    wc.hInstance = hinst
    wc.lpszClassName = cls_name

    atom = _user32.RegisterClassExW(ctypes.byref(wc))
    if not atom:
        return

    hwnd = _user32.CreateWindowExW(
        0,
        cls_name,
        "JarvisPowerMonitor",
        0,
        0,
        0,
        0,
        0,
        HWND_MESSAGE,
        None,
        hinst,
        None,
    )
    if not hwnd:
        try:
            _user32.UnregisterClassW(cls_name, hinst)
        except Exception:
            pass
        return

    tid = _kernel32.GetCurrentThreadId()
    with _power_lock:
        _power_thread_id = tid
        _power_wndproc_ref = wndproc_ref

    msg = wintypes.MSG()
    try:
        while _is_running and not _shutdown_started:
            ret = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret <= 0:
                break
            _user32.TranslateMessage(ctypes.byref(msg))
            _user32.DispatchMessageW(ctypes.byref(msg))
    except Exception:
        pass
    finally:
        with _power_lock:
            _power_thread_id = 0
            _power_wndproc_ref = None
        try:
            _user32.DestroyWindow(hwnd)
        except Exception:
            pass
        try:
            _user32.UnregisterClassW(cls_name, hinst)
        except Exception:
            pass


def _start_power_event_listener():
    global _power_thread
    if platform.system() != "Windows" or not _user32:
        return
    with _power_lock:
        if _power_thread and _power_thread.is_alive():
            return
        _power_thread = threading.Thread(target=_power_event_worker, daemon=True, name="JarvisPowerMonitor")
        _power_thread.start()


def _stop_power_event_listener():
    global _power_thread
    if platform.system() != "Windows" or not _user32:
        return
    with _power_lock:
        tid = _power_thread_id
    if tid:
        try:
            _user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
        except Exception:
            pass
    _power_thread = None


def render_banner(state="ONLINE", clear=True):
    terminal_ui.render_header(state=state, clear=clear)


def shutdown_jarvis(reason="Shutdown signal received", exit_code=0):
    global _is_running, _shutdown_started, _tray_icon, _tray_ready, _executor
    with _shutdown_lock:
        if _shutdown_started:
            return
        _shutdown_started = True
        _is_running = False
        _tray_ready = False

    _stop_close_button_hook()
    _stop_power_event_listener()
    _cleanup_instance_sync_handles()
    if not _hidden_to_tray or _is_shared_terminal_session():
        restore_console()
    cleanup_console_icon()
    terminal_ui.show_shutdown(reason)
    logger.info(f"{reason}. Initiating graceful shutdown...")

    try:
        from core.utils.shutdown import set_shutdown
        set_shutdown()
    except Exception as e:
        logger.error(f"Error setting shutdown flag: {e}")

    try:
        remove_lock_file()
    except Exception as e:
        logger.error(f"Error removing lock file: {e}")

    if _tray_icon is not None:
        try:
            _tray_icon.stop()
        except Exception:
            pass
        _tray_icon = None

    if "core.brain.Memory.LifetimeMemory" in sys.modules:
        try:
            from core.brain.Memory.LifetimeMemory import ltm_engine
            ltm_engine._save_graph()
            logger.info("LTM Graph saved successfully.")
        except Exception as e:
            logger.error(f"Error saving LTM graph: {e}")

    if "core.brain.Memory.BehavioralEngine" in sys.modules:
        try:
            from core.brain.Memory.BehavioralEngine import behavioral_pattern_engine
            behavioral_pattern_engine.shutdown()
            logger.info("Behavioral Pattern Engine state saved successfully.")
        except Exception as e:
            logger.error(f"Error saving Behavioral Pattern Engine state: {e}")

    if _executor is not None:
        try:
            _executor.shutdown(wait=False, cancel_futures=True)
        except TypeError:
            try:
                _executor.shutdown(wait=False)
            except Exception:
                pass
        except Exception:
            pass
        _executor = None

    try:
        from core.voice import stt
        if hasattr(stt, "engine") and stt.engine is not None:
            try:
                stt.engine.stop()
            except (OSError, RuntimeError, AttributeError) as stt_err:
                logger.warning(f"STT stop warning (non-fatal): {stt_err}")
    except Exception as e:
        logger.error(f"Error stopping STT engine: {e}")

    try:
        from core.voice import tts
        try:
            tts.stop_speaking()
        except Exception:
            pass
        tts.cleanup_temp()
    except Exception as e:
        logger.error(f"Error cleaning up TTS: {e}")

    try:
        import pygame
        pygame.quit()
    except Exception:
        pass

    if "Proactive.proactive_agent" in sys.modules:
        try:
            from Proactive.proactive_agent import stop_proactive_agent
            stop_proactive_agent()
            logger.info("Proactive agent stopped successfully.")
        except Exception as e:
            logger.error(f"Error stopping proactive agent: {e}")

    try:
        from core.main.ServiceWatchdog import stop_watchdog
        stop_watchdog()
    except Exception as e:
        logger.error(f"Error stopping watchdog: {e}")

    try:
        from core.main.HotKeyManager import shutdown_input_popup
        shutdown_input_popup()
    except Exception as e:
        logger.error(f"Error stopping InputPopup daemon: {e}")

    try:
        from core.main.BackgroundServices import stop_all_services
        stop_all_services()
    except Exception as e:
        logger.error(f"Error stopping background services: {e}")

    try:
        from core.utils.ProcessManager import proc_manager
        proc_manager.cleanup()
    except Exception as e:
        logger.error(f"Error cleaning up process manager: {e}")

    logger.info("Shutdown sequence complete.")
    if _faulthandler_file is not None:
        try:
            _faulthandler_file.flush()
            _faulthandler_file.close()
        except Exception:
            pass
    os._exit(exit_code)


def signal_handler(signum, frame):
    shutdown_jarvis(reason=f"Signal {signum} received", exit_code=0)


def register_shutdown_handlers():
    global _console_ctrl_handler_ref
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal_handler)
    atexit.register(lambda: shutdown_jarvis(reason="Process exit triggered", exit_code=0))

    if platform.system() == "Windows":
        try:
            HANDLER_ROUTINE = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.DWORD)

            def _win_ctrl_handler(ctrl_type):
                if ctrl_type in (0, 1, 2, 5, 6):
                    shutdown_jarvis(reason=f"Windows console close event ({ctrl_type})", exit_code=0)
                    return True
                return False

            _console_ctrl_handler_ref = HANDLER_ROUTINE(_win_ctrl_handler)
            ctypes.windll.kernel32.SetConsoleCtrlHandler(_console_ctrl_handler_ref, True)
        except Exception as e:
            logger.error(f"Failed to register Windows console handler: {e}")


def start_tray_icon():
    global _tray_icon, _tray_ready, _hidden_to_tray
    try:
        import pystray
        from PIL import Image
    except ImportError:
        logger.error("pystray or PIL not installed. Run 'pip install pystray pillow' for system tray feature.")
        return

    def show_window(icon, item):
        def _do_restore():
            time.sleep(0.05)
            restore_console()
        threading.Thread(target=_do_restore, daemon=True).start()

    def exit_app(icon, item):
        shutdown_jarvis(reason="System tray exit requested", exit_code=0)

    menu = pystray.Menu(
        pystray.MenuItem('Open Jarvis', show_window, default=True),
        pystray.MenuItem('Exit Jarvis', exit_app)
    )

    def _build_fallback_tray_image():
        from PIL import ImageDraw
        img = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.ellipse((8, 8, 120, 120), fill=(15, 23, 42, 255), outline=(56, 189, 248, 255), width=8)
        draw.ellipse((32, 32, 96, 96), outline=(14, 165, 233, 255), width=5)
        draw.ellipse((52, 52, 76, 76), fill=(125, 211, 252, 255))
        return img

    def _render_svg_to_png(svg_path, cache_path):
        try:
            import cairosvg
            cairosvg.svg2png(url=svg_path, write_to=cache_path, output_width=128, output_height=128)
            if os.path.exists(cache_path):
                return True
        except Exception:
            pass

        try:
            import fitz
            doc = fitz.open(svg_path)
            page = doc[0]
            scale = 128.0 / max(page.rect.width, page.rect.height, 1.0)
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=True)
            pix.save(cache_path)
            doc.close()
            if os.path.exists(cache_path):
                return True
        except Exception:
            pass

        try:
            from svglib.svglib import svg2rlg
            from reportlab.graphics import renderPM
            drawing = svg2rlg(svg_path)
            if drawing:
                renderPM.drawToFile(drawing, cache_path, fmt="PNG")
                if os.path.exists(cache_path):
                    return True
        except Exception:
            pass

        try:
            import subprocess
            qt_script = (
                "import sys\n"
                "from PyQt5.QtGui import QGuiApplication, QImage, QPainter, QIcon\n"
                "from PyQt5.QtCore import Qt\n"
                "app = QGuiApplication([])\n"
                "src, dst = sys.argv[1], sys.argv[2]\n"
                "ok = False\n"
                "try:\n"
                "    from PyQt5.QtSvg import QSvgRenderer\n"
                "    r = QSvgRenderer(src)\n"
                "    if r.isValid():\n"
                "        img = QImage(128, 128, QImage.Format_ARGB32)\n"
                "        img.fill(Qt.transparent)\n"
                "        p = QPainter(img)\n"
                "        p.setRenderHint(QPainter.Antialiasing, True)\n"
                "        r.render(p)\n"
                "        p.end()\n"
                "        ok = img.save(dst, 'PNG')\n"
                "except Exception:\n"
                "    ok = False\n"
                "if not ok:\n"
                "    pm = QIcon(src).pixmap(128, 128)\n"
                "    if not pm.isNull():\n"
                "        pm.save(dst, 'PNG')\n"
            )
            creation_flags = subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0
            subprocess.run(
                [sys.executable, "-c", qt_script, svg_path, cache_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=8,
                creationflags=creation_flags,
            )
            if os.path.exists(cache_path):
                return True
        except Exception:
            pass

        return False

    def _load_tray_icon_image():
        png_candidates = [
            os.path.join(PROJECT_ROOT, "Data", "icons", "jarvis.png"),
            os.path.join(PROJECT_ROOT, "Data", "icons", "jarvis_icon.png"),
        ]
        for png_path in png_candidates:
            if os.path.exists(png_path):
                try:
                    with Image.open(png_path) as png_img:
                        return png_img.convert("RGBA")
                except Exception:
                    pass

        svg_candidates = [
            os.path.join(PROJECT_ROOT, "Data", "jarvis.svg"),
            os.path.join(PROJECT_ROOT, "Data", "icons", "jarvis.svg"),
        ]
        cache_dir = os.path.join(PROJECT_ROOT, "Data", "icons")
        cache_path = os.path.join(cache_dir, ".jarvis_svg_cache.png")

        for svg_path in svg_candidates:
            if os.path.exists(svg_path):
                try:
                    os.makedirs(cache_dir, exist_ok=True)
                    needs_render = (
                        not os.path.exists(cache_path)
                        or os.path.getmtime(cache_path) < os.path.getmtime(svg_path)
                    )
                    if needs_render:
                        _render_svg_to_png(svg_path, cache_path)
                    if os.path.exists(cache_path):
                        with Image.open(cache_path) as cached_img:
                            return cached_img.convert("RGBA")
                except Exception as exc:
                    logger.warning(f"Failed loading SVG tray icon {svg_path}: {exc}")

        return _build_fallback_tray_image()

    def monitor():
        global _hidden_to_tray
        while _is_running and _tray_ready:
            try:
                if _user32 and time.time() >= _restore_grace_until:
                    if _hidden_to_tray:
                        if _console_hwnd and _user32.IsWindow(_console_hwnd) and _user32.IsWindowVisible(_console_hwnd) and not _user32.IsIconic(_console_hwnd):
                            _hidden_to_tray = False
                    else:
                        target_hwnd = get_console_hwnd(allow_probe=False)
                        if target_hwnd and _user32.IsWindowVisible(target_hwnd) and _user32.IsIconic(target_hwnd):
                            hide_console_to_tray(target_hwnd)
            except Exception:
                pass
            time.sleep(0.15)

    def _on_tray_setup(icon):
        global _tray_ready
        icon.visible = True
        _tray_ready = True
        if _start_in_tray:
            target = get_console_hwnd(allow_probe=False)
            if target and _user32 and _user32.IsWindowVisible(target):
                hide_console_to_tray(target)
        threading.Thread(target=monitor, daemon=True).start()
        _start_close_button_hook()

    try:
        image = _load_tray_icon_image()
        _tray_icon = pystray.Icon("Jarvis", image, "Jarvis", menu)
        _tray_icon.run(setup=_on_tray_setup)
    except Exception as exc:
        logger.error(f"System tray failed: {exc}")
    finally:
        _tray_ready = False
        _stop_close_button_hook()


def run_jarvis():
    global _is_running, _executor

    args = [arg.lower() for arg in sys.argv[1:]]
    debug_mode = "--debug" in args or "debug" in args
    verbose_mode = ("--verbose" in args or "-v" in args) and not debug_mode
    set_console_logging(debug_mode)
    terminal_ui.set_mode(verbose=verbose_mode, debug=debug_mode)
    configure_ui_log_bridge(
        callback=terminal_ui.show_notice,
        enabled=not debug_mode,
        verbose=verbose_mode,
    )

    register_shutdown_handlers()
    render_banner(state="BOOTING", clear=True)
    terminal_ui.start_boot_panel()

    try:
        import pygame
        from concurrent.futures import ThreadPoolExecutor
        from core.brain.Memory.Memory import ContextMemory
        from core.voice import stt, tts, interrupt
        from core.voice.stt_status import hide_stt_popup
        from Proactive.proactive_agent import start_proactive_agent
        from core.main.BackgroundServices import (
            start_agent_panel,
            start_stt_popup,
            start_rag_engine,
            start_baileys_server,
            start_mobile_bridge,
            start_telegram_remote_service,
            start_mcp_service
        )
        from core.main.CommandHandler import (
            main_command_processor,
            is_jarvis_busy,
            get_active_brain,
            enqueue_fast_chain,
            clear_fast_chain_queue,
        )
        from core.main.HotKeyManager import setup_hotkeys, is_popup_active, warmup_input_popup
        from core.main.ServiceWatchdog import start_watchdog
        from core.main.TelegramRemoteBot import set_telegram_remote_context
    except ImportError as e:
        logger.error(f"Critical module missing: {e}. Please ensure all dependencies are installed.")
        _cleanup_instance_sync_handles()
        remove_lock_file()
        sys.exit(1)

    no_wake = "no_wake" in args

    mic_available = getattr(stt.engine, 'mic_available', False)
    if mic_available:
        logger.info("Microphone detected — voice input ENABLED.")
    else:
        logger.warning("Microphone NOT detected — voice input DISABLED. Jarvis running in text-only mode.")

    try:
        from core.ui.agent_status import reset_agent_status
        reset_agent_status()
    except Exception as e:
        logger.error(f"Error resetting agent status: {e}")

    _start_power_event_listener()
    threading.Thread(target=warmup_input_popup, daemon=True, name="InputPopupWarmup").start()
    start_agent_panel()
    start_stt_popup()
    start_baileys_server()
    start_watchdog()
    start_mobile_bridge()
    start_mcp_service()

    def start_gui_warmup_background():
        try:
            from tools.SystemTools.GuiTools import warmup_gui_system
            warmup_gui_system()
        except Exception as e:
            logger.warning(f"GUI system warmup failed: {e}")

    threading.Thread(target=start_gui_warmup_background, daemon=True).start()

    try:
        from core.brain.Memory.BehavioralEngine import behavioral_pattern_engine
    except Exception as e:
        logger.error(f"Error initializing Behavioral Pattern Engine: {e}")

    def start_rag_background():
        try:
            start_rag_engine()
        except Exception as e:
            logger.error(f"RAG engine startup failed: {e}")

    threading.Thread(target=start_rag_background, daemon=True).start()

    try:
        memory = ContextMemory()
    except Exception as e:
        logger.warning(f"Failed to initialize ContextMemory, using fallback: {e}")

        class FakeMemory:
            def get_fast_history_context(self): return "No recent conversation."
            def get_agentic_fast_context(self): return "<Recent_Context>\nNo recent conversation.\n</Recent_Context>"
            def get_ephemeral_context(self, mode="agentic", current_command=""): return ""
            def get_static_ephemeral_context(self, current_command=""): return ""
            def get_dynamic_ephemeral_context(self, current_command=""): return ""
            def add_message(self, role, text, metadata=None): pass
            preferences = {"likes": []}
            ephemeral = {}
            def set_pending_confirmation(self, task_data=None, ttl_seconds=90): pass
            def clear_pending_confirmation(self): pass
            def consume_pending_confirmation(self): return None
            def consume_silent_flag(self): return False
            def set_last_artifact(self, key, file_path, ttl_seconds=600): pass
            def set_ml_ephemeral(self, ml_payload, ttl_seconds=600): pass
            def get_and_clear_feedback(self): return ""
            def add_live_feedback(self, cmd): pass
            def catchup_summaries(self): pass

        memory = FakeMemory()

    def start_memory_catchup():
        try:
            if hasattr(memory, "catchup_summaries"):
                memory.catchup_summaries()
        except Exception as e:
            logger.error(f"Memory catch-up failed at startup: {e}")

    threading.Thread(target=start_memory_catchup, daemon=True).start()

    def start_proactive_background():
        try:
            start_proactive_agent(memory, is_jarvis_busy)
        except Exception as e:
            logger.error(f"Failed to start proactive agent: {e}", extra={"ui_shown": True})
            terminal_ui.set_service_status("proactive", "failed", "start error")

    threading.Thread(target=start_proactive_background, daemon=True).start()

    if no_wake:
        terminal_ui.set_service_status("voice", "skipped", "no_wake mode")
    elif not mic_available:
        logger.warning("Skipping wake word listener — microphone not available.")
        terminal_ui.set_service_status("voice", "skipped", "no mic (text-only)")
    else:
        try:
            stt.start_background_wake_word_listener()
            terminal_ui.set_service_status("voice", "ready", "wake word active")
        except Exception as e:
            logger.error(f"Failed to start wake word listener: {e}", extra={"ui_shown": True})
            terminal_ui.set_service_status("voice", "failed", "wake word error")

    lock_console_window()

    _executor = ThreadPoolExecutor(max_workers=5)
    try:
        setup_hotkeys(_executor, memory, enable_voice_hotkey=(not no_wake and mic_available))
        set_telegram_remote_context(_executor, memory)
        start_telegram_remote_service()
        terminal_ui.finish_boot_panel(state="ONLINE")

        if no_wake or not mic_available:
            logger.info("Jarvis running in background/text-only mode. Waiting for shutdown signal...")
            while _is_running:
                time.sleep(0.5)
        else:
            while _is_running:
                try:
                    if is_popup_active():
                        try:
                            stt.close_follow_up_window(hide_popup=True)
                            hide_stt_popup()
                        except Exception:
                            pass
                        time.sleep(0.25)
                        continue
                    command = stt.listen()
                    if not _is_running:
                        break
                    if is_popup_active():
                        try:
                            stt.close_follow_up_window(hide_popup=True)
                            hide_stt_popup()
                        except Exception:
                            pass
                        continue
                    if not command:
                        continue
                    cmd_low = command.strip().lower()
                    if cmd_low in {
                        "exit jarvis",
                        "quit jarvis",
                        "shutdown jarvis",
                        "shut down jarvis",
                        "jarvis exit",
                        "jarvis quit",
                        "jarvis shutdown",
                        "jarvis shut down",
                        "band ho jao jarvis",
                        "jarvis band ho jao",
                    }:
                        logger.info("Exit command received.")
                        break
                    if cmd_low == "stop":
                        try:
                            tts.stop_speaking()
                        except Exception:
                            pass
                        clear_fast_chain_queue()
                        stt.close_follow_up_window(hide_popup=True)
                        interrupt.clear_interrupt()
                        terminal_ui.show_notice("Voice", "Stopped active speech/chain", level="info")
                        continue

                    if is_jarvis_busy():
                        brain_mode = get_active_brain()
                        if brain_mode != "agentic" and enqueue_fast_chain(command):
                            interrupt.clear_interrupt()
                        elif hasattr(memory, "add_live_feedback"):
                            try:
                                memory.add_live_feedback(command)
                                terminal_ui.show_notice("Live Feedback (Voice)", command[:120], level="info")
                                interrupt.clear_interrupt()
                            except Exception as e:
                                logger.error(f"Failed to add live feedback: {e}")
                    else:
                        if _executor is not None and _is_running:
                            _executor.submit(main_command_processor, command, _executor, memory, "voice")
                        interrupt.clear_interrupt()
                except KeyboardInterrupt:
                    logger.info("Keyboard interrupt received.")
                    break
                except Exception as e:
                    logger.error(f"Error in main event loop: {e}")
                    continue
    finally:
        shutdown_jarvis(reason="Main event loop ended", exit_code=0)


def main() -> None:
    global _start_in_tray, _hidden_to_tray, _console_hwnd, _last_hidden_hwnd
    try:
        if handle_cli_commands():
            sys.exit(0)
    except KeyboardInterrupt:
        logger.info("Operation cancelled by user.")
        sys.exit(0)

    cli_args = [arg.strip().lower() for arg in sys.argv[1:]]
    _start_in_tray = "--tray" in cli_args

    if not _acquire_single_instance_mutex(silent_wake=_start_in_tray):
        sys.exit(0)

    if is_jarvis_running():
        _cleanup_instance_sync_handles()
        if not _start_in_tray:
            logger.error("Jarvis is ALREADY running in another terminal window!")
            logger.error("Please close the existing Jarvis instance before starting a new one.")
        sys.exit(1)

    lock_console_window()
    create_lock_file()
    _start_wake_event_listener()

    set_terminal_title("Jarvis")
    if platform.system() == "Windows":
        if _start_in_tray:
            _hidden_to_tray = True
        hwnd = get_console_hwnd(allow_probe=not _start_in_tray)
        if _start_in_tray and hwnd:
            _console_hwnd = hwnd
            _last_hidden_hwnd = hwnd
        apply_console_icon(hwnd)
        try:
            import pystray
            from PIL import Image
            threading.Thread(target=start_tray_icon, daemon=True).start()
        except ImportError:
            if _start_in_tray:
                _start_in_tray = False
                restore_console()
            logger.warning("System tray disabled: 'pystray' or 'Pillow' is not installed. Run 'pip install pystray pillow'.")
            terminal_ui.show_notice("System Tray", "pystray/Pillow missing — run pip install pystray pillow", level="warning")

    run_jarvis()


if __name__ == "__main__":
    main()