import difflib
import os
import platform
import re
import shutil
import subprocess
import webbrowser
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import unquote, urlparse

try:
    from AppOpener import give_appnames, open as open_app
except Exception:
    try:
        from AppOpener import open as open_app
        give_appnames = None
    except Exception:
        open_app = None
        give_appnames = None

from core.logger.logger import logger

_ALLOWED_SCHEMES = ("http", "https", "file")

_DRIVE_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")
_UNC_PATH_RE = re.compile(r"^\\\\[^\\]+\\")
_WINDOWS_URI_RE = re.compile(r"^(?:ms-[a-z0-9-]+|mailto|tel):", re.IGNORECASE)
_LOCALHOST_RE = re.compile(
    r"^(?:localhost|\d{1,3}(?:\.\d{1,3}){3})(?::\d{1,5})?(?:/[^\s]*)?$",
    re.IGNORECASE,
)
_BARE_DOMAIN_RE = re.compile(
    r"^(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,24}(?::\d{1,5})?(?:/[^\s]*)?$"
)
_CLEAN_BRAND_RE = re.compile(r"^[a-z0-9][a-z0-9 -]{1,28}$")

_BROWSER_LOCAL_EXTENSIONS = {".html", ".htm", ".xhtml"}

_LOCAL_FILE_EXTENSIONS = {
    ".mp3", ".wav", ".flac", ".m4a", ".ogg", ".aac", ".wma",
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".rtf",
    ".txt", ".md", ".csv", ".json", ".jsonl", ".xml", ".yaml", ".yml",
    ".log", ".ini", ".cfg", ".conf", ".env",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".ico",
    ".zip", ".rar", ".7z", ".tar", ".gz",
    ".exe", ".msi", ".bat", ".cmd", ".ps1", ".lnk", ".url",
    ".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".htm", ".css",
    ".c", ".cpp", ".h", ".hpp", ".java", ".rs", ".go", ".php", ".sql",
    ".db", ".sqlite", ".sqlite3",
}

_WINDOWS_BUILTIN_ALIASES = {
    "notepad": "notepad.exe",
    "calc": "calc.exe",
    "calculator": "calc.exe",
    "paint": "mspaint.exe",
    "mspaint": "mspaint.exe",
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "powershell": "powershell.exe",
    "terminal": "wt.exe",
    "windows terminal": "wt.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "task manager": "taskmgr.exe",
    "taskmgr": "taskmgr.exe",
    "control panel": "control.exe",
    "snipping tool": "snippingtool.exe",
    "vs code": "code",
    "vscode": "code",
    "visual studio code": "code",
}

APP_PATHS = {}

WEB_URLS = {
    "youtube": "https://youtube.com",
    "google": "https://google.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
    "chatgpt": "https://chat.openai.com",
    "claude": "https://claude.ai",
    "perplexity": "https://www.perplexity.ai",
    "reddit": "https://www.reddit.com",
    "linkedin": "https://www.linkedin.com",
    "stackoverflow": "https://stackoverflow.com",
    "vercel": "https://vercel.com",
    "google drive": "https://drive.google.com",
    "google docs": "https://docs.google.com",
    "google calendar": "https://calendar.google.com",
}


def _clean_target(target: object) -> str:
    if target is None:
        return ""
    return str(target).strip().strip('"').strip("'").strip()


def _file_uri_to_path(raw: str) -> Optional[Path]:
    try:
        parsed = urlparse(raw)
        if (parsed.scheme or "").lower() != "file":
            return None
        path_str = unquote(parsed.path or "")
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            win_path = path_str.replace("/", "\\")
            unc = f"\\\\{parsed.netloc}{win_path}"
            return Path(unc)
        if len(path_str) > 2 and path_str[0] == "/" and path_str[2] == ":":
            path_str = path_str[1:]
        return Path(path_str)
    except Exception:
        return None


def _expand_path_str(raw: str) -> str:
    try:
        return os.path.expanduser(os.path.expandvars(raw))
    except Exception:
        return raw


def _has_local_file_extension(text: str) -> bool:
    clean = text.rstrip("/\\")
    _, ext = os.path.splitext(clean)
    return ext.lower() in _LOCAL_FILE_EXTENSIONS


def _normalize_web_url(raw: str) -> str:
    if not raw or any(ch.isspace() for ch in raw):
        return ""

    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme in ("http", "https") and parsed.netloc:
        return raw

    if _LOCALHOST_RE.match(raw):
        return f"http://{raw}"

    if _BARE_DOMAIN_RE.match(raw):
        host_part = raw.split("/", 1)[0].split(":", 1)[0]
        if not _has_local_file_extension(host_part):
            return f"https://{raw}"

    return ""


