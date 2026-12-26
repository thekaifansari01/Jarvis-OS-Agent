import ctypes
from ctypes import wintypes
import os
import platform
import re
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import unquote, urlparse

import psutil

try:
    from AppOpener import close as close_app
except Exception:
    close_app = None

from core.logger.logger import logger

_WM_CLOSE = 0x0010
_DRIVE_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")
_UNC_PATH_RE = re.compile(r"^\\\\[^\\]+\\")

_CRITICAL_PROCESSES: Set[str] = {
    "system",
    "system idle process",
    "registry",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "services.exe",
    "lsass.exe",
    "winlogon.exe",
    "dwm.exe",
    "explorer.exe",
    "svchost.exe",
    "fontdrvhost.exe",
    "sihost.exe",
    "taskhostw.exe",
    "ctfmon.exe",
    "runtimebroker.exe",
    "searchhost.exe",
    "startmenuexperiencehost.exe",
    "shellexperiencehost.exe",
    "applicationframehost.exe",
    "audiodg.exe",
    "conhost.exe",
    "openconsole.exe",
    "securityhealthservice.exe",
    "msmpeng.exe",
}

_GRACEFUL_EDITOR_PROCESSES: Set[str] = {
    "notepad.exe",
    "notepad++.exe",
    "code.exe",
    "winword.exe",
    "excel.exe",
    "powerpnt.exe",
}

_EXPLORER_ALIASES: Set[str] = {
    "explorer",
    "explorer.exe",
    "file explorer",
    "windows explorer",
    "my computer",
    "this pc",
}

_EXPLORER_WINDOW_CLASSES: Set[str] = {
    "CabinetWClass",
    "ExploreWClass",
}

_NON_EXE_FILE_EXTENSIONS: Set[str] = {
    ".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac", ".wma",
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".rtf",
    ".txt", ".md", ".csv", ".json", ".jsonl", ".xml", ".yaml", ".yml",
    ".log", ".ini", ".cfg", ".conf",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg",
    ".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".htm", ".css",
    ".c", ".cpp", ".h", ".hpp", ".java", ".rs", ".go", ".php", ".sql",
}

_APP_PROCESS_ALIASES: Dict[str, List[str]] = {
    "chrome": ["chrome.exe"],
    "google chrome": ["chrome.exe"],
    "edge": ["msedge.exe"],
    "microsoft edge": ["msedge.exe"],
    "msedge": ["msedge.exe"],
    "firefox": ["firefox.exe"],
    "mozilla firefox": ["firefox.exe"],
    "brave": ["brave.exe"],
    "brave browser": ["brave.exe"],
    "opera": ["opera.exe"],
    "notepad": ["notepad.exe"],
    "notepad++": ["notepad++.exe"],
    "calculator": ["calculatorapp.exe", "calculator.exe", "calc.exe"],
    "calc": ["calculatorapp.exe", "calculator.exe", "calc.exe"],
    "paint": ["mspaint.exe"],
    "mspaint": ["mspaint.exe"],
    "vs code": ["code.exe"],
    "vscode": ["code.exe"],
    "visual studio code": ["code.exe"],
    "code": ["code.exe"],
    "spotify": ["spotify.exe"],
    "vlc": ["vlc.exe"],
    "vlc media player": ["vlc.exe"],
    "media player": ["microsoft.media.player.exe", "wmplayer.exe", "music.ui.exe", "vlc.exe"],
    "windows media player": ["microsoft.media.player.exe", "wmplayer.exe"],
    "music": ["microsoft.media.player.exe", "music.ui.exe", "spotify.exe", "vlc.exe"],
    "groove": ["music.ui.exe", "microsoft.media.player.exe"],
    "groove music": ["music.ui.exe", "microsoft.media.player.exe"],
    "movies": ["video.ui.exe", "microsoft.media.player.exe", "vlc.exe"],
    "movies & tv": ["video.ui.exe", "microsoft.media.player.exe"],
    "video player": ["video.ui.exe", "microsoft.media.player.exe", "vlc.exe"],
    "photos": ["photos.exe", "microsoft.photos.exe", "photosapp.exe"],
    "whatsapp": ["whatsapp.exe", "whatsapp.root.exe"],
    "telegram": ["telegram.exe"],
    "discord": ["discord.exe"],
    "slack": ["slack.exe"],
    "zoom": ["zoom.exe"],
    "teams": ["ms-teams.exe", "teams.exe"],
    "microsoft teams": ["ms-teams.exe", "teams.exe"],
    "word": ["winword.exe"],
    "ms word": ["winword.exe"],
    "microsoft word": ["winword.exe"],
    "excel": ["excel.exe"],
    "ms excel": ["excel.exe"],
    "microsoft excel": ["excel.exe"],
    "powerpoint": ["powerpnt.exe"],
    "ms powerpoint": ["powerpnt.exe"],
    "microsoft powerpoint": ["powerpnt.exe"],
    "outlook": ["olk.exe", "outlook.exe"],
    "task manager": ["taskmgr.exe"],
    "taskmgr": ["taskmgr.exe"],
    "snipping tool": ["snippingtool.exe", "screenclippinghost.exe"],
    "cmd": ["cmd.exe"],
    "command prompt": ["cmd.exe"],
    "powershell": ["powershell.exe", "pwsh.exe"],
    "terminal": ["windowsterminal.exe"],
    "windows terminal": ["windowsterminal.exe"],
    "settings": ["systemsettings.exe"],
    "steam": ["steam.exe"],
    "obs": ["obs64.exe", "obs32.exe"],
    "obs studio": ["obs64.exe", "obs32.exe"],
    "postman": ["postman.exe"],
    "figma": ["figma.exe"],
    "notion": ["notion.exe"],
    "acrobat": ["acrobat.exe", "acrord32.exe"],
    "adobe reader": ["acrord32.exe", "acrobat.exe"],
    "sumatra": ["sumatrapdf.exe"],
    "sumatrapdf": ["sumatrapdf.exe"],
}

