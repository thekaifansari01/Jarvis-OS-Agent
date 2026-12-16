import io
import os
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
_CACHE_LOCK = threading.Lock()
_LAST_ELEMENTS = []
_LAST_SCREEN_HASH = None
_LAST_WINDOW_KEY = None
_LAST_IMAGE_B64 = None
_VISION_ENABLED = GUI_VISION_MODE != "off"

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

_JARVIS_OVERLAY_TITLES = {
    "jarvisagentpanel",
    "jarvisresponsepopup",
    "jarvisinputpopup",
    "jarvissttpopup",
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


def _capture_rgb(bbox=None):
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
            if not _is_jarvis_overlay_title(title):
                return True
            x1, y1, x2, y2 = _get_window_rect_win32(h_int)
            if (x2 - x1) < 20 or (y2 - y1) < 20:
                return True
            overlays.append({
                "hwnd": h_int,
                "title": title,
                "rect": (x1, y1, x2, y2),
                "capture_excluded": _is_hwnd_capture_excluded(h_int),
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

        title = _get_hwnd_title(hwnd) or "Untitled"
        cls_name = _get_hwnd_class(hwnd)
        proc = _get_hwnd_process_name(hwnd)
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


def _list_visible_windows():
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
            if _is_window_cloaked(h_int):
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

    windows = _list_visible_windows()
    if not windows:
        return False, "No visible desktop windows found.", None

    best = None
    best_score = -1
    for win in windows:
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
        if score > best_score:
            best_score = score
            best = win

    if not best or best_score <= 0:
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

        fg_hwnd = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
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


def _detect_text_elements(img, crop_rect=None, upscale=1.0, exclude_rects=None):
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
    elif w_w > _MAX_OCR_WIDTH:
        scale = _MAX_OCR_WIDTH / float(w_w)
        work_img = work_img.resize((int(w_w * scale), int(w_h * scale)), _RESAMPLE_BILINEAR)

    arr = np.array(work_img)
    elements = []
    ex_rects = exclude_rects or []

    try:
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

    if not label:
        try:
            legacy = ctrl.GetLegacyIAccessiblePattern()
            if legacy:
                leg_name = (legacy.Name or "").strip()
                if leg_name:
                    label = leg_name[:70]
        except Exception:
            pass

    if not label:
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


def _detect_uia_elements(screen_size, scope_rect=None, include_taskbar=True, is_browser=False):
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
    elements = []
    seen_keys = set()
    walk_depth = 24 if is_browser else 18
    deadline = time.perf_counter() + (1.50 if is_browser else 1.25)

    def bfs_walk(root_ctrl, max_depth=18, max_count=180):
        queue = deque([(root_ctrl, 0)])
        while queue and len(elements) < max_count and time.perf_counter() <= deadline:
            ctrl, depth = queue.popleft()
            if depth > max_depth:
                continue
            try:
                children = ctrl.GetChildren()
            except Exception:
                continue

            if len(children) > 70:
                children = children[:70]

            for child in children:
                if time.perf_counter() > deadline or len(elements) >= max_count:
                    break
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
                                elements.append({
                                    "text": label,
                                    "bbox": (x1, y1, x2, y2),
                                    "role": clean_role,
                                    "source": "uia",
                                    "states": states,
                                    "value": val_text,
                                })

                    if depth + 1 <= max_depth and role not in _LEAF_UIA_ROLES:
                        queue.append((child, depth + 1))
                except Exception:
                    continue

    try:
        fg = auto.GetForegroundControl()
        if fg:
            fg_name = ""
            try:
                fg_name = (fg.Name or "").strip()
            except Exception:
                pass
            if not _is_jarvis_overlay_title(fg_name):
                bfs_walk(fg, max_depth=walk_depth, max_count=170)

        if time.perf_counter() <= deadline:
            root = auto.GetRootControl()
            if root:
                extra_classes = {"#32768", "NotifyIconOverflowWindow"}
                if include_taskbar:
                    extra_classes.add("Shell_TrayWnd")
                for win in root.GetChildren():
                    if time.perf_counter() > deadline or len(elements) >= 190:
                        break
                    try:
                        win_name = (win.Name or "").strip()
                        if _is_jarvis_overlay_title(win_name):
                            continue
                        cls_name = (win.ClassName or "").strip()
                        if cls_name in extra_classes:
                            bfs_walk(win, max_depth=6, max_count=190)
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


def _element_center(el):
    x1, y1, x2, y2 = el["bbox"]
    return (x1 + x2) // 2, (y1 + y2) // 2


def _encode_marked_jpeg(img, elements, crop_offset=(0, 0)):
    orig_w, orig_h = img.size
    scale = 1.0
    if orig_w > _MAX_OUTPUT_WIDTH:
        scale = _MAX_OUTPUT_WIDTH / float(orig_w)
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
    marked.save(buf, format="JPEG", quality=_JPEG_QUALITY)
    return base64.b64encode(buf.getvalue()).decode("utf-8")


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


def _build_grounded_response(prefix_summary="", pre_captured_img=None, use_cache=True, scope="auto", ocr_mode="auto"):
    global _LAST_ELEMENTS, _LAST_SCREEN_HASH, _LAST_WINDOW_KEY, _LAST_IMAGE_B64

    t_start = time.perf_counter()
    ocr_req = str(ocr_mode or "auto").strip().lower()
    if ocr_req not in ("auto", "on", "off"):
        ocr_req = "auto"

    screenshot = pre_captured_img if pre_captured_img is not None else _capture_rgb()
    if screenshot is None:
        return "Observation: Error -> Could not capture screen."

    screen_size = screenshot.size
    fg_info = _get_foreground_window_info(screen_size)
    scope_label, crop_rect, include_taskbar = _resolve_capture_scope(scope, fg_info, screen_size)
    curr_hash = _compute_screen_hash(screenshot)
    win_key = (
        fg_info.get("hwnd", 0),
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
        proc_lower = str(fg_info.get("process") or "").strip().lower()
        is_browser = proc_lower in _BROWSER_PROCESSES
        uia_els = _detect_uia_elements(screen_size, crop_rect, include_taskbar, is_browser=is_browser)

        if (
            not uia_els
            and fg_info.get("hwnd")
            and not fg_info.get("is_overlay")
            and fg_info.get("class_name") not in _SHELL_DESKTOP_CLASSES
        ):
            time.sleep(0.25)
            retry_img = _capture_rgb()
            if retry_img is not None:
                screenshot = retry_img
                screen_size = screenshot.size
                fg_info = _get_foreground_window_info(screen_size)
                scope_label, crop_rect, include_taskbar = _resolve_capture_scope(scope, fg_info, screen_size)
                curr_hash = _compute_screen_hash(screenshot)
                proc_lower = str(fg_info.get("process") or "").strip().lower()
                is_browser = proc_lower in _BROWSER_PROCESSES
                win_key = (
                    fg_info.get("hwnd", 0),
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
                ov["rect"] for ov in _find_jarvis_overlay_windows() if not ov["capture_excluded"]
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

    prev_img = _capture_rgb()
    changed = _has_screen_changed(before_img, prev_img, target_xy)
    stable_count = 0
    required_stable = 3 if browser_nav else 2
    min_nav_elapsed = 0.70 if browser_nav else 0.0

    while (time.perf_counter() - t_start) < budget:
        time.sleep(0.14 if browser_nav else 0.12)
        curr_img = _capture_rgb()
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

    return prev_img, changed


def _resolve_target_coords(gui_cmd, action_name):
    x = gui_cmd.get("x")
    y = gui_cmd.get("y")
    eid = gui_cmd.get("element_id")

    with _CACHE_LOCK:
        elements_snapshot = list(_LAST_ELEMENTS)

    if (x is None or y is None) and eid is not None:
        try:
            eid = int(eid)
        except (ValueError, TypeError):
            eid = None
        if eid is not None and 1 <= eid <= len(elements_snapshot):
            el = elements_snapshot[eid - 1]
            x, y = _element_center(el)
            logger.info(f"Resolved element_id #{eid} '{el['text'][:40]}' -> ({x},{y})")
        else:
            return None, None, (
                f"Observation: Error -> element_id {eid} invalid. "
                f"Valid range 1-{len(elements_snapshot)}. Call 'observe' first."
            )

    if x is None or y is None:
        return None, None, (
            f"Observation: Error -> action='{action_name}' requires either 'element_id' "
            f"OR both 'x' and 'y' as integers."
        )

    try:
        return int(x), int(y), None
    except (ValueError, TypeError):
        return None, None, "Observation: Error -> 'x' and 'y' must be valid integers."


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
        is_match = False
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


def _clipboard_read_safe():
    try:
        from tools.SystemTools.clipboard_tool import read_clipboard
        return read_clipboard()
    except Exception:
        try:
            import pyperclip
            return pyperclip.paste()
        except Exception:
            return None


def _clipboard_write_safe(text):
    try:
        from tools.SystemTools.clipboard_tool import write_clipboard
        if write_clipboard(text):
            return True
    except Exception:
        pass
    try:
        import pyperclip
        pyperclip.copy(text)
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


def _execute_primitive_step(step_cmd: dict, elements_snapshot: list):
    action = str(step_cmd.get("action") or "").strip()

    if action in ("click_by_id", "double_click_by_id", "right_click_by_id"):
        eid = step_cmd.get("element_id")
        if eid is None:
            return False, "Observation: Error -> 'element_id' is required for click_by_id actions.", None
        try:
            eid = int(eid)
        except (ValueError, TypeError):
            return False, "Observation: Error -> 'element_id' must be an integer.", None
        if eid < 1 or eid > len(elements_snapshot):
            return False, (
                f"Observation: Error -> element_id {eid} out of range. "
                f"Valid range: 1-{len(elements_snapshot)}. Call 'observe' first."
            ), None

        expected_text = step_cmd.get("expected_text", "")
        if expected_text:
            verify_err = _verify_expected_text(eid, str(expected_text), elements_snapshot)
            if verify_err:
                logger.warning(f"Element verification failed for #{eid}. Expected '{expected_text}'.")
                return False, verify_err, None

        el = elements_snapshot[eid - 1]
        x, y = _element_center(el)
        logger.info(f"{action} -> element #{eid} '{el['text'][:50]}' at ({x},{y})")
        with _dodge_overlays_for_points([(x, y)]):
            pyautogui.moveTo(x, y, duration=_DEFAULT_MOVE_DURATION)
            if action == "click_by_id":
                pyautogui.click()
            elif action == "double_click_by_id":
                pyautogui.doubleClick()
            elif action == "right_click_by_id":
                pyautogui.rightClick()
        return True, f"Performed {action} on #{eid} '{el['text'][:45]}' at ({x},{y}).", (x, y)

    if action in ("click", "left_click", "right_click", "double_click", "hover"):
        x, y, err = _resolve_target_coords(step_cmd, action)
        if err:
            return False, err, None
        logger.info(f"Executing {action} at ({x},{y})")
        with _dodge_overlays_for_points([(x, y)]):
            pyautogui.moveTo(x, y, duration=_DEFAULT_MOVE_DURATION)
            if action in ("click", "left_click"):
                pyautogui.click()
            elif action == "right_click":
                pyautogui.rightClick()
            elif action == "double_click":
                pyautogui.doubleClick()
        return True, f"Performed {action} at ({x},{y}).", (x, y)

    if action == "type":
        text = str(step_cmd.get("text", "") or "")
        if not text:
            return False, "Observation: Error -> 'type' action requires a non-empty 'text' parameter.", None

        x = step_cmd.get("x")
        y = step_cmd.get("y")
        eid = step_cmd.get("element_id")
        clear_first = bool(step_cmd.get("clear_first", False))
        press_enter = bool(step_cmd.get("press_enter", False))
        target_xy = None

        if (x is None or y is None) and eid is not None:
            try:
                eid = int(eid)
            except (ValueError, TypeError):
                eid = None
            if eid is not None and 1 <= eid <= len(elements_snapshot):
                expected_text = step_cmd.get("expected_text", "")
                if expected_text:
                    verify_err = _verify_expected_text(eid, str(expected_text), elements_snapshot)
                    if verify_err:
                        return False, verify_err, None
                el = elements_snapshot[eid - 1]
                x, y = _element_center(el)
            else:
                return False, (
                    f"Observation: Error -> element_id {eid} invalid. "
                    f"Valid range 1-{len(elements_snapshot)}. Call 'observe' first."
                ), None

        if x is not None and y is not None:
            try:
                x, y = int(x), int(y)
            except (ValueError, TypeError):
                return False, "Observation: Error -> 'x' and 'y' must be valid integers.", None
            target_xy = (x, y)
            with _dodge_overlays_for_points([(x, y)]):
                pyautogui.moveTo(x, y, duration=_DEFAULT_MOVE_DURATION)
                pyautogui.click()
            time.sleep(0.1)

        if clear_first:
            pyautogui.hotkey("ctrl", "a")
            time.sleep(0.04)
            pyautogui.press("backspace")
            time.sleep(0.04)

        _type_text_fast(text)

        if press_enter:
            time.sleep(0.05)
            pyautogui.press("enter")

        enter_note = " + Enter" if press_enter else ""
        return True, f"Typed {len(text)} chars{enter_note}.", target_xy

    if action == "press_key":
        key = step_cmd.get("key")
        if not key:
            return False, "Observation: Error -> 'press_key' requires a 'key' parameter.", None
        logger.info(f"Pressing key: {key}")
        pyautogui.press(str(key))
        return True, f"Pressed key '{key}'.", None

    if action == "hotkey":
        keys = step_cmd.get("keys", [])
        if not isinstance(keys, list) or not keys:
            return False, "Observation: Error -> 'keys' array is missing or empty.", None
        clean_keys = [str(k) for k in keys if k]
        if not clean_keys:
            return False, "Observation: Error -> 'keys' array is empty.", None
        logger.info(f"Pressing hotkey: {clean_keys}")
        pyautogui.hotkey(*clean_keys)
        return True, f"Pressed hotkey {clean_keys}.", None

    if action in ("scroll_down", "scroll_up"):
        try:
            raw_amt = int(step_cmd.get("scroll_amount") or 500)
            raw_amt = max(100, min(abs(raw_amt), 2500))
        except (ValueError, TypeError):
            raw_amt = 500
        amount = -raw_amt if action == "scroll_down" else raw_amt

        x = step_cmd.get("x")
        y = step_cmd.get("y")
        eid = step_cmd.get("element_id")
        if (x is None or y is None) and eid is not None:
            try:
                eid_int = int(eid)
                if 1 <= eid_int <= len(elements_snapshot):
                    x, y = _element_center(elements_snapshot[eid_int - 1])
            except (ValueError, TypeError):
                pass
        scroll_pts = [(x, y)] if (x is not None and y is not None) else []
        with _dodge_overlays_for_points(scroll_pts):
            if x is not None and y is not None:
                try:
                    pyautogui.moveTo(int(x), int(y), duration=_DEFAULT_MOVE_DURATION)
                except (ValueError, TypeError):
                    pass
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
            sx, sy, ex, ey = int(sx), int(sy), int(ex), int(ey)
        except (ValueError, TypeError):
            return False, "Observation: Error -> Coordinates must be valid integers.", None
        with _dodge_overlays_for_points([(sx, sy), (ex, ey)]):
            pyautogui.moveTo(sx, sy, duration=_DEFAULT_MOVE_DURATION)
            pyautogui.dragTo(ex, ey, duration=0.3, button="left")
        return True, f"Dragged from ({sx},{sy}) to ({ex},{ey}).", (ex, ey)

    return False, f"Observation: Error -> Unsupported action '{action}'.", None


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
    global _LAST_ELEMENTS, _LAST_SCREEN_HASH, _LAST_WINDOW_KEY, _LAST_IMAGE_B64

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


def handle_gui_controller(gui_cmd: dict):
    try:
        action = str(gui_cmd.get("action") or "").strip()
        scope = str(gui_cmd.get("scope") or "auto").strip().lower()
        ocr_mode = str(gui_cmd.get("ocr") or "auto").strip().lower()
        try:
            wait_time = float(gui_cmd.get("wait_after_action", 0.0) or 0.0)
        except (ValueError, TypeError):
            wait_time = 0.0
        auto_observe = bool(gui_cmd.get("auto_observe", True))

        if action == "observe":
            return _build_grounded_response(use_cache=True, scope=scope, ocr_mode=ocr_mode)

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
            before_img = _capture_rgb()
            ok, msg, _ = _focus_window_by_query(title, maximize=maximize, move_to_primary=move_to_primary)
            if not ok:
                return f"Observation: Error -> {msg}"
            _invalidate_cache()
            after_img, _ = _wait_for_screen_settle(before_img, explicit_wait=wait_time, max_wait=0.9)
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
            before_img = _capture_rgb()
            if until_change:
                after_img, changed = _wait_for_screen_settle(before_img, explicit_wait=wait_sec, max_wait=wait_sec)
                status = "Screen updated and settled." if changed else f"Waited {wait_sec:.1f}s (screen unchanged)."
            else:
                time.sleep(wait_sec)
                after_img = _capture_rgb()
                status = f"Waited {wait_sec:.1f}s."
            _invalidate_cache()
            if not auto_observe:
                return f"Observation: {status}"
            return _build_grounded_response(
                prefix_summary=status, pre_captured_img=after_img, use_cache=False, scope=scope, ocr_mode=ocr_mode
            )

        if action == "zoom_region":
            return _handle_zoom_region(gui_cmd)

        if action == "sequence":
            steps = gui_cmd.get("steps")
            if not isinstance(steps, list) or not steps:
                return "Observation: Error -> 'sequence' requires a non-empty 'steps' array."
            if len(steps) > 6:
                return "Observation: Error -> 'sequence' supports at most 6 steps per call."

            with _CACHE_LOCK:
                elements_snapshot = list(_LAST_ELEMENTS)

            fg_before = _get_foreground_window_info()
            browser_nav = _is_browser_navigation_action(gui_cmd, fg_before)
            before_img = _capture_rgb()
            initial_hwnd = fg_before.get("hwnd", 0)
            completed_logs = []
            last_target_xy = None
            stop_note = ""

            for idx, sub in enumerate(steps, 1):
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

                ok, msg, target_xy = _execute_primitive_step(sub, elements_snapshot)
                if not ok:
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

            _invalidate_cache()
            after_img, changed = _wait_for_screen_settle(
                before_img,
                target_xy=last_target_xy,
                explicit_wait=wait_time,
                max_wait=1.8,
                browser_nav=browser_nav,
            )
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
            with _CACHE_LOCK:
                elements_snapshot = list(_LAST_ELEMENTS)

            fg_before = _get_foreground_window_info()
            browser_nav = _is_browser_navigation_action(gui_cmd, fg_before)
            before_img = _capture_rgb()
            ok, msg, target_xy = _execute_primitive_step(gui_cmd, elements_snapshot)
            if not ok:
                return msg

            _invalidate_cache()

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
            "Observation: Error -> Action aborted. Mouse pushed to corner "
            "triggering FailSafe."
        )
    except Exception as e:
        logger.error(f"Failed to process GUI action: {e}")
        return f"Observation: Error executing GUI action -> {e}"