def _looks_like_local_path(raw: str) -> bool:
    if not raw:
        return False
    low = raw.lower()
    if low.startswith("file:"):
        return True
    if _DRIVE_PATH_RE.match(raw) or _UNC_PATH_RE.match(raw):
        return True
    if raw.startswith(("~/", "~\\", "./", ".\\", "../", "..\\", "/")):
        return True
    if "%" in raw and os.path.expandvars(raw) != raw:
        return True
    if "\\" in raw:
        return True
    if "/" in raw and not _normalize_web_url(raw):
        return True
    if _has_local_file_extension(raw) and not _normalize_web_url(raw):
        return True
    return False


def _resolve_existing_local_path(raw: str) -> Optional[Path]:
    if not raw:
        return None

    if raw.lower().startswith("file:"):
        p = _file_uri_to_path(raw)
        try:
            return p.resolve() if (p is not None and p.exists()) else None
        except Exception:
            return p if (p is not None and p.exists()) else None

    expanded = _expand_path_str(raw)
    if not (_looks_like_local_path(raw) or _looks_like_local_path(expanded)):
        return None

    try:
        p = Path(expanded)
        if p.exists():
            return p.resolve()
    except Exception:
        pass
    return None


def _open_local_path(path_obj: Path) -> Tuple[bool, str]:
    target_str = str(path_obj)
    kind = "folder" if path_obj.is_dir() else "file"
    try:
        system = platform.system()
        if system == "Windows":
            os.startfile(target_str)
        elif system == "Darwin":
            subprocess.Popen(["open", target_str])
        else:
            subprocess.Popen(["xdg-open", target_str])
        return True, f"Opened {kind}: {target_str}"
    except Exception as e:
        return False, f"Failed to open {kind} '{target_str}': {e}"


def _open_windows_uri(uri: str) -> Tuple[bool, str]:
    if platform.system() != "Windows":
        return False, f"Windows URI not supported on this OS: {uri}"
    try:
        os.startfile(uri)
        return True, f"Opened URI: {uri}"
    except Exception as e:
        return False, f"Failed to open URI '{uri}': {e}"


