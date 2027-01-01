import io
import os
import re
import math
import time
import base64
import ctypes
import hashlib
import platform
import threading
import difflib
from collections import deque
from contextlib import contextmanager
from ctypes import wintypes
import pyautogui
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageGrab
from core.logger.logger import logger

try:
    from core.brain.config import GUI_VISION_MODE
except Exception:
    GUI_VISION_MODE = "auto"

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.02

if platform.system() == "Windows":
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(-4)
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

_RESAMPLE_LANCZOS = getattr(Image, "Resampling", Image).LANCZOS
_RESAMPLE_BILINEAR = getattr(Image, "Resampling", Image).BILINEAR

_ocr_engine = None
_ocr_lock = threading.Lock()
_ocr_infer_lock = threading.Lock()
_FAST_BUILD_LOCK = threading.Lock()
_CACHE_LOCK = threading.Lock()
_LAST_ELEMENTS = []
_LAST_ELEMENTS_HWND = 0
_LAST_SCREEN_HASH = None
_LAST_WINDOW_KEY = None
_LAST_IMAGE_B64 = None
_VISION_ENABLED = GUI_VISION_MODE != "off"

_AURA_STATE_LOCK = threading.Lock()
_ACTIVE_AURA_OWNER = ""
_ACTIVE_AURA_MODE = "gui"

_MAX_ELEMENTS = 140
_MAX_OCR_WIDTH = 960
_MAX_OUTPUT_WIDTH = 1280
_JPEG_QUALITY = 80
_DEFAULT_MOVE_DURATION = 0.05

_INTERACTIVE_UIA_ROLES = {
    "ButtonControl", "EditControl", "HyperlinkControl", "MenuItemControl",
    "ComboBoxControl", "CheckBoxControl", "RadioButtonControl", "ListItemControl",
    "TabItemControl", "TreeItemControl", "DataItemControl", "SpinnerControl",
    "SliderControl", "SplitButtonControl", "DocumentControl",
}

_CHILD_LABEL_UIA_ROLES = {
    "ButtonControl", "HyperlinkControl", "ListItemControl",
    "MenuItemControl", "TabItemControl", "TreeItemControl", "SplitButtonControl",
}

_LEAF_UIA_ROLES = {
    "ButtonControl", "HyperlinkControl", "CheckBoxControl",
    "RadioButtonControl", "EditControl",
}

_CONTAINER_UIA_ROLES = {
    "WindowControl", "PaneControl", "GroupControl", "CustomControl",
    "ToolBarControl", "MenuBarControl", "StatusBarControl", "ScrollBarControl",
    "TitleBarControl", "HeaderControl",
}

_SHELL_DESKTOP_CLASSES = {
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
}

_TRANSIENT_SHELL_CLASSES = {
    "TaskListThumbnailWnd",
    "NotifyIconOverflowWindow",
    "Shell_InputSwitchTopLevelWindow",
    "ForegroundStaging",
    "MSTaskListWClass",
}

_JARVIS_OVERLAY_TITLES = {
    "jarvisagentpanel",
    "jarvisresponsepopup",
    "jarvistypingpopup",
    "jarvisinputpopup",
    "jarvissttpopup",
    "jarvisfasthudpill",
    "jarvisfastoverlay",
    "jarvisscreencanvas",
}

_CLICK_THROUGH_OVERLAY_TITLES = {
    "jarvisfasthudpill",
    "jarvisfastoverlay",
    "jarvisscreencanvas",
}

_BROWSER_PROCESSES = {
    "brave.exe",
    "chrome.exe",
    "msedge.exe",
    "firefox.exe",
    "opera.exe",
    "vivaldi.exe",
    "arc.exe",
}

_TERMINAL_WINDOW_CLASSES = {
    "ConsoleWindowClass",
    "CASCADIA_HOSTING_WINDOW_CLASS",
}

_KEY_ALIASES = {
    "windows": "win",
    "super": "win",
    "meta": "win",
    "control": "ctrl",
    "escape": "esc",
    "return": "enter",
    "del": "delete",
}

_GWL_EXSTYLE = -20
_WS_EX_TRANSPARENT = 0x00000020
_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_DWMWA_CLOAKED = 14
_WDA_EXCLUDEFROMCAPTURE = 0x00000011
_SW_HIDE = 0
_SW_MAXIMIZE = 3
_SW_SHOWNOACTIVATE = 4
_SW_SHOW = 5
_SW_RESTORE = 9
_HWND_TOPMOST = -1
_HWND_NOTOPMOST = -2
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_SWP_SHOWWINDOW = 0x0040

_FAST_LOCK = threading.RLock()
_FAST_SNAPSHOT = None
_FAST_ELEMENTS = []
_FAST_ELEMENTS_HWND = 0
_FAST_PREWARM_DONE = threading.Event()
_FAST_PREWARM_DONE.set()
_FAST_PREWARM_RUNNING = False
_FAST_PREWARM_START = 0.0
_FAST_HOTKEY_TARGET_HWND = 0
_FAST_HOTKEY_TARGET_TS = 0.0

_FAST_GUARD_LOCK = threading.Lock()
_FAST_GUARD_ACTIVE = False
_FAST_GUARD_THREAD = None
_FAST_ABORT_EVENT = threading.Event()
_FAST_ABORT_REASON = ""
_FAST_SUPPRESS_GUARD = False
_FAST_LAST_CURSOR = None

_FAST_MOVE_DURATION = 0.01
_FAST_MAX_ELEMENTS = 90
_FAST_UIA_BUDGET_S = 0.38
_FAST_BROWSER_UIA_BUDGET_S = 0.48
_FAST_JPEG_MAX_WIDTH = 1280
_FAST_JPEG_QUALITY = 80
_MAX_FAST_OCR_WIDTH = 800

_VK_ESCAPE = 0x1B

_FAST_SAFETY_STRONG_RE = re.compile(
    r"\b(delete|permanently\s+delete|uninstall|format|erase|wipe|destroy|purge|"
    r"pay\s*now|purchase|buy\s*now|checkout|place\s*order|confirm\s*order|"
    r"confirm\s*payment|send\s*money|transfer\s*money|publish|"
    r"sign\s*out|log\s*out|logout|deactivate|factory\s*reset)\b",
    re.IGNORECASE,
)

_FAST_SAFETY_EXACT_BUTTONS = {
    "delete", "remove", "uninstall", "format", "pay", "buy", "checkout",
    "send", "publish", "reset", "erase", "wipe", "sign out", "log out", "logout",
}

_UIA_COM_LOCK = threading.RLock()
_CAPTURE_HIDE_LOCK = threading.Lock()
_MSS_MODULE = None
_MSS_CHECKED = False

_VISION_LOCK = threading.RLock()
_VISION_FRAME_BUFFER = deque(maxlen=2)
_VISION_PREWARM_DONE = threading.Event()
_VISION_PREWARM_DONE.set()
_VISION_PREWARM_RUNNING = False
_VISION_PREWARM_START = 0.0
_VISION_MAX_WIDTH = 1024
_VISION_JPEG_QUALITY = 78


def set_gui_vision_enabled(enabled: bool) -> None:
    global _VISION_ENABLED
    with _CACHE_LOCK:
        _VISION_ENABLED = bool(enabled)


def is_gui_vision_enabled() -> bool:
    if GUI_VISION_MODE == "off":
        return False
    if GUI_VISION_MODE == "on":
        return True
    return _VISION_ENABLED