_JARVIS_CHILD_MARKERS = (
    "agentpanel",
    "sttpopup",
    "inputpopup",
    "typingpopup",
    "baileys_service",
    "mobilebridge",
    "unifiedportal",
    "mcp_servers",
)

_LAST_CLOSE_STATE = threading.local()

_user32 = None
_WNDENUMPROC = None

if platform.system() == "Windows":
    try:
        _user32 = ctypes.WinDLL("user32", use_last_error=True)
        _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        _user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
        _user32.EnumWindows.restype = wintypes.BOOL
        _user32.IsWindow.argtypes = [wintypes.HWND]
        _user32.IsWindow.restype = wintypes.BOOL
        _user32.IsWindowVisible.argtypes = [wintypes.HWND]
        _user32.IsWindowVisible.restype = wintypes.BOOL
        _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        _user32.GetWindowTextLengthW.restype = ctypes.c_int
        _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        _user32.GetWindowTextW.restype = ctypes.c_int
        _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        _user32.GetClassNameW.restype = ctypes.c_int
        _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        _user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        _user32.PostMessageW.restype = wintypes.BOOL
    except Exception:
        _user32 = None
        _WNDENUMPROC = None


def _clean_target(target: object) -> str:
    if target is None:
        return ""
    return str(target).strip().strip('"').strip("'").strip()


def _get_protected_pids() -> Set[int]:
    protected: Set[int] = {os.getpid()}
    try:
        me = psutil.Process(os.getpid())
        for parent in me.parents():
            protected.add(parent.pid)
        for child in me.children(recursive=True):
            try:
                cname = (child.name() or "").lower()
                cmdline = " ".join(child.cmdline() or []).lower()
                if cname in ("python.exe", "pythonw.exe", "node.exe") and any(
                    m in cmdline for m in _JARVIS_CHILD_MARKERS
                ):
                    protected.add(child.pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except Exception:
        pass

    try:
        from core.utils.ProcessManager import proc_manager
        with proc_manager._lock:
            managed = list(proc_manager._children)
        for proc in managed:
            if proc.poll() is None:
                protected.add(proc.pid)
                try:
                    for sub in psutil.Process(proc.pid).children(recursive=True):
                        protected.add(sub.pid)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
    except Exception:
        pass

    return protected


def _enum_visible_windows() -> List[Tuple[int, int, str, str]]:
    if _user32 is None or _WNDENUMPROC is None:
        return []
    windows: List[Tuple[int, int, str, str]] = []

    def _cb(hwnd, _lparam):
        try:
            if not _user32.IsWindowVisible(hwnd):
                return True
            length = _user32.GetWindowTextLengthW(hwnd)
            title = ""
            if length > 0:
                t_buf = ctypes.create_unicode_buffer(length + 1)
                _user32.GetWindowTextW(hwnd, t_buf, length + 1)
                title = t_buf.value.strip()
            c_buf = ctypes.create_unicode_buffer(256)
            _user32.GetClassNameW(hwnd, c_buf, 256)
            cls_name = c_buf.value.strip()
            pid = wintypes.DWORD(0)
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            windows.append((int(hwnd), int(pid.value), cls_name, title))
        except Exception:
            pass
        return True

    try:
        _user32.EnumWindows(_WNDENUMPROC(_cb), 0)
    except Exception:
        pass
    return windows


def _post_close_windows(hwnds: List[int]) -> int:
    if _user32 is None or not hwnds:
        return 0
    sent = 0
    for hwnd in hwnds:
        try:
            if _user32.IsWindow(hwnd) and _user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0):
                sent += 1
        except Exception:
            continue
    return sent