def _launch_executable(exe_path: str) -> Tuple[bool, str]:
    try:
        if platform.system() == "Windows":
            low = exe_path.lower()
            if low.endswith((".cmd", ".bat")):
                subprocess.Popen(
                    [exe_path],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            else:
                os.startfile(exe_path)
        else:
            subprocess.Popen([exe_path])
        return True, f"Launched executable: {exe_path}"
    except Exception as e:
        return False, f"Failed to launch '{exe_path}': {e}"


def _try_open_configured_or_builtin(name_lower: str) -> Optional[Tuple[bool, str]]:
    for k, v in APP_PATHS.items():
        if str(k).lower().strip() == name_lower and v:
            p = Path(_expand_path_str(str(v)))
            if p.exists():
                return _launch_executable(str(p))
            return False, f"Configured app path not found: {v}"

    if platform.system() == "Windows" and name_lower in _WINDOWS_BUILTIN_ALIASES:
        cmd_name = _WINDOWS_BUILTIN_ALIASES[name_lower]
        resolved = shutil.which(cmd_name)
        if resolved:
            return _launch_executable(resolved)

    if re.match(r"^[a-z0-9._-]+$", name_lower):
        resolved = shutil.which(name_lower)
        if resolved:
            return _launch_executable(resolved)

    return None


def _try_open_via_app_opener(name_lower: str) -> Tuple[bool, str]:
    if open_app is None:
        return False, "AppOpener unavailable"

    try:
        open_app(name_lower, match_closest=False, throw_error=True)
        return True, name_lower
    except Exception:
        pass

    if callable(give_appnames):
        try:
            raw_apps = give_appnames() or []
            app_names = [str(a).lower().strip() for a in raw_apps if a]
            if app_names:
                matched = None
                if len(name_lower) >= 4:
                    word_re = re.compile(rf"\b{re.escape(name_lower)}\b")
                    word_hits = [a for a in app_names if word_re.search(a)]
                    if word_hits:
                        matched = min(word_hits, key=len)
                if not matched:
                    close = difflib.get_close_matches(name_lower, app_names, n=1, cutoff=0.78)
                    if close:
                        matched = close[0]
                if matched:
                    open_app(matched, match_closest=False, throw_error=True)
                    return True, matched
        except Exception as e:
            return False, str(e)
        return False, "App not installed"

    if len(name_lower) >= 3:
        try:
            open_app(name_lower, match_closest=True, throw_error=True)
            return True, name_lower
        except Exception as e:
            return False, str(e)

    return False, "App not installed"


def _is_clean_web_fallback_brand(name_lower: str) -> bool:
    if not _CLEAN_BRAND_RE.match(name_lower):
        return False
    return len(name_lower.split()) <= 2


def resolve_to_url(target: str) -> str:
    raw = _clean_target(target)
    if not raw:
        return ""

    web_url = _normalize_web_url(raw)
    if web_url:
        return web_url

    if raw.lower().startswith("file:"):
        p = _file_uri_to_path(raw)
        if p is not None:
            try:
                return p.resolve().as_uri() if p.exists() else p.as_uri()
            except Exception:
                return raw
        return raw

    existing = _resolve_existing_local_path(raw)
    if existing is not None:
        try:
            return existing.as_uri()
        except Exception:
            return ""

    return ""


def open_url(target: str) -> Tuple[bool, str]:
    raw = _clean_target(target)
    if not raw:
        return False, "Empty target provided"

    if _WINDOWS_URI_RE.match(raw):
        return _open_windows_uri(raw)

    existing = _resolve_existing_local_path(raw)
    if existing is not None:
        if existing.is_file() and existing.suffix.lower() in _BROWSER_LOCAL_EXTENSIONS:
            try:
                uri = existing.as_uri()
                if webbrowser.open(uri) is False:
                    return False, f"Browser refused to open: {uri}"
                return True, f"Opened in browser: {existing}"
            except Exception as e:
                return False, f"Failed to open {existing}: {e}"
        return _open_local_path(existing)

    if _looks_like_local_path(raw):
        return False, f"Local path not found: {raw}"

    url = _normalize_web_url(raw)
    if not url:
        return False, f"Unsupported or invalid target: {target}"

    try:
        result = webbrowser.open(url)
        if result is False:
            return False, f"Browser refused to open: {url}"
        return True, f"Opened: {url}"
    except Exception as e:
        return False, f"Failed to open {url}: {e}"


def open_urls_batch(targets: List[str]) -> Tuple[List[str], List[str]]:
    opened, failed = [], []
    for t in targets or []:
        ok, msg = open_url(t)
        (opened if ok else failed).append(msg)
    return opened, failed


def open_any_app(apps_to_open, silent=False):
    opened = []
    failed = []

    if isinstance(apps_to_open, str):
        apps_to_open = [apps_to_open]

    for item in apps_to_open or []:
        raw = _clean_target(item)
        if not raw:
            continue
        name_lower = raw.lower()

        if _WINDOWS_URI_RE.match(raw):
            ok, msg = _open_windows_uri(raw)
            if ok:
                logger.info(msg)
                opened.append(raw)
            else:
                logger.error(msg)
                failed.append(raw)
            continue

        direct_url = _normalize_web_url(raw)
        if direct_url:
            ok, msg = open_url(direct_url)
            if ok:
                logger.info(msg)
                opened.append(f"{raw} (web)")
            else:
                logger.error(msg)
                failed.append(raw)
            continue

        existing_path = _resolve_existing_local_path(raw)
        if existing_path is not None:
            ok, msg = _open_local_path(existing_path)
            if ok:
                logger.info(msg)
                kind_tag = "folder" if existing_path.is_dir() else "file"
                opened.append(f"{existing_path.name or str(existing_path)} ({kind_tag})")
            else:
                logger.error(msg)
                failed.append(raw)
            continue

        if _looks_like_local_path(raw):
            logger.error(f"Local file or folder not found: {raw}")
            failed.append(raw)
            continue

        if name_lower in WEB_URLS:
            logger.info(f"Opening '{raw}' in browser...")
            ok, msg = open_url(WEB_URLS[name_lower])
            if ok:
                opened.append(f"{raw} (web)")
            else:
                logger.error(msg)
                failed.append(raw)
            continue

        builtin_res = _try_open_configured_or_builtin(name_lower)
        if builtin_res is not None:
            ok, msg = builtin_res
            if ok:
                logger.info(msg)
                opened.append(raw)
            else:
                logger.error(msg)
                failed.append(raw)
            continue

        logger.info(f"Attempting to open local app '{raw}'...")
        app_ok, app_info = _try_open_via_app_opener(name_lower)
        if app_ok:
            logger.info(f"Successfully opened local app: {app_info}")
            opened.append(raw)
            continue

        if _is_clean_web_fallback_brand(name_lower):
            logger.warning(f"App '{raw}' not found on system. Trying web fallback...")
            fallback_url = f"https://www.{name_lower.replace(' ', '')}.com"
            ok, msg = open_url(fallback_url)
            if ok:
                opened.append(f"{raw} (web)")
                logger.info(f"Successfully opened via web fallback: {raw}")
            else:
                logger.error(f"Failed to open '{raw}': {msg}")
                failed.append(raw)
        else:
            logger.error(f"Could not find or open '{raw}': {app_info}")
            failed.append(raw)

    if not silent and (opened or failed):
        try:
            success_names = [n for n in opened if " (web)" not in n]
            if success_names:
                logger.info(f"Sir, {', '.join(success_names)} khol diya.")
            if failed:
                logger.warning(f"Sir, {', '.join(failed)} nahi khul paaya.")
        except Exception:
            pass

    return opened


if __name__ == "__main__":
    apps_test = ["calculator", "youtube", "facebook"]
    opened_apps = open_any_app(apps_test)
    logger.info(f"Final Opened List: {opened_apps}")