def _detect_physical_cores() -> int:
    try:
        import psutil
        cores = psutil.cpu_count(logical=False)
        if cores and cores > 0:
            return int(cores)
    except Exception:
        pass
    return max(1, (os.cpu_count() or 2) // 2)


def _get_ocr():
    global _ocr_engine
    if _ocr_engine is not None:
        return _ocr_engine

    with _ocr_lock:
        if _ocr_engine is not None:
            return _ocr_engine

        try:
            from rapidocr_onnxruntime import RapidOCR
            phys_cores = max(1, min(4, _detect_physical_cores()))
            init_attempts = [
                {"use_cls": False, "intra_op_num_threads": phys_cores, "inter_op_num_threads": 1},
                {"use_cls": False},
                {},
            ]
            created = None
            used_opts = {}
            for opts in init_attempts:
                try:
                    created = RapidOCR(**opts)
                    used_opts = opts
                    break
                except TypeError:
                    continue
            _ocr_engine = created if created is not None else False
            if _ocr_engine:
                logger.info(f"RapidOCR initialized (opts={used_opts}).")
        except Exception as e:
            logger.warning(f"RapidOCR init failed: {e}")
            _ocr_engine = False

    return _ocr_engine


def warmup_gui_system():
    hr = None
    try:
        hr = ctypes.windll.ole32.CoInitialize(None)
    except Exception:
        pass
    try:
        logger.info("Loading GUI Grounding System (UIA-First + RapidOCR)...")

        ocr = _get_ocr()
        if ocr:
            dummy = np.zeros((64, 64, 3), dtype=np.uint8)
            try:
                try:
                    ocr(dummy, use_cls=False)
                except TypeError:
                    ocr(dummy)
                logger.info("RapidOCR warmup complete.")
            except Exception as e:
                logger.warning(f"OCR warmup inference failed: {e}")

        try:
            import uiautomation
            _ = uiautomation.GetForegroundControl()
            logger.info("UIA warmup complete.")
        except Exception as e:
            logger.warning(f"UIA warmup failed: {e}")

        logger.info("GUI Grounding System ready.")
    except Exception as e:
        logger.warning(f"GUI system warmup failed: {e}")
    finally:
        if hr in (0, 1):
            try:
                ctypes.windll.ole32.CoUninitialize()
            except Exception:
                pass


def _get_primary_screen_size():
    if platform.system() == "Windows":
        try:
            w = int(ctypes.windll.user32.GetSystemMetrics(0))
            h = int(ctypes.windll.user32.GetSystemMetrics(1))
            if w > 0 and h > 0:
                return w, h
        except Exception:
            pass
    try:
        sz = pyautogui.size()
        return int(sz.width), int(sz.height)
    except Exception:
        return 1920, 1080


def _get_mss():
    global _MSS_MODULE, _MSS_CHECKED
    if _MSS_CHECKED:
        return _MSS_MODULE
    _MSS_CHECKED = True
    try:
        import mss
        _MSS_MODULE = mss
    except Exception:
        _MSS_MODULE = False
    return _MSS_MODULE


def _capture_rgb_raw(bbox=None):
    mss_mod = _get_mss()
    if mss_mod:
        try:
            mss_cls = getattr(mss_mod, "MSS", mss_mod.mss)
            with mss_cls() as sct:
                if bbox is None:
                    mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                else:
                    bx1, by1, bx2, by2 = bbox
                    mon = {
                        "left": int(bx1),
                        "top": int(by1),
                        "width": max(1, int(bx2) - int(bx1)),
                        "height": max(1, int(by2) - int(by1)),
                    }
                raw = sct.grab(mon)
                return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        except Exception:
            pass

    try:
        img = ImageGrab.grab(bbox=bbox)
        return img.convert("RGB") if img.mode != "RGB" else img
    except Exception:
        try:
            img = pyautogui.screenshot().convert("RGB")
            if bbox is not None:
                return img.crop(bbox)
            return img
        except Exception:
            return None


def _find_canvas_hwnd_needing_hide() -> int:
    if platform.system() != "Windows":
        return 0
    try:
        user32 = ctypes.windll.user32
        hwnd = int(user32.FindWindowW(None, "JarvisScreenCanvas") or 0)
        if not hwnd or not user32.IsWindowVisible(wintypes.HWND(hwnd)):
            return 0
        if _is_hwnd_capture_excluded(hwnd):
            return 0
        try:
            from tools.SystemTools.ScreenCanvasTool import get_canvas_state_snapshot
            if not get_canvas_state_snapshot().get("exclude_from_capture", True):
                return 0
        except Exception:
            pass
        return hwnd
    except Exception:
        return 0


def _capture_rgb_with_canvas_hidden(hwnd: int, bbox=None):
    user32 = ctypes.windll.user32
    h_win = wintypes.HWND(hwnd)
    dwm_flush = None
    try:
        dwm_flush = ctypes.windll.dwmapi.DwmFlush
    except Exception:
        dwm_flush = None
    did_hide = False
    try:
        if user32.IsWindow(h_win) and user32.IsWindowVisible(h_win):
            user32.ShowWindowAsync(h_win, _SW_HIDE)
            did_hide = True
            if dwm_flush is not None:
                try:
                    dwm_flush()
                    dwm_flush()
                except Exception:
                    time.sleep(0.035)
            else:
                time.sleep(0.035)
        return _capture_rgb_raw(bbox=bbox)
    finally:
        if did_hide:
            try:
                if user32.IsWindow(h_win):
                    user32.ShowWindowAsync(h_win, _SW_SHOWNOACTIVATE)
            except Exception:
                pass


def _capture_rgb(bbox=None, hide_canvas: bool = True):
    hide_hwnd = _find_canvas_hwnd_needing_hide() if hide_canvas else 0
    if hide_hwnd:
        with _CAPTURE_HIDE_LOCK:
            return _capture_rgb_with_canvas_hidden(hide_hwnd, bbox=bbox)
    return _capture_rgb_raw(bbox=bbox)


def _compute_screen_hash(img):
    small = img.resize((320, 180), _RESAMPLE_BILINEAR)
    quantized = small.point(lambda p: (p // 4) * 4)
    return hashlib.md5(quantized.tobytes()).hexdigest()


def _has_screen_changed(before_img, after_img, target_xy=None):
    if before_img is None or after_img is None:
        return True
    if _compute_screen_hash(before_img) != _compute_screen_hash(after_img):
        return True
    if target_xy is not None:
        tx, ty = target_xy
        w, h = before_img.size
        x1, y1 = max(0, tx - 160), max(0, ty - 100)
        x2, y2 = min(w, tx + 160), min(h, ty + 100)
        if x2 > x1 and y2 > y1:
            b_arr = np.asarray(before_img.crop((x1, y1, x2, y2)), dtype=np.float32)
            a_arr = np.asarray(after_img.crop((x1, y1, x2, y2)), dtype=np.float32)
            diff = np.abs(b_arr - a_arr)
            if diff.mean() > 0.9 or diff.max() > 24.0:
                return True
    return False


def _invalidate_cache():
    global _LAST_SCREEN_HASH, _LAST_WINDOW_KEY, _LAST_IMAGE_B64
    with _CACHE_LOCK:
        _LAST_SCREEN_HASH = None
        _LAST_WINDOW_KEY = None
        _LAST_IMAGE_B64 = None


def _invalidate_fast_cache():
    global _FAST_SNAPSHOT
    with _FAST_LOCK:
        _FAST_SNAPSHOT = None


def _invalidate_all_caches():
    _invalidate_cache()
    _invalidate_fast_cache()


def transfer_fast_snapshot_to_agentic() -> int:
    global _LAST_ELEMENTS, _LAST_ELEMENTS_HWND, _LAST_SCREEN_HASH, _LAST_WINDOW_KEY, _LAST_IMAGE_B64
    with _FAST_LOCK:
        fast_els = list(_FAST_ELEMENTS)
        fast_hwnd = int(_FAST_ELEMENTS_HWND or 0)
        if not fast_hwnd and isinstance(_FAST_SNAPSHOT, dict):
            fast_hwnd = int(_FAST_SNAPSHOT.get("hwnd") or 0)
    if not fast_els:
        return 0
    with _CACHE_LOCK:
        _LAST_ELEMENTS = fast_els
        _LAST_ELEMENTS_HWND = fast_hwnd
        _LAST_SCREEN_HASH = None
        _LAST_WINDOW_KEY = None
        _LAST_IMAGE_B64 = None
    logger.info(f"Transferred {len(fast_els)} Fast GUI elements into Agentic cache (hwnd={fast_hwnd}).")
    return len(fast_els)


def get_cached_elements_snapshot(source: str = "fast") -> list:
    els = []
    hwnd = 0
    if str(source or "fast").strip().lower() == "fast":
        with _FAST_LOCK:
            if _FAST_ELEMENTS:
                els = list(_FAST_ELEMENTS)
                hwnd = int(_FAST_ELEMENTS_HWND or 0)
        if not els:
            with _CACHE_LOCK:
                if _LAST_ELEMENTS:
                    els = list(_LAST_ELEMENTS)
                    hwnd = int(_LAST_ELEMENTS_HWND or 0)
    else:
        with _CACHE_LOCK:
            if _LAST_ELEMENTS:
                els = list(_LAST_ELEMENTS)
                hwnd = int(_LAST_ELEMENTS_HWND or 0)
        if not els:
            with _FAST_LOCK:
                if _FAST_ELEMENTS:
                    els = list(_FAST_ELEMENTS)
                    hwnd = int(_FAST_ELEMENTS_HWND or 0)

    if not els:
        return []
    out = []
    for el in els:
        item = dict(el)
        if hwnd > 0 and "hwnd" not in item:
            item["hwnd"] = hwnd
        out.append(item)
    return out


def _get_window_rect_win32(hwnd):
    try:
        dwmapi = ctypes.windll.dwmapi
        rect = wintypes.RECT()
        hr = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(_DWMWA_EXTENDED_FRAME_BOUNDS),
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        )
        if hr == 0 and rect.right > rect.left and rect.bottom > rect.top:
            return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
    except Exception:
        pass
    try:
        rect = wintypes.RECT()
        if ctypes.windll.user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
            return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
    except Exception:
        pass
    return 0, 0, 0, 0


def _is_window_cloaked(hwnd):
    try:
        cloaked = ctypes.c_int(0)
        hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(_DWMWA_CLOAKED),
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        return hr == 0 and cloaked.value != 0
    except Exception:
        return False


def _is_hwnd_capture_excluded(hwnd):
    if platform.system() != "Windows" or not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        affinity = wintypes.DWORD(0)
        if user32.GetWindowDisplayAffinity(wintypes.HWND(hwnd), ctypes.byref(affinity)):
            return int(affinity.value) == _WDA_EXCLUDEFROMCAPTURE
    except Exception:
        pass
    return False


def _get_hwnd_process_name(hwnd):
    try:
        import psutil
        pid = wintypes.DWORD(0)
        ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if pid.value:
            return psutil.Process(int(pid.value)).name()
    except Exception:
        pass
    return ""


def _get_hwnd_title(hwnd):
    try:
        user32 = ctypes.windll.user32
        length = user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(wintypes.HWND(hwnd), buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


def _get_hwnd_class(hwnd):
    try:
        buf = ctypes.create_unicode_buffer(256)
        ctypes.windll.user32.GetClassNameW(wintypes.HWND(hwnd), buf, 256)
        return buf.value.strip()
    except Exception:
        return ""


def _is_jarvis_overlay_title(title: str) -> bool:
    return str(title or "").strip().lower() in _JARVIS_OVERLAY_TITLES


def _is_transient_shell_window(hwnd: int) -> bool:
    if not hwnd:
        return False
    cls_name = _get_hwnd_class(hwnd)
    if cls_name in _SHELL_DESKTOP_CLASSES or cls_name in _TRANSIENT_SHELL_CLASSES:
        return True
    if not _get_hwnd_title(hwnd) and _get_hwnd_process_name(hwnd).lower() == "explorer.exe":
        return True
    return False


def _is_jarvis_or_terminal_window(hwnd: int) -> bool:
    if not hwnd:
        return False
    title = _get_hwnd_title(hwnd)
    if _is_jarvis_overlay_title(title):
        return True
    cls_name = _get_hwnd_class(hwnd)
    if cls_name in _TERMINAL_WINDOW_CLASSES:
        return True
    if title.strip().lower() in ("jarvis", "jarvis-os-agent"):
        return True
    return False


def _find_jarvis_overlay_windows():
    if platform.system() != "Windows":
        return []
    user32 = ctypes.windll.user32
    overlays = []
    wnd_enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, lparam):
        try:
            h_int = int(hwnd)
            if not user32.IsWindowVisible(hwnd):
                return True
            if _is_window_cloaked(h_int):
                return True
            title = _get_hwnd_title(h_int)
            title_l = title.strip().lower()
            if title_l not in _JARVIS_OVERLAY_TITLES:
                return True
            x1, y1, x2, y2 = _get_window_rect_win32(h_int)
            if (x2 - x1) < 20 or (y2 - y1) < 20:
                return True
            ex_style = 0
            try:
                ex_style = int(user32.GetWindowLongW(wintypes.HWND(h_int), _GWL_EXSTYLE) or 0)
            except Exception:
                ex_style = 0
            click_through = bool(ex_style & _WS_EX_TRANSPARENT) or (title_l in _CLICK_THROUGH_OVERLAY_TITLES)
            overlays.append({
                "hwnd": h_int,
                "title": title,
                "rect": (x1, y1, x2, y2),
                "capture_excluded": _is_hwnd_capture_excluded(h_int),
                "click_through": click_through,
            })
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(wnd_enum_proc(_cb), 0)
    except Exception:
        pass
    return overlays


@contextmanager
def _dodge_overlays_for_points(points):
    moved = []
    if platform.system() == "Windows" and points:
        valid_pts = [(int(px), int(py)) for px, py in points if px is not None and py is not None]
        if valid_pts:
            overlays = _find_jarvis_overlay_windows()
            sw, sh = _get_primary_screen_size()
            user32 = ctypes.windll.user32
            for ov in overlays:
                if ov.get("click_through"):
                    continue
                ox1, oy1, ox2, oy2 = ov["rect"]
                if not any((ox1 - 6) <= px <= (ox2 + 6) and (oy1 - 6) <= py <= (oy2 + 6) for px, py in valid_pts):
                    continue
                hwnd = ov["hwnd"]
                ow = max(1, ox2 - ox1)
                oh = max(1, oy2 - oy1)
                ny = max(0, sh - oh - 56) if (oy1 + oh // 2) < (sh // 2) else 12
                nx = ox1
                still_blocks = any((nx - 6) <= px <= (nx + ow + 6) and (ny - 6) <= py <= (ny + oh + 6) for px, py in valid_pts)
                if still_blocks:
                    alt_nx = 12 if (ox1 + ow // 2) >= (sw // 2) else max(0, sw - ow - 12)
                    if not any((alt_nx - 6) <= px <= (alt_nx + ow + 6) and (ny - 6) <= py <= (ny + oh + 6) for px, py in valid_pts):
                        nx = alt_nx
                        still_blocks = False
                try:
                    if still_blocks:
                        user32.ShowWindow(wintypes.HWND(hwnd), _SW_HIDE)
                        moved.append((hwnd, ox1, oy1, True))
                    else:
                        user32.SetWindowPos(
                            wintypes.HWND(hwnd),
                            0,
                            int(nx),
                            int(ny),
                            0,
                            0,
                            _SWP_NOSIZE | _SWP_NOZORDER | _SWP_NOACTIVATE,
                        )
                        moved.append((hwnd, ox1, oy1, False))
                except Exception:
                    pass
            if moved:
                time.sleep(0.04)
    try:
        yield
    finally:
        if moved and platform.system() == "Windows":
            user32 = ctypes.windll.user32
            for hwnd, ox1, oy1, was_hidden in moved:
                try:
                    if was_hidden:
                        user32.ShowWindow(wintypes.HWND(hwnd), _SW_SHOWNOACTIVATE)
                    else:
                        user32.SetWindowPos(
                            wintypes.HWND(hwnd),
                            0,
                            int(ox1),
                            int(oy1),
                            0,
                            0,
                            _SWP_NOSIZE | _SWP_NOZORDER | _SWP_NOACTIVATE,
                        )
                except Exception:
                    pass


def _has_open_popup_menu():
    if platform.system() != "Windows":
        return False
    found = [False]
    user32 = ctypes.windll.user32
    wnd_enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, lparam):
        try:
            if user32.IsWindowVisible(hwnd) and _get_hwnd_class(int(hwnd)) == "#32768":
                found[0] = True
                return False
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(wnd_enum_proc(_cb), 0)
    except Exception:
        pass
    return found[0]


def _get_foreground_window_info(screen_size=None):
    screen_w, screen_h = screen_size or _get_primary_screen_size()
    default_info = {
        "hwnd": 0,
        "title": "Unknown",
        "process": "",
        "class_name": "",
        "rect": (0, 0, screen_w, screen_h),
        "is_dialog": False,
        "is_maximized": False,
        "is_overlay": False,
        "on_primary": True,
    }
    if platform.system() != "Windows":
        return default_info

    try:
        user32 = ctypes.windll.user32
        hwnd = int(user32.GetForegroundWindow() or 0)
        if not hwnd:
            return default_info

        raw_title = _get_hwnd_title(hwnd)
        cls_name = _get_hwnd_class(hwnd)
        proc = _get_hwnd_process_name(hwnd)
        title = raw_title
        if not title:
            owner_title = ""
            try:
                owner_hwnd = int(user32.GetWindow(wintypes.HWND(hwnd), 4) or 0)
                if owner_hwnd:
                    owner_title = _get_hwnd_title(owner_hwnd)
                if not owner_title:
                    root_owner = int(user32.GetAncestor(wintypes.HWND(hwnd), 3) or 0)
                    if root_owner and root_owner != hwnd:
                        owner_title = _get_hwnd_title(root_owner)
            except Exception:
                owner_title = ""
            if owner_title:
                title = f"{owner_title} [Popup]"
            elif proc.lower() in ("systemsettings.exe", "applicationframehost.exe"):
                title = "Settings [Popup]"
            elif proc:
                stem = proc[:-4] if proc.lower().endswith(".exe") else proc
                title = f"{stem} [Popup]"
            else:
                title = "Untitled"
        is_overlay = _is_jarvis_overlay_title(title)
        x1, y1, x2, y2 = _get_window_rect_win32(hwnd)
        w = max(0, x2 - x1)
        h = max(0, y2 - y1)
        cx = (x1 + x2) // 2
        cy = (y1 + y2) // 2
        on_primary = (0 <= cx < screen_w) and (0 <= cy < screen_h)
        is_maximized = bool(user32.IsZoomed(wintypes.HWND(hwnd)))
        screen_area = max(1, screen_w * screen_h)
        win_area = w * h

        is_dialog = False
        if not is_overlay and cls_name not in _SHELL_DESKTOP_CLASSES and on_primary and not is_maximized:
            if cls_name == "#32770":
                is_dialog = True
            elif w >= 180 and h >= 100 and 0 < win_area <= int(0.55 * screen_area):
                is_dialog = True

        return {
            "hwnd": hwnd,
            "title": title,
            "process": proc,
            "class_name": cls_name,
            "rect": (x1, y1, x2, y2),
            "is_dialog": is_dialog,
            "is_maximized": is_maximized,
            "is_overlay": is_overlay,
            "on_primary": on_primary,
        }
    except Exception:
        return default_info


def _resolve_aura_window_rect(fg_info, scope: str = "auto"):
    if str(scope or "auto").strip().lower() == "full":
        return None
    if not fg_info:
        return None
    hwnd = int(fg_info.get("hwnd") or 0)
    if not hwnd or not fg_info.get("on_primary", True):
        return None
    if fg_info.get("is_overlay") or _is_jarvis_or_terminal_window(hwnd):
        return None
    if fg_info.get("class_name") in _SHELL_DESKTOP_CLASSES:
        return None
    x1, y1, x2, y2 = fg_info.get("rect") or (0, 0, 0, 0)
    if (x2 - x1) < 160 or (y2 - y1) < 100:
        return None
    return (x1, y1, x2, y2)


def sync_gui_aura_for_foreground(
    active: bool = True,
    mode: str = "agentic_gui",
    owner: str = "agentic",
    scope: str = "auto",
    fg_info: dict = None,
    screen_size=None,
):
    global _ACTIVE_AURA_OWNER, _ACTIVE_AURA_MODE
    try:
        from core.ui.agent_status import emit_gui_aura
        with _AURA_STATE_LOCK:
            if not active:
                if owner and _ACTIVE_AURA_OWNER and owner != _ACTIVE_AURA_OWNER:
                    return
                _ACTIVE_AURA_OWNER = ""
                emit_gui_aura(active=False, mode=mode, owner=owner)
                return
            _ACTIVE_AURA_OWNER = str(owner or "")
            _ACTIVE_AURA_MODE = str(mode or "gui")

        sz = screen_size or _get_primary_screen_size()
        info = fg_info if fg_info is not None else _get_foreground_window_info(sz)
        win_rect = _resolve_aura_window_rect(info, scope=scope)
        emit_gui_aura(
            active=True,
            mode=mode,
            window_rect=win_rect,
            screen_size=sz,
            owner=owner,
        )
    except Exception:
        pass


def _refresh_active_aura_if_owned(owner: str, scope: str = "auto", fg_info: dict = None, screen_size=None):
    with _AURA_STATE_LOCK:
        if _ACTIVE_AURA_OWNER != owner:
            return
        cur_mode = _ACTIVE_AURA_MODE
    sync_gui_aura_for_foreground(
        active=True,
        mode=cur_mode,
        owner=owner,
        scope=scope,
        fg_info=fg_info,
        screen_size=screen_size,
    )


def _emit_gui_overlay_effect(
    kind: str,
    x=None,
    y=None,
    from_x=None,
    from_y=None,
    end_x=None,
    end_y=None,
    bbox=None,
    label: str = "",
    keys=None,
    direction: str = "",
    accent: str = "gui",
    duration_ms: int = 460,
    glide_ms: int = 0,
):
    try:
        from core.ui.agent_status import emit_gui_effect
        emit_gui_effect(
            kind=kind,
            x=x,
            y=y,
            from_x=from_x,
            from_y=from_y,
            end_x=end_x,
            end_y=end_y,
            bbox=bbox,
            label=label,
            keys=keys,
            direction=direction,
            accent=accent,
            duration_ms=duration_ms,
            glide_ms=glide_ms,
            screen_size=_get_primary_screen_size(),
        )
    except Exception:
        pass


def _resolve_capture_scope(scope_req, fg_info, screen_size):
    req = str(scope_req or "auto").strip().lower()
    if req not in ("auto", "window", "full"):
        req = "auto"

    screen_w, screen_h = screen_size
    if req == "full":
        return "full", None, True

    valid_fg = bool(
        fg_info
        and fg_info.get("hwnd")
        and fg_info.get("on_primary")
        and not fg_info.get("is_overlay")
        and fg_info.get("class_name") not in _SHELL_DESKTOP_CLASSES
    )
    if valid_fg:
        wx1, wy1, wx2, wy2 = fg_info["rect"]
        if (wx2 - wx1) < 160 or (wy2 - wy1) < 100:
            valid_fg = False

    if not valid_fg:
        return "full", None, True

    wx1, wy1, wx2, wy2 = fg_info["rect"]

    if req == "window":
        pad = 8 if fg_info.get("is_dialog") else 16
        crop_rect = (
            max(0, wx1 - pad),
            max(0, wy1 - pad),
            min(screen_w, wx2 + pad),
            min(screen_h, wy2 + pad),
        )
        return ("dialog" if fg_info.get("is_dialog") else "window"), crop_rect, False

    if _has_open_popup_menu():
        return "full", None, True

    if fg_info.get("is_dialog"):
        crop_rect = (
            max(0, wx1 - 8),
            max(0, wy1 - 8),
            min(screen_w, wx2 + 8),
            min(screen_h, wy2 + 8),
        )
        return "dialog", crop_rect, False

    if fg_info.get("is_maximized"):
        crop_rect = (
            max(0, wx1),
            max(0, wy1),
            min(screen_w, wx2),
            min(screen_h, wy2),
        )
        return "window", crop_rect, False

    crop_rect = (
        max(0, wx1 - 24),
        max(0, wy1 - 24),
        min(screen_w, wx2 + 24),
        min(screen_h, wy2 + 24),
    )
    return "window", crop_rect, False


def _list_visible_windows(include_cloaked: bool = False):
    if platform.system() != "Windows":
        return []

    screen_w, screen_h = _get_primary_screen_size()
    user32 = ctypes.windll.user32
    fg_hwnd = int(user32.GetForegroundWindow() or 0)
    windows = []

    wnd_enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd, lparam):
        try:
            h_int = int(hwnd)
            if not user32.IsWindowVisible(hwnd):
                return True
            if not include_cloaked and _is_window_cloaked(h_int):
                return True
            title = _get_hwnd_title(h_int)
            if not title or _is_jarvis_overlay_title(title):
                return True
            cls_name = _get_hwnd_class(h_int)
            if cls_name in _SHELL_DESKTOP_CLASSES:
                return True
            is_min = bool(user32.IsIconic(hwnd))
            is_max = bool(user32.IsZoomed(hwnd))
            x1, y1, x2, y2 = _get_window_rect_win32(h_int)
            if not is_min and ((x2 - x1) < 50 or (y2 - y1) < 35):
                return True
            cx = (x1 + x2) // 2
            cy = (y1 + y2) // 2
            on_primary = is_min or ((0 <= cx < screen_w) and (0 <= cy < screen_h))
            proc = _get_hwnd_process_name(h_int)
            windows.append({
                "hwnd": h_int,
                "title": title,
                "process": proc,
                "minimized": is_min,
                "maximized": is_max,
                "focused": h_int == fg_hwnd,
                "monitor": "primary" if on_primary else "secondary",
                "rect": (x1, y1, x2, y2),
            })
        except Exception:
            pass
        return True

    try:
        cb = wnd_enum_proc(_callback)
        user32.EnumWindows(cb, 0)
    except Exception as e:
        logger.warning(f"Window enumeration failed: {e}")

    return windows


def _focus_window_by_query(query: str, maximize: bool = False, move_to_primary: bool = True):
    if platform.system() != "Windows":
        return False, "Window focus is only supported on Windows.", None

    q = str(query or "").strip().lower()
    if not q:
        return False, "Missing 'window_title' parameter.", None

    def _pick_best(win_list):
        chosen = None
        top_score = -1
        for win in win_list:
            title_l = win["title"].lower()
            proc_l = win["process"].lower()
            proc_stem = proc_l[:-4] if proc_l.endswith(".exe") else proc_l
            score = 0
            if q == title_l or q == proc_l or q == proc_stem:
                score = 100
            elif q in proc_stem or (proc_stem and proc_stem in q):
                score = 80
            elif q in title_l:
                score = 70
            else:
                ratio = max(
                    difflib.SequenceMatcher(None, q, title_l).ratio(),
                    difflib.SequenceMatcher(None, q, proc_stem).ratio() if proc_stem else 0.0,
                )
                if ratio >= 0.58:
                    score = int(ratio * 60)
            if score > 0 and not win["minimized"]:
                score += 5
            if score > top_score:
                top_score = score
                chosen = win
        return chosen, top_score

    windows = _list_visible_windows(include_cloaked=False)
    best, best_score = _pick_best(windows) if windows else (None, -1)

    if not best or best_score <= 0:
        all_windows = _list_visible_windows(include_cloaked=True)
        best, best_score = _pick_best(all_windows) if all_windows else (None, -1)
        if not windows:
            windows = all_windows

    if not best or best_score <= 0:
        if not windows:
            return False, "No visible desktop windows found.", None
        avail = ", ".join(f"'{w['title'][:45]}' ({w['process']})" for w in windows[:12])
        return False, f"No open window matching '{query}'. Open windows: {avail}", None

    hwnd = best["hwnd"]
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    screen_w, screen_h = _get_primary_screen_size()

    try:
        was_maximized = bool(user32.IsZoomed(wintypes.HWND(hwnd)))
        if user32.IsIconic(wintypes.HWND(hwnd)):
            user32.ShowWindow(wintypes.HWND(hwnd), _SW_RESTORE)
            time.sleep(0.12)
        else:
            user32.ShowWindow(wintypes.HWND(hwnd), _SW_SHOW)

        moved_from_secondary = False
        if move_to_primary:
            x1, y1, x2, y2 = _get_window_rect_win32(hwnd)
            cx = (x1 + x2) // 2
            cy = (y1 + y2) // 2
            if cx < 0 or cx >= screen_w or cy < 0 or cy >= screen_h:
                if was_maximized or bool(user32.IsZoomed(wintypes.HWND(hwnd))):
                    user32.ShowWindow(wintypes.HWND(hwnd), _SW_RESTORE)
                    time.sleep(0.08)
                    x1, y1, x2, y2 = _get_window_rect_win32(hwnd)
                w = max(640, min(max(1, x2 - x1), screen_w))
                h = max(420, min(max(1, y2 - y1), screen_h - 48))
                nx = max(0, (screen_w - w) // 2)
                ny = max(0, (screen_h - 48 - h) // 2)
                user32.MoveWindow(wintypes.HWND(hwnd), nx, ny, w, h, True)
                moved_from_secondary = True
                time.sleep(0.08)

        if maximize or (moved_from_secondary and was_maximized):
            user32.ShowWindow(wintypes.HWND(hwnd), _SW_MAXIMIZE)
            time.sleep(0.08)

        fg_hwnd = int(user32.GetForegroundWindow() or 0)
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(wintypes.HWND(fg_hwnd), None) if fg_hwnd else 0
        target_tid = user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), None)
        attached_fg = False
        attached_target = False
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        if target_tid and target_tid != cur_tid and target_tid != fg_tid:
            attached_target = bool(user32.AttachThreadInput(cur_tid, target_tid, True))
        try:
            flags = _SWP_NOMOVE | _SWP_NOSIZE | _SWP_SHOWWINDOW
            user32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(_HWND_TOPMOST), 0, 0, 0, 0, flags)
            user32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(_HWND_NOTOPMOST), 0, 0, 0, 0, flags)
            user32.BringWindowToTop(wintypes.HWND(hwnd))
            user32.SetForegroundWindow(wintypes.HWND(hwnd))
        finally:
            if attached_target:
                user32.AttachThreadInput(cur_tid, target_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)

        return True, f"Focused window '{best['title']}' ({best['process']}).", best
    except Exception as e:
        return False, f"Failed to focus window '{best['title']}': {e}", None