def _any_window_still_visible(hwnds: List[int]) -> bool:
    if _user32 is None or not hwnds:
        return False
    for hwnd in hwnds:
        try:
            if _user32.IsWindow(hwnd) and _user32.IsWindowVisible(hwnd):
                return True
        except Exception:
            continue
    return False


def _match_title_query(title: str, query_lower: str) -> bool:
    if not title or not query_lower:
        return False
    t_low = title.lower()
    if len(query_lower) < 3:
        return t_low == query_lower
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(query_lower)}(?![a-z0-9])", t_low))


def _close_explorer_windows() -> bool:
    targets = [
        hwnd
        for hwnd, _pid, cls_name, _title in _enum_visible_windows()
        if cls_name in _EXPLORER_WINDOW_CLASSES
    ]
    if not targets:
        return False
    sent = _post_close_windows(targets)
    if sent <= 0:
        return False
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        if not _any_window_still_visible(targets):
            break
        time.sleep(0.1)
    return True


def _extract_file_target_terms(raw: str) -> Optional[List[str]]:
    if not raw:
        return None
    low = raw.lower()
    candidate_path = raw

    if low.startswith("file:"):
        try:
            parsed = urlparse(raw)
            p_str = unquote(parsed.path or "")
            if len(p_str) > 2 and p_str[0] == "/" and p_str[2] == ":":
                p_str = p_str[1:]
            candidate_path = p_str
        except Exception:
            pass

    has_path_sep = bool(
        _DRIVE_PATH_RE.match(candidate_path)
        or _UNC_PATH_RE.match(candidate_path)
        or "/" in candidate_path
        or "\\" in candidate_path
    )
    _, ext = os.path.splitext(candidate_path.rstrip("/\\"))
    ext_low = ext.lower()

    if ext_low == ".exe":
        return None

    if has_path_sep or ext_low in _NON_EXE_FILE_EXTENSIONS:
        p = Path(candidate_path)
        terms = []
        for t in (p.stem, p.name):
            clean = t.strip().lower()
            if clean and len(clean) >= 3 and clean not in terms:
                terms.append(clean)
        return terms if terms else None

    return None


def _close_windows_by_terms(terms: List[str], protected_pids: Set[int]) -> bool:
    matched_hwnds = []
    for hwnd, pid, cls_name, title in _enum_visible_windows():
        if pid in protected_pids:
            continue
        if not title:
            continue
        if any(_match_title_query(title, term) for term in terms):
            matched_hwnds.append(hwnd)

    if not matched_hwnds:
        return False

    sent = _post_close_windows(matched_hwnds)
    if sent <= 0:
        return False

    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        if not _any_window_still_visible(matched_hwnds):
            return True
        time.sleep(0.1)
    return True


def _resolve_target_exes(raw: str) -> List[str]:
    low = raw.lower()
    if low.endswith(".exe"):
        return [Path(raw).name.lower()]
    if low in _APP_PROCESS_ALIASES:
        return list(_APP_PROCESS_ALIASES[low])
    compact = re.sub(r"[^a-z0-9]+", "", low)
    if len(compact) >= 3:
        return [f"{compact}.exe"]
    return []


def _find_running_processes(exe_names: Set[str], protected_pids: Set[int]) -> List[psutil.Process]:
    matched = []
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            pid = proc.info["pid"]
            pname = (proc.info["name"] or "").lower()
            if pid in protected_pids or pname in _CRITICAL_PROCESSES:
                continue
            if pname in exe_names:
                matched.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return matched


def _wait_processes_exit(procs: List[psutil.Process], timeout: float) -> List[psutil.Process]:
    deadline = time.monotonic() + timeout
    alive = list(procs)
    while alive and time.monotonic() < deadline:
        still = []
        for p in alive:
            try:
                if p.is_running() and p.status() != psutil.STATUS_ZOMBIE:
                    still.append(p)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        alive = still
        if not alive:
            break
        time.sleep(0.15)
    return alive


