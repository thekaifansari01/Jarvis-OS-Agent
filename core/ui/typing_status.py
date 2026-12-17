import json
import os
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


def is_popup_running() -> bool:
    with _popup_lock:
        return _popup_process is not None and _popup_process.poll() is None


def launch_popup():
    global _popup_process

    with _popup_lock:
        if _popup_process is None or _popup_process.poll() is not None:
            current_file = Path(__file__).resolve()
            project_root = current_file.parent.parent.parent
            popup_path = project_root / "core" / "ui" / "Popup" / "Popup.py"

            if popup_path.exists():
                try:
                    _popup_process = subprocess.Popen([sys.executable, str(popup_path)])
                    logging.info("🖥️ Streaming Popup UI launched.")
                except Exception as e:
                    logging.error(f"Failed to launch popup: {e}")
            else:
                logging.error(f"Popup UI script not found at {popup_path}")


def update_typing_status(status: str, text: str = ""):
    with _status_lock:
        tmp_path = f"{TYPING_STATUS_FILE}.{os.getpid()}.{threading.get_ident()}.tmp"
        try:
            parent = os.path.dirname(TYPING_STATUS_FILE)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump({"status": status, "text": text}, f)
            for attempt in range(4):
                try:
                    os.replace(tmp_path, TYPING_STATUS_FILE)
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