def _detect_text_elements(img, crop_rect=None, upscale=1.0, exclude_rects=None, max_width=_MAX_OCR_WIDTH):
    ocr = _get_ocr()
    if not ocr or img is None:
        return []

    orig_w, orig_h = img.size
    off_x, off_y = 0, 0
    work_img = img

    if crop_rect is not None:
        cx1, cy1, cx2, cy2 = crop_rect
        cx1 = max(0, min(orig_w - 1, int(cx1)))
        cy1 = max(0, min(orig_h - 1, int(cy1)))
        cx2 = max(cx1 + 1, min(orig_w, int(cx2)))
        cy2 = max(cy1 + 1, min(orig_h, int(cy2)))
        work_img = img.crop((cx1, cy1, cx2, cy2))
        off_x, off_y = cx1, cy1

    w_w, w_h = work_img.size
    scale = 1.0
    if upscale > 1.0:
        scale = float(upscale)
        work_img = work_img.resize((int(w_w * scale), int(w_h * scale)), _RESAMPLE_LANCZOS)
    elif w_w > max_width:
        scale = max_width / float(w_w)
        work_img = work_img.resize((int(w_w * scale), int(w_h * scale)), _RESAMPLE_BILINEAR)

    arr = np.array(work_img)
    elements = []
    ex_rects = exclude_rects or []

    try:
        with _ocr_infer_lock:
            try:
                result, _ = ocr(arr, use_cls=False)
            except TypeError:
                result, _ = ocr(arr)
        if result:
            for item in result:
                try:
                    box, text, conf = item[0], item[1], float(item[2])
                    clean_text = str(text).strip()
                    if conf < 0.45 or not clean_text:
                        continue
                    xs = [p[0] / scale + off_x for p in box]
                    ys = [p[1] / scale + off_y for p in box]
                    x1 = max(0, min(orig_w, int(round(min(xs)))))
                    y1 = max(0, min(orig_h, int(round(min(ys)))))
                    x2 = max(0, min(orig_w, int(round(max(xs)))))
                    y2 = max(0, min(orig_h, int(round(max(ys)))))
                    if (x2 - x1) < 3 or (y2 - y1) < 3:
                        continue
                    if ex_rects:
                        mcx = (x1 + x2) // 2
                        mcy = (y1 + y2) // 2
                        if any(rx1 <= mcx <= rx2 and ry1 <= mcy <= ry2 for (rx1, ry1, rx2, ry2) in ex_rects):
                            continue
                    elements.append({
                        "text": clean_text,
                        "bbox": (x1, y1, x2, y2),
                        "role": "text",
                        "source": "ocr",
                        "states": [],
                        "value": "",
                    })
                except Exception:
                    continue
    except Exception as e:
        logger.warning(f"RapidOCR inference failed: {e}")

    return elements


def _extract_uia_label_and_value(ctrl, role, deadline=None):
    val_text = ""
    if role in ("EditControl", "ComboBoxControl"):
        try:
            val_pat = ctrl.GetValuePattern()
            if val_pat:
                val_text = (val_pat.Value or "").strip()[:60]
        except Exception:
            pass

    label = ""
    try:
        name = (ctrl.Name or "").strip()
        if name:
            label = name[:75]
    except Exception:
        pass

    if not label and val_text:
        label = val_text

    if not label and (deadline is None or time.perf_counter() < deadline):
        try:
            legacy = ctrl.GetLegacyIAccessiblePattern()
            if legacy:
                leg_name = (legacy.Name or "").strip()
                if leg_name:
                    label = leg_name[:70]
        except Exception:
            pass

    if not label and (deadline is None or time.perf_counter() < deadline):
        try:
            help_text = (ctrl.HelpText or "").strip()
            if help_text:
                label = help_text[:70]
        except Exception:
            pass

    if not label and role in _CHILD_LABEL_UIA_ROLES:
        if deadline is None or time.perf_counter() < deadline:
            try:
                parts = []
                for ch in (ctrl.GetChildren() or [])[:4]:
                    ch_name = (getattr(ch, "Name", "") or "").strip()
                    if ch_name and ch_name not in parts:
                        parts.append(ch_name)
                if parts:
                    label = " ".join(parts)[:75]
            except Exception:
                pass

    if not label:
        try:
            auto_id = (ctrl.AutomationId or "").strip()
        except Exception:
            auto_id = ""
        if role in ("EditControl", "ComboBoxControl", "DocumentControl"):
            if auto_id and not auto_id.isdigit():
                label = f"Input ({auto_id})"
            else:
                label = "Input Field"
        elif role in ("ButtonControl", "SplitButtonControl", "CheckBoxControl", "RadioButtonControl"):
            if auto_id and not auto_id.isdigit():
                label = auto_id

    if val_text and label and val_text.lower() == label.lower():
        val_text = ""

    return label, val_text


def _extract_uia_states(ctrl, role):
    states = []
    try:
        if getattr(ctrl, "HasKeyboardFocus", False):
            states.append("FOCUSED")
    except Exception:
        pass

    try:
        if getattr(ctrl, "IsEnabled", True) is False:
            states.append("DISABLED")
    except Exception:
        pass

    if role == "CheckBoxControl":
        try:
            tp = ctrl.GetTogglePattern()
            if tp:
                st = tp.ToggleState
                if st == 1:
                    states.append("CHECKED")
                elif st == 0:
                    states.append("UNCHECKED")
        except Exception:
            pass
    elif role in ("RadioButtonControl", "TabItemControl"):
        try:
            sp = ctrl.GetSelectionItemPattern()
            if sp and sp.IsSelected:
                states.append("SELECTED")
        except Exception:
            pass

    return states


def _detect_uia_elements(
    screen_size,
    scope_rect=None,
    include_taskbar=True,
    is_browser=False,
    time_budget_s=None,
    max_elements=None,
    max_depth_override=None,
    target_hwnd=None,
    hard_timeout_s=None,
):
    if hard_timeout_s is None:
        if not _UIA_COM_LOCK.acquire(timeout=2.5):
            logger.warning("UIA COM lock busy — skipping UIA walk.")
            return []
        try:
            return _detect_uia_elements_impl(
                screen_size,
                scope_rect=scope_rect,
                include_taskbar=include_taskbar,
                is_browser=is_browser,
                time_budget_s=time_budget_s,
                max_elements=max_elements,
                max_depth_override=max_depth_override,
                target_hwnd=target_hwnd,
            )
        finally:
            _UIA_COM_LOCK.release()

    shared_out = []
    out_lock = threading.Lock()
    done_ev = threading.Event()

    def _runner():
        acquired = _UIA_COM_LOCK.acquire(timeout=0.35)
        if not acquired:
            done_ev.set()
            return
        try:
            _detect_uia_elements_impl(
                screen_size,
                scope_rect=scope_rect,
                include_taskbar=include_taskbar,
                is_browser=is_browser,
                time_budget_s=time_budget_s,
                max_elements=max_elements,
                max_depth_override=max_depth_override,
                target_hwnd=target_hwnd,
                out_elements=shared_out,
                out_lock=out_lock,
            )
        except Exception:
            pass
        finally:
            _UIA_COM_LOCK.release()
            done_ev.set()

    t = threading.Thread(target=_runner, daemon=True, name="UiaBoundedWalk")
    t.start()
    finished = done_ev.wait(timeout=max(0.35, float(hard_timeout_s)))
    with out_lock:
        snapshot = list(shared_out)
    if not finished:
        logger.warning(f"UIA bounded walk timed out after {float(hard_timeout_s):.2f}s (partial={len(snapshot)} elements).")
    return snapshot


