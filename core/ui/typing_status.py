import json
import os
import platform
import time
import logging
import subprocess
import sys
import threading
from pathlib import Path

TYPING_STATUS_FILE = "Data/typing_status.json"
_popup_process = None
_popup_lock = threading.Lock()
_status_lock = threading.Lock()
_last_disk_write_ts = 0.0
_last_disk_status = None


def _is_agent_panel_active() -> bool:
    try:
        bg_mod = sys.modules.get("core.main.BackgroundServices")
        if bg_mod is None:
            return False
        fn = getattr(bg_mod, "is_agent_panel_running", None)
        return bool(fn()) if callable(fn) else False
    except Exception:
        return False


def _publish_via_zmq(status: str, text: str) -> bool:
    if not _is_agent_panel_active():
        return False
    try:
        status_mod = sys.modules.get("core.ui.agent_status")
        if status_mod is None:
            import core.ui.agent_status as status_mod
        fn = getattr(status_mod, "update_typing_status_zmq", None)
        if callable(fn):
            return bool(fn(status, text))
    except Exception as e:
        logging.debug(f"ZMQ typing update failed: {e}")
    return False


def _write_status_file(status: str, text: str = "") -> None:
    global _last_disk_write_ts, _last_disk_status
    tmp_path = f"{TYPING_STATUS_FILE}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        parent = os.path.dirname(TYPING_STATUS_FILE)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump({"status": status, "text": text}, f, ensure_ascii=False)
        for attempt in range(4):
            try:
                os.replace(tmp_path, TYPING_STATUS_FILE)
                _last_disk_write_ts = time.monotonic()
                _last_disk_status = status
                return
            except PermissionError:
                if attempt == 3:
                    raise
                time.sleep(0.015)
    except Exception as e:
        logging.error(f"Failed to update typing status: {e}")
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass


def is_popup_running() -> bool:
    if _is_agent_panel_active():
        return True
    with _popup_lock:
        return _popup_process is not None and _popup_process.poll() is None


def launch_popup():
    global _popup_process
    if _is_agent_panel_active():
        return

    with _popup_lock:
        if _popup_process is None or _popup_process.poll() is not None:
            current_file = Path(__file__).resolve()
            project_root = current_file.parent.parent.parent
            popup_path = project_root / "core" / "ui" / "Popup" / "Popup.py"

            if popup_path.exists():
                try:
                    creation_flags = (
                        subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0
                    )
                    _popup_process = subprocess.Popen(
                        [sys.executable, str(popup_path)],
                        cwd=str(project_root),
                        creationflags=creation_flags,
                    )
                    logging.info("Streaming Popup UI launched.")
                except Exception as e:
                    logging.error(f"Failed to launch popup: {e}")
            else:
                logging.error(f"Popup UI script not found at {popup_path}")


def update_typing_status(status: str, text: str = ""):
    clean_status = str(status or "idle")
    clean_text = str(text or "")
    with _status_lock:
        zmq_sent = _publish_via_zmq(clean_status, clean_text)
        if not zmq_sent:
            _write_status_file(clean_status, clean_text)
            return
        now = time.monotonic()
        if (
            clean_status != _last_disk_status
            or clean_status in ("completed", "idle", "hide")
            or (now - _last_disk_write_ts) >= 0.25
        ):
            _write_status_file(clean_status, clean_text)


def hide_typing_popup(immediate: bool = False):
    with _status_lock:
        zmq_sent = False
        if _is_agent_panel_active():
            try:
                status_mod = sys.modules.get("core.ui.agent_status")
                if status_mod is not None:
                    fn = getattr(status_mod, "hide_typing_popup_zmq", None)
                    if callable(fn):
                        zmq_sent = bool(fn(immediate=immediate))
            except Exception:
                zmq_sent = False
        if not zmq_sent or _last_disk_status != "idle":
            _write_status_file("idle", "")