def _close_by_processes(
    raw: str,
    name_lower: str,
    target_exes: List[str],
    protected_pids: Set[int],
) -> Optional[str]:
    safe_exes = {e for e in target_exes if e not in _CRITICAL_PROCESSES}
    if not safe_exes:
        logger.warning(f"Refusing to terminate protected system process: '{raw}'")
        return "blocked"

    running = _find_running_processes(safe_exes, protected_pids)
    running_pids = {p.pid for p in running}

    matched_hwnds: List[int] = []
    for hwnd, pid, cls_name, title in _enum_visible_windows():
        if pid in protected_pids:
            continue
        if pid in running_pids:
            matched_hwnds.append(hwnd)
        elif cls_name == "ApplicationFrameWindow" and _match_title_query(title, name_lower):
            matched_hwnds.append(hwnd)

    if not running and not matched_hwnds:
        return None

    sent_windows = _post_close_windows(matched_hwnds)
    if sent_windows > 0:
        running = _wait_processes_exit(running, timeout=1.8)
        if not running:
            return "closed"
        is_editor = any(
            (p.name() or "").lower() in _GRACEFUL_EDITOR_PROCESSES
            for p in running
            if p.is_running()
        )
        if is_editor and _any_window_still_visible(matched_hwnds):
            logger.info(f"Graceful close requested for '{raw}' (waiting on unsaved prompt).")
            return "pending_save"

    if running:
        for p in running:
            try:
                p.terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        _, alive = psutil.wait_procs(running, timeout=2.0)
        for p in alive:
            try:
                p.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        if alive:
            psutil.wait_procs(alive, timeout=1.0)
        return "closed"

    return "closed" if sent_windows > 0 else None


def get_last_close_report() -> Dict[str, List[str]]:
    rep = getattr(_LAST_CLOSE_STATE, "report", None)
    if isinstance(rep, dict):
        return {
            "closed": list(rep.get("closed") or []),
            "pending_save": list(rep.get("pending_save") or []),
            "not_running": list(rep.get("not_running") or []),
        }
    return {"closed": [], "pending_save": [], "not_running": []}


def close_any_app_detailed(apps_to_close) -> Dict[str, List[str]]:
    closed: List[str] = []
    pending_save: List[str] = []
    not_running: List[str] = []

    if not apps_to_close:
        report = {"closed": closed, "pending_save": pending_save, "not_running": not_running}
        _LAST_CLOSE_STATE.report = report
        return report

    if isinstance(apps_to_close, str):
        apps_to_close = [apps_to_close]

    protected_pids = _get_protected_pids()

    for item in apps_to_close:
        raw = _clean_target(item)
        if not raw:
            continue
        name_lower = raw.lower()
        logger.info(f"Attempting to smoothly close '{raw}'...")

        if name_lower in _EXPLORER_ALIASES:
            if _close_explorer_windows():
                logger.info(f"Successfully closed File Explorer windows for '{raw}'.")
                closed.append(raw)
            else:
                logger.warning(f"No open File Explorer windows found for '{raw}'.")
                not_running.append(raw)
            continue

        file_terms = _extract_file_target_terms(raw)
        if file_terms is not None:
            if _close_windows_by_terms(file_terms, protected_pids):
                logger.info(f"Successfully closed window for file '{raw}'.")
                closed.append(raw)
            else:
                logger.warning(f"No open window found matching file '{raw}'.")
                not_running.append(raw)
            continue

        target_exes = _resolve_target_exes(raw)
        if target_exes:
            proc_res = _close_by_processes(raw, name_lower, target_exes, protected_pids)
            if proc_res == "closed":
                logger.info(f"Successfully closed: {raw}")
                closed.append(raw)
                continue
            if proc_res == "pending_save":
                pending_save.append(raw)
                continue
            if proc_res == "blocked":
                continue

        if _close_windows_by_terms([name_lower], protected_pids):
            logger.info(f"Successfully closed window matching '{raw}'.")
            closed.append(raw)
            continue

        if close_app is not None and name_lower not in _CRITICAL_PROCESSES and f"{name_lower}.exe" not in _CRITICAL_PROCESSES:
            try:
                close_app(name_lower, match_closest=False, throw_error=True)
                logger.info(f"Successfully closed via AppOpener: {raw}")
                closed.append(raw)
                continue
            except Exception as e:
                error_msg = str(e).lower()
                if "not running" in error_msg:
                    logger.warning(f"'{raw}' is not currently running.")
                    not_running.append(raw)
                elif "not found" in error_msg:
                    logger.warning(f"Could not find any running app matching '{raw}'.")
                    not_running.append(raw)
                else:
                    logger.error(f"Unexpected error while closing '{raw}': {e}")
        else:
            logger.warning(f"'{raw}' is not currently running.")
            not_running.append(raw)

    report = {"closed": closed, "pending_save": pending_save, "not_running": not_running}
    _LAST_CLOSE_STATE.report = report
    return report


def close_any_app(apps_to_close) -> List[str]:
    return close_any_app_detailed(apps_to_close)["closed"]


if __name__ == "__main__":
    apps = ["calculator", "notepad", "whatsapp"]
    closed_apps = close_any_app(apps)
    logger.info(f"Final Closed List: {closed_apps}")