def _detect_uia_elements_impl(
    screen_size,
    scope_rect=None,
    include_taskbar=True,
    is_browser=False,
    time_budget_s=None,
    max_elements=None,
    max_depth_override=None,
    target_hwnd=None,
    out_elements=None,
    out_lock=None,
):
    try:
        import uiautomation as auto
    except ImportError:
        return []

    initializer = None
    hr = None
    if hasattr(auto, "UIAutomationInitializerInThread"):
        try:
            initializer = auto.UIAutomationInitializerInThread()
        except Exception:
            initializer = None
    if initializer is None:
        try:
            hr = ctypes.windll.ole32.CoInitialize(None)
        except Exception:
            pass

    screen_w, screen_h = screen_size
    screen_area = max(1, screen_w * screen_h)
    elements = out_elements if out_elements is not None else []
    seen_keys = set()
    walk_depth = int(max_depth_override) if max_depth_override is not None else (24 if is_browser else 18)
    budget = float(time_budget_s) if time_budget_s is not None else (1.50 if is_browser else 1.25)
    is_fast_budget = budget <= 0.65
    primary_cap = int(max_elements) if max_elements is not None else 170
    total_cap = int(max_elements) if max_elements is not None else 190
    child_cap = 32 if is_fast_budget else 45
    node_cap = 260 if is_fast_budget else 1600
    visited_nodes = [0]
    deadline = time.perf_counter() + budget

    def _append_el(item_dict):
        if out_lock is not None:
            with out_lock:
                elements.append(item_dict)
        else:
            elements.append(item_dict)

    def bfs_walk(root_ctrl, max_depth=18, max_count=180, force_hwnd=None):
        queue = deque([(root_ctrl, 0)])
        while queue and len(elements) < max_count and visited_nodes[0] < node_cap and time.perf_counter() <= deadline:
            ctrl, depth = queue.popleft()
            if depth > max_depth:
                continue
            try:
                children = ctrl.GetChildren()
            except Exception:
                continue

            if len(children) > child_cap:
                children = children[:child_cap]

            for child in children:
                if time.perf_counter() > deadline or len(elements) >= max_count or visited_nodes[0] >= node_cap:
                    break
                visited_nodes[0] += 1
                try:
                    try:
                        if child.IsOffscreen:
                            continue
                    except Exception:
                        pass

                    rect = child.BoundingRectangle
                    if not rect:
                        continue

                    x1 = max(0, int(rect.left))
                    y1 = max(0, int(rect.top))
                    x2 = min(screen_w, int(rect.right))
                    y2 = min(screen_h, int(rect.bottom))
                    w = x2 - x1
                    h = y2 - y1

                    if w < 5 or h < 5:
                        continue

                    if scope_rect is not None:
                        sx1, sy1, sx2, sy2 = scope_rect
                        if x2 < sx1 or x1 > sx2 or y2 < sy1 or y1 > sy2:
                            continue

                    role = getattr(child, "ControlTypeName", "") or "Control"
                    area = w * h

                    if role in _CONTAINER_UIA_ROLES:
                        queue.append((child, depth + 1))
                        continue

                    if role == "DocumentControl" and area > 0.18 * screen_area:
                        queue.append((child, depth + 1))
                        continue

                    if role in _INTERACTIVE_UIA_ROLES:
                        label, val_text = _extract_uia_label_and_value(child, role, deadline=deadline)
                        if label:
                            clean_role = role.replace("Control", "").lower() or "control"
                            dedup_key = (x1 // 4, y1 // 4, x2 // 4, y2 // 4, label.lower())
                            if dedup_key not in seen_keys:
                                seen_keys.add(dedup_key)
                                states = _extract_uia_states(child, role)
                                el_item = {
                                    "text": label,
                                    "bbox": (x1, y1, x2, y2),
                                    "role": clean_role,
                                    "source": "uia",
                                    "states": states,
                                    "value": val_text,
                                }
                                if force_hwnd is not None:
                                    el_item["hwnd"] = int(force_hwnd)
                                _append_el(el_item)

                    if depth + 1 <= max_depth and role not in _LEAF_UIA_ROLES:
                        queue.append((child, depth + 1))
                except Exception:
                    continue

    try:
        fg = None
        if target_hwnd:
            try:
                fg = auto.ControlFromHandle(int(target_hwnd))
            except Exception:
                fg = None
        if fg is None:
            fg = auto.GetForegroundControl()

        if fg:
            fg_name = ""
            try:
                fg_name = (fg.Name or "").strip()
            except Exception:
                pass
            if not _is_jarvis_overlay_title(fg_name):
                bfs_walk(fg, max_depth=walk_depth, max_count=primary_cap)

        if time.perf_counter() <= deadline and len(elements) < total_cap:
            root = auto.GetRootControl()
            if root:
                extra_classes = {"#32768", "NotifyIconOverflowWindow"}
                if include_taskbar:
                    extra_classes.add("Shell_TrayWnd")
                for win in root.GetChildren():
                    if time.perf_counter() > deadline or len(elements) >= total_cap:
                        break
                    try:
                        win_name = (win.Name or "").strip()
                        if _is_jarvis_overlay_title(win_name):
                            continue
                        cls_name = (win.ClassName or "").strip()
                        if cls_name in extra_classes:
                            bfs_walk(win, max_depth=6, max_count=total_cap, force_hwnd=0)
                    except Exception:
                        continue
    except Exception as e:
        logger.warning(f"UIA detection failed: {e}")
    finally:
        if initializer is not None:
            try:
                del initializer
            except Exception:
                pass
        elif hr in (0, 1):
            try:
                ctypes.windll.ole32.CoUninitialize()
            except Exception:
                pass

    return elements


def _element_center(el):
    x1, y1, x2, y2 = el["bbox"]
    return (x1 + x2) // 2, (y1 + y2) // 2


def _assign_zone(el, screen_size, fg_info):
    screen_w, screen_h = screen_size
    cx, cy = _element_center(el)
    if fg_info and fg_info.get("is_dialog") and fg_info.get("on_primary"):
        wx1, wy1, wx2, wy2 = fg_info["rect"]
        if wx1 <= cx <= wx2 and wy1 <= cy <= wy2:
            return "DIALOG"
    if cy >= screen_h - 52:
        return "TASKBAR"
    if cy <= int(screen_h * 0.14):
        return "TOP"
    if cx <= int(screen_w * 0.20):
        return "LEFT"
    if cx >= int(screen_w * 0.80):
        return "RIGHT"
    return "MAIN"


def _merge_elements(text_els, uia_els, screen_size, fg_info):
    merged = []
    for u in uia_els:
        ux1, uy1, ux2, uy2 = u["bbox"]
        u_area = max(1, (ux2 - ux1) * (uy2 - uy1))
        u_text = u["text"].strip().lower()
        duplicate_uia = False
        for existing in merged:
            ex1, ey1, ex2, ey2 = existing["bbox"]
            e_area = max(1, (ex2 - ex1) * (ey2 - ey1))
            ix = max(0, min(ux2, ex2) - max(ux1, ex1))
            iy = max(0, min(uy2, ey2) - max(uy1, ey1))
            inter = ix * iy
            if inter > 0.72 * min(u_area, e_area) and u_text == existing["text"].strip().lower():
                duplicate_uia = True
                break
        if not duplicate_uia:
            item = dict(u)
            item["zone"] = _assign_zone(item, screen_size, fg_info)
            if item["zone"] == "TASKBAR":
                item["hwnd"] = 0
            merged.append(item)

    for t in text_els:
        tx1, ty1, tx2, ty2 = t["bbox"]
        t_area = max(1, (tx2 - tx1) * (ty2 - ty1))
        tcx = (tx1 + tx2) * 0.5
        tcy = (ty1 + ty2) * 0.5
        dup = False

        for u in merged:
            ux1, uy1, ux2, uy2 = u["bbox"]
            u_area = max(1, (ux2 - ux1) * (uy2 - uy1))
            if u_area > 6 * t_area:
                continue

            ix = max(0, min(tx2, ux2) - max(tx1, ux1))
            iy = max(0, min(ty2, uy2) - max(ty1, uy1))
            inter = ix * iy
            center_inside = (ux1 <= tcx <= ux2) and (uy1 <= tcy <= uy2)

            if inter > 0.45 * min(t_area, u_area) or (center_inside and u_area <= 4.5 * t_area):
                if u["text"].startswith("Input") and t["text"] and t["text"].lower() not in u["text"].lower():
                    u["text"] = f"{u['text']}: {t['text']}"
                dup = True
                break

        if not dup:
            item = dict(t)
            item["zone"] = _assign_zone(item, screen_size, fg_info)
            if item["zone"] == "TASKBAR":
                item["hwnd"] = 0
            merged.append(item)

    zone_order = {"DIALOG": 0, "TOP": 1, "MAIN": 2, "LEFT": 3, "RIGHT": 4, "TASKBAR": 5}
    merged.sort(key=lambda e: (zone_order.get(e.get("zone", "MAIN"), 2), e["bbox"][1] // 18, e["bbox"][0]))
    return merged[:_MAX_ELEMENTS]


def _load_font(size):
    candidates = [
        "arialbd.ttf", "segoeuib.ttf", "calibrib.ttf", "tahomabd.ttf",
        "arial.ttf", "segoeui.ttf", "calibri.ttf", "tahoma.ttf", "verdana.ttf",
    ]
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _encode_marked_jpeg(img, elements, crop_offset=(0, 0), max_width=_MAX_OUTPUT_WIDTH, quality=_JPEG_QUALITY):
    orig_w, orig_h = img.size
    scale = 1.0
    if orig_w > max_width:
        scale = max_width / float(orig_w)
        marked = img.resize((int(orig_w * scale), int(orig_h * scale)), _RESAMPLE_BILINEAR).convert("RGB")
    else:
        marked = img.copy().convert("RGB")

    draw = ImageDraw.Draw(marked, "RGBA")
    font_small = _load_font(12)
    w, h = marked.size
    off_x, off_y = crop_offset
    placed_badges = []
    scaled_boxes = []
    centers = []

    for el in elements:
        x1, y1, x2, y2 = el["bbox"]
        sx1 = max(0, min(w - 1, int(round((x1 - off_x) * scale))))
        sy1 = max(0, min(h - 1, int(round((y1 - off_y) * scale))))
        sx2 = max(0, min(w - 1, int(round((x2 - off_x) * scale))))
        sy2 = max(0, min(h - 1, int(round((y2 - off_y) * scale))))
        scaled_boxes.append((sx1, sy1, sx2, sy2))
        centers.append(((sx1 + sx2) // 2, (sy1 + sy2) // 2))

    for i, el in enumerate(elements, start=1):
        rx1, ry1, rx2, ry2 = scaled_boxes[i - 1]
        if rx2 <= rx1 or ry2 <= ry1:
            continue

        outline_color = (255, 65, 65, 225) if el.get("source") == "ocr" else (0, 175, 255, 235)
        draw.rectangle([rx1, ry1, rx2, ry2], outline=outline_color, width=2)

        badge = str(i)
        try:
            bbox = draw.textbbox((0, 0), badge, font=font_small)
            bw = bbox[2] - bbox[0]
            bh = bbox[3] - bbox[1]
        except Exception:
            bw, bh = 10, 12

        pad_w = bw + 6
        pad_h = bh + 4

        candidates = [
            (rx1, max(0, ry1 - pad_h - 1)),
            (max(0, rx1 - pad_w - 1), ry1),
            (rx1, min(h - pad_h, ry2 + 1)),
            (min(w - pad_w, rx2 - pad_w), max(0, ry1 - pad_h - 1)),
            (rx1 + 1, ry1 + 1),
        ]

        bx1, by1 = candidates[0]
        for cx, cy in candidates:
            cbx2 = min(w, cx + pad_w)
            cby2 = min(h, cy + pad_h)
            badge_overlap = any(
                not (cbx2 < px1 or cx > px2 or cby2 < py1 or cy > py2)
                for (px1, py1, px2, py2) in placed_badges
            )
            center_overlap = any(
                idx != (i - 1) and (cx <= ecx <= cbx2 and cy <= ecy <= cby2)
                for idx, (ecx, ecy) in enumerate(centers)
            )
            if not badge_overlap and not center_overlap:
                bx1, by1 = cx, cy
                break

        bx2 = min(w, bx1 + pad_w)
        by2 = min(h, by1 + pad_h)
        placed_badges.append((bx1, by1, bx2, by2))

        draw.rectangle([bx1, by1, bx2, by2], fill=(255, 220, 0, 245), outline=(0, 0, 0, 255), width=1)
        draw.text((bx1 + 3, by1 + 1), badge, fill=(0, 0, 0, 255), font=font_small)

    buf = io.BytesIO()
    marked.save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode("utf-8")


def _encode_fast_jpeg(img, elements):
    return _encode_marked_jpeg(
        img,
        elements,
        crop_offset=(0, 0),
        max_width=_FAST_JPEG_MAX_WIDTH,
        quality=_FAST_JPEG_QUALITY,
    )


def _encode_clean_jpeg(img, max_width=_VISION_MAX_WIDTH, quality=_VISION_JPEG_QUALITY):
    orig_w, orig_h = img.size
    if orig_w > max_width:
        scale = max_width / float(orig_w)
        work = img.resize((max(1, int(orig_w * scale)), max(1, int(orig_h * scale))), _RESAMPLE_BILINEAR)
    else:
        work = img
    if work.mode != "RGB":
        work = work.convert("RGB")
    buf = io.BytesIO()
    work.save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode("utf-8"), work.size[0], work.size[1]


def _format_elements_listing(elements):
    if not elements:
        return "(no elements detected)"

    lines = []
    last_zone = None
    for i, el in enumerate(elements, 1):
        zone = el.get("zone", "MAIN")
        if zone != last_zone:
            lines.append(f"[{zone}]")
            last_zone = zone
        cx, cy = _element_center(el)
        role = el.get("role", "text")
        states = el.get("states") or []
        role_tag = f"{role}|{'|'.join(states)}" if states else role
        text_preview = el["text"][:70].replace("\n", " ")
        val = (el.get("value") or "").replace("\n", " ").strip()
        val_part = f' val="{val[:55]}"' if val else ""
        lines.append(f'#{i} [{role_tag}] "{text_preview}"{val_part} @({cx},{cy})')

    return "\n".join(lines)


def _format_window_header(fg_info, screen_size, scope_label="full", ocr_used=False, zoom_box=None):
    w, h = screen_size
    title = (fg_info or {}).get("title", "Unknown")[:80]
    proc = (fg_info or {}).get("process", "")
    flags = []
    if (fg_info or {}).get("is_dialog"):
        flags.append("MODAL/DIALOG")
    if (fg_info or {}).get("is_maximized"):
        flags.append("MAXIMIZED")
    if not (fg_info or {}).get("on_primary", True):
        flags.append("ON_SECONDARY_MONITOR")
    flag_str = f" [{', '.join(flags)}]" if flags else ""
    proc_str = f" ({proc})" if proc else ""
    mode_tag = "UIA+OCR" if ocr_used else "UIA-fast"
    zoom_str = f" | ZOOM_REGION={zoom_box}" if zoom_box else ""
    return f"Active Window: \"{title}\"{proc_str}{flag_str} | Screen: {w}x{h} | Scope: {scope_label} | Scan: {mode_tag}{zoom_str}"


def _get_cursor_pos_fast():
    if platform.system() == "Windows":
        try:
            pt = wintypes.POINT()
            if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
                return int(pt.x), int(pt.y)
        except Exception:
            pass
    try:
        pos = pyautogui.position()
        return int(pos.x), int(pos.y)
    except Exception:
        return None


def _sync_fast_guard_cursor():
    global _FAST_LAST_CURSOR
    pos = _get_cursor_pos_fast()
    with _FAST_GUARD_LOCK:
        if pos is not None:
            _FAST_LAST_CURSOR = pos


def _fast_guard_monitor_loop():
    global _FAST_ABORT_REASON, _FAST_LAST_CURSOR
    user32 = ctypes.windll.user32 if platform.system() == "Windows" else None
    if user32:
        try:
            user32.GetAsyncKeyState(_VK_ESCAPE)
        except Exception:
            pass

    while True:
        with _FAST_GUARD_LOCK:
            if not _FAST_GUARD_ACTIVE:
                break
            suppressed = _FAST_SUPPRESS_GUARD
            last_pos = _FAST_LAST_CURSOR

        if not suppressed:
            if user32:
                try:
                    if user32.GetAsyncKeyState(_VK_ESCAPE) & 0x8000:
                        _FAST_ABORT_REASON = "Esc key pressed by user"
                        _FAST_ABORT_EVENT.set()
                        logger.info("🛑 GUI automation aborted by user (Esc).")
                        break
                except Exception:
                    pass

            curr_pos = _get_cursor_pos_fast()
            if curr_pos is not None:
                if last_pos is None:
                    with _FAST_GUARD_LOCK:
                        _FAST_LAST_CURSOR = curr_pos
                else:
                    dx = curr_pos[0] - last_pos[0]
                    dy = curr_pos[1] - last_pos[1]
                    if (dx * dx + dy * dy) > (65 * 65):
                        _FAST_ABORT_REASON = "Mouse moved by user"
                        _FAST_ABORT_EVENT.set()
                        logger.info("🛑 GUI automation aborted by user (mouse override).")
                        break

        time.sleep(0.035)


def start_fast_gui_guard():
    global _FAST_GUARD_ACTIVE, _FAST_GUARD_THREAD, _FAST_ABORT_REASON, _FAST_SUPPRESS_GUARD, _FAST_LAST_CURSOR
    with _FAST_GUARD_LOCK:
        _FAST_ABORT_EVENT.clear()
        _FAST_ABORT_REASON = ""
        _FAST_SUPPRESS_GUARD = False
        _FAST_LAST_CURSOR = _get_cursor_pos_fast()
        _FAST_GUARD_ACTIVE = True
        if _FAST_GUARD_THREAD is None or not _FAST_GUARD_THREAD.is_alive():
            _FAST_GUARD_THREAD = threading.Thread(
                target=_fast_guard_monitor_loop,
                daemon=True,
                name="FastGuiGuard",
            )
            _FAST_GUARD_THREAD.start()


def stop_fast_gui_guard():
    global _FAST_GUARD_ACTIVE, _FAST_SUPPRESS_GUARD
    with _FAST_GUARD_LOCK:
        _FAST_GUARD_ACTIVE = False
        _FAST_SUPPRESS_GUARD = False


def is_fast_gui_aborted() -> bool:
    return _FAST_ABORT_EVENT.is_set()


def get_fast_gui_abort_reason() -> str:
    return _FAST_ABORT_REASON


start_gui_abort_guard = start_fast_gui_guard
stop_gui_abort_guard = stop_fast_gui_guard
is_gui_aborted = is_fast_gui_aborted
get_gui_abort_reason = get_fast_gui_abort_reason


@contextmanager
def _suppress_fast_guard():
    global _FAST_SUPPRESS_GUARD
    with _FAST_GUARD_LOCK:
        _FAST_SUPPRESS_GUARD = True
    try:
        yield
    finally:
        _sync_fast_guard_cursor()
        with _FAST_GUARD_LOCK:
            _FAST_SUPPRESS_GUARD = False


def get_open_windows_hint(limit: int = 6) -> str:
    try:
        windows = _list_visible_windows()
        names = []
        seen = set()
        for w in windows:
            hwnd = int(w.get("hwnd") or 0)
            if _is_jarvis_or_terminal_window(hwnd):
                continue
            title = str(w.get("title") or "").strip()[:48]
            proc = str(w.get("process") or "").strip()
            if not title:
                continue
            key = (title.lower(), proc.lower())
            if key in seen:
                continue
            seen.add(key)
            names.append(f'"{title}" ({proc})' if proc else f'"{title}"')
            if len(names) >= limit:
                break
        return ", ".join(names)
    except Exception:
        return ""


def capture_foreground_hwnd() -> int:
    if platform.system() != "Windows":
        return 0
    try:
        user32 = ctypes.windll.user32
        hwnd = int(user32.GetForegroundWindow() or 0)
        if not hwnd or not user32.IsWindow(wintypes.HWND(hwnd)):
            return 0
        if not user32.IsWindowVisible(wintypes.HWND(hwnd)) or _is_window_cloaked(hwnd):
            return 0
        if _is_jarvis_or_terminal_window(hwnd):
            return 0
        if _is_transient_shell_window(hwnd):
            return 0
        return hwnd
    except Exception:
        return 0


def get_last_prewarmed_hwnd(max_age_s: float = 90.0) -> int:
    with _FAST_LOCK:
        if _FAST_HOTKEY_TARGET_HWND and (time.monotonic() - _FAST_HOTKEY_TARGET_TS) <= max_age_s:
            return _FAST_HOTKEY_TARGET_HWND
    return 0


def clear_prewarmed_hwnd() -> None:
    global _FAST_HOTKEY_TARGET_HWND, _FAST_HOTKEY_TARGET_TS
    with _FAST_LOCK:
        _FAST_HOTKEY_TARGET_HWND = 0
        _FAST_HOTKEY_TARGET_TS = 0.0


def focus_hwnd_direct(hwnd: int) -> bool:
    if platform.system() != "Windows" or not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        h_win = wintypes.HWND(int(hwnd))
        if not user32.IsWindow(h_win) or not user32.IsWindowVisible(h_win):
            return False
        if int(user32.GetForegroundWindow() or 0) == int(hwnd):
            return True
        if user32.IsIconic(h_win):
            user32.ShowWindow(h_win, _SW_RESTORE)
        fg_hwnd = int(user32.GetForegroundWindow() or 0)
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(wintypes.HWND(fg_hwnd), None) if fg_hwnd else 0
        target_tid = user32.GetWindowThreadProcessId(h_win, None)
        attached_fg = False
        attached_target = False
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        if target_tid and target_tid != cur_tid and target_tid != fg_tid:
            attached_target = bool(user32.AttachThreadInput(cur_tid, target_tid, True))
        try:
            user32.BringWindowToTop(h_win)
            user32.SetForegroundWindow(h_win)
        finally:
            if attached_target:
                user32.AttachThreadInput(cur_tid, target_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
        return True
    except Exception:
        return False


def _get_hwnd_window_info(hwnd: int, screen_size=None) -> dict:
    if not hwnd or platform.system() != "Windows":
        return _get_foreground_window_info(screen_size)
    screen_w, screen_h = screen_size or _get_primary_screen_size()
    try:
        user32 = ctypes.windll.user32
        h_win = wintypes.HWND(int(hwnd))
        if not user32.IsWindow(h_win) or not user32.IsWindowVisible(h_win) or _is_window_cloaked(int(hwnd)):
            return _get_foreground_window_info(screen_size)
        title = _get_hwnd_title(int(hwnd)) or "Untitled"
        cls_name = _get_hwnd_class(int(hwnd))
        proc = _get_hwnd_process_name(int(hwnd))
        is_overlay = _is_jarvis_overlay_title(title)
        x1, y1, x2, y2 = _get_window_rect_win32(int(hwnd))
        w = max(0, x2 - x1)
        h = max(0, y2 - y1)
        cx = (x1 + x2) // 2
        cy = (y1 + y2) // 2
        on_primary = (0 <= cx < screen_w) and (0 <= cy < screen_h)
        is_maximized = bool(user32.IsZoomed(h_win))
        screen_area = max(1, screen_w * screen_h)
        win_area = w * h
        is_dialog = False
        if not is_overlay and cls_name not in _SHELL_DESKTOP_CLASSES and on_primary and not is_maximized:
            if cls_name == "#32770":
                is_dialog = True
            elif w >= 180 and h >= 100 and 0 < win_area <= int(0.55 * screen_area):
                is_dialog = True
        return {
            "hwnd": int(hwnd),
            "title": title,
            "process": proc,
            "class_name": cls_name,
            "rect": (x1, y1, x2, y2),
            "is_dialog": is_dialog,
            "is_maximized": is_maximized,
            "is_overlay": is_overlay,
            "on_primary": on_primary,
        }
    except Exception:
        return _get_foreground_window_info(screen_size)


def _ensure_target_app_focus():
    hotkey_hwnd = get_last_prewarmed_hwnd(max_age_s=90.0)
    if not hotkey_hwnd:
        return
    cur_fg = _get_foreground_window_info()
    cur_hwnd = int(cur_fg.get("hwnd") or 0)
    if cur_hwnd == hotkey_hwnd:
        return
    cur_cls = str(cur_fg.get("class_name") or "")
    should_restore = (
        not cur_hwnd
        or cur_fg.get("is_overlay")
        or cur_cls in _SHELL_DESKTOP_CLASSES
        or _is_transient_shell_window(cur_hwnd)
        or _is_jarvis_or_terminal_window(cur_hwnd)
    )
    if should_restore:
        with _suppress_fast_guard():
            if focus_hwnd_direct(hotkey_hwnd):
                time.sleep(0.05)


def _normalize_label(s):
    return " ".join(str(s or "").strip().lower().split())


def _verify_expected_text(eid, expected_text, elements_snapshot):
    el = elements_snapshot[eid - 1]
    actual = _normalize_label(el["text"])
    expected_lower = _normalize_label(expected_text)

    if not expected_lower:
        return None

    if expected_lower == actual:
        return None

    if len(expected_lower) <= 2:
        cleaned_tokens = (
            actual.replace("[", " ")
            .replace("]", " ")
            .replace("(", " ")
            .replace(")", " ")
            .replace(":", " ")
            .split()
        )
        if expected_lower in cleaned_tokens:
            return None
    else:
        if expected_lower in actual:
            return None
        if len(actual) >= 4 and len(actual) >= int(len(expected_lower) * 0.6) and actual in expected_lower:
            return None
        if difflib.SequenceMatcher(None, expected_lower, actual).ratio() >= 0.72:
            return None

    candidates = []
    for idx, e in enumerate(elements_snapshot, 1):
        e_text = _normalize_label(e["text"])
        if not e_text:
            continue
        if len(expected_lower) <= 2:
            tokens = e_text.replace("[", " ").replace("]", " ").replace("(", " ").replace(")", " ").split()
            is_match = (expected_lower == e_text) or (expected_lower in tokens)
        else:
            is_match = (
                expected_lower in e_text
                or e_text in expected_lower
                or difflib.SequenceMatcher(None, expected_lower, e_text).ratio() >= 0.65
            )
        if is_match:
            cx, cy = _element_center(e)
            candidates.append(f"#{idx} [{e.get('role', 'el')}] '{e['text'][:40]}' @({cx},{cy})")
            if len(candidates) >= 6:
                break

    hint = f" Close matches: {', '.join(candidates)}." if candidates else " No close matches found."

    return (
        f"Observation: Error -> element_id #{eid} actual text is '{el['text'][:50]}' "
        f"but you expected '{expected_text}'. CLICK REJECTED to prevent wrong action."
        f"{hint} Pick the correct element_id or call 'observe'."
    )


def _try_recover_element_by_label(expected_text: str, elements_snapshot: list):
    exp_norm = _normalize_label(expected_text)
    if len(exp_norm) < 2 or not elements_snapshot:
        return None

    scored = []
    for idx, el in enumerate(elements_snapshot, start=1):
        actual = _normalize_label(el.get("text", ""))
        if not actual:
            continue
        score = 0.0
        if exp_norm == actual:
            score = 1.0
        elif len(exp_norm) >= 4 and exp_norm in actual and (len(exp_norm) / float(len(actual))) >= 0.65:
            score = 0.91
        else:
            ratio = difflib.SequenceMatcher(None, exp_norm, actual).ratio()
            if ratio >= 0.86:
                score = ratio
        if score >= 0.86:
            scored.append((score, idx, el))

    if not scored:
        return None

    scored.sort(key=lambda item: item[0], reverse=True)
    best_score, best_idx, best_el = scored[0]
    if len(scored) == 1 or (best_score - scored[1][0]) >= 0.08:
        return best_idx, best_el
    return None


def _is_risky_label(label: str, role: str = "") -> bool:
    norm = _normalize_label(label)
    if not norm:
        return False
    if role and role.lower() in ("edit", "combobox", "document"):
        return False
    if _FAST_SAFETY_STRONG_RE.search(norm):
        return True
    if norm in _FAST_SAFETY_EXACT_BUTTONS:
        return True
    words = norm.split()
    if len(words) <= 3 and any(w in ("delete", "uninstall", "format", "pay", "buy", "send", "publish") for w in words):
        return True
    return False


def _find_element_at_point(x: int, y: int, elements_snapshot: list):
    best = None
    best_area = None
    for el in elements_snapshot:
        bx1, by1, bx2, by2 = el["bbox"]
        if bx1 <= x <= bx2 and by1 <= y <= by2:
            area = max(1, (bx2 - bx1) * (by2 - by1))
            if best_area is None or area < best_area:
                best_area = area
                best = el
    return best


def _check_safety_brake(gui_cmd: dict, elements_snapshot: list):
    if bool(gui_cmd.get("confirmed_risky", False)):
        return None

    def _inspect_step(step_dict: dict):
        act = str(step_dict.get("action") or "").strip()
        if act not in ("click_by_id", "double_click_by_id", "click", "left_click", "double_click"):
            return None
        eid = step_dict.get("element_id")
        exp = str(step_dict.get("expected_text") or "").strip()
        if eid is not None:
            try:
                eid_int = int(eid)
                if 1 <= eid_int <= len(elements_snapshot):
                    el = elements_snapshot[eid_int - 1]
                    if _is_risky_label(el.get("text", ""), el.get("role", "")):
                        return el.get("text", "")[:60]
            except (ValueError, TypeError):
                pass
        if exp and _is_risky_label(exp, "button"):
            return exp[:60]
        rx, ry = step_dict.get("x"), step_dict.get("y")
        if rx is not None and ry is not None and elements_snapshot:
            try:
                hit_el = _find_element_at_point(int(rx), int(ry), elements_snapshot)
                if hit_el and _is_risky_label(hit_el.get("text", ""), hit_el.get("role", "")):
                    return hit_el.get("text", "")[:60]
            except (ValueError, TypeError):
                pass
        return None

    if str(gui_cmd.get("action") or "").strip() == "sequence":
        for sub in gui_cmd.get("steps") or []:
            if isinstance(sub, dict):
                risky = _inspect_step(sub)
                if risky:
                    return risky
        return None

    return _inspect_step(gui_cmd)


def _emit_safety_brake_overlay(gui_cmd: dict, elements_snapshot: list, risky_label: str):
    def _find_target(step_dict: dict):
        eid = step_dict.get("element_id")
        if eid is not None:
            try:
                eid_int = int(eid)
                if 1 <= eid_int <= len(elements_snapshot):
                    el = elements_snapshot[eid_int - 1]
                    cx, cy = _element_center(el)
                    return cx, cy, el.get("bbox")
            except (ValueError, TypeError):
                pass
        rx, ry = step_dict.get("x"), step_dict.get("y")
        if rx is not None and ry is not None:
            try:
                ix, iy = int(rx), int(ry)
                hit_el = _find_element_at_point(ix, iy, elements_snapshot)
                return ix, iy, (hit_el.get("bbox") if hit_el else None)
            except (ValueError, TypeError):
                pass
        return None, None, None

    tx, ty, tbox = _find_target(gui_cmd)
    if tx is None and str(gui_cmd.get("action") or "").strip() == "sequence":
        for sub in gui_cmd.get("steps") or []:
            if isinstance(sub, dict):
                tx, ty, tbox = _find_target(sub)
                if tx is not None:
                    break

    if tx is not None or tbox is not None:
        cur_pos = _get_cursor_pos_fast()
        _emit_gui_overlay_effect(
            kind="safety_brake",
            x=tx,
            y=ty,
            from_x=cur_pos[0] if cur_pos else None,
            from_y=cur_pos[1] if cur_pos else None,
            bbox=tbox,
            label=f'Confirm "{risky_label[:24]}"?',
            accent="warning",
            duration_ms=3200,
            glide_ms=140,
        )


def _clipboard_read_safe():
    try:
        import pyperclip
        val = pyperclip.paste()
        return val if isinstance(val, str) else None
    except Exception:
        return None


def _clipboard_write_safe(text):
    try:
        import pyperclip
        pyperclip.copy(str(text))
        return True
    except Exception:
        return False


def _type_text_fast(text: str):
    if text.isascii() and "\n" not in text and len(text) <= 25:
        pyautogui.write(text, interval=0.01)
        return

    prev_clip = _clipboard_read_safe()
    if _clipboard_write_safe(text):
        time.sleep(0.03)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.06)
        if isinstance(prev_clip, str) and prev_clip != text:
            _clipboard_write_safe(prev_clip)
        return

    pyautogui.write(text, interval=0.015)


def _resolve_element_for_step(step_cmd: dict, elements_snapshot: list):
    eid = step_cmd.get("element_id")
    expected_text = str(step_cmd.get("expected_text") or "").strip()

    if eid is not None:
        try:
            eid_int = int(eid)
        except (ValueError, TypeError):
            eid_int = None

        if eid_int is not None and 1 <= eid_int <= len(elements_snapshot):
            verify_err = _verify_expected_text(eid_int, expected_text, elements_snapshot) if expected_text else None
            if verify_err is None:
                return eid_int, elements_snapshot[eid_int - 1], None
            if expected_text:
                recovered = _try_recover_element_by_label(expected_text, elements_snapshot)
                if recovered:
                    rec_idx, rec_el = recovered
                    logger.info(
                        f"GUI auto-recovered #{eid_int} -> #{rec_idx} '{rec_el['text'][:40]}'"
                    )
                    return rec_idx, rec_el, None
                return None, None, verify_err
        elif expected_text:
            recovered = _try_recover_element_by_label(expected_text, elements_snapshot)
            if recovered:
                rec_idx, rec_el = recovered
                logger.info(
                    f"GUI auto-recovered out-of-range #{eid} -> #{rec_idx} '{rec_el['text'][:40]}'"
                )
                return rec_idx, rec_el, None
            return None, None, (
                f"Observation: Error -> element_id {eid} out of range "
                f"(valid: 1-{len(elements_snapshot)}). Call 'observe' first."
            )
        else:
            return None, None, (
                f"Observation: Error -> element_id {eid} out of range "
                f"(valid: 1-{len(elements_snapshot)}). Call 'observe' first."
            )

    if expected_text:
        recovered = _try_recover_element_by_label(expected_text, elements_snapshot)
        if recovered:
            return recovered[0], recovered[1], None
        return None, None, f"Observation: Error -> No matching element for '{expected_text}'."

    return None, None, "Observation: Error -> 'element_id' is required."


def _clamp_screen_point(x_val, y_val):
    sw, sh = _get_primary_screen_size()
    ix = max(1, min(sw - 2, int(x_val)))
    iy = max(1, min(sh - 2, int(y_val)))
    return ix, iy


def _compute_glide_ms(from_pos, tx: int, ty: int, is_fast: bool) -> int:
    if from_pos is None:
        return 65 if is_fast else 85
    dist = math.hypot(tx - from_pos[0], ty - from_pos[1])
    if dist < 24.0:
        return 30
    base = 85.0 if is_fast else 105.0
    extra = min(55.0, dist * 0.06)
    return int(round(base + extra))


def _glide_cursor_smooth(from_pos, tx: int, ty: int, glide_ms: int):
    if glide_ms <= 30 or from_pos is None or platform.system() != "Windows":
        pyautogui.moveTo(tx, ty, duration=max(0.01, glide_ms * 0.001))
        return

    x0, y0 = float(from_pos[0]), float(from_pos[1])
    x1, y1 = float(tx), float(ty)
    dx, dy = x1 - x0, y1 - y0
    dist = math.hypot(dx, dy)
    if dist < 16.0:
        ctypes.windll.user32.SetCursorPos(int(tx), int(ty))
        return

    nx, ny = -dy / dist, dx / dist
    if ny > 0.0:
        nx, ny = -nx, -ny
    arc = min(22.0, dist * 0.055)
    cx = (x0 + x1) * 0.5 + nx * arc
    cy = (y0 + y1) * 0.5 + ny * arc

    user32 = ctypes.windll.user32
    dur_s = glide_ms * 0.001
    t_start = time.perf_counter()
    while True:
        elapsed = time.perf_counter() - t_start
        t = min(1.0, elapsed / dur_s)
        u = 1.0 - ((1.0 - t) ** 4)
        inv = 1.0 - u
        px = int(round(inv * inv * x0 + 2.0 * inv * u * cx + u * u * x1))
        py = int(round(inv * inv * y0 + 2.0 * inv * u * cy + u * u * y1))
        user32.SetCursorPos(px, py)
        if t >= 1.0:
            break
        time.sleep(0.008)


def _execute_gui_primitive(step_cmd: dict, elements_snapshot: list, mode: str = "agentic"):
    if is_fast_gui_aborted():
        return False, f"Aborted: {get_fast_gui_abort_reason()}", None

    is_fast = (mode == "fast")
    accent = "gui" if is_fast else "agentic_gui"
    owner = "fast" if is_fast else "agentic"
    move_dur = _FAST_MOVE_DURATION if is_fast else _DEFAULT_MOVE_DURATION
    action = str(step_cmd.get("action") or "").strip()

    if action in ("click_by_id", "double_click_by_id", "right_click_by_id"):
        resolved_idx, resolved_el, err = _resolve_element_for_step(step_cmd, elements_snapshot)
        if err:
            cur_pos = _get_cursor_pos_fast()
            _emit_gui_overlay_effect(
                kind="error",
                x=cur_pos[0] if cur_pos else None,
                y=cur_pos[1] if cur_pos else None,
                accent="error",
                duration_ms=400,
            )
            return False, err, None

        x, y = _clamp_screen_point(*_element_center(resolved_el))
        cur_pos = _get_cursor_pos_fast()
        glide_ms = _compute_glide_ms(cur_pos, x, y, is_fast)
        kind_map = {
            "click_by_id": "click",
            "double_click_by_id": "double_click",
            "right_click_by_id": "right_click",
        }
        logger.info(f"{action} -> #{resolved_idx} '{resolved_el['text'][:45]}' @({x},{y})")
        _emit_gui_overlay_effect(
            kind=kind_map[action],
            x=x,
            y=y,
            from_x=cur_pos[0] if cur_pos else None,
            from_y=cur_pos[1] if cur_pos else None,
            bbox=resolved_el.get("bbox"),
            label="",
            accent=accent,
            duration_ms=440 if action == "double_click_by_id" else 380,
            glide_ms=glide_ms,
        )
        with _suppress_fast_guard(), _dodge_overlays_for_points([(x, y)]):
            _glide_cursor_smooth(cur_pos, x, y, glide_ms)
            if action == "click_by_id":
                pyautogui.click()
            elif action == "double_click_by_id":
                pyautogui.doubleClick()
            elif action == "right_click_by_id":
                pyautogui.rightClick()
        return True, f"Performed {action} on #{resolved_idx} '{resolved_el['text'][:45]}' @({x},{y}).", (x, y)

    if action in ("click", "left_click", "right_click", "double_click", "hover"):
        raw_x = step_cmd.get("x")
        raw_y = step_cmd.get("y")
        target_bbox = None
        label_text = ""

        if (raw_x is None or raw_y is None) and step_cmd.get("element_id") is not None:
            resolved_idx, resolved_el, err = _resolve_element_for_step(step_cmd, elements_snapshot)
            if err:
                cur_pos = _get_cursor_pos_fast()
                _emit_gui_overlay_effect(
                    kind="error",
                    x=cur_pos[0] if cur_pos else None,
                    y=cur_pos[1] if cur_pos else None,
                    accent="error",
                    duration_ms=400,
                )
                return False, err, None
            raw_x, raw_y = _element_center(resolved_el)
            target_bbox = resolved_el.get("bbox")

        if raw_x is None or raw_y is None:
            return False, (
                f"Observation: Error -> action='{action}' requires either 'element_id' "
                f"OR both 'x' and 'y' as integers."
            ), None

        try:
            x, y = _clamp_screen_point(raw_x, raw_y)
        except (ValueError, TypeError):
            return False, "Observation: Error -> 'x' and 'y' must be valid integers.", None

        cur_pos = _get_cursor_pos_fast()
        glide_ms = _compute_glide_ms(cur_pos, x, y, is_fast)
        kind_map = {
            "click": "click",
            "left_click": "click",
            "double_click": "double_click",
            "right_click": "right_click",
            "hover": "hover",
        }
        logger.info(f"Executing {action} @({x},{y})")
        _emit_gui_overlay_effect(
            kind=kind_map[action],
            x=x,
            y=y,
            from_x=cur_pos[0] if cur_pos else None,
            from_y=cur_pos[1] if cur_pos else None,
            bbox=target_bbox,
            label=label_text,
            accent=accent,
            duration_ms=540 if action == "double_click" else 480,
            glide_ms=glide_ms,
        )
        with _suppress_fast_guard(), _dodge_overlays_for_points([(x, y)]):
            _glide_cursor_smooth(cur_pos, x, y, glide_ms)
            if action in ("click", "left_click"):
                pyautogui.click()
            elif action == "right_click":
                pyautogui.rightClick()
            elif action == "double_click":
                pyautogui.doubleClick()
        return True, f"Performed {action} @({x},{y}).", (x, y)

    if action == "type":
        text = str(step_cmd.get("text", "") or "")
        if not text:
            return False, "Observation: Error -> 'type' action requires a non-empty 'text' parameter.", None

        raw_x = step_cmd.get("x")
        raw_y = step_cmd.get("y")
        eid = step_cmd.get("element_id")
        clear_first = bool(step_cmd.get("clear_first", False))
        press_enter = bool(step_cmd.get("press_enter", False))
        target_xy = None
        target_bbox = None

        if (raw_x is None or raw_y is None) and eid is not None:
            _, resolved_el, err = _resolve_element_for_step(step_cmd, elements_snapshot)
            if err:
                cur_pos = _get_cursor_pos_fast()
                _emit_gui_overlay_effect(
                    kind="error",
                    x=cur_pos[0] if cur_pos else None,
                    y=cur_pos[1] if cur_pos else None,
                    accent="error",
                    duration_ms=400,
                )
                return False, err, None
            raw_x, raw_y = _element_center(resolved_el)
            target_bbox = resolved_el.get("bbox")

        cur_pos = _get_cursor_pos_fast()
        with _suppress_fast_guard():
            if raw_x is not None and raw_y is not None:
                try:
                    x, y = _clamp_screen_point(raw_x, raw_y)
                except (ValueError, TypeError):
                    return False, "Observation: Error -> 'x' and 'y' must be valid integers.", None
                target_xy = (x, y)
                glide_ms = _compute_glide_ms(cur_pos, x, y, is_fast)
                _emit_gui_overlay_effect(
                    kind="type",
                    x=x,
                    y=y,
                    from_x=cur_pos[0] if cur_pos else None,
                    from_y=cur_pos[1] if cur_pos else None,
                    bbox=target_bbox,
                    label="",
                    accent=accent,
                    duration_ms=620,
                    glide_ms=glide_ms,
                )
                with _dodge_overlays_for_points([(x, y)]):
                    _glide_cursor_smooth(cur_pos, x, y, glide_ms)
                    pyautogui.click()
                time.sleep(0.05 if is_fast else 0.08)
            elif cur_pos is not None:
                _emit_gui_overlay_effect(
                    kind="type",
                    x=cur_pos[0],
                    y=cur_pos[1],
                    label="",
                    accent=accent,
                    duration_ms=520,
                )

            if clear_first:
                pyautogui.hotkey("ctrl", "a")
                time.sleep(0.02 if is_fast else 0.04)
                pyautogui.press("backspace")
                time.sleep(0.02 if is_fast else 0.04)

            _type_text_fast(text)

            if press_enter:
                time.sleep(0.03 if is_fast else 0.05)
                pyautogui.press("enter")

        enter_note = " + Enter" if press_enter else ""
        return True, f"Typed {len(text)} chars{enter_note}.", target_xy

    if action == "press_key":
        raw_key = str(step_cmd.get("key") or "").strip().lower()
        key = _KEY_ALIASES.get(raw_key, raw_key)
        if not key:
            return False, "Observation: Error -> 'press_key' requires a 'key' parameter.", None
        logger.info(f"Pressing key: {key}")
        _emit_gui_overlay_effect(
            kind="press_key",
            keys=[key],
            accent=accent,
            duration_ms=540,
        )
        with _suppress_fast_guard():
            pyautogui.press(key)
        return True, f"Pressed key '{key}'.", None

    if action == "hotkey":
        raw_keys = step_cmd.get("keys")
        if isinstance(raw_keys, str):
            raw_list = [k.strip() for k in re.split(r"[\s+,]+", raw_keys) if k.strip()]
        elif isinstance(raw_keys, list):
            raw_list = [str(k).strip() for k in raw_keys if str(k or "").strip()]
        else:
            raw_list = []
        clean_keys = [_KEY_ALIASES.get(k.lower(), k.lower()) for k in raw_list]
        if not clean_keys:
            return False, "Observation: Error -> 'hotkey' requires non-empty 'keys' array.", None
        logger.info(f"Pressing hotkey: {clean_keys}")
        _emit_gui_overlay_effect(
            kind="hotkey",
            keys=clean_keys,
            accent=accent,
            duration_ms=600,
        )
        with _suppress_fast_guard():
            pyautogui.hotkey(*clean_keys)
        return True, f"Pressed hotkey {clean_keys}.", None

    if action == "wait":
        try:
            max_cap = 4.0 if is_fast else 15.0
            wait_sec = max(0.1, min(float(step_cmd.get("wait_seconds") or step_cmd.get("seconds") or 0.8), max_cap))
        except (ValueError, TypeError):
            wait_sec = 0.8
        end_ts = time.perf_counter() + wait_sec
        while time.perf_counter() < end_ts:
            if is_fast_gui_aborted():
                return False, f"Aborted: {get_fast_gui_abort_reason()}", None
            time.sleep(min(0.05, max(0.01, end_ts - time.perf_counter())))
        return True, f"Waited {wait_sec:.2f}s.", None

    if action == "focus_window":
        title = str(step_cmd.get("window_title") or step_cmd.get("text") or "").strip()
        maximize = bool(step_cmd.get("maximize", False))
        move_to_primary = bool(step_cmd.get("move_to_primary", True))
        with _suppress_fast_guard():
            ok, msg, _ = _focus_window_by_query(title, maximize=maximize, move_to_primary=move_to_primary)
        if ok:
            _refresh_active_aura_if_owned(owner=owner, scope=str(step_cmd.get("scope") or "auto"))
        return ok, msg, None

    if action in ("scroll_down", "scroll_up"):
        try:
            raw_amt = max(100, min(abs(int(step_cmd.get("scroll_amount") or 500)), 2500))
        except (ValueError, TypeError):
            raw_amt = 500
        amount = -raw_amt if action == "scroll_down" else raw_amt

        raw_x = step_cmd.get("x")
        raw_y = step_cmd.get("y")
        eid = step_cmd.get("element_id")
        if (raw_x is None or raw_y is None) and eid is not None:
            try:
                eid_int = int(eid)
                if 1 <= eid_int <= len(elements_snapshot):
                    raw_x, raw_y = _element_center(elements_snapshot[eid_int - 1])
            except (ValueError, TypeError):
                pass

        scroll_pts = []
        vis_x, vis_y = None, None
        if raw_x is not None and raw_y is not None:
            try:
                vis_x, vis_y = _clamp_screen_point(raw_x, raw_y)
                scroll_pts = [(vis_x, vis_y)]
            except (ValueError, TypeError):
                pass
        if vis_x is None or vis_y is None:
            cur_pos = _get_cursor_pos_fast()
            if cur_pos:
                vis_x, vis_y = cur_pos

        _emit_gui_overlay_effect(
            kind=action,
            x=vis_x,
            y=vis_y,
            direction="up" if action == "scroll_up" else "down",
            accent=accent,
            duration_ms=460,
        )
        with _suppress_fast_guard(), _dodge_overlays_for_points(scroll_pts):
            if scroll_pts:
                pyautogui.moveTo(scroll_pts[0][0], scroll_pts[0][1], duration=move_dur)
            pyautogui.scroll(amount)
        return True, f"Scrolled {action} ({raw_amt}).", None

    if action == "drag_and_drop":
        sx = step_cmd.get("start_x")
        sy = step_cmd.get("start_y")
        ex = step_cmd.get("end_x")
        ey = step_cmd.get("end_y")
        if None in (sx, sy, ex, ey):
            return False, "Observation: Error -> drag_and_drop requires start_x, start_y, end_x, end_y.", None
        try:
            sx, sy = _clamp_screen_point(sx, sy)
            ex, ey = _clamp_screen_point(ex, ey)
        except (ValueError, TypeError):
            return False, "Observation: Error -> Coordinates must be valid integers.", None

        drag_ms = 240 if is_fast else 320
        cur_pos = _get_cursor_pos_fast()
        with _suppress_fast_guard(), _dodge_overlays_for_points([(sx, sy), (ex, ey)]):
            _glide_cursor_smooth(cur_pos, sx, sy, _compute_glide_ms(cur_pos, sx, sy, is_fast))
            _emit_gui_overlay_effect(
                kind="drag",
                from_x=sx,
                from_y=sy,
                end_x=ex,
                end_y=ey,
                label="",
                accent=accent,
                duration_ms=drag_ms + 320,
                glide_ms=drag_ms,
            )
            pyautogui.dragTo(ex, ey, duration=drag_ms * 0.001, button="left")
        return True, f"Dragged ({sx},{sy}) -> ({ex},{ey}).", (ex, ey)

    return False, f"Observation: Error -> Unsupported GUI action '{action}'.", None


def _is_browser_navigation_action(gui_cmd: dict, fg_info: dict) -> bool:
    proc = str((fg_info or {}).get("process") or "").strip().lower()
    if proc not in _BROWSER_PROCESSES:
        return False
    action = str(gui_cmd.get("action") or "").strip()
    if action == "type" and bool(gui_cmd.get("press_enter", False)):
        return True
    if action == "press_key" and str(gui_cmd.get("key") or "").strip().lower() in ("enter", "return"):
        return True
    if action == "sequence":
        for sub in gui_cmd.get("steps") or []:
            if not isinstance(sub, dict):
                continue
            sa = str(sub.get("action") or "").strip()
            if sa == "type" and bool(sub.get("press_enter", False)):
                return True
            if sa == "press_key" and str(sub.get("key") or "").strip().lower() in ("enter", "return"):
                return True
    return False


def _wait_for_screen_settle(before_img, target_xy=None, explicit_wait=0.0, max_wait=1.5, browser_nav=False):
    t_start = time.perf_counter()
    if explicit_wait > 0:
        budget = float(explicit_wait)
    else:
        budget = max(float(max_wait), 2.8) if browser_nav else float(max_wait)
    budget = max(0.25, min(budget, 15.0))
    initial_sleep = 0.20 if browser_nav else (0.12 if budget >= 0.25 else budget * 0.5)
    time.sleep(initial_sleep)

    if is_fast_gui_aborted():
        return _capture_rgb(hide_canvas=True), False

    prev_img = _capture_rgb(hide_canvas=False)
    changed = _has_screen_changed(before_img, prev_img, target_xy)
    stable_count = 0
    required_stable = 3 if browser_nav else 2
    min_nav_elapsed = 0.70 if browser_nav else 0.0

    while (time.perf_counter() - t_start) < budget:
        if is_fast_gui_aborted():
            break
        time.sleep(0.14 if browser_nav else 0.12)
        curr_img = _capture_rgb(hide_canvas=False)
        if curr_img is None:
            continue

        if not changed and _has_screen_changed(before_img, curr_img, target_xy):
            changed = True
            stable_count = 0
        elif changed:
            if not _has_screen_changed(prev_img, curr_img):
                stable_count += 1
                min_settle_elapsed = max(
                    min_nav_elapsed,
                    min(0.5, explicit_wait * 0.4) if explicit_wait > 0 else 0.0,
                )
                if stable_count >= required_stable and (time.perf_counter() - t_start) >= min_settle_elapsed:
                    prev_img = curr_img
                    break
            else:
                stable_count = 0
        else:
            no_change_limit = 1.10 if browser_nav else 0.85
            if explicit_wait <= 0 and (time.perf_counter() - t_start) >= no_change_limit:
                prev_img = curr_img
                break

        prev_img = curr_img

    if _find_canvas_hwnd_needing_hide():
        clean_final = _capture_rgb(hide_canvas=True)
        if clean_final is not None:
            prev_img = clean_final

    return prev_img, changed


def _build_grounded_response(prefix_summary="", pre_captured_img=None, use_cache=True, scope="auto", ocr_mode="auto", emit_scan=False):
    global _LAST_ELEMENTS, _LAST_ELEMENTS_HWND, _LAST_SCREEN_HASH, _LAST_WINDOW_KEY, _LAST_IMAGE_B64

    t_start = time.perf_counter()
    ocr_req = str(ocr_mode or "auto").strip().lower()
    if ocr_req not in ("auto", "on", "off"):
        ocr_req = "auto"

    screenshot = pre_captured_img if pre_captured_img is not None else _capture_rgb()
    if screenshot is None:
        return "Observation: Error -> Could not capture screen."

    screen_size = screenshot.size
    fg_info = _get_foreground_window_info(screen_size)
    fg_hwnd = int(fg_info.get("hwnd") or 0)

    if str(scope or "auto").strip().lower() != "full" and (
        not fg_hwnd or fg_info.get("is_overlay") or _is_jarvis_or_terminal_window(fg_hwnd)
    ):
        open_windows_hint = get_open_windows_hint(limit=8)
        prefix_block = f"{prefix_summary.strip()}\n" if prefix_summary else ""
        with _CACHE_LOCK:
            _LAST_ELEMENTS = []
            _LAST_ELEMENTS_HWND = 0
            _LAST_SCREEN_HASH = None
            _LAST_WINDOW_KEY = None
            _LAST_IMAGE_B64 = None
        return (
            f"Observation: {prefix_block}"
            f"Active Window: None (Jarvis console/overlay is focused) | Screen: {screen_size[0]}x{screen_size[1]}\n"
            f"Open Desktop Windows: {open_windows_hint or '(none detected)'}\n"
            f"Call 'focus_window' on the target app, launch it with 'system_controller', "
            f"or pass scope='full' if you need desktop/taskbar icons."
        )

    scope_label, crop_rect, include_taskbar = _resolve_capture_scope(scope, fg_info, screen_size)
    _refresh_active_aura_if_owned(owner="agentic", scope=scope, fg_info=fg_info, screen_size=screen_size)

    curr_hash = _compute_screen_hash(screenshot)
    win_key = (
        fg_hwnd,
        fg_info.get("title", ""),
        fg_info.get("is_dialog", False),
        scope_label,
        crop_rect,
        ocr_req,
    )
    vision_on = is_gui_vision_enabled()

    elements = None
    img_b64 = None
    ocr_used = False

    if use_cache:
        with _CACHE_LOCK:
            if (
                curr_hash == _LAST_SCREEN_HASH
                and win_key == _LAST_WINDOW_KEY
                and _LAST_ELEMENTS
            ):
                elements = list(_LAST_ELEMENTS)
                ocr_used = any(e.get("source") == "ocr" for e in elements)
                if vision_on and _LAST_IMAGE_B64:
                    img_b64 = _LAST_IMAGE_B64
                logger.info(f"Screen unchanged - reusing {len(elements)} cached elements.")

    if elements is None:
        if emit_scan:
            _emit_gui_overlay_effect(
                kind="scan",
                bbox=crop_rect,
                label="Scanning Window" if crop_rect else "Scanning Screen",
                accent="agentic_gui",
                duration_ms=660,
            )

        proc_lower = str(fg_info.get("process") or "").strip().lower()
        is_browser = proc_lower in _BROWSER_PROCESSES
        uia_els = _detect_uia_elements(screen_size, crop_rect, include_taskbar, is_browser=is_browser)

        if (
            not uia_els
            and fg_hwnd
            and not fg_info.get("is_overlay")
            and fg_info.get("class_name") not in _SHELL_DESKTOP_CLASSES
        ):
            time.sleep(0.25)
            retry_img = _capture_rgb()
            if retry_img is not None:
                screenshot = retry_img
                screen_size = screenshot.size
                fg_info = _get_foreground_window_info(screen_size)
                fg_hwnd = int(fg_info.get("hwnd") or 0)
                scope_label, crop_rect, include_taskbar = _resolve_capture_scope(scope, fg_info, screen_size)
                curr_hash = _compute_screen_hash(screenshot)
                proc_lower = str(fg_info.get("process") or "").strip().lower()
                is_browser = proc_lower in _BROWSER_PROCESSES
                win_key = (
                    fg_hwnd,
                    fg_info.get("title", ""),
                    fg_info.get("is_dialog", False),
                    scope_label,
                    crop_rect,
                    ocr_req,
                )
            uia_els = _detect_uia_elements(screen_size, crop_rect, include_taskbar, is_browser=is_browser)

        main_uia_count = sum(
            1 for el in uia_els if _element_center(el)[1] > int(screen_size[1] * 0.14)
        )
        if ocr_req == "on":
            run_ocr = True
        elif ocr_req == "off":
            run_ocr = False
        else:
            run_ocr = (len(uia_els) < 4) or (not vision_on and is_browser and main_uia_count < 8)

        text_els = []
        if run_ocr:
            ocr_used = True
            ocr_crop = crop_rect
            if ocr_req == "auto" and is_browser and len(uia_els) >= 5:
                top_cut = int(screen_size[1] * 0.11)
                if ocr_crop is None:
                    ocr_crop = (0, top_cut, screen_size[0], screen_size[1])
                else:
                    cx1, cy1, cx2, cy2 = ocr_crop
                    ny1 = max(cy1, top_cut)
                    if (cy2 - ny1) >= 120:
                        ocr_crop = (cx1, ny1, cx2, cy2)
            unexcluded_overlay_rects = [
                ov["rect"] for ov in _find_jarvis_overlay_windows()
                if not ov["capture_excluded"] and not ov.get("click_through")
            ]
            text_els = _detect_text_elements(screenshot, ocr_crop, 1.0, unexcluded_overlay_rects)

        elements = _merge_elements(text_els, uia_els, screen_size, fg_info)
        elapsed_ms = int((time.perf_counter() - t_start) * 1000)

        logger.info(
            f"GUI Grounding ({'UIA+OCR' if ocr_used else 'UIA-only'} | {elapsed_ms}ms): "
            f"{len(uia_els)} UIA + {len(text_els)} OCR = {len(elements)} elements | "
            f"Window='{fg_info.get('title', '')[:40]}' scope={scope_label} dialog={fg_info.get('is_dialog', False)}"
        )

        if vision_on:
            img_b64 = _encode_marked_jpeg(screenshot, elements)

        with _CACHE_LOCK:
            _LAST_ELEMENTS = list(elements)
            _LAST_ELEMENTS_HWND = fg_hwnd
            _LAST_SCREEN_HASH = curr_hash
            _LAST_WINDOW_KEY = win_key
            _LAST_IMAGE_B64 = img_b64
    elif vision_on and not img_b64:
        img_b64 = _encode_marked_jpeg(screenshot, elements)
        with _CACHE_LOCK:
            _LAST_IMAGE_B64 = img_b64

    header = _format_window_header(fg_info, screen_size, scope_label=scope_label, ocr_used=ocr_used)
    listing = _format_elements_listing(elements)
    prefix_block = f"{prefix_summary.strip()}\n" if prefix_summary else ""

    if not vision_on:
        obs_text = (
            f"Observation: {prefix_block}{header}\n"
            f"Mode: TEXT_ONLY_GUI (no image attached — rely strictly on element IDs, states, zones, and keyboard shortcuts; if a needed label is missing, call observe with ocr='on' or zoom_region).\n"
            f"Detected Elements ({len(elements)}):\n{listing}"
        )
        return obs_text

    ocr_hint = "" if ocr_used else " If a visible target has no numbered box, use raw click(x,y), zoom_region, or observe(ocr='on')."
    obs_text = (
        f"Observation: {prefix_block}{header}\n"
        f"Detected Elements ({len(elements)} — updated screen attached; act directly without calling 'observe' again.{ocr_hint}):\n"
        f"{listing}"
    )

    return {
        "type": "image_payload",
        "data": [{"mime_type": "image/jpeg", "data": img_b64}],
        "observation": obs_text,
    }


def _resolve_zoom_box(gui_cmd, screen_size, fg_info):
    w, h = screen_size
    x1, y1, x2, y2 = gui_cmd.get("x1"), gui_cmd.get("y1"), gui_cmd.get("x2"), gui_cmd.get("y2")
    if None not in (x1, y1, x2, y2):
        try:
            bx1 = max(0, min(w - 20, int(x1)))
            by1 = max(0, min(h - 20, int(y1)))
            bx2 = max(bx1 + 20, min(w, int(x2)))
            by2 = max(by1 + 20, min(h, int(y2)))
            return (bx1, by1, bx2, by2)
        except (ValueError, TypeError):
            return None

    region = str(gui_cmd.get("region") or "").strip().lower()
    if region == "active_window" and fg_info and fg_info.get("on_primary") and not fg_info.get("is_overlay"):
        wx1, wy1, wx2, wy2 = fg_info["rect"]
        bx1 = max(0, min(w - 20, wx1))
        by1 = max(0, min(h - 20, wy1))
        bx2 = max(bx1 + 20, min(w, wx2))
        by2 = max(by1 + 20, min(h, wy2))
        return (bx1, by1, bx2, by2)

    presets = {
        "top_left": (0, 0, w // 2, h // 2),
        "top_right": (w // 2, 0, w, h // 2),
        "bottom_left": (0, h // 2, w // 2, h),
        "bottom_right": (w // 2, h // 2, w, h),
        "center": (w // 4, h // 4, (w * 3) // 4, (h * 3) // 4),
        "top": (0, 0, w, h // 2),
        "bottom": (0, h // 2, w, h),
        "left": (0, 0, w // 2, h),
        "right": (w // 2, 0, w, h),
    }
    return presets.get(region)


def _handle_zoom_region(gui_cmd):
    global _LAST_ELEMENTS, _LAST_ELEMENTS_HWND, _LAST_SCREEN_HASH, _LAST_WINDOW_KEY, _LAST_IMAGE_B64

    t_start = time.perf_counter()
    screenshot = _capture_rgb()
    if screenshot is None:
        return "Observation: Error -> Could not capture screen for zoom_region."

    screen_size = screenshot.size
    fg_info = _get_foreground_window_info(screen_size)
    box = _resolve_zoom_box(gui_cmd, screen_size, fg_info)
    if box is None:
        return (
            "Observation: Error -> zoom_region requires 'region' "
            "(top_left/top_right/bottom_left/bottom_right/center/top/bottom/left/right/active_window) "
            "or integer box coordinates x1, y1, x2, y2."
        )

    _emit_gui_overlay_effect(
        kind="scan",
        bbox=box,
        label="Zoom Scan",
        accent="agentic_gui",
        duration_ms=660,
    )

    proc_lower = str(fg_info.get("process") or "").strip().lower()
    is_browser = proc_lower in _BROWSER_PROCESSES
    unexcluded_overlay_rects = [
        ov["rect"] for ov in _find_jarvis_overlay_windows() if not ov["capture_excluded"]
    ]
    uia_els = _detect_uia_elements(screen_size, box, True, is_browser=is_browser)
    text_els = _detect_text_elements(screenshot, box, 2.0, unexcluded_overlay_rects)
    elements = _merge_elements(text_els, uia_els, screen_size, fg_info)
    elapsed_ms = int((time.perf_counter() - t_start) * 1000)

    logger.info(
        f"GUI Zoom ({elapsed_ms}ms): {len(uia_els)} UIA + {len(text_els)} OCR = {len(elements)} elements | box={box}"
    )

    with _CACHE_LOCK:
        _LAST_ELEMENTS = list(elements)
        _LAST_ELEMENTS_HWND = int(fg_info.get("hwnd") or 0)
        _LAST_SCREEN_HASH = None
        _LAST_WINDOW_KEY = None
        _LAST_IMAGE_B64 = None

    header = _format_window_header(fg_info, screen_size, scope_label="zoom", ocr_used=True, zoom_box=box)
    listing = _format_elements_listing(elements)

    if not is_gui_vision_enabled():
        return (
            f"Observation: Zoomed region {box} (coordinates mapped to full screen).\n"
            f"{header}\n"
            f"Mode: TEXT_ONLY_GUI.\n"
            f"Detected Elements ({len(elements)}):\n{listing}"
        )

    cropped = screenshot.crop(box)
    img_b64 = _encode_marked_jpeg(cropped, elements, crop_offset=(box[0], box[1]))
    return {
        "type": "image_payload",
        "data": [{"mime_type": "image/jpeg", "data": img_b64}],
        "observation": (
            f"Observation: Zoomed region {box} (element IDs and coordinates mapped to full screen).\n"
            f"{header}\n"
            f"Detected Elements ({len(elements)}):\n{listing}"
        ),
    }


def _cmd_uses_element_id(gui_cmd: dict) -> bool:
    if gui_cmd.get("element_id") is not None:
        return True
    if str(gui_cmd.get("action") or "").strip() == "sequence":
        for sub in gui_cmd.get("steps") or []:
            if isinstance(sub, dict) and sub.get("element_id") is not None:
                return True
    return False


def handle_gui_controller(gui_cmd: dict):
    try:
        if is_fast_gui_aborted():
            reason = get_fast_gui_abort_reason() or "User override"
            return (
                f"Observation: [USER_CANCELLED] [GUI_ABORTED] GUI stopped by user ({reason}). "
                f"Stop GUI actions and call 'complete_task' to acknowledge."
            )

        action = str(gui_cmd.get("action") or "").strip()
        scope = str(gui_cmd.get("scope") or "auto").strip().lower()
        ocr_mode = str(gui_cmd.get("ocr") or "auto").strip().lower()
        try:
            wait_time = float(gui_cmd.get("wait_after_action", 0.0) or 0.0)
        except (ValueError, TypeError):
            wait_time = 0.0
        auto_observe = bool(gui_cmd.get("auto_observe", True))

        if action == "observe":
            if scope != "full":
                _ensure_target_app_focus()
            return _build_grounded_response(
                use_cache=True,
                scope=scope,
                ocr_mode=ocr_mode,
                emit_scan=True,
            )

        if action == "list_windows":
            windows = _list_visible_windows()
            if not windows:
                return "Observation: No visible desktop windows detected."
            lines = []
            for idx, w in enumerate(windows[:30], 1):
                st = []
                if w["focused"]:
                    st.append("FOCUSED")
                if w["minimized"]:
                    st.append("MINIMIZED")
                if w["maximized"]:
                    st.append("MAXIMIZED")
                st.append(w["monitor"].upper())
                lines.append(f"{idx}. \"{w['title'][:75]}\" ({w['process']}) [{', '.join(st)}]")
            return "Observation: Open Desktop Windows:\n" + "\n".join(lines)

        if action == "focus_window":
            title = str(gui_cmd.get("window_title") or gui_cmd.get("text") or "").strip()
            maximize = bool(gui_cmd.get("maximize", False))
            move_to_primary = bool(gui_cmd.get("move_to_primary", True))
            before_img = _capture_rgb(hide_canvas=False)
            with _suppress_fast_guard():
                ok, msg, _ = _focus_window_by_query(title, maximize=maximize, move_to_primary=move_to_primary)
            if not ok:
                return f"Observation: Error -> {msg}"
            _invalidate_all_caches()
            _refresh_active_aura_if_owned(owner="agentic", scope=scope)
            after_img, _ = _wait_for_screen_settle(before_img, explicit_wait=wait_time, max_wait=0.9)
            if is_fast_gui_aborted():
                reason = get_fast_gui_abort_reason() or "User override"
                return f"Observation: [USER_CANCELLED] [GUI_ABORTED] GUI stopped by user ({reason}). Call 'complete_task' to acknowledge."
            if not auto_observe:
                return f"Observation: {msg}"
            return _build_grounded_response(
                prefix_summary=msg, pre_captured_img=after_img, use_cache=False, scope=scope, ocr_mode=ocr_mode
            )

        if action == "wait":
            try:
                wait_sec = float(gui_cmd.get("wait_seconds") or wait_time or 2.0)
            except (ValueError, TypeError):
                wait_sec = 2.0
            wait_sec = max(0.5, min(wait_sec, 15.0))
            until_change = bool(gui_cmd.get("until_change", True))
            before_img = _capture_rgb(hide_canvas=False)
            if until_change:
                after_img, changed = _wait_for_screen_settle(before_img, explicit_wait=wait_sec, max_wait=wait_sec)
                status = "Screen updated and settled." if changed else f"Waited {wait_sec:.1f}s (screen unchanged)."
            else:
                end_ts = time.perf_counter() + wait_sec
                while time.perf_counter() < end_ts:
                    if is_fast_gui_aborted():
                        break
                    time.sleep(min(0.08, max(0.01, end_ts - time.perf_counter())))
                after_img = _capture_rgb()
                status = f"Waited {wait_sec:.1f}s."
            if is_fast_gui_aborted():
                reason = get_fast_gui_abort_reason() or "User override"
                return f"Observation: [USER_CANCELLED] [GUI_ABORTED] GUI stopped by user ({reason}). Call 'complete_task' to acknowledge."
            _invalidate_all_caches()
            if not auto_observe:
                return f"Observation: {status}"
            return _build_grounded_response(
                prefix_summary=status, pre_captured_img=after_img, use_cache=False, scope=scope, ocr_mode=ocr_mode
            )

        if action == "zoom_region":
            if scope != "full":
                _ensure_target_app_focus()
            return _handle_zoom_region(gui_cmd)

        if scope != "full":
            _ensure_target_app_focus()

        with _CACHE_LOCK:
            elements_snapshot = list(_LAST_ELEMENTS)
            cached_hwnd = int(_LAST_ELEMENTS_HWND or 0)

        fg_before = _get_foreground_window_info()
        fg_hwnd = int(fg_before.get("hwnd") or 0)

        if (
            _cmd_uses_element_id(gui_cmd)
            and cached_hwnd
            and fg_hwnd
            and fg_hwnd != cached_hwnd
            and not fg_before.get("is_overlay")
            and not _is_jarvis_or_terminal_window(fg_hwnd)
            and fg_before.get("class_name") not in _SHELL_DESKTOP_CLASSES
        ):
            return (
                f"Observation: Error -> Active window changed to '{fg_before.get('title', 'Unknown')[:60]}' "
                f"since elements were grounded (previous element_ids are stale). Call 'observe' or 'focus_window' first."
            )

        risky_label = _check_safety_brake(gui_cmd, elements_snapshot)
        if risky_label:
            _emit_safety_brake_overlay(gui_cmd, elements_snapshot, risky_label)
            logger.warning(f"🛡️ Agentic GUI safety brake triggered on '{risky_label}'.")
            return (
                f"Observation: [SAFETY_BRAKE] Blocked risky click on '{risky_label}'. "
                f"This target looks destructive or high-stakes. Call 'ask_user' to get explicit user confirmation first; "
                f"only if the user approves, retry this exact gui_controller call with confirmed_risky=true."
            )

        if action == "sequence":
            steps = gui_cmd.get("steps")
            if not isinstance(steps, list) or not steps:
                return "Observation: Error -> 'sequence' requires a non-empty 'steps' array."
            if len(steps) > 6:
                return "Observation: Error -> 'sequence' supports at most 6 steps per call."

            browser_nav = _is_browser_navigation_action(gui_cmd, fg_before)
            before_img = _capture_rgb(hide_canvas=False)
            initial_hwnd = fg_hwnd
            completed_logs = []
            last_target_xy = None
            stop_note = ""

            for idx, sub in enumerate(steps, 1):
                if is_fast_gui_aborted():
                    reason = get_fast_gui_abort_reason() or "User override"
                    return (
                        f"Observation: [USER_CANCELLED] [GUI_ABORTED] GUI sequence stopped by user at step {idx} ({reason}). "
                        f"Call 'complete_task' to acknowledge."
                    )
                if not isinstance(sub, dict):
                    stop_note = f"Stopped at step {idx}: step must be an object."
                    break
                sub_action = str(sub.get("action") or "").strip()
                if sub_action in ("sequence", "observe", "zoom_region", "list_windows"):
                    stop_note = f"Stopped at step {idx}: '{sub_action}' is not allowed inside 'sequence'."
                    break

                if idx > 1 and sub.get("element_id") is not None:
                    curr_hwnd = _get_foreground_window_info().get("hwnd", 0)
                    if curr_hwnd != initial_hwnd:
                        stop_note = (
                            f"Stopped before step {idx} ({sub_action}) because foreground window changed "
                            f"(previous element_ids are now stale)."
                        )
                        break

                ok, msg, target_xy = _execute_gui_primitive(sub, elements_snapshot, mode="agentic")
                if not ok:
                    if is_fast_gui_aborted():
                        reason = get_fast_gui_abort_reason() or "User override"
                        return (
                            f"Observation: [USER_CANCELLED] [GUI_ABORTED] GUI sequence stopped by user ({reason}). "
                            f"Call 'complete_task' to acknowledge."
                        )
                    stop_note = f"Step {idx} failed -> {msg}"
                    break
                completed_logs.append(f"{idx}. {msg}")
                if target_xy is not None:
                    last_target_xy = target_xy

                try:
                    sub_wait = float(sub.get("wait_after_action", 0.0) or 0.0)
                except (ValueError, TypeError):
                    sub_wait = 0.0
                if idx < len(steps):
                    time.sleep(max(0.10, min(sub_wait, 3.0)) if sub_wait > 0 else 0.12)

            _invalidate_all_caches()
            after_img, changed = _wait_for_screen_settle(
                before_img,
                target_xy=last_target_xy,
                explicit_wait=wait_time,
                max_wait=1.8,
                browser_nav=browser_nav,
            )
            if is_fast_gui_aborted():
                reason = get_fast_gui_abort_reason() or "User override"
                return f"Observation: [USER_CANCELLED] [GUI_ABORTED] GUI stopped by user ({reason}). Call 'complete_task' to acknowledge."

            summary = f"Sequence executed ({len(completed_logs)}/{len(steps)} steps): " + " | ".join(completed_logs)
            if stop_note:
                summary += f" [STOPPED: {stop_note}]"
            if not changed and not stop_note:
                summary += " WARNING: Screen looks IDENTICAL after sequence."

            if not completed_logs and stop_note:
                return stop_note

            if not auto_observe:
                return f"Observation: {summary}"
            return _build_grounded_response(
                prefix_summary=summary, pre_captured_img=after_img, use_cache=False, scope=scope, ocr_mode=ocr_mode
            )

        if action in (
            "click_by_id", "double_click_by_id", "right_click_by_id",
            "click", "left_click", "right_click", "double_click", "hover",
            "type", "press_key", "hotkey", "scroll_down", "scroll_up", "drag_and_drop",
        ):
            browser_nav = _is_browser_navigation_action(gui_cmd, fg_before)
            before_img = _capture_rgb(hide_canvas=False)
            ok, msg, target_xy = _execute_gui_primitive(gui_cmd, elements_snapshot, mode="agentic")
            if not ok:
                if is_fast_gui_aborted():
                    reason = get_fast_gui_abort_reason() or "User override"
                    return f"Observation: [USER_CANCELLED] [GUI_ABORTED] GUI stopped by user ({reason}). Call 'complete_task' to acknowledge."
                return msg

            _invalidate_all_caches()

            if action == "hover":
                time.sleep(wait_time if wait_time > 0 else 0.28)
                after_img = _capture_rgb()
                if not auto_observe:
                    return f"Observation: {msg}"
                return _build_grounded_response(
                    prefix_summary=msg, pre_captured_img=after_img, use_cache=False, scope=scope, ocr_mode=ocr_mode
                )

            after_img, changed = _wait_for_screen_settle(
                before_img,
                target_xy=target_xy,
                explicit_wait=wait_time,
                max_wait=1.5,
                browser_nav=browser_nav,
            )
            if is_fast_gui_aborted():
                reason = get_fast_gui_abort_reason() or "User override"
                return f"Observation: [USER_CANCELLED] [GUI_ABORTED] GUI stopped by user ({reason}). Call 'complete_task' to acknowledge."

            warning = ""
            if not changed and action not in ("scroll_down", "scroll_up"):
                logger.warning(f"Action '{action}' produced no visible screen change.")
                warning = (
                    " WARNING: Screen looks IDENTICAL after this action. "
                    "Do NOT blindly repeat the same target — check if focus/window changed, "
                    "try a keyboard shortcut, or pick a different element."
                )

            full_summary = f"{msg}{warning}"
            if not auto_observe:
                return f"Observation: {full_summary}"
            return _build_grounded_response(
                prefix_summary=full_summary, pre_captured_img=after_img, use_cache=False, scope=scope, ocr_mode=ocr_mode
            )

        return f"Observation: Error -> Unknown GUI action '{action}' requested."

    except pyautogui.FailSafeException:
        logger.warning("PyAutoGUI FailSafe Triggered.")
        return (
            "Observation: [USER_CANCELLED] [GUI_ABORTED] Action aborted. Mouse pushed to corner "
            "triggering FailSafe. Call 'complete_task' to acknowledge."
        )
    except Exception as e:
        logger.error(f"Failed to process GUI action: {e}")
        return f"Observation: Error executing GUI action -> {e}"


def _build_fast_snapshot_sync(
    target_hwnd=None,
    pre_captured_img=None,
    scope="auto",
    ocr_mode="auto",
    encode_image=False,
    vision_available=None,
):
    global _FAST_SNAPSHOT, _FAST_ELEMENTS, _FAST_ELEMENTS_HWND

    t_start = time.perf_counter()
    ocr_req = str(ocr_mode or "auto").strip().lower()
    if ocr_req not in ("auto", "on", "off"):
        ocr_req = "auto"
    has_vision = bool(encode_image if vision_available is None else vision_available)

    screenshot = pre_captured_img if pre_captured_img is not None else _capture_rgb()
    if screenshot is None:
        return None

    screen_size = screenshot.size
    fg_info = _get_hwnd_window_info(target_hwnd, screen_size) if target_hwnd else _get_foreground_window_info(screen_size)
    fg_hwnd = int(fg_info.get("hwnd") or 0)

    if scope != "full" and (
        not fg_hwnd
        or fg_info.get("is_overlay")
        or _is_jarvis_or_terminal_window(fg_hwnd)
        or _is_transient_shell_window(fg_hwnd)
    ):
        open_windows_hint = get_open_windows_hint(limit=8)
        elapsed_ms = int((time.perf_counter() - t_start) * 1000)
        logger.info(f"⚡ Fast GUI Snapshot (no-app-focused | {elapsed_ms}ms) | open_windows={bool(open_windows_hint)}")
        snap = {
            "ts": time.monotonic(),
            "hwnd": 0,
            "fg_info": fg_info,
            "screen_size": screen_size,
            "scope_label": "none",
            "ocr_used": False,
            "no_target_app": True,
            "elements": [],
            "header": f"Active Window: None (Jarvis console/overlay is focused) | Screen: {screen_size[0]}x{screen_size[1]}",
            "listing": '(no target app focused — call gui(action="focus_window") using [OPEN_WINDOWS] or open the app via system_controller)',
            "open_windows_hint": open_windows_hint,
            "img": screenshot,
            "img_b64": None,
        }
        with _FAST_LOCK:
            _FAST_SNAPSHOT = snap
            _FAST_ELEMENTS = []
            _FAST_ELEMENTS_HWND = 0
        return snap

    scope_label, crop_rect, include_taskbar = _resolve_capture_scope(scope, fg_info, screen_size)
    proc_lower = str(fg_info.get("process") or "").strip().lower()
    is_browser = proc_lower in _BROWSER_PROCESSES
    uia_budget = _FAST_BROWSER_UIA_BUDGET_S if is_browser else _FAST_UIA_BUDGET_S

    uia_hard_timeout = 1.05 if is_browser else 0.90
    uia_els = _detect_uia_elements(
        screen_size,
        crop_rect,
        include_taskbar,
        is_browser=is_browser,
        time_budget_s=uia_budget,
        max_elements=_FAST_MAX_ELEMENTS,
        max_depth_override=10 if is_browser else 12,
        target_hwnd=fg_hwnd or target_hwnd,
        hard_timeout_s=uia_hard_timeout,
    )

    if len(uia_els) < 4 and ocr_req != "on" and (time.perf_counter() - t_start) < 0.75:
        time.sleep(0.16)
        retry_img = _capture_rgb()
        if retry_img is not None:
            screenshot = retry_img
            screen_size = screenshot.size
        fg_info = _get_hwnd_window_info(target_hwnd, screen_size) if target_hwnd else _get_foreground_window_info(screen_size)
        fg_hwnd = int(fg_info.get("hwnd") or 0)
        scope_label, crop_rect, include_taskbar = _resolve_capture_scope(scope, fg_info, screen_size)
        proc_lower = str(fg_info.get("process") or "").strip().lower()
        is_browser = proc_lower in _BROWSER_PROCESSES
        uia_els = _detect_uia_elements(
            screen_size,
            crop_rect,
            include_taskbar,
            is_browser=is_browser,
            time_budget_s=uia_budget,
            max_elements=_FAST_MAX_ELEMENTS,
            max_depth_override=10 if is_browser else 12,
            target_hwnd=fg_hwnd or target_hwnd,
            hard_timeout_s=0.80,
        )

    body_top_y = int(screen_size[1] * 0.14)
    body_uia_count = sum(1 for el in uia_els if _element_center(el)[1] > body_top_y)
    if ocr_req == "on":
        run_ocr = True
    elif ocr_req == "off":
        run_ocr = False
    elif has_vision:
        run_ocr = len(uia_els) < 4
    else:
        needs_browser_body_ocr = is_browser and (body_uia_count < 4) and (len(uia_els) < 12)
        needs_sparse_app_ocr = (len(uia_els) < 4) or (body_uia_count < 2 and len(uia_els) < 8)
        run_ocr = needs_browser_body_ocr or needs_sparse_app_ocr

    text_els = []
    ocr_used = False
    if run_ocr:
        ocr_used = True
        ocr_crop = crop_rect
        if ocr_req == "auto" and is_browser and len(uia_els) >= 4:
            top_cut = int(screen_size[1] * 0.11)
            if ocr_crop is None:
                ocr_crop = (0, top_cut, screen_size[0], screen_size[1])
            else:
                cx1, cy1, cx2, cy2 = ocr_crop
                ny1 = max(cy1, top_cut)
                if (cy2 - ny1) >= 120:
                    ocr_crop = (cx1, ny1, cx2, cy2)
        unexcluded_overlay_rects = [
            ov["rect"] for ov in _find_jarvis_overlay_windows() if not ov["capture_excluded"]
        ]
        text_els = _detect_text_elements(
            screenshot,
            ocr_crop,
            1.0,
            unexcluded_overlay_rects,
            max_width=_MAX_FAST_OCR_WIDTH,
        )

    elements = _merge_elements(text_els, uia_els, screen_size, fg_info)[:_FAST_MAX_ELEMENTS]
    header = _format_window_header(fg_info, screen_size, scope_label=scope_label, ocr_used=ocr_used)
    listing = _format_elements_listing(elements)
    img_b64 = _encode_fast_jpeg(screenshot, elements) if encode_image else None
    elapsed_ms = int((time.perf_counter() - t_start) * 1000)

    active_hwnd = fg_hwnd
    is_non_app_fg = (
        not active_hwnd
        or _is_jarvis_or_terminal_window(active_hwnd)
        or fg_info.get("class_name") in _SHELL_DESKTOP_CLASSES
        or len(elements) < 5
    )
    open_windows_hint = get_open_windows_hint(limit=6) if is_non_app_fg else ""

    logger.info(
        f"⚡ Fast GUI Snapshot ({'UIA+OCR' if ocr_used else 'UIA-fast'} | {elapsed_ms}ms): "
        f"{len(uia_els)} UIA + {len(text_els)} OCR = {len(elements)} elements | "
        f"Window='{fg_info.get('title', '')[:40]}'"
    )

    snap = {
        "ts": time.monotonic(),
        "hwnd": active_hwnd,
        "fg_info": fg_info,
        "screen_size": screen_size,
        "scope_label": scope_label,
        "crop_rect": crop_rect,
        "ocr_used": ocr_used,
        "no_target_app": False,
        "elements": elements,
        "header": header,
        "listing": listing,
        "open_windows_hint": open_windows_hint,
        "img": screenshot,
        "img_b64": img_b64,
    }

    with _FAST_LOCK:
        _FAST_SNAPSHOT = snap
        _FAST_ELEMENTS = list(elements)
        _FAST_ELEMENTS_HWND = active_hwnd

    return snap


def prewarm_fast_snapshot(target_hwnd=None, capture_frame_sync=False, async_run=True):
    global _FAST_PREWARM_RUNNING, _FAST_PREWARM_START, _FAST_HOTKEY_TARGET_HWND, _FAST_HOTKEY_TARGET_TS

    now = time.monotonic()
    with _FAST_LOCK:
        if target_hwnd:
            _FAST_HOTKEY_TARGET_HWND = int(target_hwnd)
            _FAST_HOTKEY_TARGET_TS = now
        if _FAST_PREWARM_RUNNING and (now - _FAST_PREWARM_START) < 1.5:
            return
        _FAST_PREWARM_RUNNING = True
        _FAST_PREWARM_START = now
        _FAST_PREWARM_DONE.clear()

    pre_img = _capture_rgb() if capture_frame_sync else None

    def _worker():
        global _FAST_PREWARM_RUNNING
        try:
            with _FAST_BUILD_LOCK:
                _build_fast_snapshot_sync(
                    target_hwnd=target_hwnd,
                    pre_captured_img=pre_img,
                    scope="auto",
                    ocr_mode="off",
                    encode_image=False,
                    vision_available=True,
                )
        except Exception as e:
            logger.debug(f"Fast snapshot prewarm failed: {e}")
        finally:
            with _FAST_LOCK:
                _FAST_PREWARM_RUNNING = False
                _FAST_PREWARM_DONE.set()

    if async_run:
        threading.Thread(target=_worker, daemon=True, name="FastGuiPrewarm").start()
    else:
        _worker()


def _try_reuse_cached_fast_snap(max_age_s: float, vision_available=None):
    with _FAST_LOCK:
        cand = _FAST_SNAPSHOT
    if cand is None:
        return None
    age = time.monotonic() - float(cand.get("ts", 0.0))
    if age > max_age_s:
        return None
    els_count = len(cand.get("elements") or [])
    if not cand.get("ocr_used"):
        if els_count < 4:
            return None
        if vision_available is False and els_count < 12:
            return None
    cur_fg = capture_foreground_hwnd()
    snap_hwnd = int(cand.get("hwnd") or 0)
    hotkey_hwnd = get_last_prewarmed_hwnd(max_age_s=90.0)
    same_window = (
        not cur_fg
        or cur_fg == snap_hwnd
        or (hotkey_hwnd and snap_hwnd == hotkey_hwnd)
    )
    if same_window and snap_hwnd and not _is_jarvis_or_terminal_window(snap_hwnd) and not _is_transient_shell_window(snap_hwnd):
        return cand
    return None


def get_fast_snapshot(
    max_age_s: float = 6.0,
    include_image: bool = False,
    force_refresh: bool = False,
    scope: str = "auto",
    ocr_mode: str = "auto",
    target_hwnd: int = 0,
    vision_available=None,
):
    if not force_refresh and not _FAST_PREWARM_DONE.is_set():
        _FAST_PREWARM_DONE.wait(timeout=2.20)

    snap = None
    if not force_refresh and scope == "auto" and ocr_mode == "auto":
        snap = _try_reuse_cached_fast_snap(max_age_s, vision_available=vision_available)

    if snap is None:
        with _FAST_BUILD_LOCK:
            if not force_refresh and scope == "auto" and ocr_mode == "auto":
                snap = _try_reuse_cached_fast_snap(max_age_s, vision_available=vision_available)
            if snap is None:
                hotkey_hwnd = get_last_prewarmed_hwnd(max_age_s=90.0)
                effective_hwnd = target_hwnd or capture_foreground_hwnd() or hotkey_hwnd or 0
                if effective_hwnd and not capture_foreground_hwnd():
                    with _suppress_fast_guard():
                        if focus_hwnd_direct(effective_hwnd):
                            time.sleep(0.05)
                snap = _build_fast_snapshot_sync(
                    target_hwnd=effective_hwnd or None,
                    scope=scope,
                    ocr_mode=ocr_mode,
                    encode_image=include_image,
                    vision_available=vision_available,
                )

    if snap is not None and include_image and not snap.get("img_b64") and snap.get("img") is not None:
        img_b64 = _encode_fast_jpeg(snap["img"], snap.get("elements") or [])
        snap["img_b64"] = img_b64

    return snap


def _wait_for_fast_settle(
    before_img,
    before_hwnd: int,
    before_title: str,
    target_xy=None,
    max_wait: float = 0.65,
    browser_nav: bool = False,
):
    budget = max(0.20, min(float(max_wait), 2.5))
    if browser_nav:
        budget = max(budget, 1.35)
    t_start = time.perf_counter()
    time.sleep(0.14 if browser_nav else 0.08)

    if is_fast_gui_aborted():
        return _capture_rgb(hide_canvas=True), False

    prev_img = _capture_rgb(hide_canvas=False)
    cur_fg = _get_foreground_window_info()
    hwnd_changed = bool(before_hwnd and cur_fg.get("hwnd") and cur_fg.get("hwnd") != before_hwnd)
    title_changed = bool(before_title and cur_fg.get("title") and cur_fg.get("title") != before_title)

    if hwnd_changed or title_changed:
        time.sleep(0.10)
        return _capture_rgb(hide_canvas=True) or prev_img, True

    changed = _has_screen_changed(before_img, prev_img, target_xy)
    stable_ticks = 0
    no_change_cutoff = 0.85 if browser_nav else 0.42

    while (time.perf_counter() - t_start) < budget:
        if is_fast_gui_aborted():
            break
        time.sleep(0.06)
        curr_img = _capture_rgb(hide_canvas=False)
        if curr_img is None:
            continue

        if not changed and _has_screen_changed(before_img, curr_img, target_xy):
            changed = True
            stable_ticks = 0
        elif changed:
            if not _has_screen_changed(prev_img, curr_img, target_xy):
                stable_ticks += 1
                if stable_ticks >= 1:
                    prev_img = curr_img
                    break
            else:
                stable_ticks = 0
        elif (time.perf_counter() - t_start) >= no_change_cutoff:
            prev_img = curr_img
            break

        prev_img = curr_img

    if _find_canvas_hwnd_needing_hide():
        clean_final = _capture_rgb(hide_canvas=True)
        if clean_final is not None:
            prev_img = clean_final

    return prev_img, changed


_FOCUS_SHIFT_HOTKEYS = (
    frozenset({"ctrl", "t"}),
    frozenset({"ctrl", "l"}),
    frozenset({"ctrl", "n"}),
    frozenset({"ctrl", "w"}),
    frozenset({"ctrl", "k"}),
    frozenset({"ctrl", "f"}),
    frozenset({"ctrl", "shift", "t"}),
    frozenset({"alt", "tab"}),
    frozenset({"alt", "d"}),
    frozenset({"win", "r"}),
)


def _sequence_step_settle_s(sub: dict, next_sub: dict = None, default_s: float = 0.04) -> float:
    try:
        explicit = float(sub.get("wait_after_action") or 0.0)
        if explicit > 0.0:
            return max(0.04, min(explicit, 3.0))
    except (ValueError, TypeError):
        pass

    act = str(sub.get("action") or "").strip()
    if act == "focus_window":
        return 0.20

    if act == "hotkey":
        raw_keys = sub.get("keys")
        if isinstance(raw_keys, str):
            k_list = [k.strip().lower() for k in re.split(r"[\s+,]+", raw_keys) if k.strip()]
        elif isinstance(raw_keys, list):
            k_list = [str(k).strip().lower() for k in raw_keys if str(k or "").strip()]
        else:
            k_list = []
        norm_set = frozenset(_KEY_ALIASES.get(k, k) for k in k_list)
        if norm_set in _FOCUS_SHIFT_HOTKEYS:
            return 0.18

    if act in ("click_by_id", "double_click_by_id", "click", "left_click", "double_click"):
        next_act = str((next_sub or {}).get("action") or "").strip()
        if next_act in ("type", "hotkey", "press_key"):
            return 0.08

    return default_s


def execute_fast_gui_action(gui_cmd: dict, allow_vision: bool = False) -> dict:
    def _resp(ok, status, summary, observation="", image_b64=None, elements_count=0, fg_title="", fg_process="", safety_label="", abort_reason=""):
        return {
            "ok": ok,
            "status": status,
            "summary": summary,
            "observation": observation or summary,
            "image_b64": image_b64,
            "elements_count": elements_count,
            "fg_title": fg_title,
            "fg_process": fg_process,
            "safety_label": safety_label,
            "abort_reason": abort_reason,
        }

    try:
        if is_fast_gui_aborted():
            reason = get_fast_gui_abort_reason() or "User override"
            return _resp(False, "aborted", f"Fast GUI stopped: {reason}", abort_reason=reason)

        action = str(gui_cmd.get("action") or "").strip()
        is_final = bool(gui_cmd.get("is_final", False))
        scope = str(gui_cmd.get("scope") or "auto").strip().lower()
        ocr_mode = str(gui_cmd.get("ocr") or "auto").strip().lower()
        logger.info(f"⚡ fast_gui args | action={action} | is_final={is_final} | cmd={str(gui_cmd)[:220]}")

        if action in ("re_observe", "observe"):
            _ensure_target_app_focus()
            fg_now = _get_foreground_window_info()
            _, scan_crop, _ = _resolve_capture_scope(scope, fg_now, _get_primary_screen_size())
            _emit_gui_overlay_effect(
                kind="scan",
                bbox=scan_crop,
                label="Quick Scan",
                accent="gui",
                duration_ms=560,
            )
            snap = get_fast_snapshot(
                max_age_s=0.0,
                include_image=allow_vision,
                force_refresh=True,
                scope=scope,
                ocr_mode=ocr_mode,
            )
            if not snap:
                return _resp(False, "error", "Could not capture screen.")
            _refresh_active_aura_if_owned(
                owner="fast",
                scope=scope,
                fg_info=snap.get("fg_info"),
                screen_size=snap.get("screen_size"),
            )
            obs = f"{snap['header']}\nDetected Elements ({len(snap['elements'])}):\n{snap['listing']}"
            return _resp(
                True,
                "observed",
                f"Observed {len(snap['elements'])} elements.",
                observation=obs,
                image_b64=snap.get("img_b64") if allow_vision else None,
                elements_count=len(snap["elements"]),
                fg_title=snap["fg_info"].get("title", ""),
                fg_process=snap["fg_info"].get("process", ""),
            )

        if action == "list_windows":
            windows = _list_visible_windows()
            if not windows:
                return _resp(True, "ok", "No visible desktop windows.")
            lines = []
            for idx, w in enumerate(windows[:20], 1):
                st = [s for s, flag in (("FOCUSED", w["focused"]), ("MINIMIZED", w["minimized"]), ("MAXIMIZED", w["maximized"])) if flag]
                lines.append(f"{idx}. \"{w['title'][:65]}\" ({w['process']}) [{', '.join(st) or 'NORMAL'}]")
            listing = "Open Desktop Windows:\n" + "\n".join(lines)
            return _resp(True, "ok", f"Listed {len(lines)} open windows.", observation=listing)

        if action == "focus_window":
            title = str(gui_cmd.get("window_title") or gui_cmd.get("text") or "").strip()
            maximize = bool(gui_cmd.get("maximize", False))
            move_to_primary = bool(gui_cmd.get("move_to_primary", True))
            before_img = _capture_rgb(hide_canvas=False)
            fg_before = _get_foreground_window_info()
            with _suppress_fast_guard():
                ok, msg, _ = _focus_window_by_query(title, maximize=maximize, move_to_primary=move_to_primary)
            if not ok:
                return _resp(False, "error", msg)
            _invalidate_all_caches()
            _refresh_active_aura_if_owned(owner="fast", scope=scope)
            if is_final:
                return _resp(True, "ok", msg)
            after_img, _ = _wait_for_fast_settle(
                before_img, fg_before.get("hwnd", 0), fg_before.get("title", ""), max_wait=0.55
            )
            snap = _build_fast_snapshot_sync(pre_captured_img=after_img, scope=scope, ocr_mode=ocr_mode, encode_image=allow_vision)
            if not snap:
                return _resp(True, "ok", msg)
            _refresh_active_aura_if_owned(
                owner="fast",
                scope=scope,
                fg_info=snap.get("fg_info"),
                screen_size=snap.get("screen_size"),
            )
            obs = f"{msg}\n{snap['header']}\nDetected Elements ({len(snap['elements'])}):\n{snap['listing']}"
            return _resp(
                True, "ok", msg, observation=obs,
                image_b64=snap.get("img_b64") if allow_vision else None,
                elements_count=len(snap["elements"]),
                fg_title=snap["fg_info"].get("title", ""),
                fg_process=snap["fg_info"].get("process", ""),
            )

        if action == "wait":
            try:
                wait_sec = max(0.3, min(float(gui_cmd.get("wait_seconds") or 1.0), 5.0))
            except (ValueError, TypeError):
                wait_sec = 1.0
            before_img = _capture_rgb(hide_canvas=False)
            fg_before = _get_foreground_window_info()
            after_img, changed = _wait_for_fast_settle(
                before_img, fg_before.get("hwnd", 0), fg_before.get("title", ""), max_wait=wait_sec
            )
            _invalidate_all_caches()
            msg = "Screen updated." if changed else f"Waited {wait_sec:.1f}s."
            if is_final:
                return _resp(True, "ok", msg)
            snap = _build_fast_snapshot_sync(pre_captured_img=after_img, scope=scope, ocr_mode=ocr_mode, encode_image=allow_vision)
            obs = f"{msg}\n{snap['header']}\nDetected Elements ({len(snap['elements'])}):\n{snap['listing']}" if snap else msg
            return _resp(
                True, "ok", msg, observation=obs,
                image_b64=(snap.get("img_b64") if (snap and allow_vision) else None),
                elements_count=len(snap["elements"]) if snap else 0,
            )

        _ensure_target_app_focus()

        with _FAST_LOCK:
            elements_snapshot = list(_FAST_ELEMENTS)
            cached_hwnd = int(_FAST_ELEMENTS_HWND or 0)

        fg_before = _get_foreground_window_info()
        fg_hwnd = int(fg_before.get("hwnd") or 0)

        if (
            _cmd_uses_element_id(gui_cmd)
            and cached_hwnd
            and fg_hwnd
            and fg_hwnd != cached_hwnd
            and not fg_before.get("is_overlay")
            and not _is_jarvis_or_terminal_window(fg_hwnd)
            and fg_before.get("class_name") not in _SHELL_DESKTOP_CLASSES
        ):
            return _resp(
                False,
                "error",
                f"Active window changed to '{fg_before.get('title', 'Unknown')[:60]}' "
                f"since elements were grounded (previous element_ids are stale). Call 're_observe' or 'focus_window' first.",
            )

        risky_label = _check_safety_brake(gui_cmd, elements_snapshot)
        if risky_label:
            _emit_safety_brake_overlay(gui_cmd, elements_snapshot, risky_label)
            msg = f"SAFETY_BRAKE: Target '{risky_label}' looks destructive or high-stakes. Ask user for confirmation before clicking."
            logger.warning(f"🛡️ Fast GUI safety brake triggered on '{risky_label}'.")
            return _resp(False, "safety_brake", msg, safety_label=risky_label)

        browser_nav = _is_browser_navigation_action(gui_cmd, fg_before)
        before_img = None if is_final else _capture_rgb(hide_canvas=False)

        if action == "sequence":
            steps = gui_cmd.get("steps")
            if not isinstance(steps, list) or not steps:
                return _resp(False, "error", "'sequence' requires a non-empty 'steps' array.")
            if len(steps) > 5:
                return _resp(False, "error", "'sequence' supports at most 5 steps in FastBrain.")

            initial_hwnd = fg_hwnd
            completed_logs = []
            last_target_xy = None
            stop_note = ""

            for idx, sub in enumerate(steps, 1):
                if is_fast_gui_aborted():
                    reason = get_fast_gui_abort_reason() or "User override"
                    return _resp(False, "aborted", f"Fast GUI stopped at step {idx}: {reason}", abort_reason=reason)
                if not isinstance(sub, dict):
                    stop_note = f"Step {idx} must be an object."
                    break
                sub_action = str(sub.get("action") or "").strip()
                if sub_action in ("sequence", "observe", "re_observe", "zoom_region", "list_windows"):
                    stop_note = f"Step {idx}: '{sub_action}' is not allowed inside 'sequence'."
                    break
                if idx > 1 and sub.get("element_id") is not None:
                    if _get_foreground_window_info().get("hwnd", 0) != initial_hwnd:
                        stop_note = f"Foreground window changed before step {idx}; element_ids became stale."
                        break
                ok, msg, target_xy = _execute_gui_primitive(sub, elements_snapshot, mode="fast")
                if not ok:
                    stop_note = f"Step {idx} failed -> {msg}"
                    break
                completed_logs.append(f"{idx}. {msg}")
                if target_xy is not None:
                    last_target_xy = target_xy
                if idx < len(steps):
                    next_step = steps[idx] if isinstance(steps[idx], dict) else None
                    time.sleep(_sequence_step_settle_s(sub, next_step, default_s=0.04))

            _invalidate_all_caches()

            if not completed_logs and stop_note:
                return _resp(False, "error", stop_note)

            summary = f"Sequence ({len(completed_logs)}/{len(steps)}): " + " | ".join(completed_logs)
            if stop_note:
                summary += f" [STOPPED: {stop_note}]"

            if is_final and not stop_note:
                return _resp(True, "ok", summary)

            after_img, changed = _wait_for_fast_settle(
                before_img, fg_before.get("hwnd", 0), fg_before.get("title", ""),
                target_xy=last_target_xy, max_wait=0.75, browser_nav=browser_nav,
            )
            if is_fast_gui_aborted():
                reason = get_fast_gui_abort_reason() or "User override"
                return _resp(False, "aborted", f"Fast GUI stopped: {reason}", abort_reason=reason)

            snap = _build_fast_snapshot_sync(
                pre_captured_img=after_img, scope=scope, ocr_mode=ocr_mode,
                encode_image=allow_vision,
            )
            if snap:
                _refresh_active_aura_if_owned(
                    owner="fast",
                    scope=scope,
                    fg_info=snap.get("fg_info"),
                    screen_size=snap.get("screen_size"),
                )
            if not changed and not stop_note:
                summary += " (No visible screen change detected.)"
            obs = f"{summary}\n{snap['header']}\nDetected Elements ({len(snap['elements'])}):\n{snap['listing']}" if snap else summary
            return _resp(
                not bool(stop_note), "ok" if not stop_note else "error", summary,
                observation=obs,
                image_b64=(snap.get("img_b64") if (snap and allow_vision) else None),
                elements_count=len(snap["elements"]) if snap else 0,
                fg_title=snap["fg_info"].get("title", "") if snap else "",
                fg_process=snap["fg_info"].get("process", "") if snap else "",
            )

        ok, msg, target_xy = _execute_gui_primitive(gui_cmd, elements_snapshot, mode="fast")
        if not ok:
            if is_fast_gui_aborted():
                reason = get_fast_gui_abort_reason() or "User override"
                return _resp(False, "aborted", f"Fast GUI stopped: {reason}", abort_reason=reason)
            return _resp(False, "error", msg)

        _invalidate_all_caches()

        if is_final:
            return _resp(
                True, "ok", msg,
                fg_title=fg_before.get("title", ""),
                fg_process=fg_before.get("process", ""),
            )

        after_img, changed = _wait_for_fast_settle(
            before_img, fg_before.get("hwnd", 0), fg_before.get("title", ""),
            target_xy=target_xy, max_wait=0.65, browser_nav=browser_nav,
        )
        if is_fast_gui_aborted():
            reason = get_fast_gui_abort_reason() or "User override"
            return _resp(False, "aborted", f"Fast GUI stopped: {reason}", abort_reason=reason)

        snap = _build_fast_snapshot_sync(
            pre_captured_img=after_img, scope=scope, ocr_mode=ocr_mode,
            encode_image=allow_vision,
        )
        if snap:
            _refresh_active_aura_if_owned(
                owner="fast",
                scope=scope,
                fg_info=snap.get("fg_info"),
                screen_size=snap.get("screen_size"),
            )
        summary = msg if (changed or action in ("scroll_down", "scroll_up")) else f"{msg} (Screen looked unchanged.)"
        obs = f"{summary}\n{snap['header']}\nDetected Elements ({len(snap['elements'])}):\n{snap['listing']}" if snap else summary
        return _resp(
            True, "ok", summary,
            observation=obs,
            image_b64=(snap.get("img_b64") if (snap and allow_vision) else None),
            elements_count=len(snap["elements"]) if snap else 0,
            fg_title=snap["fg_info"].get("title", "") if snap else "",
            fg_process=snap["fg_info"].get("process", "") if snap else "",
        )

    except pyautogui.FailSafeException:
        return _resp(False, "aborted", "Mouse pushed to corner (PyAutoGUI FailSafe).", abort_reason="PyAutoGUI FailSafe")
    except Exception as e:
        logger.error(f"Fast GUI execution error: {e}")
        return _resp(False, "error", f"Fast GUI error: {e}")


def _capture_vision_frame_sync(target_hwnd=None):
    t_start = time.perf_counter()
    screenshot = _capture_rgb()
    if screenshot is None:
        return None

    screen_size = screenshot.size
    fg_info = _get_hwnd_window_info(target_hwnd, screen_size) if target_hwnd else _get_foreground_window_info(screen_size)
    fg_hwnd = int(fg_info.get("hwnd") or 0)

    if not fg_hwnd or fg_info.get("is_overlay") or _is_jarvis_or_terminal_window(fg_hwnd):
        fallback_hwnd = get_last_prewarmed_hwnd(max_age_s=90.0)
        if fallback_hwnd:
            fg_info = _get_hwnd_window_info(fallback_hwnd, screen_size)
            fg_hwnd = int(fg_info.get("hwnd") or 0)

    frame_hash = _compute_screen_hash(screenshot)
    now_mono = time.monotonic()
    now_wall = time.time()

    with _VISION_LOCK:
        if _VISION_FRAME_BUFFER and _VISION_FRAME_BUFFER[-1].get("hash") == frame_hash:
            reused = _VISION_FRAME_BUFFER[-1]
            reused["ts"] = now_mono
            reused["wall_ts"] = now_wall
            if fg_hwnd:
                reused["hwnd"] = fg_hwnd
                reused["title"] = str(fg_info.get("title") or reused.get("title") or "Unknown")[:80]
                reused["process"] = str(fg_info.get("process") or reused.get("process") or "")
            return dict(reused)

    img_b64, enc_w, enc_h = _encode_clean_jpeg(screenshot)
    elapsed_ms = int((time.perf_counter() - t_start) * 1000)

    frame = {
        "ts": now_mono,
        "wall_ts": now_wall,
        "hash": frame_hash,
        "hwnd": fg_hwnd,
        "title": str(fg_info.get("title") or "Unknown")[:80],
        "process": str(fg_info.get("process") or ""),
        "screen_size": screen_size,
        "encoded_size": (enc_w, enc_h),
        "img_b64": img_b64,
    }

    with _VISION_LOCK:
        _VISION_FRAME_BUFFER.append(frame)

    logger.debug(
        f"Vision frame captured ({elapsed_ms}ms | {enc_w}x{enc_h}) | Window='{frame['title'][:40]}'"
    )
    return dict(frame)


def prewarm_vision_frame(target_hwnd=None, async_run=True):
    global _VISION_PREWARM_RUNNING, _VISION_PREWARM_START

    now = time.monotonic()
    with _VISION_LOCK:
        if _VISION_PREWARM_RUNNING and (now - _VISION_PREWARM_START) < 1.2:
            return
        if _VISION_FRAME_BUFFER and (now - float(_VISION_FRAME_BUFFER[-1].get("ts", 0.0))) < 0.35:
            return
        _VISION_PREWARM_RUNNING = True
        _VISION_PREWARM_START = now
        _VISION_PREWARM_DONE.clear()

    def _worker():
        global _VISION_PREWARM_RUNNING
        try:
            _capture_vision_frame_sync(target_hwnd=target_hwnd)
        except Exception as e:
            logger.debug(f"Vision frame prewarm failed: {e}")
        finally:
            with _VISION_LOCK:
                _VISION_PREWARM_RUNNING = False
                _VISION_PREWARM_DONE.set()

    if async_run:
        threading.Thread(target=_worker, daemon=True, name="VisionFramePrewarm").start()
    else:
        _worker()


def get_vision_frame(
    max_age_s: float = 4.5,
    force_refresh: bool = False,
    include_previous: bool = False,
    prev_max_age_s: float = 20.0,
    target_hwnd: int = 0,
):
    if not force_refresh and not _VISION_PREWARM_DONE.is_set():
        _VISION_PREWARM_DONE.wait(timeout=0.35)

    frame = None
    now_mono = time.monotonic()

    if not force_refresh:
        with _VISION_LOCK:
            cand = dict(_VISION_FRAME_BUFFER[-1]) if _VISION_FRAME_BUFFER else None
        if cand is not None and (now_mono - float(cand.get("ts", 0.0))) <= max_age_s:
            cur_fg = capture_foreground_hwnd()
            cand_hwnd = int(cand.get("hwnd") or 0)
            if not cur_fg or not cand_hwnd or cur_fg == cand_hwnd:
                frame = cand

    if frame is None:
        frame = _capture_vision_frame_sync(target_hwnd=target_hwnd or None)

    if frame is None:
        return None

    out = dict(frame)
    if include_previous:
        with _VISION_LOCK:
            prev_cand = dict(_VISION_FRAME_BUFFER[-2]) if len(_VISION_FRAME_BUFFER) >= 2 else None
        if (
            prev_cand is not None
            and prev_cand.get("hash") != out.get("hash")
            and (time.monotonic() - float(prev_cand.get("ts", 0.0))) <= prev_max_age_s
        ):
            out["previous_frame"] = prev_cand

    return out


def clear_vision_frame_buffer():
    with _VISION_LOCK:
        _VISION_FRAME_BUFFER.clear()


def capture_canvas_verify_frame(max_width: int = 1280, quality: int = 84):
    screenshot = _capture_rgb_raw()
    if screenshot is None:
        return None
    img_b64, enc_w, enc_h = _encode_clean_jpeg(
        screenshot,
        max_width=max(640, int(max_width)),
        quality=max(60, min(95, int(quality))),
    )
    return {
        "img_b64": img_b64,
        "screen_size": screenshot.size,
        "encoded_size": (enc_w, enc_h),
    }
